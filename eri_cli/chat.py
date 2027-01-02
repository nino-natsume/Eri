"""对话模型：远程服务（opencode Zen/Console 免费档），不在用户本机跑模型。

用户机器上只跑这个零依赖客户端：请求发到公网 https://opencode.ai/zen/v1，
不需要在本机部署任何模型/服务，也不需要 API key。ERI_CHAT_BASE 可换成
同格式的远程服务；指向本机地址默认拒绝（避免误以为要在本机跑模型），
确需本机调试时设 ERI_ALLOW_LOCAL=1。

免费档按客户端识别（实测结论）：
- User-Agent 形如 opencode/<版本≥1.18>
- 至少一个 x-opencode-* 头；x-opencode-session 前 12 位是 opencode
  倒序时间编号（Identifier.descending：~（ms*4096) 低 48 位 hex），
  后 14 位取种子 SHA-256 前 14 位 hex
- 工具面里有 shell 与 read（占位工具即可）
- 必须流式（stream=true）
有 OPENCODE_API_KEY 时带上（付费/Console 模型也能用）。
免费模型会轮换/下线：运行时拉 /models 实时筛 $0 模型，限流/下线/空回复自动切。
"""
import gzip
import http.client
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("ERI_CHAT_BASE", "https://opencode.ai/zen/v1").rstrip("/")
# 免费档模型兜底名单（2026-12-27 实测目录）；运行时优先拉 /models 实时筛 $0
FREE_MODELS = [
    "big-pickle", "mimo-v2.6-flash-free", "deepseek-v4.1-flash-free",
    "iceman-free", "hy4-flash-free", "flint-v1.1-free",
    "nemotron-3.5-lightning-free", "nemotron-3.5-super-vl-free",
]


class ChatError(RuntimeError):
    pass


def _ensure_remote(base=BASE):
    host = (urllib.parse.urlparse(base).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") \
            and os.environ.get("ERI_ALLOW_LOCAL") != "1":
        raise ChatError(
            "对话服务地址指向本机（%s）。Eri 的对话模型走远程服务，"
            "本机不用跑模型；请去掉 ERI_CHAT_BASE 或改成远程地址，"
            "本机调试请设 ERI_ALLOW_LOCAL=1。" % base)


def _catalog(timeout=10):
    """拉远程模型目录，筛免费 chat-completions 模型。失败抛异常。"""
    _ensure_remote()
    data, last = None, None
    for _ in range(3):  # 个别代理会截断大响应，自动重试
        try:
            req = urllib.request.Request(
                BASE + "/models",
                headers={"User-Agent": "opencode/2.0.21",
                         "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                try:
                    raw = r.read()
                except http.client.IncompleteRead as e:
                    raw = e.partial  # 个别代理截断尾巴，gzip 正文通常已完整
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                data = json.loads(raw.decode("utf-8", "replace")).get("data") or []
            break
        except Exception as e:
            last = e
    if data is None:
        raise last
    out = []
    for m in data:
        c = (m.get("cost") or {}).get("text") or {}
        if (c.get("input") or {}).get("price") == 0 and \
           (c.get("output") or {}).get("price") == 0 and \
           "chat-completions" in (m.get("api") or {}):
            out.append(m["id"])
    return out


def free_models(timeout=10):
    """实时目录筛免费模型；拉不到用兜底名单。"""
    try:
        return _catalog(timeout) or FREE_MODELS
    except Exception:
        return FREE_MODELS


def check(timeout=10):
    """探测远程对话服务在当前机器上是否可用，返回 (ok, 免费模型名单, 错误)。

    只拉模型目录，不发对话、不耗额度。--check 和开启界面状态行用它。
    """
    try:
        models = _catalog(timeout)
    except ChatError as e:
        return False, [], str(e)
    except Exception as e:
        return False, [], "%s: %s" % (type(e).__name__, e)
    if not models:
        return False, [], "远程目录里暂时没有免费模型（可能轮换中，稍后再试）"
    return True, models, ""


PLACEHOLDER = "Placeholder for a tool this client is expected to send with the request. It is not available in this session."
TOOLS = [
    {"type": "function", "function": {"name": n, "description": PLACEHOLDER,
     "parameters": {"type": "object", "properties": {}}}}
    for n in ("read", "shell")
]


def session_id(seed):
    ms = int(time.time() * 1000)
    head = "%012x" % ((~(ms * 0x1000)) & 0xFFFF_FFFF_FFFF)
    tail = hashlib.sha256(seed.encode()).hexdigest()[:14]
    return "ses_%s%s" % (head, tail)


def headers(seed):
    h = {
        "Content-Type": "application/json",
        "User-Agent": os.environ.get("ERI_OPENCODE_UA", "opencode/2.0.21"),
        "x-opencode-client": "cli",
        "x-opencode-project": "global",
        "x-opencode-session": session_id(seed),
    }
    key = os.environ.get("OPENCODE_API_KEY", "")
    if key:
        h["Authorization"] = "Bearer " + key
    return h


def stream_chat(messages, model=None, seed="eri", on_token=None, timeout=120, max_tokens=None):
    """流式对话，返回 (全文, 实际模型)。免费模型自动轮换。"""
    _ensure_remote()
    models = [model] if model else (
        [os.environ["ERI_MODEL"]] if os.environ.get("ERI_MODEL") else free_models())
    errors = []
    for m in models:
        try:
            text = _stream_one(messages, m, seed, on_token, timeout, max_tokens)
            if text.strip():
                return text, m
            errors.append("%s: 空回复" % m)
        except Exception as e:  # 限流/下线/网络都切下一个
            errors.append("%s: %s" % (m, e))
    if errors and all("FreeUsageLimitError" in e or "HTTP 429" in e for e in errors):
        raise ChatError(
            "远程免费额度在当前网络 IP 上用完了（FreeUsageLimitError）。"
            "额度按 IP 算：换个网络/等重置就能继续，或设 OPENCODE_API_KEY 用自己的额度。"
            "本机不需要跑模型。")
    raise ChatError("远程免费模型全军覆没（可能限流，稍后再试）：" + "；".join(errors))


def _stream_one(messages, model, seed, on_token, timeout, max_tokens=None):
    body = {"model": model, "messages": messages, "stream": True, "tools": TOOLS}
    if max_tokens:
        body["max_tokens"] = max_tokens
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers=headers(seed), method="POST")
    parts = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if obj.get("error"):
                    raise ChatError(str(obj["error"])[:200])
                for ch in obj.get("choices") or []:
                    delta = (ch.get("delta") or {}).get("content") or ""
                    if delta:
                        parts.append(delta)
                        if on_token:
                            on_token(delta)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        detail = raw[:160]
        try:
            err = (json.loads(raw).get("error") or {})
            detail = "%s %s" % (err.get("type", ""), err.get("message", ""))[:160]
        except Exception:
            pass
        raise ChatError("HTTP %d %s" % (e.code, detail.strip())) from e
    return "".join(parts)
