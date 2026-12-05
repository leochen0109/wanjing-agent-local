"""OpenAI-compatible LLM client (Qwen via DashScope compatible mode by default).

- chat(): plain / tool-calling completion with a model fallback chain
- chat_json(): ask for a JSON object and parse it robustly
- vision_json(): send images to a VL model (Qwen-VL) and parse JSON
"""
from __future__ import annotations

import base64
import json
import mimetypes
import re
from pathlib import Path
from typing import Any

from . import settings

_override = None   # tests can inject a fake backend with .chat(messages, tools, json_mode, model)


def set_backend(fake) -> None:
    global _override
    _override = fake


class LLMError(RuntimeError):
    pass


def _client():
    from openai import OpenAI
    s = settings.load()
    key = settings.llm_key(s)
    if not key:
        raise LLMError("还没有配置大模型 API Key。请到「设置」里填写 DashScope API Key（或任意 OpenAI 兼容接口）。")
    return OpenAI(base_url=settings.llm_base(s), api_key=key, timeout=180)


def _model_chain(primary: str, fallbacks: list[str]) -> list[str]:
    chain = [primary] + [m for m in (fallbacks or []) if m and m != primary]
    return [m for m in chain if m]


def _is_model_error(e: Exception) -> bool:
    msg = str(e).lower()
    return any(k in msg for k in ("model_not_found", "model not found", "does not exist", "invalid model",
                                   "not supported", "unsupported model", "access denied", "model is not"))


def chat(messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False,
         temperature: float = 0.7, model: str | None = None, vision: bool = False) -> dict:
    """Returns {"content": str, "tool_calls": [{"id","name","arguments"}]}"""
    if _override is not None:
        return _override.chat(messages, tools=tools, json_mode=json_mode, model=model)
    s = settings.load()
    if vision:
        chain = _model_chain(model or s["vl_model"], s.get("vl_fallback_models", []))
    else:
        chain = _model_chain(model or s["llm_model"], s.get("llm_fallback_models", []))
    client = _client()
    last: Exception | None = None
    for m in chain:
        kwargs: dict[str, Any] = {"model": m, "messages": messages, "temperature": temperature}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if m.startswith("qwen3") and not vision:
            kwargs["extra_body"] = {"enable_thinking": False}
        try:
            r = client.chat.completions.create(**kwargs)
        except Exception as e:  # noqa: BLE001
            last = e
            if _is_model_error(e):
                continue
            # some endpoints reject extra_body / response_format: retry once without them
            if "extra_body" in kwargs or "response_format" in kwargs:
                kwargs.pop("extra_body", None)
                kwargs.pop("response_format", None)
                try:
                    r = client.chat.completions.create(**kwargs)
                except Exception as e2:  # noqa: BLE001
                    last = e2
                    if _is_model_error(e2):
                        continue
                    raise LLMError(f"大模型调用失败（{m}）：{e2}") from e2
            else:
                raise LLMError(f"大模型调用失败（{m}）：{e}") from e
        msg = r.choices[0].message
        calls = []
        for tc in (msg.tool_calls or []):
            calls.append({"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments or "{}"})
        return {"content": msg.content or "", "tool_calls": calls, "model": m}
    raise LLMError(f"所有候选模型都不可用：{chain}，最后错误：{last}")


def parse_json(text: str) -> Any:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        frag = t[start:end + 1]
        try:
            return json.loads(frag)
        except Exception:
            frag2 = re.sub(r",\s*([}\]])", r"\1", frag)  # trailing commas
            return json.loads(frag2)
    raise ValueError("模型没有返回合法 JSON")


def chat_json(system: str, user: str, temperature: float = 0.7, retries: int = 2) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    err = None
    for _ in range(retries + 1):
        r = chat(messages, json_mode=True, temperature=temperature)
        try:
            return parse_json(r["content"])
        except Exception as e:  # noqa: BLE001
            err = e
            messages = messages + [{"role": "assistant", "content": r["content"][:4000]},
                                   {"role": "user", "content": "上面的输出不是合法 JSON。请只输出一个完整、合法的 JSON 对象，不要任何解释或 Markdown。"}]
    raise LLMError(f"JSON 解析失败：{err}")


def image_data_uri(path: str | Path, max_side: int = 1024) -> str:
    """Downscale and inline an image for a VL model."""
    from PIL import Image
    import io
    p = Path(path)
    try:
        im = Image.open(p).convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        mime = mimetypes.guess_type(str(p))[0] or "image/png"
        return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def vision_json(prompt: str, images: list[str | Path], model: str | None = None) -> dict:
    content: list[dict] = [{"type": "image_url", "image_url": {"url": image_data_uri(i)}} for i in images]
    content.append({"type": "text", "text": prompt})
    r = chat([{"role": "user", "content": content}], vision=True, temperature=0.2, model=model)
    return parse_json(r["content"])
