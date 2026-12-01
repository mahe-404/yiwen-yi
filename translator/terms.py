"""术语索引：Aho-Corasick 自动机 + 边界校验 + 覆盖剪枝。

设计要点
--------
1. 4 万条术语 + 每段 1~2KB 文本，朴素 substring 扫描太慢；用 AC 自动机一次扫描 O(n)。
2. 短词必须做词边界校验，否则 `rat` 会命中 rate / accurate，`iron` 会命中 environment。
3. 长术语优先：`myocardial infarction` 命中后，内部的 `infarction` 不再重复注入。
4. 全大写缩写（PCR / CT / MRI）大小写敏感，避免 `ct` 乱命中。
"""
from __future__ import annotations

import csv
import os
import re
import sys
from collections import deque
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Term:
    source: str
    target: str
    cat: str


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    term: Term


class _Automaton:
    __slots__ = ("goto", "fail", "out")

    def __init__(self) -> None:
        self.goto: list[dict[str, int]] = [{}]
        self.fail: list[int] = [0]
        self.out: list[list[int]] = [[]]

    def add(self, word: str, idx: int) -> None:
        st = 0
        for ch in word:
            nxt = self.goto[st].get(ch)
            if nxt is None:
                nxt = len(self.goto)
                self.goto[st][ch] = nxt
                self.goto.append({})
                self.fail.append(0)
                self.out.append([])
            st = nxt
        self.out[st].append(idx)

    def build(self) -> None:
        q: deque[int] = deque()
        for st in self.goto[0].values():
            q.append(st)
            self.fail[st] = 0
        while q:
            r = q.popleft()
            for ch, u in self.goto[r].items():
                q.append(u)
                f = self.fail[r]
                while f and ch not in self.goto[f]:
                    f = self.fail[f]
                self.fail[u] = self.goto[f].get(ch, 0)
                if self.out[self.fail[u]]:
                    self.out[u] = self.out[u] + self.out[self.fail[u]]


def _is_alnum(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


_PLURAL_OK = ("es", "s")


def _boundary_ok(text: str, start: int, end: int, src_len: int, boundary_len: int) -> bool:
    """短词边界校验；允许英文复数与所有格后缀（rats / courses / patient's）。"""
    if src_len > boundary_len:
        return True
    if start > 0 and _is_alnum(text[start - 1]):
        return False
    if end >= len(text) or not _is_alnum(text[end]):
        return True
    for suf in _PLURAL_OK:
        seg = text[end : end + len(suf)].lower()
        if seg == suf:
            after = end + len(suf)
            if after >= len(text) or not _is_alnum(text[after]):
                return True
    # 所有格：rat's
    if text[end] == "'" or text[end] == "\u2019":
        after = end + 1
        if after < len(text) and text[after].lower() == "s":
            after += 1
            if after >= len(text) or not _is_alnum(text[after]):
                return True
    return False


class TermIndex:
    """加载术语 CSV，构建匹配索引。"""

    def __init__(
        self,
        csv_paths: Iterable[str],
        *,
        max_per_segment: int = 60,
        boundary_len: int = 8,
    ) -> None:
        self.max_per_segment = max_per_segment
        self.boundary_len = boundary_len
        self.terms: list[Term] = []
        self._lower: list[str] = []
        self._upper_only: list[bool] = []
        seen: set[str] = set()

        for path in csv_paths:
            if not os.path.exists(path):
                continue
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                for row in reader:
                    if len(row) < 2:
                        continue
                    src, tgt = row[0].strip(), row[1].strip()
                    if not src or not tgt or len(src) < 3:
                        continue
                    key = src.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    self.terms.append(Term(src, tgt, row[2].strip() if len(row) > 2 else ""))
                    self._lower.append(key)
                    self._upper_only.append(src.isupper() and len(src) <= 8)

        self._ac = _Automaton()
        for i, w in enumerate(self._lower):
            self._ac.add(w, i)
        self._ac.build()

    def __len__(self) -> int:
        return len(self.terms)

    # ------------------------------------------------------------------ 匹配
    def match(self, text: str) -> list[Hit]:
        if not text:
            return []
        low = text.lower()
        raw: list[tuple[int, int, int]] = []  # (start, end, term_idx)
        st = 0
        goto, fail, out = self._ac.goto, self._ac.fail, self._ac.out
        for i, ch in enumerate(low):
            while st and ch not in goto[st]:
                st = fail[st]
            st = goto[st].get(ch, 0)
            if out[st]:
                for idx in out[st]:
                    start = i - len(self._lower[idx]) + 1
                    raw.append((start, i + 1, idx))

        kept: list[tuple[int, int, int]] = []
        for start, end, idx in raw:
            src_lower = self._lower[idx]
            # 边界校验：短词两端不能贴着字母数字（允许复数后缀）
            if not _boundary_ok(text, start, end, len(src_lower), self.boundary_len):
                continue
            # 全大写缩写要求原文大小写一致
            if self._upper_only[idx] and text[start:end] != self.terms[idx].source:
                continue
            kept.append((start, end, idx))

        # 长术语优先，重叠即丢
        kept.sort(key=lambda t: (t[1] - t[0]), reverse=True)
        chosen: list[tuple[int, int, int]] = []
        seen_term: set[int] = set()
        for start, end, idx in kept:
            if idx in seen_term:
                continue
            if any(not (end <= s or start >= e) for s, e, _ in chosen):
                continue
            chosen.append((start, end, idx))
            seen_term.add(idx)

        chosen.sort(key=lambda t: t[0])
        return [Hit(s, e, self.terms[i]) for s, e, i in chosen][: self.max_per_segment]

    def match_pairs(self, text: str) -> list[tuple[str, str]]:
        return [(h.term.source, h.term.target) for h in self.match(text)]


def _collect_csvs(sources: Iterable[str]) -> list[str]:
    """把「目录 / CSV 文件」混合列表展开成去重后的 CSV 路径列表（保序）。"""
    out: list[str] = []
    for raw in sources:
        if not raw:
            continue
        p = os.path.abspath(os.path.expanduser(str(raw).strip()))
        if os.path.isdir(p):
            out.extend(
                sorted(
                    os.path.join(p, f)
                    for f in os.listdir(p)
                    if f.lower().endswith(".csv")
                )
            )
        elif os.path.isfile(p):
            out.append(p)
        else:
            print(f"[warn] 术语路径不存在，已跳过：{p}", file=sys.stderr)

    seen: set[str] = set()
    uniq: list[str] = []
    for f in out:
        k = os.path.normcase(f)
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


def load_index(glossary_dir, *, extra=None, extra_first: bool = False, **kwargs) -> TermIndex:
    """加载术语库。

    glossary_dir : 主术语库目录（仍接受单个目录字符串，向后兼容）
    extra        : 额外术语来源，可为目录或 .csv 文件；接受字符串或列表。
                   用于「按需加载」——论文/专题术语只在本次翻译生效，
                   不污染通用术语库。
    extra_first  : True 时让额外库排在主库之前。TermIndex 内部按 source
                   去重且「先到先得」，因此该开关等价于「额外库可覆盖主库
                   的同名术语」；默认 False，只做补充，主库译法优先。
    """
    sources = [glossary_dir] if isinstance(glossary_dir, (str, os.PathLike)) else list(glossary_dir)
    if extra:
        extra_list = [extra] if isinstance(extra, (str, os.PathLike)) else list(extra)
        sources = (extra_list + sources) if extra_first else (sources + extra_list)
    paths = _collect_csvs(sources)
    return TermIndex(paths, **kwargs)


if __name__ == "__main__":
    import sys
    import time

    # 默认读仓库根下的 glossary/，按本文件位置推，不写死绝对路径
    d = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "glossary"
    )
    t0 = time.time()
    idx = load_index(d)
    print(f"术语 {len(idx)} 条，构建 {time.time() - t0:.2f}s")

    samples = [
        "Patients with acute myocardial infarction received pembrolizumab. The rat model showed increased iron levels in the environment.",
        "The rats were fed a high-iron diet; the accurate rate of CT and MRI was compared. PCR was performed. Each rat's tail was measured.",
        "Chronic kidney disease patients with hypertension were randomized. Adverse events included neutropenia and rash in 12% of cases. "
        "The PI3K-Akt signaling pathway was activated, and oxidative stress increased in the tumor microenvironment. "
        "All animal experiments were approved by the institutional ethics committee and performed in accordance with the Guide for the Care and Use of Laboratory Animals.",
    ]
    for s in samples:
        t1 = time.time()
        hits = idx.match(s)
        cost = (time.time() - t1) * 1000
        print(f"\n[{len(hits)} 命中 / {cost:.2f}ms / {len(s)} 字符] {s[:46]}...")
        for h in hits:
            print(f"   {h.term.source!r} -> {h.term.target}")
