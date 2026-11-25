"""假的 OpenAI 兼容接口，用来把翻译管线整条跑通而不花钱。

为什么需要它
------------
真翻译要 API Key 和余额，但管线里最值得测的东西 —— 术语到底有没有进 prompt、
429 会不会重试、限速有没有生效、缓存命不命中、术语质检报不报警 ——
跟模型答得好不好无关。这个 mock 每次请求都记下来，测试可以直接断言 prompt 内容。

启动
----
    python tests/mock_api.py [port]        # 默认 8899

接口
----
    POST /v1/chat/completions   假的补全（OpenAI 格式）
    GET  /_dump                 收到过的全部请求（含 system/user/术语解析结果）
    GET  /_stats                请求数、并发峰值、模式
    POST /_mode?name=good       切模式：good / ignore / flaky / error / slow
    POST /_reset                清空记录

模式
----
    good    把原文里的术语换成中文译法（模拟听话的模型，质检应通过）
    ignore  原样回显原文（模拟不听话，术语质检应全部报警）
    flaky   前 2 次返回 429，第 3 次正常（测重试）
    error   一律 500（测失败统计与重试耗尽）
    slow    睡 1.5s 再返回（测并发与超时）
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from typing import Any

from flask import Flask, jsonify, request

app = Flask(__name__)

LOCK = threading.Lock()
STATE: dict[str, Any] = {
    "mode": "good",
    "requests": [],
    "in_flight": 0,
    "peak": 0,
    "flaky_left": 2,
}

# mock 解析出来的术语行，例如  chronic kidney disease = 慢性肾脏病
TERM_RE = re.compile(r"^\s*(.+?)\s*=\s*(.+?)\s*$")
BODY_MARK = "【原文】"


def parse_terms(user: str) -> list[tuple[str, str]]:
    """从 user 消息里抠出注入的术语对。

    真实 prompt 的形状（deepseek.build_user_message）：
        【术语表】以下英文术语…：
        chronic kidney disease = 慢性肾脏病
        …
        <空行>
        【原文】
        <待译文本>
    这里只在【术语表】那一段里找 `x = y`，免得把正文里的等号误当成术语。
    """
    block = user
    head, sep, tail = user.partition(BODY_MARK)
    if sep:
        block = head
    out: list[tuple[str, str]] = []
    for line in block.splitlines():
        m = TERM_RE.match(line)
        if m and len(m.group(1)) < 80 and len(m.group(2)) < 80:
            out.append((m.group(1), m.group(2)))
    return out


def extract_body(user: str) -> str:
    """取【原文】之后的部分作为待译文本。"""
    _, sep, tail = user.partition(BODY_MARK)
    return (tail if sep else user).strip()


def fake_translate(text: str, terms: list[tuple[str, str]], mode: str) -> str:
    """good 模式：长术语优先把英文换掉，模拟真实译文。"""
    if mode == "ignore" or not terms:
        return text
    for en, zh in sorted(terms, key=lambda t: -len(t[0])):
        text = re.sub(re.escape(en), zh, text, flags=re.IGNORECASE)
    return text


@app.post("/v1/chat/completions")
def completions():
    body = request.get_json(silent=True) or {}
    msgs = body.get("messages") or []
    system = next((m.get("content", "") for m in msgs if m.get("role") == "system"), "")
    user = next((m.get("content", "") for m in msgs if m.get("role") == "user"), "")
    terms = parse_terms(user)

    with LOCK:
        mode = STATE["mode"]
        STATE["requests"].append(
            {
                "model": body.get("model"),
                "system": system,
                "user": user,
                "n_terms": len(terms),
                "terms": terms[:50],
                "ts": time.time(),
            }
        )
        STATE["in_flight"] += 1
        STATE["peak"] = max(STATE["peak"], STATE["in_flight"])
        if mode == "flaky":
            left = STATE["flaky_left"]
            STATE["flaky_left"] = max(0, left - 1)

    try:
        if mode == "error":
            return jsonify({"error": {"message": "mock 500"}}), 500
        if mode == "flaky" and left > 0:
            return jsonify({"error": {"message": "mock 429 rate limited"}}), 429
        if mode == "slow":
            time.sleep(1.5)

        # 正文：user 里【原文】之后的部分
        body_text = extract_body(user) or user.strip()
        out = fake_translate(body_text, terms, mode)

        return jsonify(
            {
                "id": "mock-1",
                "object": "chat.completion",
                "model": body.get("model") or "mock",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": out}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": max(1, len(user) // 4),
                    "completion_tokens": max(1, len(out) // 4),
                    "total_tokens": max(2, (len(user) + len(out)) // 4),
                },
            }
        )
    finally:
        with LOCK:
            STATE["in_flight"] -= 1


@app.get("/_dump")
def dump():
    with LOCK:
        return jsonify({"mode": STATE["mode"], "count": len(STATE["requests"]), "requests": STATE["requests"]})


@app.get("/_stats")
def stats():
    with LOCK:
        return jsonify({"mode": STATE["mode"], "count": len(STATE["requests"]), "peak_concurrency": STATE["peak"]})


@app.post("/_mode")
def set_mode():
    name = request.args.get("name") or (request.get_json(silent=True) or {}).get("name") or "good"
    with LOCK:
        STATE["mode"] = name
        STATE["flaky_left"] = 2
    return jsonify({"ok": True, "mode": name})


@app.post("/_reset")
def reset():
    with LOCK:
        STATE["requests"] = []
        STATE["peak"] = 0
        STATE["flaky_left"] = 2
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    print(f"mock OpenAI API on http://127.0.0.1:{port}/v1")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
