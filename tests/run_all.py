"""一键跑完不需要浏览器的四层测试：引擎 / 接口 / 命令行。

它会自己起 mock 接口和服务端、临时改 translator/config.json，跑完还原并清理。
浏览器相关的两层（扩展链路、术语库工作台）单独跑，见 tests/README.md。

用法：
    python tests/run_all.py
    python tests/run_all.py --keep     # 跑完不停服务，方便手工点页面
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TR = ROOT / "translator"
PY = sys.executable
MOCK_PORT = 8899
WEB_PORT = 8770
CONFIG = TR / "config.json"

MOCK_CFG = {
    "base_url": f"http://127.0.0.1:{MOCK_PORT}/v1",
    "model": "mock-model",
    "api_key": "test-key-not-real",
    "workers": 2,
    "qps": 5,
}

procs: list[subprocess.Popen] = []


def say(msg: str) -> None:
    print(msg, flush=True)


def wait_http(url: str, timeout: float = 40.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if requests.get(url, timeout=2).status_code < 500:
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def start(script: str, cwd: Path, port_check: str) -> bool:
    log = HERE / (Path(script).stem + ".log")
    with open(log, "w", encoding="utf-8") as fh:
        p = subprocess.Popen([PY, "-X", "utf8", str(cwd / script)], cwd=str(cwd),
                             stdout=fh, stderr=subprocess.STDOUT)
    procs.append(p)
    return wait_http(port_check)


def run_script(name: str) -> int:
    say(f"\n{'=' * 60}\n  {name}\n{'=' * 60}")
    r = subprocess.run([PY, "-X", "utf8", str(HERE / name)], cwd=str(ROOT))
    return r.returncode


def main() -> int:
    keep = "--keep" in sys.argv

    say("准备测试素材 …")
    subprocess.run([PY, "-X", "utf8", str(HERE / "make_fixtures.py")], cwd=str(ROOT))

    say("起 mock 接口 …")
    if not start("mock_api.py", HERE, f"http://127.0.0.1:{MOCK_PORT}/_stats"):
        say("[X] mock 起不来（端口被占？）")
        return 2
    say(f"   OK  http://127.0.0.1:{MOCK_PORT}")

    saved = CONFIG.read_text(encoding="utf-8") if CONFIG.exists() else None
    CONFIG.write_text(json.dumps(MOCK_CFG, ensure_ascii=False, indent=2), encoding="utf-8")

    say("起服务端 …")
    if not start("server.py", TR, f"http://127.0.0.1:{WEB_PORT}/api/info"):
        say("[X] 服务端起不来")
        return 2
    say(f"   OK  http://127.0.0.1:{WEB_PORT}")

    codes = {}
    try:
        codes["引擎层"] = run_script("test_engine.py")
        codes["接口层"] = run_script("test_api.py")
        codes["命令行"] = run_script("test_cli.py")
    finally:
        if not keep:
            for p in procs:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
            if saved is None:
                CONFIG.unlink(missing_ok=True)
            else:
                CONFIG.write_text(saved, encoding="utf-8")
            for f in ("mock_api.log", "server.log"):
                p = HERE / f
                if p.exists():
                    p.unlink()

    say("\n" + "=" * 60)
    for k, v in codes.items():
        say(f"  {k:8} {'通过' if v == 0 else '有失败'}")
    say("=" * 60)
    say("浏览器相关两层单独跑：node tests/ext-e2e-translate.js / node tests/test_workbench.js")
    return 0 if all(v == 0 for v in codes.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
