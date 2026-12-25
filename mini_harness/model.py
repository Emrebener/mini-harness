"""One HTTP call to OpenRouter. No other file knows which provider is behind the model."""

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
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=300,  # a long answer arrives in one piece, so waiting is normal
            transport=transport,
        )
        self.requests = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cost = 0.0

    def reply(self, messages: list[dict], tools: list[dict]) -> dict:
        """Send the whole conversation, return the assistant's next message.

        The message comes back untouched. It can hold signed reasoning blocks, and some
        providers refuse a conversation in which those were changed or left out.
        """
        body = {"model": self.name, "messages": messages, **self.options}
        if tools:
            body["tools"] = tools
        response = self.http.post(URL, json=body)

        try:
            data = response.json()
        except ValueError:
            raise ModelError(f"HTTP {response.status_code}: {response.text[:500]}") from None

        # A 200 can still carry an error, at the top level or on the choice.
        error = data.get("error") or (data.get("choices") or [{}])[0].get("error")
        if error:
            raise ModelError(f"{error.get('code')}: {error.get('message')}")

        self._count(data.get("usage") or {})
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ModelError("the reply was cut off at the token limit")
        return choice["message"]

    def _count(self, usage: dict) -> None:
        self.requests += 1
        self.prompt_tokens += usage.get("prompt_tokens") or 0
        self.completion_tokens += usage.get("completion_tokens") or 0
        self.cost += usage.get("cost") or 0
