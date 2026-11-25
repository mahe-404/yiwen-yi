"""引擎层测试：术语匹配、文档切分、翻译管线、缓存、重试、限速、术语质检。

不依赖真 API —— 走 tests/mock_api.py 那个会记录 prompt 的假接口，
所以能直接断言「术语到底有没有进 prompt」这种真问题。

用法：
    python tests/test_engine.py [--mock http://127.0.0.1:8899]
"""
from __future__ import annotations

import os
import shutil
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "translator"))

import requests  # noqa: E402

from deepseek import DeepSeekClient  # noqa: E402
from pipeline import render_report, save_outputs, translate_document  # noqa: E402
from segment import load_document, parse_html, parse_text, split_long  # noqa: E402
from terms import load_index  # noqa: E402

FIX = HERE / "fixtures"
OUT = HERE / "_out"
MOCK = "http://127.0.0.1:8899"
GLOSSARY = ROOT / "glossary"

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


def skip(name: str, why: str) -> None:
    RESULTS.append((GROUP, name, True, f"SKIP: {why}"))
    print(f"  – {name}   (跳过：{why})")


def mock_alive() -> bool:
    try:
        return requests.get(f"{MOCK}/_stats", timeout=3).status_code == 200
    except Exception:
        return False


def mock_mode(name: str) -> None:
    requests.post(f"{MOCK}/_mode", params={"name": name}, timeout=5)
    requests.post(f"{MOCK}/_reset", timeout=5)


def mock_dump() -> dict:
    return requests.get(f"{MOCK}/_dump", timeout=10).json()


def mock_count() -> int:
    return requests.get(f"{MOCK}/_stats", timeout=5).json()["count"]


def client(mode_ref: str = "good", **kw) -> DeepSeekClient:
    return DeepSeekClient(
        "test-key-not-real",
        base_url=f"{MOCK}/v1",
        model="mock-model",
        qps=kw.pop("qps", 50),
        cache_path=kw.pop("cache_path", None),
        dry_run=False,
        **kw,
    )


# ════════════════════════════════════════════════════════ A 术语匹配
def test_terms() -> None:
    group("A 术语库与匹配")
    idx = load_index(str(GLOSSARY))
    check("A1 库条数 41,627", len(idx) == 41627, f"实际 {len(idx)}")

    pairs = idx.match_pairs("patients with chronic kidney disease")
    d = dict(pairs)
    check("A2 命中 chronic kidney disease → 慢性肾脏病", d.get("chronic kidney disease") == "慢性肾脏病", str(d))
    check("A3 命中 patient → 患者", d.get("patient") == "患者", str(d))

    pairs = idx.match_pairs("acute myocardial infarction after therapy")
    srcs = [a for a, _ in pairs]
    check("A4 长术语优先命中 myocardial infarction",
          "myocardial infarction" in srcs, str(srcs))
    check("A5 剪枝：infarction 不再单独出现", "infarction" not in srcs, str(srcs))

    pairs = idx.match_pairs("the rate of adverse events was low")
    srcs = [a.lower() for a, _ in pairs]
    check("A6 边界校验：rate 不误命中 rat", "rat" not in srcs, str(srcs))
    check("A7 边界校验：rate 本身能命中", "rate" in srcs, str(srcs))

    pairs = idx.match_pairs("we used a rat model")
    check("A8 单独出现的 rat 正常命中", "rat" in [a.lower() for a, _ in pairs], str(pairs))

    up = [a for a, _ in idx.match_pairs("PCR was positive")]
    low = [a for a, _ in idx.match_pairs("pcr was negative")]
    check("A9 全大写缩写 PCR 命中", "PCR" in up, str(up))
    check("A10 小写 pcr 不命中", not low, str(low))

    pairs = idx.match_pairs("Chronic Kidney Disease")
    check("A11 普通术语大小写不敏感",
          any(a.lower() == "chronic kidney disease" for a, _ in pairs), str(pairs))

    check("A12 空文本返回空", idx.match_pairs("") == [])

    pairs = idx.match_pairs("OCT was performed in the ophthalmology cohort")
    d = dict(pairs)
    # 已知边界：库里 OCT 是产科「缩宫素激惹试验」，眼科应为「光学相干断层扫描」
    if d.get("OCT") == "缩宫素激惹试验":
        print(f"  ℹ A13 已知跨科歧义复现：OCT → {d['OCT']}（眼科文献里应是「光学相干断层扫描」）")
        check("A13 跨科歧义（已记录为已知边界）", True)
    else:
        check("A13 跨科歧义（已记录为已知边界）", False, f"实际 {d.get('OCT')}")


# ════════════════════════════════════════════════════════ B 切分
def test_segment() -> None:
    group("B 文档切分")
    md = (FIX / "med.md").read_text(encoding="utf-8")
    blocks = parse_text(md, md=True)

    kinds = [b.kind for b in blocks]
    check("B1 md 标题识别为 heading", "heading" in kinds, str(kinds))
    check("B2 md 表格不翻译",
          any(b.kind == "table" and not b.translate for b in blocks), "没有 table 块")

    code_block = [b for b in blocks if "def egfr" in b.text]
    check("B3 md 代码块未被当成正文切出", not code_block, f"切出了 {len(code_block)} 块")

    prot = [p for b in blocks for p in b.protected]
    check("B4 行内代码进 protected", any("eGFR < 60" in p for p in prot), str(prot[:3]))
    holder = [b for b in blocks if "must survive translation" in b.text]
    if holder:
        check("B5 行内代码在正文里变成占位符",
              "eGFR < 60" not in holder[0].text, holder[0].text[:80])
        check("B6 占位符可还原",
              "eGFR < 60" in holder[0].__class__.unmask(holder[0].text, holder[0].protected),
              holder[0].text[:80])
    else:
        check("B5 行内代码在正文里变成占位符", False, "没找到含该句的块")

    html = (FIX / "med.html").read_text(encoding="utf-8")
    hb = parse_html(html)
    joined = " ".join(b.text for b in hb)
    check("B6 html 抓到正文段落", "chronic kidney disease received pembrolizumab" in joined, joined[:120])
    check("B7 html 跳过 script", "tracking" not in joined)
    check("B8 html 跳过 style", "display:none" not in joined)
    check("B9 html 跳过 pre", "preformatted block" not in joined)
    check("B10 html 跳过 nav", "Home | About" not in joined)
    check("B11 html 跳过 footer", "Copyright" not in joined)
    check("B12 html 跳过 svg", "svg text ignored" not in joined)
    check("B13 html 抓到表格单元格", any("0.92" in b.text for b in hb), str([b.text for b in hb if b.kind == "para"][:3]))
    check("B14 html 抓到 blockquote 内容",
          "prospective validation" in joined, str([b.kind for b in hb]))

    pblocks, kind = load_document(str(FIX / "med.pdf"))
    check("B15 pdf 类型识别", kind == "pdf", kind)
    ptxt = " ".join(b.text for b in pblocks).lower()
    check("B16 pdf 抽出正文",
          "pembrolizumab" in ptxt and "myocardial infarction" in ptxt, ptxt[:100])

    tblocks, kind = load_document(str(FIX / "plain.txt"))
    check("B17 txt 段落数 3", len(tblocks) == 3, f"实际 {len(tblocks)}")

    long_blocks, _ = load_document(str(FIX / "long.txt"), max_chars=400)
    check("B18 超长段落被切成多块", len(long_blocks) > 1, f"实际 {len(long_blocks)}")
    check("B19 每块不超过 max_chars(400)",
          all(len(b.text) <= 400 for b in long_blocks),
          f"最长 {max(len(b.text) for b in long_blocks)}")
    check("B20 切分内容不丢句子",
          "Sentence number 60" in " ".join(b.text for b in long_blocks))


# ════════════════════════════════════════════════════════ C 管线 dry-run
def test_pipeline_dry() -> None:
    group("C 管线（演练模式，不调 API）")
    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    idx = load_index(str(GLOSSARY))
    c = DeepSeekClient("", dry_run=True, base_url=f"{MOCK}/v1")
    job = translate_document(str(FIX / "med.md"), idx, c, max_chars=800, max_workers=2)
    check("C1 块数 > 0", len(job.blocks) > 0, str(len(job.blocks)))
    paths = save_outputs(job, str(OUT), "med", title="med")
    check("C2 三个输出文件都存在", all(os.path.exists(p) for p in paths.values()), str(paths))
    check("C3 双语稿含原文与译文",
          "【模拟译文】" in Path(paths["bilingual"]).read_text(encoding="utf-8"))
    check("C4 纯译文不含原文对照标记",
          "> " not in Path(paths["target"]).read_text(encoding="utf-8")[:400])
    rep = render_report(job)
    check("C5 报告字段齐全",
          all(k in rep for k in ("blocks", "terms_hit", "total_tokens", "warnings")), str(list(rep)))
    check("C6 演练模式术语仍命中", rep["terms_hit"] > 0, f"terms_hit={rep['terms_hit']}")


# ════════════════════════════════════════════════════════ D 管线 + mock
def test_pipeline_live() -> None:
    group("D 管线（真 HTTP，指向 mock 接口）")
    if not mock_alive():
        for n in ("D1 术语进入 prompt", "D2 质检通过", "D3 质检报警", "D4 缓存命中",
                  "D5 并发", "D6 限速", "D7 重试", "D8 失败统计", "D9 usage"):
            skip(n, "mock 没起来")
        return

    idx = load_index(str(GLOSSARY))
    tx = FIX / "plain.txt"

    # --- D1 术语真的进了 prompt
    mock_mode("good")
    c = client()
    job = translate_document(str(tx), idx, c, max_chars=1600, max_workers=1)
    dump = mock_dump()
    reqs = dump["requests"]
    check("D1 请求真的发出去了", len(reqs) > 0, str(len(reqs)))
    if reqs:
        with_terms = [r for r in reqs if r["n_terms"] > 0]
        check("D2 prompt 里带上了术语对", len(with_terms) > 0, f"{len(with_terms)}/{len(reqs)}")
        sample_terms = {e.lower() for r in reqs for e, _ in r["terms"]}
        check("D3 术语内容确实是库里的（chronic kidney disease）",
              "chronic kidney disease" in sample_terms, str(sorted(sample_terms)[:6]))
        check("D4 system prompt 非空且含医学指令",
              bool(reqs[0]["system"]) and ("医学" in reqs[0]["system"] or "译" in reqs[0]["system"]),
              reqs[0]["system"][:60])

    # --- D5 good 模式：术语落实，质检不报警
    miss = [m for b in job.blocks for m in (b.missing_terms or [])]
    check("D5 good 模式术语全部落实（质检无 miss）", not miss, f"miss={miss[:5]}")

    # --- D6 ignore 模式：质检应报警
    mock_mode("ignore")
    c = client()
    job2 = translate_document(str(tx), idx, c, max_chars=1600, max_workers=1)
    miss2 = [m for b in job2.blocks for m in (b.missing_terms or [])]
    check("D6 ignore 模式术语未落实 → 质检报警", len(miss2) > 0, f"miss={miss2[:5]}")

    # --- D7 缓存命中
    mock_mode("good")
    cache_path = str(HERE / "_cache_test.sqlite")
    if os.path.exists(cache_path):
        os.remove(cache_path)
    c1 = client(cache_path=cache_path)
    translate_document(str(tx), idx, c1, max_chars=1600, max_workers=1)
    n_after_first = mock_count()
    c2 = client(cache_path=cache_path)
    job3 = translate_document(str(tx), idx, c2, max_chars=1600, max_workers=1)
    n_after_second = mock_count()
    check("D7 第二次不再请求接口", n_after_second == n_after_first,
          f"{n_after_first} → {n_after_second}")
    check("D8 缓存块标记 cached=True",
          any(b.cached for b in job3.blocks), str([b.cached for b in job3.blocks]))

    # --- D9 并发（用 slow 模式把请求拉长，否则 mock 几毫秒就返回，抓不到重叠）
    mock_mode("slow")
    c = client(qps=100)
    translate_document(str(tx), idx, c, max_chars=1600, max_workers=3)
    peak = requests.get(f"{MOCK}/_stats", timeout=8).json()["peak_concurrency"]
    check("D9 workers=3 时真并发（peak>=2）", peak >= 2, f"peak={peak}")

    # --- D10 限速
    mock_mode("good")
    c = client(qps=2)
    t0 = time.time()
    translate_document(str(FIX / "long.txt"), idx, c, max_chars=400, max_workers=3)
    elapsed = time.time() - t0
    check("D10 qps=2 时被限速（3 块耗时 >= 0.9s）", elapsed >= 0.9, f"{elapsed:.2f}s")

    # --- D11 重试：前 2 次 429
    mock_mode("flaky")
    c = client()
    try:
        job4 = translate_document(str(tx), idx, c, max_chars=1600, max_workers=1)
        errs = [b.error for b in job4.blocks if b.error]
        check("D11 429 后重试成功（无块失败）", not errs, f"errs={errs[:2]}")
    except Exception as exc:
        check("D11 429 后重试成功（无块失败）", False, f"抛异常 {exc}")

    # --- D12 失败统计
    mock_mode("error")
    c = client()
    job5 = translate_document(str(tx), idx, c, max_chars=1600, max_workers=1)
    failed = [b for b in job5.blocks if b.error]
    rep5 = render_report(job5)
    check("D12 接口持续 500 → 块被标失败", len(failed) > 0, f"失败 {len(failed)} 块")
    check("D13 报告如实统计失败数", rep5.get("blocks_failed", 0) > 0, str(rep5.get("blocks_failed")))

    # --- D14 usage
    mock_mode("good")
    c = client()
    job6 = translate_document(str(tx), idx, c, max_chars=1600, max_workers=1)
    check("D14 token 用量被累计", job6.usage.total > 0, str(job6.usage.total))

    # Windows 上 sqlite 连接刚关可能有短暂锁，删不掉不算失败
    for p in (cache_path,):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


# ════════════════════════════════════════════════════════ 汇总
def main() -> int:
    arg = sys.argv[1:]
    global MOCK
    if "--mock" in arg:
        MOCK = arg[arg.index("--mock") + 1]

    print("=" * 60)
    print("  医文译 · 引擎层测试")
    print(f"  术语库 {GLOSSARY}")
    print(f"  mock   {MOCK}")
    print("=" * 60)

    for fn in (test_terms, test_segment, test_pipeline_dry, test_pipeline_live):
        try:
            fn()
        except Exception:
            print(f"\n[!] {fn.__name__} 崩溃：")
            traceback.print_exc()
            RESULTS.append((GROUP, f"{fn.__name__} 整体", False, "执行时抛异常"))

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
