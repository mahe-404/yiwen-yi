"""恢复语义召回所需的模型与索引（一次性）。

拿到这个包的人不用重新理解任何东西，跑一条命令就行：

    python setup-models.py

它会：
1. 检查 models/bge-m3-int8/ 下的模型文件，缺的从 HuggingFace 下（支持断点续传）
2. 检查 models/terms.vectors.npz，没有就调 semantic.build() 全量编码
3. 自检：编一个词，打印最近邻

模型 542 MB + 索引 314 MB，都不进安装包 —— 太大，而且完全可重建。
换机器、换目录、重装系统都跑这一条。

网络：国内下 HuggingFace 需要代理。三种给法，任选其一：
    python setup-models.py --proxy http://127.0.0.1:7897
    set HTTPS_PROXY=http://127.0.0.1:7897 && python setup-models.py
    或用镜像：python setup-models.py --mirror https://hf-mirror.com
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE / "models" / "bge-m3-int8"
INDEX = HERE / "models" / "terms.vectors.npz"

REPO = "Xenova/bge-m3"
FILES = [
    ("config.json", 0.001),
    ("tokenizer.json", 16.3),
    ("tokenizer_config.json", 0.001),
    ("special_tokens_map.json", 0.001),
    ("onnx/model_int8.onnx", 542.1),
]


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def have(path: Path, expect_mb: float) -> bool:
    """存在的判定：文件在，且大小不小于期望的 95%（防半截文件）。"""
    if not path.is_file():
        return False
    size_mb = path.stat().st_size / 1e6
    return size_mb >= expect_mb * 0.95


def download(base: str, proxy: str | None, log=print) -> bool:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    ok = True
    for rel, expect in FILES:
        out = MODEL_DIR / rel
        if have(out, expect):
            log(f"  ✓ {rel:<30} 已存在 ({human(out.stat().st_size)})")
            continue
        url = f"{base}/{REPO}/resolve/main/{rel}"
        out.parent.mkdir(parents=True, exist_ok=True)
        log(f"  ↓ {rel}  ({expect} MB)")
        cmd = [
            "curl", "-L", "-C", "-", "--retry", "5", "--retry-delay", "3",
            "--retry-all-errors", "--progress-bar", "-o", str(out), "-A", "Mozilla/5.0", url,
        ]
        if proxy:
            cmd[1:1] = ["-x", proxy]
        t0 = time.time()
        rc = subprocess.call(cmd)
        if rc != 0 or not have(out, expect):
            log(f"  ✗ {rel} 下载失败（curl 退出码 {rc}）")
            log(f"    手动下载：{url}")
            log(f"    放到：{out}")
            ok = False
            continue
        log(f"    ✓ {rel}  {human(out.stat().st_size)}  {time.time()-t0:.0f}s")
    return ok


def build_index(log=print) -> bool:
    if INDEX.is_file():
        log(f"  ✓ 向量表已存在 ({human(INDEX.stat().st_size)})")
        return True
    log("  构建向量表（41,969 条 × 2 侧，约 8 分钟）…")
    sys.path.insert(0, str(HERE))
    try:
        import semantic
        semantic.build(log=log)
        return INDEX.is_file()
    except Exception as exc:
        log(f"  ✗ 构建失败：{exc}")
        return False


def selfcheck(log=print) -> bool:
    sys.path.insert(0, str(HERE))
    try:
        import semantic
    except Exception as exc:
        log(f"  ✗ 导入 semantic 失败：{exc}")
        return False
    if not semantic.available():
        log(f"  ✗ 未就绪：{semantic.note()}")
        log("    依赖缺失的话：pip install numpy onnxruntime tokenizers")
        return False
    t0 = time.time()
    hits = semantic.search("心梗", k=3)
    cost = (time.time() - t0) * 1000
    if not hits:
        log(f"  ✗ 查询返回空：{semantic.note()}")
        return False
    log(f"  ✓ 「心梗」→ {hits[0][1]}（{hits[0][2]:.3f}，{cost:.0f}ms）")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="恢复语义召回的模型与索引")
    ap.add_argument("--proxy", default=os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY"))
    ap.add_argument("--mirror", default="https://huggingface.co",
                    help="huggingface.co 或 https://hf-mirror.com")
    ap.add_argument("--skip-download", action="store_true")
    ap.add_argument("--skip-index", action="store_true")
    args = ap.parse_args()

    print("=" * 60)
    print("医文译 · 语义召回环境恢复")
    print("=" * 60)

    print("\n[1/3] 依赖")
    missing = []
    for mod in ("numpy", "onnxruntime", "tokenizers"):
        try:
            __import__(mod)
            print(f"  ✓ {mod}")
        except ImportError:
            print(f"  ✗ {mod} 缺失")
            missing.append(mod)
    if missing:
        print(f"\n先装依赖：\n    pip install {' '.join(missing)}")
        return 2

    if not args.skip_download:
        print("\n[2/3] 模型文件")
        if not download(args.mirror.rstrip("/"), args.proxy):
            return 3
    else:
        print("\n[2/3] 模型文件（跳过）")

    if not args.skip_index:
        print("\n[3/3] 向量表")
        if not build_index():
            return 4
    else:
        print("\n[3/3] 向量表（跳过）")

    print("\n自检")
    ok = selfcheck()
    print("\n" + ("就绪。启动服务：python server.py → http://127.0.0.1:8770"
                  if ok else "未就绪，看上面的报错"))
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
