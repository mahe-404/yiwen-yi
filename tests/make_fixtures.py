"""生成测试用的输入文件（md / html / txt / pdf / 超长段落）。

为什么手写 PDF 而不装 reportlab：测试只需要一个能被 pypdf 抽出文本的合法 PDF，
手写 PDF 1.4 的最小结构就够，不必为跑测试再拉依赖。

用法： python tests/make_fixtures.py
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"

MED_MD = """# Chronic Kidney Disease and Pembrolizumab

## Background

Chronic kidney disease (CKD) is common in patients receiving immune checkpoint inhibitors.
Pembrolizumab, a PD-1 inhibitor, has been associated with acute kidney injury (AKI).

## Methods

We enrolled 412 patients with chronic kidney disease between January 2019 and March 2022.
Myocardial infarction and heart failure were recorded as adverse events of special interest.

| Characteristic | Cohort (n=412) | Control (n=380) |
|---|---|---|
| Age, median | 67 | 65 |
| eGFR, mL/min | 48 | 52 |

> This exploratory analysis was not powered for subgroup comparisons.

- Overall survival was similar between groups.
- Progression-free survival favored combination therapy.

Inline code such as `eGFR < 60` must survive translation untouched.

```python
# 这段代码不该被翻译
def egfr(creatinine, age, sex):
    return 141 * (min(creatinine / 0.9, 1) ** -0.411) * (0.993 ** age)
```

Concluding remark: renal function should be monitored monthly in this population.
"""

MED_HTML = """<!DOCTYPE html>
<html><head><title>Effect of Combination Therapy</title>
<style>.hidden{display:none}</style>
<script>var tracking = {id: 42};</script>
</head>
<body>
<nav>Home | About | Contact</nav>
<article>
  <h1>Combination Therapy in Advanced Disease</h1>
  <p>Patients with chronic kidney disease received pembrolizumab every three weeks.</p>
  <p>Acute kidney injury occurred in 12% of the cohort, and myocardial infarction in 3%.</p>
  <ul>
    <li>Overall survival was not significantly different.</li>
    <li>Adverse events were consistent with prior reports.</li>
  </ul>
  <pre>preformatted block should not be translated</pre>
  <p>Dosing followed the standard protocol with <code>200 mg IV</code> every 21 days.</p>
  <blockquote>These findings require prospective validation.</blockquote>
  <table><tr><th>Endpoint</th><th>HR</th></tr><tr><td>Death</td><td>0.92</td></tr></table>
  <svg><text>svg text ignored</text></svg>
  <noscript>enable javascript</noscript>
</article>
<footer>Copyright 2024</footer>
</body></html>
"""

PLAIN_TXT = """Chronic kidney disease is a major public health problem worldwide.

Pembrolizumab was administered intravenously every three weeks until progression.

Myocardial infarction was adjudicated by an independent committee.
"""

# 一段超长文本，用来验证 split_long 按句子聚合
LONG_PARA = " ".join(
    f"Sentence number {i} describes the effect of pembrolizumab on renal outcomes in cohort {i}."
    for i in range(1, 61)
)

PDF_LINES = [
    "Chronic Kidney Disease and Immune Checkpoint Inhibitors",
    "",
    "Patients with chronic kidney disease received pembrolizumab.",
    "Acute kidney injury was the primary safety endpoint.",
    "Myocardial infarction occurred in three patients.",
    "",
    "Overall survival did not differ between treatment arms.",
]


def write_min_pdf(path: Path, lines: list[str]) -> None:
    """写一个最小但合法的单页 PDF（Helvetica，ASCII 文本）。"""
    # 转义 PDF 字符串里的特殊字符
    def esc(s: str) -> str:
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    content_parts = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
    for line in lines:
        content_parts.append(f"({esc(line)}) Tj")
        content_parts.append("T*")
    content_parts.append("ET")
    stream = "\n".join(content_parts).encode("latin-1", "replace")

    objs: list[bytes] = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
    )
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        b"trailer\n<< /Size " + str(len(objs) + 1).encode() + b" /Root 1 0 R >>\n"
        b"startxref\n" + str(xref_at).encode() + b"\n%%EOF\n"
    )
    path.write_bytes(bytes(out))


def main() -> int:
    FIX.mkdir(parents=True, exist_ok=True)
    (FIX / "med.md").write_text(MED_MD, encoding="utf-8")
    (FIX / "med.html").write_text(MED_HTML, encoding="utf-8")
    (FIX / "plain.txt").write_text(PLAIN_TXT, encoding="utf-8")
    (FIX / "long.txt").write_text(LONG_PARA, encoding="utf-8")
    write_min_pdf(FIX / "med.pdf", PDF_LINES)
    for p in sorted(FIX.iterdir()):
        print(f"  {p.name:12} {p.stat().st_size:>7} B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
