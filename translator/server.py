"""本地 Web UI：Flask + 轮询进度。

启动：python server.py            → http://127.0.0.1:8770
"""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory

from deepseek import DEFAULT_BASE, DEFAULT_MODEL, DeepSeekClient
from pipeline import render_bilingual, render_target, save_outputs, to_payload, translate_document
from terms import load_index

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
OUT = os.path.join(HERE, "out")
DEFAULT_GLOSSARY = os.path.abspath(os.path.join(HERE, "..", "glossary"))
CONFIG_PATH = os.path.join(HERE, "config.json")

app = Flask(__name__, static_folder=None)

_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()
_INDEX = None
_INDEX_LOCK = threading.Lock()


def load_config() -> dict:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            pass
    return {}


def _split_paths(raw) -> list[str]:
    """把 "a;b,c" / 列表 拆成路径列表（供 glossary_extra 用）。"""
    if not raw:
        return []
    items = raw if isinstance(raw, (list, tuple)) else str(raw).replace(";", ",").split(",")
    out: list[str] = []
    for p in items:
        p = str(p).strip().strip('"').strip("'")
        if p:
            out.append(os.path.expanduser(p))
    return out


def _extra_glossary_conf() -> tuple[list[str], bool]:
    """读取额外术语库配置。

    优先级：环境变量 > config.json。
    YIWENYI_GLOSSARY_EXTRA      多个路径用 ; 或 , 分隔
    YIWENYI_GLOSSARY_EXTRA_WINS 1/true/yes 表示额外库可覆盖主库译法
    """
    cfg = load_config()
    raw = os.environ.get("YIWENYI_GLOSSARY_EXTRA") or cfg.get("glossary_extra")
    extra = _split_paths(raw)
    wins_raw = os.environ.get("YIWENYI_GLOSSARY_EXTRA_WINS")
    if wins_raw is None:
        wins = bool(cfg.get("glossary_extra_wins", False))
    else:
        wins = wins_raw.strip().lower() in ("1", "true", "yes", "on")
    return extra, wins


def get_index(glossary_dir: str):
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None:
            extra, wins = _extra_glossary_conf()
            if extra:
                mode = "覆盖主库" if wins else "仅补充，主库优先"
                print(f"[术语] 额外术语库 {len(extra)} 处（{mode}）：")
                for p in extra:
                    print(f"       {p}")
            _INDEX = load_index(glossary_dir, extra=extra or None, extra_first=wins)
        return _INDEX


# ---------------------------------------------------------------- 页面
@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/web/<path:name>")
def web_asset(name: str):
    return send_from_directory(WEB, name)


# ---------------------------------------------------------------- 术语库语义召回
# 独立打开的「术语库工作台.html」是 file:// 页面，origin 为 null，所以要显式放开 CORS。
# 语义层是可选的：没模型/没索引/没依赖时这里返回 ready=false，前端静默退回纯字面。
_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}


def _json_with_cors(payload: dict, code: int = 200):
    resp = jsonify(payload)
    resp.status_code = code
    for k, v in _CORS.items():
        resp.headers[k] = v
    return resp


@app.route("/api/semantic/status", methods=["GET", "OPTIONS"])
def semantic_status():
    if request.method == "OPTIONS":
        return _json_with_cors({})
    try:
        import semantic
        st = semantic.status()
        st["ready"] = semantic.available()
        st["note"] = semantic.note()
        return _json_with_cors(st)
    except Exception as exc:
        return _json_with_cors({"ready": False, "note": f"语义层不可用：{exc}"})


@app.route("/api/semantic/search", methods=["GET", "POST", "OPTIONS"])
def semantic_search():
    if request.method == "OPTIONS":
        return _json_with_cors({})
    q = (request.args.get("q") or (request.get_json(silent=True) or {}).get("q") or "").strip()
    if not q:
        return _json_with_cors({"error": "缺少 q"}, 400)
    try:
        k = int(request.args.get("k") or 20)
    except ValueError:
        k = 20
    try:
        import semantic
        if not semantic.available():
            return _json_with_cors({"ready": False, "hits": [], "note": semantic.note()})
        t0 = time.time()
        hits = semantic.search(q, k=k)
        return _json_with_cors({
            "ready": True,
            "done": True,
            "query": q,
            "ms": round((time.time() - t0) * 1000),
            "hits": [{"source": en, "target": zh, "score": round(sc, 4)} for en, zh, sc in hits],
            "note": semantic.note(),
        })
    except Exception as exc:
        return _json_with_cors({"ready": False, "hits": [], "note": f"语义召回失败：{exc}"})


# ---------------------------------------------------------------- 接口
@app.get("/api/info")
def info():
    cfg = load_config()
    try:
        idx = get_index(DEFAULT_GLOSSARY)
        n_terms = len(idx)
    except Exception:
        n_terms = 0
    return jsonify(
        {
            "terms": n_terms,
            "model": cfg.get("model", DEFAULT_MODEL),
            "base_url": cfg.get("base_url", DEFAULT_BASE),
            "has_key": bool(os.environ.get("DEEPSEEK_API_KEY") or cfg.get("api_key")),
            "glossary_dir": DEFAULT_GLOSSARY,
        }
    )


@app.get("/api/extension")
def extension_status():
    """检测浏览器扩展装了没。"""
    try:
        import install_ext as ie

        ext_dir = os.path.abspath(os.path.join(HERE, "..", "extension"))
        if not os.path.exists(os.path.join(ext_dir, "manifest.json")):
            alt = os.path.abspath(os.path.join(HERE, "extension"))
            if os.path.exists(os.path.join(alt, "manifest.json")):
                ext_dir = alt
        out = []
        for b in ie.find_browsers():
            ok, detail = ie.check(b, ext_dir)
            out.append({"name": b.name, "installed": ok, "detail": detail, "running": b.running})
        return jsonify({
            "ext_dir": ext_dir,
            "browsers": out,
            "can_auto_install": bool(out) and os.path.exists(os.path.join(ext_dir, "manifest.json")),
            "command": "python cli.py install-extension",
        })
    except Exception as exc:
        return jsonify({"error": str(exc), "browsers": [], "can_auto_install": False})


@app.post("/api/extension/install")
def extension_install():
    """一键安装：起一个脱离 Flask 的独立进程去干。

    必须独立的原因：这个接口返回的瞬间浏览器就要被关掉，用户页面会消失。
    真正的活（等 3 秒 → 关浏览器 → 带 --load-extension 重开 → 写结果页 → 打开结果页）
    交给 detached 进程，Flask 死不死都不影响它跑完。
    """
    import subprocess

    try:
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--install-extension-relaunch"]
            cwd = str(Path(sys.executable).resolve().parent)
        else:
            cmd = [sys.executable, os.path.join(HERE, "launcher.py"), "--install-extension-relaunch"]
            cwd = HERE
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags)
        return jsonify({"ok": True, "countdown": 3,
                        "msg": "3 秒后浏览器会关闭并重建，标签页会自动恢复"})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/api/translate")
def translate():
    cfg = load_config()
    api_key = request.form.get("api_key") or cfg.get("api_key") or os.environ.get("DEEPSEEK_API_KEY", "")
    dry_run = request.form.get("dry_run") == "1"
    if not api_key and not dry_run:
        return jsonify({"error": "缺少 API Key，请在设置里填或在环境变量 DEEPSEEK_API_KEY 中提供"}), 400

    model = request.form.get("model") or cfg.get("model") or DEFAULT_MODEL
    workers = int(request.form.get("workers") or cfg.get("workers", 4))
    qps = float(request.form.get("qps") or cfg.get("qps", 3))
    max_chars = int(request.form.get("max_chars") or cfg.get("max_chars", 1600))

    job_id = uuid.uuid4().hex[:12]
    upload = request.files.get("file")
    text = request.form.get("text") or ""

    if upload and upload.filename:
        raw = upload.read()
        name = upload.filename
        ext = os.path.splitext(name)[1].lower()
        os.makedirs(OUT, exist_ok=True)
        src_path = os.path.join(OUT, f"_in_{job_id}{ext}")
        with open(src_path, "wb") as fh:
            fh.write(raw)
        stem = os.path.splitext(name)[0]
    elif text.strip():
        os.makedirs(OUT, exist_ok=True)
        src_path = os.path.join(OUT, f"_in_{job_id}.md")
        with open(src_path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        stem = "粘贴文本"
    else:
        return jsonify({"error": "没有内容"}), 400

    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "id": job_id,
            "status": "running",
            "done": 0,
            "total": 0,
            "msg": "准备中…",
            "started": time.time(),
            "stem": stem,
            "result": None,
            "error": "",
        }

    def run() -> None:
        try:
            idx = get_index(DEFAULT_GLOSSARY)
            client = DeepSeekClient(
                api_key,
                model=model,
                base_url=cfg.get("base_url", DEFAULT_BASE),
                qps=qps,
                cache_path=None if dry_run else os.path.join(HERE, ".cache.sqlite"),
                dry_run=dry_run,
            )

            def on_progress(done: int, total: int, msg: str) -> None:
                with _JOBS_LOCK:
                    j = _JOBS.get(job_id)
                    if j:
                        j["done"], j["total"], j["msg"] = done, total, msg

            job = translate_document(
                src_path, idx, client,
                max_chars=max_chars, max_workers=workers, progress=on_progress,
            )
            paths = save_outputs(job, OUT, stem)
            payload = to_payload(job)
            payload["paths"] = paths
            payload["bilingual"] = render_bilingual(job)
            payload["target"] = render_target(job)
            with _JOBS_LOCK:
                _JOBS[job_id].update(status="done", msg="完成", result=payload)
        except Exception as exc:
            with _JOBS_LOCK:
                _JOBS[job_id].update(status="error", error=str(exc), msg="失败")
        finally:
            try:
                os.remove(src_path)
            except OSError:
                pass

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.get("/api/progress/<job_id>")
def progress(job_id: str):
    with _JOBS_LOCK:
        j = _JOBS.get(job_id)
        if not j:
            return jsonify({"error": "not found"}), 404
        return jsonify(
            {
                "id": j["id"],
                "status": j["status"],
                "done": j["done"],
                "total": j["total"],
                "msg": j["msg"],
                "error": j["error"],
                "elapsed": round(time.time() - j["started"], 1),
            }
        )


@app.get("/api/result/<job_id>")
def result(job_id: str):
    with _JOBS_LOCK:
        j = _JOBS.get(job_id)
        if not j:
            return jsonify({"error": "not found"}), 404
        return jsonify(j["result"] or {})


@app.get("/api/download/<job_id>/<kind>")
def download(job_id: str, kind: str):
    with _JOBS_LOCK:
        j = _JOBS.get(job_id)
        if not j or not j.get("result"):
            return jsonify({"error": "not found"}), 404
        paths = j["result"].get("paths", {})
    path = paths.get(kind)
    if not path or not os.path.exists(path):
        return jsonify({"error": "no file"}), 404
    return send_file(path, as_attachment=True, download_name=os.path.basename(path))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    print("医文译 Web UI → http://127.0.0.1:8770")
    app.run(host="127.0.0.1", port=8770, debug=False, threaded=True)
