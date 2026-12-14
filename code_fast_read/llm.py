"""LLM 层：OpenAI 兼容 API 客户端（可选依赖 httpx）。"""
from __future__ import annotations

import json

from .config import load_llm_config


class LLMError(RuntimeError):
    pass


def llm_ready() -> bool:
    cfg = load_llm_config()
    return bool(cfg["base_url"] and cfg["model"])


def chat(system: str, user: str, temperature: float = 0.2) -> str:
    cfg = load_llm_config()
    if not (cfg["base_url"] and cfg["api_key"] and cfg["model"]):
        raise LLMError(
            "LLM 未配置。请运行 `cfr llm-config --base-url ... --api-key ... --model ...`，"
            "或使用 `--no-llm` 只输出上下文与提示词（可粘贴给 Trae 等 AI 编辑器）。"
        )
    try:
        import httpx
    except ImportError:
        raise LLMError("缺少 httpx，请先执行: pip install httpx")

    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg["model"],
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=300) as client:
        r = client.post(url, content=json.dumps(payload), headers=headers)
        if r.status_code != 200:
            raise LLMError(f"LLM 请求失败 HTTP {r.status_code}: {r.text[:500]}")
        data = r.json()
    return data["choices"][0]["message"]["content"]
