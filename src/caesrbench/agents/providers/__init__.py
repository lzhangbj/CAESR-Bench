"""Pure wire codecs: no network, credentials, or provider-side tools."""

from .codecs import (
    AnthropicCodec, ChatCompletionsCodec, GeminiCodec, ProtocolError, ResponsesCodec,
)

CODECS = {cls.provider: cls for cls in (
    ResponsesCodec, AnthropicCodec, GeminiCodec, ChatCompletionsCodec,
)}

__all__ = ["CODECS", "ProtocolError", "ResponsesCodec", "AnthropicCodec",
           "GeminiCodec", "ChatCompletionsCodec"]
