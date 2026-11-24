#!/usr/bin/env python
"""把 translator/dist/医文译.exe 打成两个可直接分发的压缩包。

为什么要有这个脚本
------------------
exe 和分发包原来靠手工拼，出过两次事故：源码改完了 exe 没重建、zip 里装的
还是几小时前的旧 exe；以及包里漏了 extension 目录，界面上"一键安装扩展"
永远不出现。这个脚本把三件事绑在一起：

  1. 检查 exe 是否比源码新，不新就拒绝打包（--force 可跳过）
  2. 按固定清单铺包内容（含 extension，剔除开发用的测试文件）
  3. 打 zip 并打印完整清单与体积

用法
----
    python build-packages.py                # 基础版 + 完整版
    python build-packages.py --lite-only    # 只打基础版
    python build-packages.py --no-zip       # 只铺目录，不打 zip
    python build-packages.py --force        # 无视 exe 新鲜度检查
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = ROOT / "translator" / "dist" / "医文译.exe"
WEB = ROOT / "translator" / "web"
GLOSSARY = ROOT / "glossary"
EXTENSION = ROOT / "extension"
TEMPLATES = ROOT / "packaging"
MODELS = ROOT / "translator" / "models"

# 完整版带的模型文件（向量表是 .npy，bge-m3 是 onnx）
MODEL_FILES = [
    ("bge-m3-int8/config.json", True),
    ("bge-m3-int8/tokenizer.json", True),
    ("bge-m3-int8/tokenizer_config.json", True),
    ("bge-m3-int8/special_tokens_map.json", True),
    ("bge-m3-int8/onnx/model_int8.onnx", True),
    ("aliases.json", False),
    ("terms.matrix.npy", False),
    ("terms.meta.json", False),
]

# extension 里给开发者用的东西，分发包不带
EXT_DEV_ONLY = {"e2e-test.js", "test-page.html", "test-terms.js", "make-icons.py"}

ZIP_LEVEL = 6


def say(msg: str = "") -> None:
    print(msg, flush=True)


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024.0
    return f"{n:.1f} GB"


def newest_source_mtime() -> tuple[float, Path]:
    """源码里最新的修改时间 —— 包括会打进 exe 的 py，和打进包的 web/extension。"""
    newest, where = 0.0, ROOT
    for base, patterns in (
        (ROOT / "translator", ("*.py",)),
        (WEB, ("*",)),
        (EXTENSION, ("*.js", "*.json", "*.html", "*.css")),
    ):
        if not base.is_dir():
            continue
        for pat in patterns:
            for p in base.rglob(pat):
                if p.is_file() and p.stat().st_mtime > newest:
                    newest, where = p.stat().st_mtime, p
    return newest, where


def check_exe(force: bool) -> bool:
    if not EXE.is_file():
        say(f"[X] 找不到 exe：{EXE}")
        say("    先跑：python -m PyInstaller build.spec --noconfirm  （在 translator/ 下）")
        return False
    exe_t = EXE.stat().st_mtime
    src_t, src_p = newest_source_mtime()
    exe_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(exe_t))
    src_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(src_t))
    say(f"  exe      {exe_s}  {human(EXE.stat().st_size)}")
    say(f"  最新源码 {src_s}  {src_p.relative_to(ROOT)}")
    if exe_t + 1 < src_t:
        say()
        say("[X] exe 比源码旧 —— 包里的程序会缺最新改动，拒绝打包。")
        say("    重新构建： cd translator && python -m PyInstaller build.spec --noconfirm")
        say("    确有理由跳过： 加 --force")
        return bool(force)
    say("  [OK] exe 不旧于源码")
    return True


def sync_file(src: Path, dst: Path) -> str:
    """同大小同时间就不复制，让完整版的 875 MB 模型不用每次重搬。"""
    if dst.is_file() and dst.stat().st_size == src.stat().st_size \
            and abs(dst.stat().st_mtime - src.stat().st_mtime) < 2:
        return "skip"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return "copy"


def sync_tree(src: Path, dst: Path, skip_names: set[str] | None = None) -> tuple[int, int]:
    copied = skipped = 0
    skip_names = skip_names or set()
    for p in sorted(src.rglob("*")):
        if not p.is_file() or p.name in skip_names:
            continue
        rel = p.relative_to(src)
        if sync_file(p, dst / rel) == "copy":
            copied += 1
        else:
            skipped += 1
    return copied, skipped


def write_readme(template: str, dst: Path) -> None:
    """说明文件写成 GBK + CRLF：中文 Windows 记事本双击即开，零配置。"""
    text = (TEMPLATES / template).read_text(encoding="utf-8")
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    dst.write_bytes(text.encode("gbk", errors="replace"))


def build_tree(target: Path, full: bool, stale_removed: list[str]) -> None:
    pkg = target / "医文译"
    if pkg.is_dir():
        # 只清掉已知会变的东西，模型目录留着（省 875 MB 的搬运）
        for name in ("医文译.exe", "使用说明.txt"):
            f = pkg / name
            if f.is_file():
                f.unlink()
        for name in ("extension", "out"):
            d = pkg / name
            if d.is_dir():
                shutil.rmtree(d)
    pkg.mkdir(parents=True, exist_ok=True)

    shutil.copy2(EXE, pkg / "医文译.exe")
    say("  [OK] 医文译.exe")

    c, s = sync_tree(GLOSSARY, pkg / "glossary")
    say(f"  [OK] glossary/  复制 {c}  跳过 {s}")

    c, s = sync_tree(EXTENSION, pkg / "extension", EXT_DEV_ONLY)
    say(f"  [OK] extension/ 复制 {c}  跳过 {s}")

    if full:
        for rel, _req in MODEL_FILES:
            src = MODELS / rel
            if not src.is_file():
                stale_removed.append(f"models/{rel}")
                continue
            sync_file(src, pkg / "models" / rel)
        say(f"  [OK] models/    {len(MODEL_FILES) - len(stale_removed)} 个文件")

    write_readme("使用说明-基础版.txt" if not full else "使用说明-完整版.txt", pkg / "使用说明.txt")
    say("  [OK] 使用说明.txt")


def make_zip(pkg_dir: Path, out: Path) -> int:
    total = sum(p.stat().st_size for p in pkg_dir.rglob("*") if p.is_file())
    say(f"  打包 {out.name}  未压缩 {human(total)} …")
    t0 = time.time()
    if out.exists():
        out.unlink()
    done = 0
    last = -1
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=ZIP_LEVEL) as zf:
        for p in sorted(pkg_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(pkg_dir)
            # out/ 是运行时产物，不该跟着包发出去
            if rel.parts and rel.parts[0] == "out":
                continue
            zf.write(p, arcname=str(Path(pkg_dir.name) / rel))
            done += p.stat().st_size
            pct = int(done / total * 100) if total else 0
            if pct >= last + 10:
                say(f"       {pct}%  {human(done)} / {human(total)}")
                last = pct
    say(f"  [OK] {out.name}  {human(out.stat().st_size)}  用时 {time.time()-t0:.0f}s")
    return out.stat().st_size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lite-only", action="store_true", help="只打基础版")
    ap.add_argument("--no-zip", action="store_true", help="只铺目录")
    ap.add_argument("--force", action="store_true", help="跳过 exe 新鲜度检查")
    args = ap.parse_args()

    say("=" * 56)
    say("  医文译 打包")
    say("=" * 56)
    if not check_exe(args.force):
        return 2

    targets = [(ROOT / "_pkg_lite", False)]
    if not args.lite_only:
        targets.append((ROOT / "_pkg_full", True))

    missing: list[str] = []
    for target, full in targets:
        label = "完整版" if full else "基础版"
        say()
        say(f"--- {label} → {target.name} ---")
        build_tree(target, full, missing)

    if missing:
        say()
        say(f"[!] 完整版缺模型文件，包会不完整：{', '.join(missing)}")
        say("    先跑： python setup-models.py   （在 translator/ 下）")

    if args.no_zip:
        say()
        say("已铺好目录，未打 zip。")
        return 0

    say()
    say("--- 压缩 ---")
    for target, full in targets:
        name = "医文译-完整版-v1.0.zip" if full else "医文译-基础版-v1.0.zip"
        make_zip(target / "医文译", ROOT / name)

    say()
    say("完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
