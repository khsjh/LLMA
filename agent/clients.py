from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Generator, List, Optional
from agent.output_guard import sanitize_model_answer
import base64
import json
import os

import requests


QWEN_STOP_TOKENS = [
    "<|endoftext|>",
    "<|im_start|>user",
    "<|im_start|>assistant",
    "<|im_start|>system",
    "<|im_start|>",
    "<|im_end|>",
]


PLANNING_MARKERS = [
    "Drafting Content:",
    "**Drafting Content:**",
    "*   **Drafting Content:**",
    "Final Polish:",
    "**Final Polish:**",
    "*   **Final Polish:**",
    "Wait, checking",
    "Wait, check constraint",
    "Wait, one more",
    "I must answer",
    "Let's draft",
    "Okay, ready to write",
    "No special tokens like",
    "special tokens like",
]

CONTENT_START_MARKERS = [
    "### ",
    "## ",
    "1. ",
    "| ",
    "```mermaid",
    "ANN",
    "DNN",
    "CNN",
    "RNN",
    "인공 신경망",
    "Artificial Neural Network",
]


def assert_local_model_name(model_name: str) -> None:
    tag = model_name.split(":")[-1] if ":" in model_name else model_name

    if model_name.endswith("-cloud") or tag.endswith("-cloud"):
        raise ValueError(f"Cloud/offload model is blocked by local-only policy: {model_name}")


def remove_think_blocks(text: str) -> str:
    """Remove hidden thinking blocks without deleting the whole answer."""
    if not text:
        return ""

    # Remove normal <think>...</think> blocks.
    while "<think>" in text and "</think>" in text:
        before, rest = text.split("<think>", 1)
        _, after = rest.split("</think>", 1)
        text = before + after

    # If only closing tag exists, keep content after it.
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[-1]

    # If only opening tag exists, keep content before it.
    if "<think>" in text:
        text = text.split("<think>", 1)[0]

    text = text.replace("<think>", "").replace("</think>", "").strip()

    # If the model emitted an explicit final-answer marker, keep after it.
    final_markers = [
        "최종 답변:",
        "최종답변:",
        "Final Answer:",
        "final answer:",
    ]

    for marker in final_markers:
        if marker in text:
            text = text.rsplit(marker, 1)[-1].strip()
            break

    # Remove common planning lines only line-by-line.
    # Do NOT erase the whole answer.
    planning_fragments = [
        "Drafting Content",
        "Final Polish",
        "Wait, checking",
        "Wait, check constraint",
        "I must answer",
        "Let's draft",
        "Okay, ready to write",
        "No special tokens like",
        "special tokens like",
        "I will avoid special tokens",
        "I will use natural Korean",
        "I will not output",
        "I will ensure",
    ]

    cleaned_lines = []
    for line in text.splitlines():
        stripped = line.strip()

        if not stripped:
            cleaned_lines.append(line)
            continue

        if any(fragment.lower() in stripped.lower() for fragment in planning_fragments):
            continue

        cleaned_lines.append(line)

    return "\n".join(cleaned_lines).strip()


def clean_model_output(
    text: str,
    show_thinking: bool = False,
) -> str:
    return sanitize_model_answer(
        text,
        remove_thinking=not show_thinking,
    )


def generation_options(
    temperature: float,
    num_ctx: int,
    num_predict: int,
) -> dict:
    return {
        "temperature": float(temperature),
        "num_ctx": int(num_ctx),
        "num_predict": int(num_predict),
        "stop": [
            "<|endoftext|>",
            "<|im_start|>",
            "<|im_end|>",
        ],
    }


class OllamaChatClient:
    def __init__(
        self,
        model: str,
        endpoint: str,
        temperature: float = 0.2,
        num_ctx: int = 4096,
        num_predict: Optional[int] = 4096,
        timeout_seconds: int = 1200,
        show_thinking: bool = False,
    ) -> None:
        os.environ["OLLAMA_NO_CLOUD"] = "1"
        assert_local_model_name(model)

        self.model = model
        self.endpoint = endpoint
        self.temperature = float(temperature)
        self.num_ctx = int(num_ctx)
        self.num_predict = None if num_predict is None else int(num_predict)
        self.timeout_seconds = int(timeout_seconds)
        self.show_thinking = bool(show_thinking)

    def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        show_thinking: Optional[bool] = None,
        num_predict: Optional[int] = None,
    ) -> Generator[str, None, None]:
        """Yields raw text chunks from Ollama streaming API."""
        os.environ["OLLAMA_NO_CLOUD"] = "1"
        assert_local_model_name(self.model)

        effective_num_predict = self.num_predict if num_predict is None else int(num_predict)
        effective_show_thinking = self.show_thinking if show_thinking is None else bool(show_thinking)

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": True,
            "think": bool(effective_show_thinking),
            "options": generation_options(
                self.temperature,
                self.num_ctx,
                effective_num_predict,
            ),
        }

        with requests.post(
            self.endpoint,
            json=payload,
            stream=True,
            timeout=self.timeout_seconds,
        ) as response:
            response.raise_for_status()
            for raw_line in response.iter_lines():
                if not raw_line:
                    continue
                try:
                    data = json.loads(raw_line.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                content = data.get("message", {}).get("content", "")
                if content:
                    yield content
                if data.get("done"):
                    break

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        show_thinking: Optional[bool] = None,
        num_predict: Optional[int] = None,
    ) -> Dict[str, Any]:
        os.environ["OLLAMA_NO_CLOUD"] = "1"
        assert_local_model_name(self.model)

        effective_num_predict = self.num_predict if num_predict is None else int(num_predict)
        effective_show_thinking = self.show_thinking if show_thinking is None else bool(show_thinking)
        safe_user_prompt = user_prompt

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": safe_user_prompt,
                },
            ],
            "stream": False,
            "think": bool(effective_show_thinking),
            "options": generation_options(
                self.temperature,
                self.num_ctx,
                effective_num_predict,
            ),
        }

        response = requests.post(
            self.endpoint,
            json=payload,
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()

        data = response.json()

        effective_show_thinking = self.show_thinking if show_thinking is None else bool(show_thinking)
        content = data.get("message", {}).get("content", "")

        data.setdefault("message", {})["content"] = clean_model_output(
            content,
            show_thinking=effective_show_thinking,
        )

        return data


class OllamaEmbeddingClient:
    def __init__(
        self,
        model: str,
        endpoint: str,
        timeout_seconds: int = 1200,
    ) -> None:
        os.environ["OLLAMA_NO_CLOUD"] = "1"
        assert_local_model_name(model)

        self.model = model
        self.endpoint = endpoint
        self.timeout_seconds = int(timeout_seconds)

    def embed(
        self,
        texts: List[str],
    ) -> List[List[float]]:
        response = requests.post(
            self.endpoint,
            json={"model": self.model, "input": texts},
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()

        data = response.json()

        if "embeddings" in data:
            return data["embeddings"]

        if "embedding" in data:
            return [data["embedding"]]

        raise RuntimeError(f"Unexpected Ollama embedding response keys: {list(data.keys())}")


class OllamaVisionClient:
    def __init__(
        self,
        model: str,
        endpoint: str,
        temperature: float = 0.2,
        num_ctx: int = 4096,
        num_predict: Optional[int] = 4096,
        timeout_seconds: int = 1200,
        show_thinking: bool = False,
    ) -> None:
        os.environ["OLLAMA_NO_CLOUD"] = "1"
        assert_local_model_name(model)

        self.model = model
        self.endpoint = endpoint
        self.temperature = float(temperature)
        self.num_ctx = int(num_ctx)
        self.num_predict = None if num_predict is None else int(num_predict)
        self.timeout_seconds = int(timeout_seconds)
        self.show_thinking = bool(show_thinking)

    @staticmethod
    def image_to_base64(image_path: Path) -> str:
        return base64.b64encode(image_path.read_bytes()).decode("utf-8")

    def inspect_image(
        self,
        image_path: Path,
        prompt: str,
        show_thinking: Optional[bool] = None,
        num_predict: Optional[int] = None,
    ) -> str:
        effective_num_predict = self.num_predict if num_predict is None else int(num_predict)
        effective_show_thinking = self.show_thinking if show_thinking is None else bool(show_thinking)
        safe_prompt = prompt if effective_show_thinking else f"/no_think\n{prompt}"

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": safe_prompt,
                    "images": [self.image_to_base64(image_path)],
                }
            ],
            "stream": False,
            "think": bool(effective_show_thinking),
            "options": generation_options(
                self.temperature,
                self.num_ctx,
                effective_num_predict,
            ),
        }

        response = requests.post(
            self.endpoint,
            json=payload,
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()

        data = response.json()

        effective_show_thinking = self.show_thinking if show_thinking is None else bool(show_thinking)

        return clean_model_output(
            data.get("message", {}).get("content", ""),
            show_thinking=effective_show_thinking,
        )


def make_chat_client(cfg: Dict[str, Any]) -> OllamaChatClient:
    runtime = cfg.get("runtime", {})
    answer = cfg.get("answer", {})

    return OllamaChatClient(
        model=cfg["models"]["llm"],
        endpoint=runtime["llm_endpoint"],
        temperature=answer.get("temperature", 0.2),
        num_ctx=answer.get("num_ctx", 4096),
        num_predict=answer.get("num_predict", 4096),
        timeout_seconds=runtime.get(
            "chat_timeout_seconds",
            runtime.get("request_timeout_seconds", 1200),
        ),
        show_thinking=answer.get("show_thinking", False),
    )


def make_embedding_client(cfg: Dict[str, Any]) -> OllamaEmbeddingClient:
    runtime = cfg.get("runtime", {})

    return OllamaEmbeddingClient(
        model=cfg["models"]["embedding"],
        endpoint=runtime["embedding_endpoint"],
        timeout_seconds=runtime.get(
            "embedding_timeout_seconds",
            runtime.get("request_timeout_seconds", 1200),
        ),
    )


def make_vision_client(cfg: Dict[str, Any]) -> OllamaVisionClient:
    runtime = cfg.get("runtime", {})
    answer = cfg.get("answer", {})

    return OllamaVisionClient(
        model=cfg["models"]["vision"],
        endpoint=runtime["llm_endpoint"],
        temperature=answer.get("temperature", 0.2),
        num_ctx=answer.get("num_ctx", 4096),
        num_predict=answer.get("num_predict", 4096),
        timeout_seconds=runtime.get(
            "vision_timeout_seconds",
            runtime.get("request_timeout_seconds", 1200),
        ),
        show_thinking=answer.get("show_thinking", False),
    )
