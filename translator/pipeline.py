"""翻译主流程：切分 → 匹配术语 → 并发调用 → 输出 + 质检。"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from deepseek import DEFAULT_MODEL, DeepSeekClient, SYSTEM_PROMPT, Usage
from segment import Block, load_document
from terms import TermIndex


@dataclass
class BlockResult:
    block: Block
    translated: str = ""
    terms: list[tuple[str, str]] = field(default_factory=list)
    cached: bool = False
    error: str = ""
    missing_terms: list[str] = field(default_factory=list)


@dataclass
class JobResult:
    blocks: list[BlockResult]
    elapsed: float
    usage: Usage
    model: str
    total_terms_hit: int
    unique_terms: int


Progress = Callable[[int, int, str], None]


def _noop(done: int, total: int, msg: str) -> None:
    pass


# ---------------------------------------------------------------- 术语核对
def check_terms(translated: str, terms: list[tuple[str, str]]) -> list[str]:
    """译文里是否真的用上了指定译法（宽松比对：容错空格与标点）。

    只核对 3 字以上的译名：'疗效''反应''治疗' 这类两字词在中文里几乎必然以
    变体形式出现，逐条核对只会制造噪声。
    """
    if not translated:
        return []
    flat = re.sub(r"\s+", "", translated)
    missing: list[str] = []
    for _, tgt in terms:
        core = re.sub(r"\s+", "", tgt)
        if len(core) < 3:
            continue
        if core in flat:
            continue
        pieces = [core[i : i + 2] for i in range(0, max(len(core) - 1, 1), 2)]
        if pieces and all(p in flat for p in pieces):
            continue
        missing.append(tgt)
    return missing


# ---------------------------------------------------------------- 主流程
def translate_document(
    path: str,
    index: TermIndex,
    client: DeepSeekClient,
    *,
    max_chars: int = 1600,
    max_workers: int = 4,
    system_prompt: str = SYSTEM_PROMPT,
    context_chars: int = 280,
    progress: Progress = _noop,
) -> JobResult:
    t0 = time.time()
    blocks, kind = load_document(path, max_chars=max_chars)
    todo = [b for b in blocks if b.translate and b.text.strip()]
    progress(0, len(todo), f"载入 {os.path.basename(path)}（{kind}）：{len(blocks)} 块，待译 {len(todo)} 块")

    results: dict[int, BlockResult] = {}
    for b in blocks:
        results[b.idx] = BlockResult(block=b)
    for b in blocks:
        if not b.translate:
            results[b.idx].translated = b.text

    # 前文语境：按文档顺序取上一段的尾部，供模型接上指代与术语。
    # 原文是静态的，不依赖译文，因此不影响并发。
    ctx_map: dict[int, str] = {}
    if context_chars > 0:
        for i, b in enumerate(todo):
            if i == 0:
                continue
            tail = todo[i - 1].masked().strip()
            if tail:
                ctx_map[b.idx] = tail[-context_chars:]

    done = 0
    lock_holder = {"n": 0}

    def work(b: Block) -> None:
        nonlocal done
        pairs = index.match_pairs(b.masked())
        try:
            out, cached = client.translate(
                b.masked(), system_prompt=system_prompt, terms=pairs,
                context=ctx_map.get(b.idx, ""),
            )
            out = Block.unmask(out, b.protected)
        except Exception as exc:  # 单块失败不拖垮整篇
            results[b.idx].error = str(exc)
            out, cached = "", False
        r = results[b.idx]
        r.translated = out
        r.terms = pairs
        r.cached = cached
        if out:
            r.missing_terms = check_terms(out, pairs)
        with_cl = {"v": 0}
        done += 1
        n = done
        progress(n, len(todo), f"[{n}/{len(todo)}] {b.text[:34]}…")

    if todo:
        with cf.ThreadPoolExecutor(max_workers=max_workers) as pool:
            list(pool.map(work, todo))

    ordered = [results[b.idx] for b in blocks if b.translate or b.text.strip()]
    all_terms = [t for r in ordered for t in r.terms]
    return JobResult(
        blocks=ordered,
        elapsed=time.time() - t0,
        usage=client.usage,
        model=client.model,
        total_terms_hit=len(all_terms),
        unique_terms=len({a for a, _ in all_terms}),
    )


# ---------------------------------------------------------------- 输出
def render_bilingual(job: JobResult, title: str = "") -> str:
    lines: list[str] = []
    if title:
        lines += [f"# {title}", "", f"> 模型 `{job.model}` · 用时 {job.elapsed:.1f}s · 命中术语 {job.total_terms_hit} 次（去重 {job.unique_terms}）", ""]
    for r in job.blocks:
        b = r.block
        if b.kind == "table":
            lines += [b.text, ""]
            continue
        if not b.translate:
            continue
        if b.kind == "heading":
            lvl = b.level or 2
            quoted = "\n".join("> " + ln for ln in b.text.splitlines())
            # 标题也输出原文对照：解析端才能还原层级与双语标题
            lines += [quoted, "", f"{'#' * lvl} {r.translated or b.text}", ""]
            continue
        if r.error:
            lines += [f"> {b.text}", "", f"*[翻译失败：{r.error}]*", ""]
            continue
        # 原文用引用块，译文正常段落
        quoted = "\n".join("> " + ln for ln in b.text.splitlines())
        lines += [quoted, "", r.translated, ""]
    return "\n".join(lines).rstrip() + "\n"


def render_target(job: JobResult, title: str = "") -> str:
    lines: list[str] = []
    if title:
        lines += [f"# {title}", ""]
    for r in job.blocks:
        b = r.block
        if not b.translate:
            if b.kind == "table":
                lines += [b.text, ""]
            continue
        if b.kind == "heading":
            lvl = b.level or 2
            lines += [f"{'#' * lvl} {r.translated or b.text}", ""]
        elif r.translated:
            lines += [r.translated, ""]
    return "\n".join(lines).rstrip() + "\n"


def render_report(job: JobResult) -> dict:
    warnings = []
    for r in job.blocks:
        if r.error:
            warnings.append({"type": "error", "text": r.block.text[:60], "detail": r.error})
        if r.missing_terms:
            warnings.append(
                {
                    "type": "term_miss",
                    "text": r.block.text[:60],
                    "terms": r.missing_terms[:8],
                }
            )
    return {
        "model": job.model,
        "elapsed_sec": round(job.elapsed, 1),
        "blocks": len(job.blocks),
        "blocks_failed": sum(1 for r in job.blocks if r.error),
        "blocks_cached": sum(1 for r in job.blocks if r.cached),
        "terms_hit": job.total_terms_hit,
        "terms_unique": job.unique_terms,
        "prompt_tokens": job.usage.prompt_tokens,
        "completion_tokens": job.usage.completion_tokens,
        "total_tokens": job.usage.total,
        "warnings": warnings,
    }


def to_payload(job: JobResult) -> dict:
    """给 Web UI 的结构化结果。"""
    items = []
    for r in job.blocks:
        b = r.block
        items.append(
            {
                "kind": b.kind,
                "level": b.level,
                "src": b.text,
                "dst": r.translated,
                "terms": [list(t) for t in r.terms],
                "cached": r.cached,
                "error": r.error,
                "miss": r.missing_terms,
            }
        )
    return {"blocks": items, "report": render_report(job)}


def save_outputs(job: JobResult, out_dir: str, stem: str, title: str = "") -> dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "bilingual": os.path.join(out_dir, f"{stem}.bilingual.md"),
        "target": os.path.join(out_dir, f"{stem}.zh.md"),
        "report": os.path.join(out_dir, f"{stem}.report.json"),
    }
    with open(paths["bilingual"], "w", encoding="utf-8") as fh:
        fh.write(render_bilingual(job, title))
    with open(paths["target"], "w", encoding="utf-8") as fh:
        fh.write(render_target(job, title))
    with open(paths["report"], "w", encoding="utf-8") as fh:
        json.dump(render_report(job), fh, ensure_ascii=False, indent=2)
    return paths
