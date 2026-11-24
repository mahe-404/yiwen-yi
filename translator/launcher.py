"""exe 入口：起服务 + 开浏览器 + 按住不放。

为什么单独一个 launcher：
server.py 是"被 import 和直接运行"两用的，进了 exe 之后路径全变了
（sys._MEIPASS），直接在 server.py 里塞 frozen 判断会把模块搞脏。
这里只做三件事：解析数据目录、起服务、开浏览器。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

PORT = 8770


def _fix_console_encoding() -> None:
    """exe 双击时控制台代码页是系统默认（中文 Windows = 936）。

    Python 3.12 默认往 stdout 写 UTF-8，在 936 控制台上中文全是 ``ҽ����``。
    按系统代码页重新配置，中文就正常了；英文系统上 locale 会给出 cp1252/utf-8，同样成立。
    """
    try:
        import locale
        enc = locale.getpreferredencoding(False) or "utf-8"
    except Exception:
        enc = "utf-8"
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding=enc, errors="replace")
        except Exception:
            pass


def base_dir() -> Path:
    """exe 旁边那个目录 —— 术语库、模型、输出都放这儿，不塞进 exe 里。

    这样换术语库、加模型都不用重新打包。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_dir() -> Path:
    """打包进 exe 的只读资源（前端页面等）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", base_dir()))
    return Path(__file__).resolve().parent


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def probe_owner(port: int, timeout: float = 1.5) -> tuple[str, dict | str]:
    """端口上跑的是不是医文译自己。

    为什么需要：只看端口占用就打开浏览器，会出现"我明明双击的是新下载的包，
    看到的却是另一个目录里跑着的旧版本"——静默连错服务，最难排查。
    这里用 /api/info 的返回形状认亲。

    返回 ('self', info) / ('other', 说明) / ('unknown', 异常文本)。
    """
    import urllib.request

    try:
        url = f"http://127.0.0.1:{port}/api/info"
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = resp.read().decode("utf-8", "replace")
        import json as _json
        info = _json.loads(data)
        if isinstance(info, dict) and "glossary_dir" in info and "terms" in info:
            return "self", info
        return "other", data[:200]
    except Exception as exc:  # noqa: BLE001 —— 认不出就是 unknown，一律当不能用处理
        return "unknown", str(exc)


def decide_port(preferred: int) -> tuple[int, str]:
    """返回 (可用端口, 说明)。

    说明取值：
      ""            直接用这个端口
      "self:<库路径>" 端口上已经是医文译自己
      "all-busy"    往后 10 个端口都不行

    只在首选端口上做一次 /api/info 探活（最多 0.8s），后面的候选只看端口空不空 ——
    逐个探活会让撞车时启动慢十几秒，而那种情况下用户要的只是"换个位置起来"。
    """
    if not port_in_use(preferred):
        return preferred, ""

    kind, info = probe_owner(preferred, timeout=0.8)
    if kind == "self":
        where = (info or {}).get("glossary_dir", "") if isinstance(info, dict) else ""
        return preferred, f"self:{where}"

    for candidate in range(preferred + 1, preferred + 11):
        if not port_in_use(candidate):
            return candidate, ""
    return preferred, "all-busy"


def banner(port: int) -> None:
    print()
    print("  ================================================")
    print("     医文译 · 医学文献翻译")
    print("  ================================================")
    print()
    print(f"  数据目录  {base_dir()}")
    print(f"  网页地址  http://127.0.0.1:{port}")
    print()


def setup_models(mirror: str = "https://hf-mirror.com") -> int:
    """下载语义模型并建索引。exe 版没有 setup-models.py，所以内联一份。

    用法：医文译.exe --setup-models [--mirror https://huggingface.co]
    """
    import urllib.request

    home = base_dir()
    model_dir = home / "models" / "bge-m3-int8"
    repo = "Xenova/bge-m3"
    files = [
        ("config.json", 0.001),
        ("tokenizer.json", 16.3),
        ("tokenizer_config.json", 0.001),
        ("special_tokens_map.json", 0.001),
        ("onnx/model_int8.onnx", 542.1),
    ]

    print()
    print("  ================================================")
    print("     语义搜索模型安装（约 542 MB）")
    print("  ================================================")
    print()

    model_dir.mkdir(parents=True, exist_ok=True)
    for rel, expect in files:
        out = model_dir / rel
        if out.is_file() and out.stat().st_size / 1e6 >= expect * 0.95:
            print(f"  [OK] {rel} 已存在")
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        url = f"{mirror.rstrip('/')}/{repo}/resolve/main/{rel}"
        print(f"  [..] 下载 {rel}  ({expect} MB)")
        tmp = out.with_suffix(out.suffix + ".part")
        start = tmp.stat().st_size if tmp.is_file() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        if start:
            req.add_header("Range", f"bytes={start}-")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "ab") as fh:
                done = start
                total = start + int(resp.headers.get("Content-Length") or 0)
                last = 0
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    pct = int(done / total * 100) if total else 0
                    if pct >= last + 5:
                        print(f"       {pct}%  {done/1e6:.0f}/{total/1e6:.0f} MB")
                        last = pct
        except Exception as exc:
            print(f"  [X] 下载失败：{exc}")
            print(f"      手动下载 {url}")
            print(f"      放到 {out}")
            return 3
        tmp.replace(out)
        print(f"  [OK] {rel}  {out.stat().st_size/1e6:.0f} MB")

    print()
    print("  建索引（41,627 条 × 2 侧，约 8 分钟）…")
    sys.path.insert(0, str(bundled_dir()))
    os.environ["MTERMS_HOME"] = str(home)
    try:
        import semantic
        semantic.build(log=print)
    except Exception as exc:
        print(f"  [X] 建索引失败：{exc}")
        return 4

    print()
    print("  自检…")
    hits = semantic.search("心梗", k=1)
    if hits:
        print(f"  [OK] 「心梗」→ {hits[0][1]}（{hits[0][2]:.3f}）")
        print()
        print("  装好了。重新启动本程序即可使用语义搜索。")
        return 0
    print(f"  [X] 自检失败：{semantic.note()}")
    return 5


def install_extension() -> int:
    """供 Web UI 调用的扩展安装入口（也支持命令行）。

    用 exe 自己作为宿主：打包后 sys.executable 就是 医文译.exe，
    subprocess 再拉一次自己加 --install-extension-relaunch 参数即可。
    源码运行时 sys.executable 是 python.exe，改用 install_ext 模块直接跑。
    """
    sys.path.insert(0, str(bundled_dir()))
    ext_dir = str(base_dir() / "extension")
    # 源码版扩展在项目根的 extension/，exe 版可能在 exe 旁边
    if not os.path.exists(os.path.join(ext_dir, "manifest.json")):
        alt = str(base_dir().parent / "extension")
        if os.path.exists(os.path.join(alt, "manifest.json")):
            ext_dir = alt

    import install_ext
    if "--install-extension-relaunch" in sys.argv:
        return install_ext.install_and_relaunch(ext_dir)
    return install_ext.install(ext_dir, assume_yes="--yes" in sys.argv)


def main() -> int:
    _fix_console_encoding()
    os.environ.setdefault("MTERMS_HOME", str(base_dir()))

    if "--install-extension" in sys.argv or "--install-extension-relaunch" in sys.argv:
        return install_extension()

    if "--setup-models" in sys.argv:
        mirror = "https://hf-mirror.com"
        if "--mirror" in sys.argv:
            i = sys.argv.index("--mirror")
            if i + 1 < len(sys.argv):
                mirror = sys.argv[i + 1]
        return setup_models(mirror)

    # 端口：先看是不是自己已经在跑，再决定复用还是往后挪
    port = PORT
    if "--port" in sys.argv:
        i = sys.argv.index("--port")
        if i + 1 < len(sys.argv):
            try:
                port = int(sys.argv[i + 1])
            except ValueError:
                print(f"  --port 给了个不是数字的值：{sys.argv[i + 1]}，忽略")
                port = PORT

    port, note = decide_port(port)
    if note == "all-busy":
        print(f"  ✗ 从 {port} 往后 10 个端口全被占用了，起不来服务。")
        print("    先关掉占端口的程序，或者指定一个空端口：")
        print(f"        医文译.exe --port 8899")
        return 7
    if note.startswith("self:"):
        where = note[5:]
        print(f"  已经有医文译在跑（端口 {port}），直接打开浏览器。")
        mine = os.path.normcase(str(Path(base_dir()) / "glossary"))
        if where and os.path.normcase(where) != mine:
            print(f"  注意：它读的是这个目录的术语库 —— {where}")
            print("        不是你刚双击的这一份。要开这一份，先关掉它的黑窗口。")
            print()
        webbrowser.open(f"http://127.0.0.1:{port}")
        time.sleep(2)
        return 0
    if port != PORT:
        print(f"  端口 {PORT} 被别的程序占着，改用 {port}。")

    banner(port)

    # 让 server 能找到 exe 旁边的数据
    sys.path.insert(0, str(bundled_dir()))
    import server  # noqa: E402  （必须在路径调整之后）

    server.HERE = str(base_dir())
    server.WEB = str(bundled_dir() / "web")
    server.OUT = str(base_dir() / "out")
    server.CONFIG_PATH = str(base_dir() / "config.json")

    # 术语库：exe 版在 exe 旁边；源码版在本文件的上级目录（项目根的 glossary/）
    g = base_dir() / "glossary"
    if not g.is_dir():
        alt = Path(__file__).resolve().parent.parent / "glossary"
        if alt.is_dir():
            g = alt
    server.DEFAULT_GLOSSARY = str(g)
    os.makedirs(server.OUT, exist_ok=True)

    # 术语库存在性提示 —— 别让人对着一个空库翻译
    g = Path(server.DEFAULT_GLOSSARY)
    n_csv = len(list(g.glob("*.csv"))) if g.is_dir() else 0
    if n_csv == 0:
        print(f"  ⚠ 没找到术语库：{g}")
        print("    把 glossary 文件夹放在 exe 旁边，否则翻译时不会注入任何术语。")
        print()

    # 等一会儿再开浏览器，避免打开时服务还没监听
    def opener() -> None:
        for _ in range(40):
            if port_in_use(port):
                webbrowser.open(f"http://127.0.0.1:{port}")
                return
            time.sleep(0.25)
        webbrowser.open(f"http://127.0.0.1:{port}")

    threading.Thread(target=opener, daemon=True).start()

    print("  关闭本窗口 = 停止服务")
    print()
    try:
        server.app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
