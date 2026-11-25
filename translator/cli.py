"""命令行入口：python cli.py <文件...> [-o 输出目录] [--dry-run]"""
from __future__ import annotations

import argparse
import json
import os
import sys

from deepseek import DEFAULT_BASE, DEFAULT_MODEL, DeepSeekClient
from pipeline import save_outputs, translate_document
from terms import load_index

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_GLOSSARY = os.path.abspath(os.path.join(HERE, "..", "glossary"))
CONFIG_PATH = os.path.join(HERE, "config.json")


def load_config() -> dict:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}
    return {}


def resolve_key(cli_key: str | None, cfg: dict) -> str:
    return (
        cli_key
        or os.environ.get("DEEPSEEK_API_KEY")
        or cfg.get("api_key", "")
        or ""
    )


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # 子命令：安装/重载浏览器扩展（不参与翻译的参数解析）
    if argv and argv[0] in ("install-extension", "install-ext", "install"):
        from install_ext import install

        ext_dir = os.path.abspath(os.path.join(HERE, "..", "extension"))
        browser = None
        rest = argv[1:]
        i = 0
        # 逐个走，认出 --browser 的值 —— 早先的写法把所有非 -- 开头的词都当目录，
        # 于是 `install-extension --browser chrome` 会把 "chrome" 当扩展目录，
        # 报「这个目录里没有 manifest.json」。
        while i < len(rest):
            a = rest[i]
            if a == "--browser" and i + 1 < len(rest):
                browser = rest[i + 1]
                i += 2
                continue
            if not a.startswith("--"):
                ext_dir = a
            i += 1
        if not browser:
            browser = next(
                (argv[i + 1] for i, a in enumerate(argv) if a == "--browser" and i + 1 < len(argv)),
                None,
            )
        return install(
            ext_dir,
            browser_name=browser,
            assume_yes="--yes" in argv or "-y" in argv,
        )

    ap = argparse.ArgumentParser(description="医学文献翻译器（DeepSeek）")
    ap.add_argument("inputs", nargs="*", help="待译文件：txt / md / html / pdf")
    ap.add_argument("-o", "--out", default=os.path.join(HERE, "out"), help="输出目录")
    ap.add_argument("--glossary", default=DEFAULT_GLOSSARY, help="术语库目录")
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--max-chars", type=int, default=None, help="单块最大字符数")
    ap.add_argument("--qps", type=float, default=None, help="每秒请求数上限")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="不调 API，只验证管线")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args(argv)

    cfg = load_config()
    model = args.model or cfg.get("model") or DEFAULT_MODEL
    base_url = args.base_url or cfg.get("base_url") or DEFAULT_BASE
    workers = args.workers or int(cfg.get("workers", 4))
    max_chars = args.max_chars or int(cfg.get("max_chars", 1600))
    qps = args.qps if args.qps is not None else float(cfg.get("qps", 3.0))
    cache_path = None if args.no_cache else (cfg.get("cache_path") or os.path.join(HERE, ".cache.sqlite"))
    key = resolve_key(args.api_key, cfg)

    if not args.inputs:
        ap.print_help()
        return 2
    if not key and not args.dry_run:
        print("缺少 API Key：设置环境变量 DEEPSEEK_API_KEY，或在 translator/config.json 里填 api_key。", file=sys.stderr)
        return 2

    print(f"加载术语库 … {args.glossary}")
    index = load_index(args.glossary)
    print(f"  术语 {len(index)} 条")

    client = DeepSeekClient(
        key, model=model, base_url=base_url, qps=qps,
        cache_path=cache_path, dry_run=args.dry_run,
    )
    os.makedirs(args.out, exist_ok=True)

    for path in args.inputs:
        if not os.path.exists(path):
            print(f"跳过（不存在）：{path}", file=sys.stderr)
            continue
        stem = os.path.splitext(os.path.basename(path))[0]

        def show(done: int, total: int, msg: str) -> None:
            if args.verbose or done == total or done == 0 or done % 10 == 0:
                pct = (done / total * 100) if total else 100
                print(f"  [{pct:5.1f}%] {msg}")

        job = translate_document(
            path, index, client,
            max_chars=max_chars, max_workers=workers, progress=show,
        )
        paths = save_outputs(job, args.out, stem, title=stem)
        print(
            f"✔ {stem}: {len(job.blocks)} 块 · 术语命中 {job.total_terms_hit} · "
            f"{job.elapsed:.1f}s · tokens {job.usage.total}"
        )
        for k, v in paths.items():
            print(f"    {k:10} {v}")

    if client.cache:
        print(f"缓存条目 {client.cache.count()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
