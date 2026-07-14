import json
from urllib import error, request


class AIReplyError(Exception):
    pass


DEFAULT_SYSTEM_PROMPT = (
    "你是一个微信聊天助手。请根据提供的聊天上下文，"
    "生成一条自然、礼貌、简洁、适合直接发送的中文回复。"
    "除非上下文明确要求，否则不要分点，不要解释你的推理。"
)


def generate_reply(api_base: str, api_key: str, model: str, context: str, system_prompt: str = "") -> str:
    api_base = (api_base or "").strip().rstrip("/")
    api_key = (api_key or "").strip()
    model = (model or "").strip()
    context = (context or "").strip()
    system_prompt = (system_prompt or DEFAULT_SYSTEM_PROMPT).strip()

    if not api_base:
        raise AIReplyError("请先配置 AI API Base URL。")
    if not api_key:
        raise AIReplyError("请先配置 AI API Key。")
    if not model:
        raise AIReplyError("请先配置 AI 模型名称。")
    if not context:
        raise AIReplyError("请先提供聊天上下文。")

    if not api_base.endswith("/chat/completions"):
        api_base = f"{api_base}/chat/completions"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"聊天上下文如下：\n{context}\n\n请生成一条适合直接发送的回复。"},
        ],
        "temperature": 0.7,
    }

    data = json.dumps(payload).encode("utf-8")
    req = request.Request(
        api_base,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8")
    except error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")
        raise AIReplyError(f"AI 接口请求失败：HTTP {e.code}\n{detail}")
    except error.URLError as e:
        raise AIReplyError(f"无法连接 AI 接口：{e}")
    except Exception as e:
        raise AIReplyError(f"调用 AI 接口失败：{e}")

    try:
        result = json.loads(body)
        return result["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise AIReplyError(f"解析 AI 返回结果失败：{e}\n原始返回：{body}")
