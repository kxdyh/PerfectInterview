import base64
from typing import Any

import httpx


class ModelError(RuntimeError):
    pass


class DashScopeClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        chat_model: str,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.chat_model = chat_model
        self.http = http

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
        enable_thinking: bool | None = None,
        max_tokens: int | None = None,
    ) -> str:
        payload = {"model": model or self.chat_model, "messages": messages, "stream": False, "temperature": 0.2}
        if response_format is not None:
            payload["response_format"] = response_format
        if enable_thinking is not None:
            payload["enable_thinking"] = enable_thinking
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        return await self._complete(payload)

    async def read_document_image(self, image: bytes, model: str) -> str:
        image_url = "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")
        return await self._complete({
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": image_url}},
                    {"type": "text", "text": "逐行转写图片中的简历文字。保持栏目与自然阅读顺序。保留姓名、技术术语、数字和日期。只输出看得清的原文，不补写或评价。"},
                ],
            }],
            "stream": False,
        })

    async def _complete(self, payload: dict[str, Any]) -> str:
        if not self.api_key or self.api_key == "your_dashscope_api_key_here":
            raise ModelError("请在项目根目录的 .env 填写 DASHSCOPE_API_KEY。")
        options = {
            "headers": {"Authorization": f"Bearer {self.api_key}"},
            "json": payload,
        }
        url = f"{self.base_url}/chat/completions"
        try:
            if self.http is None:
                async with httpx.AsyncClient(timeout=40) as client:
                    response = await client.post(url, **options)
            else:
                response = await self.http.post(url, **options)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            model = payload.get("model")
            raise ModelError(f"百炼模型 {model} 请求失败（HTTP {code}）。") from exc
        except httpx.RequestError as exc:
            raise ModelError("百炼连接超时或暂时不可用，请稍后重试。") from exc
        except (KeyError, ValueError, IndexError, TypeError) as exc:
            raise ModelError("百炼返回了无法读取的结果，请重试。") from exc
        return content.strip() if isinstance(content, str) else ""
