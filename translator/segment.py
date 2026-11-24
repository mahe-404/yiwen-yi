"""文档切分：把 txt / md / html / pdf 拆成可翻译的块。

规则
----
* 按空行切自然段；超长段落再按句子聚合到目标长度。
* Markdown 代码块、表格、HTML 的 <script>/<style>/<pre> 不翻译。
* 行内代码与 <code>/<kbd> 用占位符保护，翻译后原样还原。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

PLACEHOLDER = "\u2e28{}\u2e29"  # ⸨n⸩
_PH_RE = re.compile(r"\u2e28(\d+)\u2e29")


@dataclass
class Block:
    idx: int
    text: str
    kind: str = "para"           # para / heading / list / quote / table
    translate: bool = True
    protected: list[str] = field(default_factory=list)
    level: int = 0               # heading 层级

    def masked(self) -> str:
        """把保护片段换成占位符后的文本。"""
        out = self.text
        for i, seg in enumerate(self.protected):
            out = out.replace(seg, PLACEHOLDER.format(i), 1)
        return out

    @staticmethod
    def unmask(text: str, protected: list[str]) -> str:
        def sub(m: re.Match[str]) -> str:
            i = int(m.group(1))
            return protected[i] if i < len(protected) else m.group(0)

        return _PH_RE.sub(sub, text)


# ---------------------------------------------------------------- 句子切分
_SENT_END = re.compile(r"(?<=[.!?\u3002\uff01\uff1f])\s+|(?<=\n)")


def split_long(text: str, max_chars: int) -> list[str]:
    """把超长段落按句子聚合成若干块。"""
    if len(text) <= max_chars:
        return [text]
    parts = [p for p in _SENT_END.split(text) if p and p.strip()]
    out: list[str] = []
    buf = ""
    for p in parts:
        if buf and len(buf) + len(p) + 1 > max_chars:
            out.append(buf.strip())
            buf = p
        else:
            buf = f"{buf} {p}" if buf else p
    if buf.strip():
        out.append(buf.strip())
    return out


# ---------------------------------------------------------------- 文本 / Markdown
_MD_FENCE = re.compile(r"^```.*?^```", re.S | re.M)
_MD_TABLE = re.compile(r"^\s*\|.*\|\s*$")
_INLINE_CODE = re.compile(r"`[^`\n]+`")


def parse_text(content: str, *, max_chars: int = 1600, md: bool = False) -> list[Block]:
    blocks: list[Block] = []
    guard: list[str] = []

    if md:
        # 代码块整体挖掉，原位留标记
        def stash(m: re.Match[str]) -> str:
            guard.append(m.group(0))
            return f"\n\n{PLACEHOLDER.format(len(guard) - 1)}\n\n"
        content = _MD_FENCE.sub(stash, content)

    def stash_inline(m: re.Match[str]) -> str:
        guard.append(m.group(0))
        return PLACEHOLDER.format(len(guard) - 1)

    content = _INLINE_CODE.sub(stash_inline, content)

    for raw in re.split(r"\n\s*\n", content):
        chunk = raw.strip()
        if not chunk:
            continue
        if _MD_TABLE.match(chunk.splitlines()[0]):
            blocks.append(Block(len(blocks), chunk, "table", False))
            continue
        if chunk.startswith("#"):
            m = re.match(r"^(#{1,6})\s*", chunk)
            level = len(m.group(1)) if m else 2
            body = re.sub(r"^#{1,6}\s*", "", chunk, flags=re.M).strip()
            for piece in split_long(body, max_chars):
                blocks.append(Block(len(blocks), piece, "heading", level=level))
            continue
        if re.match(r"^(\s*[-*+]\s|\s*\d+[.)]\s)", chunk):
            kind = "list"
        elif chunk.startswith(">"):
            kind = "quote"
        else:
            kind = "para"
        for piece in split_long(chunk, max_chars):
            blocks.append(Block(len(blocks), piece, kind))

    for b in blocks:
        b.protected = guard
    return blocks


# ---------------------------------------------------------------- HTML
_BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "blockquote", "figcaption"}
_SKIP_TAGS = {"script", "style", "pre", "code", "noscript", "nav", "footer", "svg"}


def parse_html(html: str, *, max_chars: int = 1600) -> list[Block]:
    try:
        from lxml import html as LH
    except ImportError:  # 退化：粗暴去标签
        plain = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
        plain = re.sub(r"(?s)<[^>]+>", "\n\n", plain)
        return parse_text(plain, max_chars=max_chars)

    doc = LH.fromstring(html)
    for bad in doc.xpath("//script|//style|//noscript|//svg"):
        bad.getparent().remove(bad)

    blocks: list[Block] = []
    for el in doc.iter():
        tag = (el.tag if isinstance(el.tag, str) else "").lower()
        if tag not in _BLOCK_TAGS:
            continue
        # 跳过嵌套在 skip 标签里的
        if any((a.tag if isinstance(a.tag, str) else "") in _SKIP_TAGS for a in el.iterancestors()):
            continue
        protected: list[str] = []
        for code in el.xpath(".//code|.//kbd|.//samp"):
            txt = "".join(code.itertext())
            if txt.strip():
                protected.append(txt.strip())
        text = " ".join("".join(el.itertext()).split())
        if not text:
            continue
        kind = "heading" if tag.startswith("h") else ("list" if tag == "li" else "para")
        level = int(tag[1]) if (tag.startswith("h") and len(tag) == 2 and tag[1].isdigit()) else 0
        for piece in split_long(text, max_chars):
            blocks.append(Block(len(blocks), piece, kind, True, protected, level))
    return blocks


# ---------------------------------------------------------------- PDF
def parse_pdf(path: str, *, max_chars: int = 1600) -> list[Block]:
    from pypdf import PdfReader

    reader = PdfReader(path)
    pages: list[str] = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")
    text = "\n\n".join(pages)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # PDF 抽出来的句子常被硬换行切断，先接回去
    text = re.sub(r"(?<=[a-z,])\n(?=[a-z])", " ", text)
    return parse_text(text, max_chars=max_chars)


# ---------------------------------------------------------------- 入口
def load_document(path: str, *, max_chars: int = 1600) -> tuple[list[Block], str]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return parse_pdf(path, max_chars=max_chars), "pdf"
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        content = fh.read()
    if ext in (".html", ".htm"):
        return parse_html(content, max_chars=max_chars), "html"
    if ext in (".md", ".markdown"):
        return parse_text(content, max_chars=max_chars, md=True), "md"
    return parse_text(content, max_chars=max_chars), "txt"


if __name__ == "__main__":
    import sys

    for p in sys.argv[1:]:
        bs, kind = load_document(p)
        n_tr = sum(1 for b in bs if b.translate)
        print(f"\n== {os.path.basename(p)}  ({kind})  块 {len(bs)} / 可译 {n_tr}")
        for b in bs[:6]:
            print(f"   [{b.kind:7}] {b.text[:80]}")
