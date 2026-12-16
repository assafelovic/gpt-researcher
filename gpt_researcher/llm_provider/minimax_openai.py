"""MiniMax-M4's extensions to the Chat Completions protocol."""

from typing import Any

from openai import BaseModel
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI


class MiniMaxM4Chat(ChatOpenAI):
    """Carry MiniMax reasoning through LangChain tool turns, including streams."""

    def _create_chat_result(self, response: dict | BaseModel, generation_info: dict | None = None) -> ChatResult:
        result = super()._create_chat_result(response, generation_info)
        choices = response["choices"] if isinstance(response, dict) else response.choices
        for generation, choice in zip(result.generations, choices):
            reasoning = (
                choice["message"].get("reasoning_content")
                if isinstance(choice, dict)
                else getattr(choice.message, "reasoning_content", None)
            )
            if reasoning:
                generation.message.additional_kwargs["minimax_reasoning_content"] = reasoning
        return result

    def _convert_chunk_to_generation_chunk(
        self, chunk: dict, default_chunk_class: type, base_generation_info: dict | None,
    ) -> ChatGenerationChunk | None:
        generation = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        choices = chunk.get("choices") or chunk.get("chunk", {}).get("choices")
        if generation is not None and choices:
            reasoning = (choices[0].get("delta") or {}).get("reasoning_content")
            if reasoning:
                # LangChain concatenates string deltas in AIMessageChunk.additional_kwargs.
                generation.message.additional_kwargs["minimax_reasoning_content"] = reasoning
        return generation

    def _get_request_payload(self, input_: LanguageModelInput, *, stop: list[str] | None = None, **kwargs: Any) -> dict:
        messages = self._convert_input(input_).to_messages()
        payload = super()._get_request_payload(messages, stop=stop, **kwargs)
        if "messages" not in payload:
            return payload
        # ChatOpenAI uses OpenAI's newer spelling. MiniMax enforces max_tokens.
        if "max_completion_tokens" in payload:
            payload["max_tokens"] = payload.pop("max_completion_tokens")
        for message, encoded in zip(messages, payload["messages"]):
            if isinstance(message, AIMessage) and encoded.get("tool_calls"):
                reasoning = message.additional_kwargs.get("minimax_reasoning_content")
                if reasoning:
                    encoded["reasoning_content"] = reasoning
        return payload
