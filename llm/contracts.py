"""Inference interface shared by the Quiz and Q&A agents."""

from typing import Any, Protocol


class ModelError(Exception):
    """Controlled model transport or response failure."""


class ModelOutputTruncated(ModelError):
    """The model hit its token limit, so the response was cut off. A shorter request may work."""


class LLMClient(Protocol):
    def generate_structured(
        self, *, task: str, instructions: str, input_data: dict,
        output_schema: dict,
    ) -> dict[str, Any]: ...
