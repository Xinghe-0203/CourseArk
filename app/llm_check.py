"""AI 接口连通性测试（设置页「测试连接」）。

用与 Worker 相同的方式（OpenAI 兼容的 /chat/completions）发一个最小请求，
把失败归类成用户能据此行动的几类：没填 Key、地址不对、连不上、认证失败、
额度/限流、服务端故障、返回格式不兼容。

只访问用户配置的 AI 接口，不涉及学习通。
"""

import time
from urllib.parse import urlsplit

import requests

TEST_PROMPT = "请只回复数字 1"
# 测试请求的上限等待：比任务里的超时短得多，按钮点下去不该让用户干等三分钟
TEST_TIMEOUT = 20.0
# 探测的输出额度：推理型模型会先花 token 思考，16 个 token 常常只剩空正文
PROBE_MAX_TOKENS = 64
# 正文为空且 finish_reason=length：说明额度被思考过程占满，换更大额度再试一次
PROBE_RETRY_MAX_TOKENS = 256


def _content_text(value) -> str:
    """content 可能是字符串，也可能是 [{type:"text", text:"..."}] 分段列表。"""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return "" if value is None else str(value).strip()


def _parse_choice(response) -> dict:
    """取正文 / 推理过程 / finish_reason；响应不是 JSON 时抛 ValueError。"""
    data = response.json()
    choices = data.get("choices") if isinstance(data, dict) else None
    message, finish, legacy = {}, "", ""
    if isinstance(choices, list) and choices:
        choice = choices[0] if isinstance(choices[0], dict) else {}
        if isinstance(choice.get("message"), dict):
            message = choice["message"]
        finish = str(choice.get("finish_reason") or "")
        legacy = str(choice.get("text") or "")
    usage = data.get("usage") if isinstance(data, dict) else None
    details = usage.get("completion_tokens_details") if isinstance(usage, dict) else None
    try:
        reasoning_tokens = int((details or {}).get("reasoning_tokens") or 0)
    except (TypeError, ValueError):
        reasoning_tokens = 0
    return {
        "content": _content_text(message.get("content")) or legacy.strip(),
        "reasoning": (_content_text(message.get("reasoning_content"))
                      or _content_text(message.get("reasoning"))),
        "finish": finish,
        "reasoning_tokens": reasoning_tokens,
    }


def _result(ok: bool, code: str, message: str, action: str = "", **extra) -> dict:
    payload = {"ok": ok, "code": code, "message": message, "action": action}
    payload.update(extra)
    return payload


def test_connection(base_url: str, api_key: str, model: str,
                    timeout: float = TEST_TIMEOUT) -> dict:
    """
    测试 AI 接口是否可用。

    Returns:
        {ok, code, message, action, latency_ms, model, reply}
        ok=False 时 code 说明失败类别，message 是给用户看的一句话。
    """
    base_url = str(base_url or "").strip().rstrip("/")
    api_key = str(api_key or "").strip()
    model = str(model or "").strip()
    timeout = max(3.0, min(float(timeout or TEST_TIMEOUT), 60.0))

    if not api_key:
        return _result(False, "missing_key", "还没有填写 API Key，无法测试。",
                       "请填写 API Key；没有 Key 时请把答题方式改为「手动」",
                       latency_ms=0, model=model, reply="")
    if not base_url:
        return _result(False, "missing_url", "还没有填写 AI 接口地址。",
                       "例如 https://api.deepseek.com/v1", latency_ms=0, model=model, reply="")
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return _result(False, "invalid_url", "AI 接口地址格式不正确，应以 http:// 或 https:// 开头。",
                       "例如 https://api.deepseek.com/v1", latency_ms=0, model=model, reply="")
    if not model:
        return _result(False, "missing_model", "还没有填写模型名称。",
                       "例如 deepseek-chat", latency_ms=0, model=model, reply="")

    url = f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": TEST_PROMPT}],
        "max_tokens": PROBE_MAX_TOKENS,
        "temperature": 0,
    }
    started = time.monotonic()
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        return _result(False, "timeout",
                       f"AI 接口在 {int(timeout)} 秒内没有响应。",
                       "请检查网络或代理；地址与模型无误的话，稍后再试",
                       latency_ms=int((time.monotonic() - started) * 1000), model=model, reply="")
    except requests.exceptions.SSLError:
        return _result(False, "ssl_error", "与 AI 接口建立安全连接失败（证书校验未通过）。",
                       "请检查接口地址是否拼写正确，或本机是否有代理/安全软件在拦截",
                       latency_ms=int((time.monotonic() - started) * 1000), model=model, reply="")
    except requests.exceptions.ConnectionError:
        return _result(False, "unreachable",
                       f"无法连接到 {parts.netloc}。",
                       "请检查接口地址、网络与代理设置",
                       latency_ms=int((time.monotonic() - started) * 1000), model=model, reply="")
    except requests.exceptions.RequestException as exc:
        return _result(False, "request_error", f"请求没有发出去：{exc}",
                       "请检查接口地址与网络设置",
                       latency_ms=int((time.monotonic() - started) * 1000), model=model, reply="")
    latency_ms = int((time.monotonic() - started) * 1000)

    status = response.status_code
    if status in (401, 403):
        return _result(False, "auth_failed", f"认证失败（HTTP {status}）：API Key 不正确，或该 Key 没有这个模型的权限。",
                       "请核对 API Key；仍不行请到服务商后台确认模型权限", latency_ms=latency_ms,
                       model=model, reply="", http_status=status)
    if status == 404:
        return _result(False, "not_found",
                       f"接口返回 404：接口地址或模型名称不对。",
                       "地址通常以 /v1 结尾（按服务商文档为准）；模型名称要与服务商列出的一致",
                       latency_ms=latency_ms, model=model, reply="", http_status=status)
    if status == 429:
        return _result(False, "rate_limited", "接口返回 429：请求过于频繁，或额度/余额已用完。",
                       "请稍后再试，或到服务商后台查看余额与限流", latency_ms=latency_ms,
                       model=model, reply="", http_status=status)
    if status >= 500:
        return _result(False, "server_error", f"AI 服务暂时不可用（HTTP {status}）。",
                       "这是服务商一侧的故障，请稍后再试", latency_ms=latency_ms,
                       model=model, reply="", http_status=status)
    if status >= 400:
        detail = ""
        try:
            body = response.json()
            error = body.get("error") if isinstance(body, dict) else None
            if isinstance(error, dict):
                detail = str(error.get("message") or "")
            elif isinstance(error, str):
                detail = error
            else:
                detail = str(body.get("message") or "")[:200]
        except ValueError:
            detail = response.text[:200]
        return _result(False, "rejected",
                       f"接口拒绝了请求（HTTP {status}）" + (f"：{detail}" if detail else ""),
                       "请核对接口地址、模型名称与请求参数", latency_ms=latency_ms,
                       model=model, reply="", http_status=status)
    try:
        parsed = _parse_choice(response)
    except ValueError:
        return _result(False, "bad_format", "接口返回的不是 JSON，可能不是 OpenAI 兼容接口。",
                       "请核对接口地址（应填到 /v1 这一层）", latency_ms=latency_ms,
                       model=model, reply="", http_status=status)
    # 推理型模型（如 deepseek-flash / reasoner）会先花 token 思考：
    # 小额度的输出可能只剩 finish_reason=length、正文为空。换更大额度再试一次。
    if not parsed["content"] and parsed["finish"] == "length":
        retry_payload = {**payload, "max_tokens": PROBE_RETRY_MAX_TOKENS}
        try:
            retry_response = requests.post(url, headers=headers, json=retry_payload,
                                           timeout=timeout)
            if retry_response.status_code < 400:
                retry_parsed = _parse_choice(retry_response)
                if retry_parsed["content"]:
                    parsed = retry_parsed
                    status = retry_response.status_code
        except (requests.exceptions.RequestException, ValueError):
            pass  # 重试失败时保留第一次的结论（已经证明了连通性）
        latency_ms = int((time.monotonic() - started) * 1000)

    extra = {"finish_reason": parsed["finish"],
             "reasoning_tokens": parsed["reasoning_tokens"]}
    if parsed["content"]:
        return _result(True, "ok", f"连接成功，模型已正常回复（耗时 {latency_ms} 毫秒）。",
                       latency_ms=latency_ms, model=model, reply=parsed["content"][:60],
                       http_status=status, **extra)
    if parsed["reasoning"]:
        return _result(True, "reasoning_only",
                       "连接成功：模型有响应，但本次只返回了推理过程（没有正文）。",
                       "不影响连通性；作答时若经常得不到正文，请调大「最大输出长度」或换用非推理模型",
                       latency_ms=latency_ms, model=model, reply="", http_status=status,
                       **extra)
    if parsed["finish"] == "length":
        return _result(True, "output_limited",
                       "连接成功，但输出额度内模型没有返回正文（额度被思考过程占满了）。",
                       "请调大「最大输出长度」，或换用非推理模型后再作答",
                       latency_ms=latency_ms, model=model, reply="", http_status=status,
                       **extra)
    return _result(False, "empty_reply", "接口返回成功，但模型没有任何输出。",
                   "请换一个模型名称再试；若仍为空，请确认该接口兼容 OpenAI 的 chat/completions 协议",
                   latency_ms=latency_ms, model=model, reply="", http_status=status, **extra)
