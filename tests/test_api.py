"""HTTP 接口层测试：服务端每个端点、正常路径与错误分支。

前提：translator/config.json 指向 mock 接口（tests/run_all.py 会临时写好并还原），
      server.py 已在 127.0.0.1:8770 运行。

用法： python tests/test_api.py [--base http://127.0.0.1:8770]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8770"
HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"

RESULTS: list[tuple[str, str, bool, str]] = []
GROUP = "?"


def group(name: str) -> None:
    global GROUP
    GROUP = name
    print(f"\n── {name} " + "─" * max(0, 52 - len(name)))


def check(name: str, cond: bool, detail: str = "") -> bool:
    RESULTS.append((GROUP, name, bool(cond), detail))
    print(f"  {'✓' if cond else '✗'} {name}" + (f"   {detail}" if detail and not cond else ""))
    return bool(cond)


def wait_job(job_id: str, timeout: float = 60.0) -> dict:
    t0 = time.time()
    p: dict = {}
    while time.time() - t0 < timeout:
        p = requests.get(f"{BASE}/api/progress/{job_id}", timeout=10).json()
        if p.get("status") in ("done", "error"):
            return p
        time.sleep(0.3)
    return p


# ════════════════════════════════════════════════════ E 页面与元信息
def test_meta() -> None:
    group("E 页面与元信息")
    r = requests.get(BASE + "/", timeout=15)
    check("E1 首页 200", r.status_code == 200, str(r.status_code))
    for token, label in (
        ("<title>医文译", "E2 标题"),
        ('id="btnGo"', "E3 开始翻译按钮"),
        ('id="text"', "E4 粘贴框"),
        ('id="btnSet"', "E5 设置按钮"),
        ('data-tab="both"', "E6 对照视图标签"),
        ("extStatus", "E7 扩展状态块"),
    ):
        check(f"{label}存在", token in r.text, token)

    r = requests.get(BASE + "/web/index.html", timeout=15)
    check("E8 静态资源路由可用", r.status_code == 200, str(r.status_code))

    info = requests.get(BASE + "/api/info", timeout=15).json()
    check("E9 术语条数 41,969", info.get("terms") == 41969, str(info.get("terms")))
    check("E10 返回模型名", bool(info.get("model")), str(info.get("model")))
    check("E11 返回接口地址", "base_url" in info, str(info))
    check("E12 has_key 反映配置真值", info.get("has_key") is True, str(info.get("has_key")))


# ════════════════════════════════════════════════════ F 扩展检测
def test_extension() -> None:
    group("F 浏览器扩展检测")
    r = requests.get(BASE + "/api/extension", timeout=40)
    check("F1 接口 200", r.status_code == 200, str(r.status_code))
    d = r.json()
    check("F2 taken 字段齐全",
          all(k in d for k in ("ext_dir", "browsers", "can_auto_install")), str(list(d)))
    check("F3 找到浏览器", len(d.get("browsers", [])) > 0,
          str(d.get("browsers")))
    if d.get("browsers"):
        b = d["browsers"][0]
        check("F4 浏览器条目含判断结果",
              all(k in b for k in ("name", "installed", "detail", "running")), str(b))
    check("F5 can_auto_install 为真（extension 目录存在）",
          d.get("can_auto_install") is True, str(d.get("can_auto_install")))
    check("F6 ext_dir 指向仓库 extension", d.get("ext_dir", "").endswith("extension"),
          d.get("ext_dir", ""))


# ════════════════════════════════════════════════════ G 语义召回
def test_semantic() -> None:
    group("G 语义召回")
    st = requests.get(BASE + "/api/semantic/status", timeout=60).json()
    check("G1 语义层就绪（模型与索引都在）", st.get("ready") is True,
          str(st.get("note"))[:90])

    r = requests.get(BASE + "/api/semantic/search", params={"q": "心梗", "k": 5}, timeout=60)
    d = r.json()
    check("G2 搜索接口 200", r.status_code == 200, str(r.status_code))
    check("G3 ready=true", d.get("ready") is True, str(d.get("note"))[:90])
    hits = d.get("hits") or []
    check("G4 有召回结果", len(hits) > 0, str(len(hits)))
    if hits:
        top = hits[0]
        check("G5 结果结构完整", all(k in top for k in ("source", "target", "score")), str(top))
        check("G6 分数在 0~1", 0 <= top["score"] <= 1, str(top["score"]))
        joined = " ".join(f"{h['source']} {h['target']}" for h in hits)
        check("G7 「心梗」能招回心肌梗死", "心肌梗死" in joined, joined[:100])
        check("G8 返回耗时字段", isinstance(d.get("ms"), int), str(d.get("ms")))

    r = requests.get(BASE + "/api/semantic/search", params={"q": "thyroid storm", "k": 5}, timeout=60)
    d2 = r.json()
    hits2 = d2.get("hits") or []
    check("G9 英文查询也能召回", len(hits2) > 0, str(len(hits2)))
    if hits2:
        check("G10 英文查询首条相关（甲状腺危象）",
              "甲状腺" in hits2[0]["target"], str(hits2[0]))

    r = requests.options(BASE + "/api/semantic/search", timeout=15)
    check("G11 CORS 预检放行", r.headers.get("Access-Control-Allow-Origin") == "*",
          str(r.headers.get("Access-Control-Allow-Origin")))

    r = requests.get(BASE + "/api/semantic/search", params={"q": ""}, timeout=15)
    check("G12 空查询返回 400", r.status_code == 400, str(r.status_code))


# ════════════════════════════════════════════════════ H 翻译任务
def test_translate() -> None:
    group("H 翻译任务（走 mock 接口）")
    text = (
        "Patients with chronic kidney disease received pembrolizumab every three weeks.\n\n"
        "Acute kidney injury was the primary safety endpoint.\n\n"
        "Myocardial infarction occurred in three patients."
    )

    r = requests.post(BASE + "/api/translate",
                      data={"text": text, "workers": "2", "qps": "5"}, timeout=60)
    check("H1 提交任务 200", r.status_code == 200, str(r.status_code))
    job = r.json()
    check("H2 返回 job_id", "job_id" in job, str(job))
    if "job_id" not in job:
        return
    jid = job["job_id"]

    p = wait_job(jid)
    check("H3 任务跑完", p.get("status") == "done", str(p))
    check("H4 进度计数正确", p.get("done") == p.get("total") and p.get("total", 0) > 0, str(p))
    check("H5 有耗时字段", isinstance(p.get("elapsed"), (int, float)), str(p.get("elapsed")))

    res = requests.get(f"{BASE}/api/result/{jid}", timeout=30).json()
    check("H6 结果含五段结构",
          all(k in res for k in ("blocks", "bilingual", "target", "report", "paths")), str(list(res)))
    blocks = res.get("blocks") or []
    check("H7 三块全部译出", len(blocks) == 3 and all(b.get("dst") for b in blocks),
          f"{len(blocks)} 块")
    check("H8 译文确实被替换成中文（术语生效）",
          blocks and "慢性肾脏病" in blocks[0]["dst"], blocks[0]["dst"][:70] if blocks else "")
    check("H9 术语对已记录", bool(blocks and blocks[0].get("terms")), str(blocks[0].get("terms")[:3]) if blocks else "")
    rep = res.get("report") or {}
    check("H10 报告 terms_hit > 0", rep.get("terms_hit", 0) > 0, str(rep.get("terms_hit")))
    check("H11 报告无失败块", rep.get("blocks_failed") == 0, str(rep.get("blocks_failed")))
    check("H12 术语未落实警告为空（mock 听话）",
          not [w for w in rep.get("warnings", []) if w.get("type") == "term_miss"],
          str(rep.get("warnings"))[:100])

    # 三种下载
    for kind, label, ext in (("bilingual", "H13 下载双语稿", ".md"),
                             ("target", "H14 下载纯译文", ".md"),
                             ("report", "H15 下载报告", ".json")):
        d = requests.get(f"{BASE}/api/download/{jid}/{kind}", timeout=30)
        ok = d.status_code == 200 and len(d.content) > 100
        check(f"{label}（{kind}）", ok, f"{d.status_code} {len(d.content)}B")
        if kind == "report" and ok:
            try:
                json.loads(d.content.decode("utf-8"))
                check("H16 报告文件是合法 JSON", True)
            except Exception as exc:
                check("H16 报告文件是合法 JSON", False, str(exc))


# ════════════════════════════════════════════════════ I 上传与错误分支
def test_upload_and_errors() -> None:
    group("I 文件上传与错误分支")
    with open(FIX / "med.html", "rb") as fh:
        r = requests.post(BASE + "/api/translate",
                          files={"file": ("med.html", fh, "text/html")},
                          data={"workers": "2", "qps": "5"}, timeout=60)
    check("I1 上传 HTML 提交成功", r.status_code == 200, str(r.status_code))
    if r.status_code == 200:
        jid = r.json()["job_id"]
        p = wait_job(jid)
        check("I2 上传的文件跑完", p.get("status") == "done", str(p))
        res = requests.get(f"{BASE}/api/result/{jid}", timeout=30).json()
        check("I3 上传结果有块", len(res.get("blocks") or []) > 0, str(len(res.get("blocks") or [])))
        check("I4 输出文件名用了上传的名字", "med" in str(res.get("paths")), str(res.get("paths")))

    r = requests.post(BASE + "/api/translate", data={"text": "   "}, timeout=20)
    check("I5 空内容返回 400", r.status_code == 400, str(r.status_code))

    r = requests.get(BASE + "/api/progress/不存在的任务", timeout=20)
    check("I6 未知任务进度返回 404", r.status_code == 404, str(r.status_code))

    r = requests.get(BASE + "/api/result/不存在的任务", timeout=20)
    check("I7 未知任务结果返回 404", r.status_code == 404, str(r.status_code))

    r = requests.get(BASE + "/api/download/不存在的任务/bilingual", timeout=20)
    check("I8 未知任务下载返回 404", r.status_code == 404, str(r.status_code))

    # 演练模式：不花钱也能跑通
    r = requests.post(BASE + "/api/translate",
                      data={"text": "Chronic kidney disease is common.", "dry_run": "1"}, timeout=30)
    check("I9 演练模式可提交", r.status_code == 200, str(r.status_code))
    if r.status_code == 200:
        p = wait_job(r.json()["job_id"])
        check("I10 演练模式跑完", p.get("status") == "done", str(p))


# ════════════════════════════════════════════════════ 汇总
def main() -> int:
    global BASE
    arg = sys.argv[1:]
    if "--base" in arg:
        BASE = arg[arg.index("--base") + 1]

    print("=" * 60)
    print("  医文译 · HTTP 接口测试")
    print(f"  {BASE}")
    print("=" * 60)

    for fn in (test_meta, test_extension, test_semantic, test_translate, test_upload_and_errors):
        try:
            fn()
        except Exception as exc:
            print(f"\n[!] {fn.__name__} 崩溃：{exc!r}")
            RESULTS.append((GROUP, f"{fn.__name__} 整体", False, repr(exc)))

    total = len(RESULTS)
    failed = [r for r in RESULTS if not r[2]]
    print("\n" + "=" * 60)
    print(f"  共 {total} 项，通过 {total - len(failed)}，失败 {len(failed)}")
    if failed:
        print("\n  失败明细：")
        for g, n, _, d in failed:
            print(f"    [{g}] {n}  {d}")
    print("=" * 60)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
