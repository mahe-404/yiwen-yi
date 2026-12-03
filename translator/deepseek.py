"""DeepSeek API 客户端：重试、限速、SQLite 缓存。"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass

import requests

DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"


class RateLimiter:
    """简单令牌桶，控制每秒请求数。"""

    def __init__(self, qps: float) -> None:
        self.interval = 1.0 / qps if qps > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if self.interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                sleep = self._next - now
            else:
                sleep = 0.0
            self._next = max(now, self._next) + self.interval
        if sleep > 0:
            time.sleep(sleep)


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class Cache:
    """翻译结果缓存，键 = 模型 + 提示词 + 原文 + 术语。"""

    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS t (k TEXT PRIMARY KEY, v TEXT, ts REAL)"
        )
        self._db.commit()

    @staticmethod
    def key(model: str, system: str, text: str, terms: list[tuple[str, str]]) -> str:
        h = hashlib.sha256()
        h.update(model.encode())
        h.update(b"\x00")
        h.update(system.encode())
        h.update(b"\x00")
        h.update(text.encode())
        h.update(b"\x00")
        h.update("|".join(f"{a}={b}" for a, b in terms).encode())
        return h.hexdigest()

    def get(self, k: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT v FROM t WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def put(self, k: str, v: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO t (k,v,ts) VALUES (?,?,?)", (k, v, time.time())
            )
            self._db.commit()

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM t").fetchone()[0]


class DeepSeekClient:
    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE,
        timeout: int = 180,
        max_retries: int = 4,
        qps: float = 3.0,
        cache_path: str | None = None,
        dry_run: bool = False,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.limiter = RateLimiter(qps)
        self.cache = Cache(cache_path) if cache_path else None
        self.dry_run = dry_run
        self.usage = Usage()
        self._usage_lock = threading.Lock()
        self._session = requests.Session()

    # -------------------------------------------------------------- 调用
    def chat(self, system: str, user: str, *, temperature: float = 0.2) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/chat/completions"

        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            self.limiter.wait()
            try:
                resp = self._session.post(url, headers=headers, json=payload, timeout=self.timeout)
            except requests.RequestException as exc:
                last_err = exc
                time.sleep(min(2 ** attempt, 16))
                continue

            if resp.status_code == 200:
                data = resp.json()
                if "usage" in data and data["usage"]:
                    u = Usage(
                        int(data["usage"].get("prompt_tokens", 0)),
                        int(data["usage"].get("completion_tokens", 0)),
                    )
                    with self._usage_lock:
                        self.usage.add(u)
                try:
                    return data["choices"][0]["message"]["content"]
                except (KeyError, IndexError) as exc:
                    raise RuntimeError(f"响应结构异常: {data}") from exc

            if resp.status_code in (429, 500, 502, 503, 504):
                wait = min(2 ** attempt, 20) + (0.5 * attempt)
                time.sleep(wait)
                last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                continue

            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:400]}")

        raise RuntimeError(f"重试 {self.max_retries} 次仍失败: {last_err}")

    # -------------------------------------------------------------- 翻译一段
    def translate(
        self,
        text: str,
        *,
        system_prompt: str,
        terms: list[tuple[str, str]],
        context: str = "",
    ) -> tuple[str, bool]:
        """返回 (译文, 是否命中缓存)。

        context: 上一段原文的尾部，仅用于让模型接上指代与术语，
                 不翻译、不输出。缓存 key 包含它，避免跨上下文误复用。
        """
        if self.dry_run:
            return f"【模拟译文】{text}", False

        ck = None
        if self.cache:
            ck = Cache.key(self.model, system_prompt, (context + "\x00" if context else "") + text, terms)
            hit = self.cache.get(ck)
            if hit is not None:
                return hit, True

        user = build_user_message(text, terms, context)
        out = self.chat(system_prompt, user)
        out = out.strip()
        if self.cache and ck:
            self.cache.put(ck, out)
        return out, False


def build_user_message(text: str, terms: list[tuple[str, str]], context: str = "") -> str:
    parts: list[str] = []
    if context:
        parts.append(
            "【上文（仅供理解语境与指代，不要翻译，不要出现在输出里）】\n"
            f"{context}\n"
        )
    if terms:
        lines = "\n".join(f"{a} = {b}" for a, b in terms)
        parts.append(
            "【术语表】以下英文术语在本段中必须严格使用其后给出的中文译法，"
            "不得改写、不得另译：\n"
            f"{lines}\n"
        )
    parts.append("【原文】\n" + text)
    return "\n".join(parts)


SYSTEM_PROMPT = """你是一名医学文献翻译专家，服务于中文医学研究者。

翻译规则：
1. 疾病名、药物名、解剖结构、检验指标一律使用国内临床与教材的标准译名，首次出现时可在括号内保留英文原词。
2. 缩写（RCT、HR、CI、PPI、MRI 等）保留英文缩写，不硬译。
3. 统计量、剂量、单位、基因/蛋白符号（如 TP53、IL-6、BRCA1）原样保留，不改写大小写。
4. 不使用口语化表达，不增删原文信息，不"润色"掉限定词——may、suggests、associated with、not statistically significant 必须如实译出。
5. 保留原文的标点层级与句子切分，不要合并或拆分句子。
6. 若原文是标题或列表项，译文也应保持简短的标题/列表形态。
7. 作者姓名、机构名、期刊名、临床试验注册号（NCT 号）保留英文原文，不音译、不意译。
8. 只输出译文本身，不要添加任何解释、注释或"以下是译文"之类的前缀。"""


if __name__ == "__main__":
    import sys

    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        print("未设置 DEEPSEEK_API_KEY，跳过真实调用；演示 dry-run。")
        client = DeepSeekClient("", dry_run=True)
    else:
        client = DeepSeekClient(key, qps=1)
    text = sys.argv[1] if len(sys.argv) > 1 else "Patients with chronic kidney disease received pembrolizumab."
    out, cached = client.translate(
        text, system_prompt=SYSTEM_PROMPT, terms=[("chronic kidney disease", "慢性肾脏病")]
    )
    print(f"[cached={cached}] {out}")
