"""One HTTP call to OpenRouter. No other file knows which provider is behind the model."""

import json

import httpx

URL = "https://openrouter.ai/api/v1/chat/completions"


class ModelError(Exception):
    pass


class Model:
    def __init__(
        self,
        name: str,
        api_key: str,
        options: dict | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.name = name
        self.options = options or {}  # more fields for the request, such as "reasoning"
        self.http = httpx.Client(
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=300,  # a long answer arrives in one piece, so waiting is normal
            transport=transport,
        )
        self.requests = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost = 0.0

    def reply(self, messages: list[dict], tools: list[dict]) -> dict:
        """Send the whole conversation, return the assistant's next message.

        The message comes back untouched, and belongs in the conversation like that. It can hold
        signed reasoning, and Anthropic refuses the next request if a signature doesn't match.
        """
        # Every request repeats the ones before it. Most providers notice and charge less for the
        # repeated part. Anthropic does so only when asked.
        cache = {"cache_control": {"type": "ephemeral"}}
        body = {"model": self.name, "messages": messages, **cache, **self.options}
        if tools:
            body["tools"] = tools
        # File names and model replies can hold broken characters, which would fail to encode.
        content = json.dumps(body, ensure_ascii=False).encode(errors="replace")
        try:
            response = self.http.post(URL, content=content)
        except httpx.HTTPError as error:
            raise ModelError(f"{type(error).__name__}: {error}") from None

        try:
            data = response.json()
        except ValueError:
            raise ModelError(f"HTTP {response.status_code}: {response.text[:500]}") from None

        # A 200 can still carry an error, at the top level or on the choice.
        error = data.get("error") or (data.get("choices") or [{}])[0].get("error")
        if error:
            details = error.get("metadata") or ""  # often the provider's own explanation
            raise ModelError(f"{error.get('code')}: {error.get('message')} {details}".strip())
        if not data.get("choices"):
            raise ModelError(f"HTTP {response.status_code}: {response.text[:500]}")

        self._count(data.get("usage") or {})
        choice = data["choices"][0]
        message = choice["message"]
        if choice.get("finish_reason") == "length":
            raise ModelError("the reply was cut off at the token limit")
        if not message.get("content") and not message.get("tool_calls"):
            raise ModelError(f"the reply was empty (finish_reason {choice.get('finish_reason')})")
        return message

    def _count(self, usage: dict) -> None:
        self.requests += 1
        self.prompt_tokens += usage.get("prompt_tokens") or 0
        self.completion_tokens += usage.get("completion_tokens") or 0
        self.cost += usage.get("cost") or 0
