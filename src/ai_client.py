"""免费 AI 多引擎客户端（优先智谱 / 硅基流动等国内免代理 OpenAI 兼容接口，支持自动回退）。"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from src.http_client import http_post_json
from src.models import AIProviderConfig

logger = logging.getLogger(__name__)


def extract_json_from_text(text: str) -> Any:
    """从大模型返回文本中稳健提取 JSON（自动剥离 <think> 思考块、Markdown 代码块与尾随逗号）。"""
    if not text:
        raise ValueError("Empty AI response")

    cleaned = text.strip()
    # 兼容 Qwen3 / DeepSeek-R1 等推理模型可能输出的 <think>...</think>
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()

    # 优先提取 ```json ... ``` 或 ``` ... ``` 代码块
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    candidates: list[str] = [cleaned]
    # 尝试定位最外层的 JSON 对象或数组
    obj_start = cleaned.find("{")
    obj_end = cleaned.rfind("}")
    if obj_start != -1 and obj_end > obj_start:
        candidates.append(cleaned[obj_start : obj_end + 1])

    arr_start = cleaned.find("[")
    arr_end = cleaned.rfind("]")
    if arr_start != -1 and arr_end > arr_start:
        candidates.append(cleaned[arr_start : arr_end + 1])

    last_err: Exception | None = None
    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError as exc:
            last_err = exc
            # 修复常见的尾随逗号问题
            repaired = re.sub(r",\s*([}\]])", r"\1", cand)
            try:
                return json.loads(repaired)
            except json.JSONDecodeError as exc2:
                last_err = exc2

    raise ValueError(f"无法从 AI 返回内容解析合法 JSON: {last_err}; 原始内容片段: {cleaned[:260]}")


class FreeAIClient:
    """支持多免费平台自动故障转移的 OpenAI 兼容客户端。"""

    def __init__(
        self,
        providers: list[AIProviderConfig],
        *,
        temperature: float = 0.4,
        timeout_sec: float = 60.0,
        request_interval_sec: float = 2.0,
    ) -> None:
        self.providers = providers
        self.temperature = temperature
        self.timeout_sec = timeout_sec
        self.request_interval_sec = request_interval_sec
        self._last_call_ts: float = 0.0
        self.last_provider_used: str = ""

    @property
    def is_available(self) -> bool:
        return bool(self.providers)

    def _pace(self) -> None:
        if self._last_call_ts > 0 and self.request_interval_sec > 0:
            elapsed = time.monotonic() - self._last_call_ts
            if elapsed < self.request_interval_sec:
                time.sleep(self.request_interval_sec - elapsed)

    def _call_provider(
        self,
        provider: AIProviderConfig,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
        expect_json: bool,
    ) -> str:
        endpoint = f"{provider.base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": provider.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        # 智谱 / 硅基流动等主流 OpenAI 兼容端点支持 json_object 约束；若个别模型不支持会在外层重试去掉
        if expect_json and provider.key in ("zhipu", "siliconflow"):
            payload["response_format"] = {"type": "json_object"}

        headers = {"Authorization": f"Bearer {provider.api_key}"}

        try:
            resp = http_post_json(
                endpoint,
                payload,
                headers=headers,
                timeout=self.timeout_sec,
                retries=2,
            )
        except RuntimeError as exc:
            if "response_format" in payload and ("400" in str(exc) or "json_object" in str(exc).lower()):
                payload.pop("response_format", None)
                resp = http_post_json(
                    endpoint,
                    payload,
                    headers=headers,
                    timeout=self.timeout_sec,
                    retries=1,
                )
            else:
                raise

        choices = resp.get("choices") if isinstance(resp, dict) else None
        if not choices or not isinstance(choices, list):
            raise RuntimeError(f"AI 返回缺少 choices 字段: {str(resp)[:260]}")

        message = choices[0].get("message") or {}
        content = message.get("content")
        if not content or not isinstance(content, str):
            raise RuntimeError(f"AI 返回内容为空: {str(resp)[:260]}")
        return content.strip()

    def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int = 1200,
        expect_json: bool = False,
    ) -> str:
        if not self.providers:
            raise RuntimeError("未配置任何免费 AI API Key")

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        errors: list[str] = []

        for provider in self.providers:
            self._pace()
            self._last_call_ts = time.monotonic()
            try:
                content = self._call_provider(
                    provider,
                    messages,
                    max_tokens=max_tokens,
                    expect_json=expect_json,
                )
                self.last_provider_used = f"{provider.name} ({provider.model})"
                return content
            except Exception as exc:
                logger.warning("免费 AI 引擎 [%s / %s] 调用失败，尝试回退: %s", provider.name, provider.model, exc)
                errors.append(f"{provider.key}: {exc}")

        raise RuntimeError("所有已配置的免费 AI 引擎均调用失败 -> " + " | ".join(errors))

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int = 2400,
    ) -> Any:
        """请求并解析严格 JSON，首次解析失败时自动追加格式纠偏提示重试一次。"""
        raw = self.chat_text(system_prompt, user_prompt, max_tokens=max_tokens, expect_json=True)
        try:
            return extract_json_from_text(raw)
        except ValueError as first_err:
            logger.info("首次 JSON 解析失败，触发格式纠偏重试: %s", first_err)
            repair_prompt = (
                f"{user_prompt}\n\n"
                "【严格格式要求】请仅输出一个合法的 JSON 对象，不要包含任何解释文字、注释或 Markdown 围栏。"
            )
            raw_retry = self.chat_text(
                system_prompt,
                repair_prompt,
                max_tokens=max_tokens,
                expect_json=True,
            )
            return extract_json_from_text(raw_retry)
