"""术语库语义召回 —— 可选层。

设计直接照搬 scheda 的 ``ragvec.py``（HF，AGPL-3.0）那套取舍，逐条对应：

1. **默认关闭**。不开的时候不 import numpy、不加载模型、行为与纯字面完全一致。
   接线的第一步不该改变任何人的现有结果。
2. **只在需要时补一路**。字面已经命中够多就不走向量 —— 字面 0.5ms，向量冷启动
   要几秒。自然语言改写型查询恰恰是字面 0 命中的那类，这个触发条件正对场景。
3. **任何异常都只降级、不报错**。模型缺失、numpy 缺失、ONNX 加载失败，一律返回
   None 并在 note 里写明原因，调用方退回纯字面。
4. **RRF 融合，k=60**。两路分数量纲不同（字面是"是否包含"，余弦是 0-1），
   直接加权相加没有意义。融合后的 score 是 RRF 值，不是余弦 —— 这点写进 note。

与 scheda 的差别：它是 HTTP 调 ollama，这里是本地 ONNX（onnxruntime + tokenizers），
不需要常驻服务，也不吃 GPU。

模型
----
``bge-m3`` int8 ONNX（Xenova 导出），1024 维，多语言。放 ``models/bge-m3-int8/``：
    onnx/model_int8.onnx   tokenizer.json   config.json
换模型只需改 ``MODEL_DIR`` 与 ``DIM``，向量表要一起重建。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

__all__ = [
    "DEFAULT_MODEL_DIR", "RRF_K", "available", "build", "search", "rrf_fuse",
    "note", "status",
]

HERE = Path(__file__).resolve().parent


def _home() -> Path:
    """数据目录：exe 版用 exe 旁边的，源码版用本文件所在目录。

    launcher.py 会设 MTERMS_HOME；PyInstaller 下 __file__ 指向临时解包目录，
    模型留在那儿的话每次重启都要重下一遍 542 MB，所以必须指回 exe 旁边。
    """
    env = os.environ.get("MTERMS_HOME")
    if env:
        return Path(env)
    return HERE


DEFAULT_MODEL_DIR = _home() / "models" / "bge-m3-int8"


def _index_paths() -> dict:
    """向量表两套格式并存：

    * ``terms.matrix.npy`` + ``terms.meta.json`` —— 裸 float32 + JSON，用 mmap 装载，
      实测 **0.02 秒**。341 MB 但启动瞬间完成。
    * ``terms.vectors.npz`` —— 压缩版，体积小（314 MB）但要解压，装载 2.8 秒。

    优先用 npy；没有就回退 npz。exe 版首次查询慢 10 秒基本都卡在 npz 解压上。
    """
    if os.environ.get("MTERMS_VECTORS"):
        return {"npy": Path(os.environ["MTERMS_VECTORS"]), "meta": None,
                "npz": Path(os.environ["MTERMS_VECTORS"])}
    d = _home() / "models"
    return {
        "npy": d / "terms.matrix.npy",
        "meta": d / "terms.meta.json",
        "npz": d / "terms.vectors.npz",
    }


DEFAULT_INDEX = _index_paths()["npz"]
RRF_K = 60
DIM = 1024
MAX_LEN = 64          # 术语是短语，64 token 绰绰有余；越大越慢
BATCH = 32

_LOCK = threading.Lock()
_SESSION = None
_TOKENIZER = None
_MATRIX = None        # (N, DIM) float32，已 L2 归一化
_META = None          # [(en, zh), ...] 与矩阵行一一对应
_NOTE = ""
_ALIASES = None       # 中文口语简称 → 标准全称


def _aliases() -> dict[str, str]:
    """医学中文简称表。实测 bge-m3 认不出「慢阻肺」（排第 19，0.819），
    但认得全称「慢性阻塞性肺疾病」（0.988）—— 做个查询展开就能补上。"""
    global _ALIASES
    if _ALIASES is None:
        path = Path(os.environ.get("MTERMS_ALIASES",
                                   Path(os.environ.get("MTERMS_MODEL_DIR", DEFAULT_MODEL_DIR)).parent / "aliases.json"))
        try:
            with open(path, "r", encoding="utf-8") as fh:
                _ALIASES = json.load(fh).get("aliases", {})
        except Exception:
            _ALIASES = {}
    return _ALIASES


def note() -> str:
    return _NOTE


def status() -> dict:
    """给 UI 用的状态。不加载模型。"""
    model_dir = Path(os.environ.get("MTERMS_MODEL_DIR", DEFAULT_MODEL_DIR))
    p = _index_paths()
    use_npy = p["npy"].is_file() and (p["meta"] is None or p["meta"].is_file())
    idx = p["npy"] if use_npy else p["npz"]
    onnx_ok = (model_dir / "onnx" / "model_int8.onnx").is_file()
    tok_ok = (model_dir / "tokenizer.json").is_file()
    return {
        "model_dir": str(model_dir),
        "model_ready": onnx_ok and tok_ok,
        "index_path": str(idx),
        "index_ready": idx.is_file(),
        "index_terms": _index_terms_hint(idx, use_npy),
        "index_format": "npy+json" if use_npy else ("npz" if p["npz"].is_file() else "none"),
        "dim": DIM,
        "rrf_k": RRF_K,
    }


def _index_terms_hint(path: Path, is_npy: bool) -> int:
    if not path.is_file():
        return 0
    try:
        if is_npy:
            import numpy as np
            return int(np.load(path, mmap_mode="r").shape[0])
        import numpy as np
        with np.load(path, allow_pickle=False) as z:
            return int(z["matrix"].shape[0])
    except Exception:
        return 0


def available() -> bool:
    """模型与索引都在、依赖能 import —— 但不加载模型。"""
    global _NOTE
    model_dir = Path(os.environ.get("MTERMS_MODEL_DIR", DEFAULT_MODEL_DIR))
    p = _index_paths()
    if not (model_dir / "onnx" / "model_int8.onnx").is_file():
        _NOTE = f"模型缺失：{model_dir}/onnx/model_int8.onnx"
        return False
    if not (model_dir / "tokenizer.json").is_file():
        _NOTE = f"tokenizer 缺失：{model_dir}/tokenizer.json"
        return False
    has_npy = p["npy"].is_file() and (p["meta"] is None or p["meta"].is_file())
    if not (has_npy or p["npz"].is_file()):
        _NOTE = f"向量表未构建：{p['npy'].parent}（跑 setup-models.py）"
        return False
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError as exc:
        _NOTE = f"依赖缺失：{exc.name}（pip install numpy onnxruntime tokenizers）"
        return False
    return True


# ---------------------------------------------------------------- 模型

def _load_model():
    global _SESSION, _TOKENIZER, _NOTE
    if _SESSION is not None:
        return _SESSION
    with _LOCK:
        if _SESSION is not None:
            return _SESSION
        model_dir = Path(os.environ.get("MTERMS_MODEL_DIR", DEFAULT_MODEL_DIR))
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = max(1, (os.cpu_count() or 4) // 2)
            opts.log_severity_level = 3
            sess = ort.InferenceSession(
                str(model_dir / "onnx" / "model_int8.onnx"),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
            tok.enable_truncation(max_length=MAX_LEN)
            tok.enable_padding(length=None, pad_id=1, pad_token="<pad>")
            _TOKENIZER = tok
            _SESSION = sess
        except Exception as exc:  # 任何失败都只降级
            _NOTE = f"模型加载失败：{exc}"
            raise
    return _SESSION


def _encode(texts: list[str]) -> "object":
    """批量编码，返回 L2 归一化后的 (N, DIM) float32。"""
    import numpy as np

    sess = _load_model()
    tok = _TOKENIZER
    encs = tok.encode_batch(texts)
    ids = np.asarray([e.ids for e in encs], dtype=np.int64)
    mask = np.asarray([e.attention_mask for e in encs], dtype=np.int64)
    feeds = {"input_ids": ids, "attention_mask": mask}
    names = {i.name for i in sess.get_inputs()}
    if "token_type_ids" in names:
        feeds["token_type_ids"] = np.zeros_like(ids)
    out = sess.run(None, {k: v for k, v in feeds.items() if k in names})
    # 句向量：取 last_hidden_state，用 attention_mask 做 mean pooling，再 L2 归一化
    hidden = out[0]
    m = mask[..., None].astype(np.float32)
    summed = (hidden * m).sum(axis=1)
    counts = np.clip(m.sum(axis=1), 1e-6, None)
    vecs = summed / counts
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (vecs / norms).astype(np.float32)


# ---------------------------------------------------------------- 构建

def build(csv_paths: list[str] | None = None, out: str | None = None, log=print) -> int:
    """把术语库编码成向量表。一次性离线任务。"""
    import csv as _csv
    import numpy as np

    if csv_paths is None:
        g = HERE.parent / "glossary"
        csv_paths = [str(g / "医学_生物学_全量_zh-CN.csv")]
    out_path = Path(out or os.environ.get("MTERMS_VECTORS", DEFAULT_INDEX))
    out_path.parent.mkdir(parents=True, exist_ok=True)

    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    for p in csv_paths:
        if not os.path.isfile(p):
            log(f"跳过（不存在）：{p}")
            continue
        with open(p, "r", encoding="utf-8-sig", newline="") as fh:
            rd = _csv.reader(fh)
            next(rd, None)
            for row in rd:
                if len(row) < 2:
                    continue
                en, zh = row[0].strip(), row[1].strip()
                if not en or not zh:
                    continue
                key = en.lower()
                if key in seen:
                    continue
                seen.add(key)
                rows.append((en, zh))
    log(f"术语 {len(rows)} 条，开始编码（{DIM} 维，int8 模型）…")
    log("  每条编两次：英文侧一次、中文侧一次 —— 实测这条比拼接 en+zh 明显准")
    log("  （中文查询「心梗」：纯中文索引里 myocardial infarction 排第 1（0.898），")
    log("  拼接形态只排第 2（0.834）；英文查询「thyroid storm」纯英文侧 0.991 碾压）")

    texts: list[str] = []
    keys: list[str] = []
    for en, zh in rows:
        texts.append(en)
        keys.append(f"{en}\t{zh}")
        texts.append(zh)
        keys.append(f"{en}\t{zh}")

    t0 = time.time()
    chunks = []
    total = len(texts)
    for i in range(0, total, BATCH):
        chunks.append(_encode(texts[i : i + BATCH]))
        done = min(i + BATCH, total)
        if done % 4096 < BATCH or done == total:
            cost = time.time() - t0
            eta = cost / done * (total - done)
            log(f"  {done}/{total}  {cost:.0f}s  预计还要 {eta:.0f}s")

    matrix = np.vstack(chunks).astype(np.float32)
    # 双格式输出：裸 npy 供 mmap 秒开，npz 供小体积归档
    npy = out_path.with_suffix("") if out_path.suffix == ".npz" else out_path
    npy = npy.with_name("terms.matrix.npy")
    meta = npy.with_name("terms.meta.json")
    np.save(npy, matrix)
    with open(meta, "w", encoding="utf-8") as fh:
        json.dump(keys, fh, ensure_ascii=False)
    np.savez_compressed(
        out_path,
        matrix=matrix,
        terms=np.asarray(keys, dtype=object),
    )
    log(f"✓ 写入 {npy.name} ({matrix.shape[0]} × {matrix.shape[1]}, "
        f"{npy.stat().st_size / 1e6:.0f} MB, mmap 秒开)")
    log(f"✓ 写入 {meta.name} ({meta.stat().st_size / 1e6:.1f} MB)")
    log(f"✓ 写入 {out_path.name} ({out_path.stat().st_size / 1e6:.0f} MB, 压缩备份)")
    log(f"  {len(rows)} 条术语 × 2 侧 = {matrix.shape[0]} 行，用时 {time.time() - t0:.0f}s")
    return len(rows)


def _load_index():
    global _MATRIX, _META
    if _MATRIX is not None:
        return
    with _LOCK:
        if _MATRIX is not None:
            return
        import numpy as np
        p = _index_paths()
        # 优先 mmap 裸 npy：0.02 秒装载，不占内存
        if p["npy"].is_file() and (p["meta"] is None or p["meta"].is_file()):
            _MATRIX = np.load(p["npy"], mmap_mode="r")
            meta_path = p["meta"]
            if meta_path is not None and meta_path.is_file():
                with open(meta_path, "r", encoding="utf-8") as fh:
                    _META = [tuple(s.split("\t", 1)) for s in json.load(fh)]
            else:
                _META = None
            if _META is not None and len(_META) == _MATRIX.shape[0]:
                return
            _MATRIX = None  # 长度对不上，退回 npz
        with np.load(p["npz"], allow_pickle=True) as z:
            _MATRIX = z["matrix"].astype(np.float32)
            _META = [tuple(s.split("\t", 1)) for s in z["terms"].tolist()]


# ---------------------------------------------------------------- 检索

def search(query: str, k: int = 20) -> list[tuple[str, str, float]]:
    """语义召回。返回 [(en, zh, cosine)]，失败返回空列表且 note 写明原因。"""
    global _NOTE
    if not query or not query.strip():
        return []
    if not available():
        return []
    try:
        _load_index()
        import numpy as np
        q = query.strip()
        # 简称展开：用户输「慢阻肺」时，额外用全称再算一遍，两路取最高分。
        # 只加成，不替换 —— 原词本身就是全称时展开等于没变。
        variants = [q]
        alias = _aliases().get(q)
        if alias and alias != q:
            variants.insert(0, alias)

        best: dict[tuple[str, str], float] = {}
        for v in variants:
            qv = _encode([v])[0]
            scores = _MATRIX @ qv                 # 都已归一化，点积即余弦
            # 同一条术语有英文侧、中文侧两行，取更高的那个 —— 中文查询中文行胜出，
            # 英文查询英文行胜出，不用猜用户用的是哪种语言。
            for i in range(len(scores)):
                key = _META[i]
                sc = float(scores[i])
                if key not in best or sc > best[key]:
                    best[key] = sc
        ranked = sorted(best.items(), key=lambda kv: -kv[1])[: max(1, k)]
        return [(en, zh, sc) for (en, zh), sc in ranked]
    except Exception as exc:
        _NOTE = f"语义召回失败：{exc}"
        return []


def rrf_fuse(
    lexical: list[tuple[str, str]],
    semantic: list[tuple[str, str, float]],
    *,
    k: int = RRF_K,
    lexical_weight: float = 1.0,
    semantic_weight: float = 0.85,
) -> list[tuple[str, str, float]]:
    """倒数排名融合。

    沿用 scheda 的口径：``score += w / (k + rank)``，rank 从 1 起算。
    semantic_weight 默认 0.85 —— 词法命中是确定的（用户输的字符串真的在库里），
    语义只是"意思接近"，不该压过它。要调语义强度就改这个数。
    """
    fused: dict[tuple[str, str], float] = {}
    for rank, (en, zh) in enumerate(lexical, start=1):
        fused[(en, zh)] = fused.get((en, zh), 0.0) + lexical_weight / (k + rank)
    for rank, (en, zh, _cos) in enumerate(semantic, start=1):
        fused[(en, zh)] = fused.get((en, zh), 0.0) + semantic_weight / (k + rank)
    return [(en, zh, round(sc, 6)) for (en, zh), sc in
            sorted(fused.items(), key=lambda kv: -kv[1])]


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "build":
        raise SystemExit(0 if build(log=print) else 1)
    if cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        print("available:", available(), "|", note() or "ok")
        raise SystemExit(0)
    if cmd == "search":
        avail = available()
        print("available:", avail, "|", note() or "ok")
        for q in sys.argv[2:]:
            t0 = time.time()
            hits = search(q)
            print(f"\n[{len(hits)} 条 / {(time.time()-t0)*1000:.0f}ms] {q}")
            for en, zh, sc in hits[:8]:
                print(f"   {sc:.3f}  {en}  →  {zh}")
        raise SystemExit(0)
    print("用法: python semantic.py [build|status|search 词...]")
