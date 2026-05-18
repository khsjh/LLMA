from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class Attachment:
    path: Path
    kind: str = "unknown"  # image, table, pdf, unknown
    original_name: Optional[str] = None
    mime_type: Optional[str] = None


@dataclass
class ChatRequest:
    question: str
    attachments: List[Attachment] = field(default_factory=list)
    debug: bool = False
    show_thinking: bool = False

    # Optional manual override from CLI or future web API.
    # If this is set, it takes priority over planner output_profile.
    num_predict_override: Optional[int] = None


@dataclass
class PlannerDecision:
    domains: List[str]
    intent: str
    data_types: List[str]
    collections: List[str]
    tools: List[str]
    answer_template: str
    requires_rag: bool = False
    requires_vision: bool = False
    reason: str = ""
    confidence: float = 0.5

    # default | long | extra_long
    # ChatService uses this to choose num_predict per request.
    output_profile: str = "default"


@dataclass
class ChatResponse:
    answer: str
    decision: PlannerDecision
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    debug_info: Dict[str, Any] = field(default_factory=dict)
