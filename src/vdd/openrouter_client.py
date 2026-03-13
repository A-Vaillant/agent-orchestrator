"""OpenRouter API client for VDD."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger("vdd")


@dataclass(frozen=True)
class CallRecord:
    """Timing record for a single API call."""

    model: str
    duration_s: float
    input_chars: int   # total chars in messages (rough proxy for tokens)
    output_chars: int  # chars in response content


class OpenRouterError(Exception):
    """Error from OpenRouter API."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response_body: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body

    def __str__(self) -> str:
        parts = [super().__str__()]
        if self.status_code is not None:
            parts.append(f"status_code={self.status_code}")
        if self.response_body:
            parts.append(f"response={self.response_body[:200]}...")
        return " | ".join(parts)


class OpenRouterClient:
    """Client for OpenRouter API."""

    API_URL = "https://openrouter.ai/api/v1/chat/completions"
    MAX_TIMEOUT = 600  # 10 minutes

    def __init__(self, api_key: str, timeout: int = 120):
        """Initialize OpenRouter client.

        Args:
            api_key: OpenRouter API key
            timeout: Request timeout in seconds (max 600)

        Raises:
            ValueError: If timeout is invalid
        """
        if not 0 < timeout <= self.MAX_TIMEOUT:
            raise ValueError(f"Timeout must be between 1 and {self.MAX_TIMEOUT} seconds")

        self._api_key = api_key
        self.timeout = timeout
        self.call_log: list[CallRecord] = []
        # Reuse HTTP client for connection pooling
        self._client = httpx.Client(timeout=timeout)

    def __repr__(self) -> str:
        key_hint = f"{self._api_key[:8]}..." if self._api_key else "<unset>"
        closed = self._client is None
        return f"OpenRouterClient(key={key_hint}, timeout={self.timeout}, closed={closed})"

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - cleanup client."""
        self.close()
        return False  # Propagate exceptions

    def close(self):
        """Close HTTP client and release resources."""
        if hasattr(self, '_client') and self._client is not None:
            self._client.close()
            self._client = None

    def chat_completion(
        self,
        model: str,
        messages: list[dict[str, str]],
    ) -> str:
        """Call OpenRouter chat completion API.

        Args:
            model: Model identifier (e.g., "anthropic/claude-3.5-sonnet")
            messages: List of message dicts with "role" and "content"

        Returns:
            Response content from the model.

        Raises:
            OpenRouterError: If API call fails or returns unexpected response.
            ValueError: If model is empty or messages are invalid.
        """
        if self._client is None:
            raise OpenRouterError("Client has been closed")

        # Input validation
        if not model or not model.strip():
            raise ValueError("Model name cannot be empty")
        if not messages:
            raise ValueError("Messages list cannot be empty")
        for msg in messages:
            if "role" not in msg or "content" not in msg:
                raise ValueError("Each message must have 'role' and 'content' keys")

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": model.strip(),
            "messages": messages,
        }

        input_chars = sum(len(m.get("content", "")) for m in messages)
        t0 = time.monotonic()

        try:
            response = self._client.post(
                self.API_URL,
                headers=headers,
                json=payload,
            )
        except httpx.TimeoutException as e:
            raise OpenRouterError(
                f"Request timed out after {self.timeout}s"
            ) from e
        except httpx.RequestError as e:
            raise OpenRouterError(
                f"Request failed: {e}"
            ) from e

        # Handle HTTP errors
        if response.status_code != 200:
            self._handle_error_response(response)

        # Parse response
        try:
            data = response.json()
        except (ValueError, KeyError) as e:
            raise OpenRouterError(
                f"Failed to parse JSON response: {e}",
                status_code=response.status_code,
                response_body=response.text[:500],
            ) from e

        # Extract content from response
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as e:
            raise OpenRouterError(
                f"Unexpected response structure: {e}",
                status_code=response.status_code,
                response_body=response.text[:500],
            ) from e

        duration = time.monotonic() - t0
        record = CallRecord(
            model=model.strip(),
            duration_s=round(duration, 2),
            input_chars=input_chars,
            output_chars=len(content),
        )
        self.call_log.append(record)
        logger.debug(
            "api_call model=%s duration=%.2fs input_chars=%d output_chars=%d",
            record.model, record.duration_s, record.input_chars, record.output_chars,
        )

        return content

    def _handle_error_response(self, response: httpx.Response) -> None:
        """Handle HTTP error responses with helpful messages.

        Raises:
            OpenRouterError: Always raises with context about the error.
        """
        status = response.status_code

        # Try to extract error message from response
        try:
            error_data = response.json()
            error_msg = error_data.get("error", {}).get("message", response.text)
        except Exception:
            error_msg = response.text

        # Provide helpful context based on status code
        if status == 401:
            raise OpenRouterError(
                "Authentication failed. Check your API key.",
                status_code=status,
                response_body=error_msg,
            )
        elif status == 404:
            raise OpenRouterError(
                "Model not found. Check the model name is correct. "
                "Browse available models at: https://openrouter.ai/models",
                status_code=status,
                response_body=error_msg,
            )
        elif status == 429:
            raise OpenRouterError(
                "Rate limit exceeded. Wait a moment and try again.",
                status_code=status,
                response_body=error_msg,
            )
        elif status >= 500:
            raise OpenRouterError(
                "OpenRouter server error. Try again later.",
                status_code=status,
                response_body=error_msg,
            )
        else:
            raise OpenRouterError(
                f"API request failed: {error_msg}",
                status_code=status,
                response_body=error_msg,
            )
