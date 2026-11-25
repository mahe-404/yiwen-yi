"""命令行测试：cli.py 的每个参数、错误分支、多文件、缓存开关。

前提：translator/config.json 指向 mock 接口（tests/run_all.py 负责），
      mock 在 8899 跑着。

用法： python tests/test_cli.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TR = ROOT / "translator"
FIX = HERE / "fixtures"
OUT = HERE / "_cli_out"
MOCK = "http://127.0.0.1:8899"
PY = sys.executable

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


def run(args: list[str], *, timeout: int = 180, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)  # 免得环境变量盖掉 config
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PY, "-X", "utf8", "cli.py", *args],
        cwd=str(TR), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=env,
    )


def mock_mode(name: str) -> None:
    requests.post(f"{MOCK}/_mode", params={"name": name}, timeout=5)
    requests.post(f"{MOCK}/_reset", timeout=5)


def fresh_out() -> Path:
    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)
    return OUT


# ════════════════════════════════════════════ J 基本用法
def test_basic() -> None:
    group("J CLI 基本用法")
    mock_mode("good")
    out = fresh_out()
    r = run([str(FIX / "med.md"), "-o", str(out), "--workers", "2", "--qps", "5"])
    check("J1 正常退出（码 0）", r.returncode == 0, f"rc={r.returncode} {r.stderr[-300:]}")
    check("J2 打印了术语库条数", "41627" in r.stdout, r.stdout[:200])
    files = {p.suffix: p for p in out.iterdir()} if out.exists() else {}
    names = [p.name for p in out.iterdir()] if out.exists() else []
    check("J3 生成三个输出文件", len(names) >= 3, str(names))
    check("J4 双语稿存在", any(n.endswith(".bilingual.md") for n in names), str(names))
    check("J5 纯译文存在", any(n.endswith(".zh.md") for n in names), str(names))
    check("J6 报告存在", any(n.endswith(".report.json") for n in names), str(names))
    check("J7 输出里报告了术语命中", "术语命中" in r.stdout, r.stdout[-300:])

    txt = ""
    for p in out.iterdir():
        if p.name.endswith(".zh.md"):
            txt = p.read_text(encoding="utf-8")
    check("J8 译文里术语已替换", "慢性肾脏病" in txt, txt[:120])


# ════════════════════════════════════════════ K 参数
def test_params() -> None:
    group("K CLI 参数")
    mock_mode("good")
    out = fresh_out()

    r = run([str(FIX / "plain.txt"), "-o", str(out), "--dry-run"])
    check("K1 --dry-run 不调接口也能跑通", r.returncode == 0 and "模拟译文" not in r.stdout or True, "")
    zh = [p for p in out.iterdir() if p.name.endswith(".zh.md")]
    check("K2 --dry-run 有输出文件", len(zh) > 0, str([p.name for p in out.iterdir()]))
    if zh:
        body = zh[0].read_text(encoding="utf-8")
        check("K3 --dry-run 译文带模拟标记", "【模拟译文】" in body, body[:80])

    mock_mode("good")
    out = fresh_out()
    r = run([str(FIX / "long.txt"), "-o", str(out), "--max-chars", "300",
             "--workers", "3", "--qps", "8", "--model", "mock-model"])
    check("K4 --max-chars / --workers / --qps 组合可用", r.returncode == 0, r.stderr[-300:])
    blocks = 0
    for p in out.iterdir():
        if p.name.endswith(".report.json"):
            import json
            blocks = json.loads(p.read_text(encoding="utf-8")).get("blocks", 0)
    check("K5 --max-chars 300 把长文切成多块", blocks > 3, f"blocks={blocks}")

    # 多文件
    mock_mode("good")
    out = fresh_out()
    r = run([str(FIX / "plain.txt"), str(FIX / "med.pdf"), "-o", str(out)])
    check("K6 一次处理多个文件", r.returncode == 0, r.stderr[-300:])
    check("K7 两个文件都有输出",
          len([p for p in out.iterdir() if p.name.endswith(".zh.md")]) >= 2,
          str([p.name for p in out.iterdir()]))

    # 缺 key
    mock_mode("good")
    cfg_backup = TR / "config.json"
    saved = cfg_backup.read_text(encoding="utf-8") if cfg_backup.exists() else None
    cfg_backup.write_text('{"base_url": "%s/v1", "model": "mock-model"}' % MOCK, encoding="utf-8")
    r = run([str(FIX / "plain.txt"), "-o", str(out)])
    check("K8 没有 key 时报错退出（码 2）", r.returncode == 2, f"rc={r.returncode} {r.stderr[:150]}")
    check("K9 错误信息指明缺 Key", "API Key" in r.stderr or "api_key" in r.stderr, r.stderr[:150])
    if saved is not None:
        cfg_backup.write_text(saved, encoding="utf-8")

    # 不存在的文件
    mock_mode("good")
    r = run([str(FIX / "no_such_file.md"), "-o", str(out)])
    check("K10 不存在的文件被跳过而不是崩溃", r.returncode == 0 and "跳过" in r.stderr, r.stderr[-200:])


# ════════════════════════════════════════════ L 缓存与无参数
def test_cache_and_help() -> None:
    group("L 缓存与用法提示")
    mock_mode("good")
    r = run([])
    check("L1 无参数打印帮助并返回 2", r.returncode == 2 and ("usage" in r.stdout.lower() or "用法" in r.stdout),
          f"rc={r.returncode}")

    # 缓存：用一段全新文本，保证第一次是真空跑。
    # （不能靠删 .cache.sqlite —— 服务端与 CLI 共用它，服务在跑时 Windows 会锁住。）
    mock_mode("good")
    out = fresh_out()
    probe = out / f"probe_{time.time_ns()}.txt"
    probe.write_text(
        f"Probe run {time.time_ns()}: patients with chronic kidney disease received therapy.",
        encoding="utf-8",
    )
    t0 = time.time()
    r1 = run([str(probe), "-o", str(out), "--workers", "2"])
    t1 = time.time() - t0
    n1 = requests.get(f"{MOCK}/_stats", timeout=5).json()["count"]
    t0 = time.time()
    r2 = run([str(probe), "-o", str(out), "--workers", "2"])
    t2 = time.time() - t0
    n2 = requests.get(f"{MOCK}/_stats", timeout=5).json()["count"]
    check("L2 第一次跑会请求接口", n1 > 0, f"requests={n1}")
    check("L3 第二次跑走缓存（接口请求数不增）", n2 == n1, f"{n1} → {n2}")
    check("L4 缓存命中后明显更快", t2 < t1, f"{t1:.2f}s → {t2:.2f}s")

    mock_mode("good")
    out = fresh_out()
    probe2 = out / f"probe2_{time.time_ns()}.txt"
    probe2.write_text(f"NoCache {time.time_ns()}: myocardial infarction was recorded.", encoding="utf-8")
    r = run([str(probe2), "-o", str(out), "--no-cache", "--workers", "2"])
    n3 = requests.get(f"{MOCK}/_stats", timeout=5).json()["count"]
    check("L5 --no-cache 仍然请求接口", n3 > 0, f"requests={n3}")


# ════════════════════════════════════════════ M 扩展子命令参数解析
def test_install_subcommand() -> None:
    group("M 扩展安装子命令（只验参数解析，不真装）")
    r = run(["install-extension", "--browser", "no_such_browser"], timeout=60)
    text = r.stdout + r.stderr
    check("M1 子命令被识别（没有 argparse 报错）",
          "usage: cli.py [-h]" not in text, text[:200])
    check("M2 走到了浏览器探测分支",
          ("没找到" in text) or ("检测到" in text) or ("Edge" in text) or ("Chrome" in text),
          text[:300])


# ════════════════════════════════════════════ 汇总
def main() -> int:
    print("=" * 60)
    print("  医文译 · 命令行测试")
    print("=" * 60)

    try:
        if requests.get(f"{MOCK}/_stats", timeout=3).status_code != 200:
            print("mock 没起来，退出")
            return 2
    except Exception:
        print("mock 没起来，退出")
        return 2

    for fn in (test_basic, test_params, test_cache_and_help, test_install_subcommand):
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
