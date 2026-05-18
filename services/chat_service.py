from __future__ import annotations

from typing import Any, Dict, Generator, List, Optional, Tuple
import json

from agent.clients import make_chat_client, make_embedding_client, make_vision_client
from agent.models import ChatRequest, ChatResponse, PlannerDecision
from agent.output_guard import needs_retry_answer, sanitize_model_answer
from agent.planner import plan, parse_deg_thresholds
from agent.vectorstore import retrieve

from domains.bio_experiment.deg_interpreter import interpret_deg_table
from domains.bio_experiment.image_interpreter import interpret_bio_image
from domains.bio_experiment.prompts import (
    BIO_RESULT_SYSTEM_PROMPT,
    RAG_BIO_INSTRUCTIONS,
    get_bio_instructions,
)
from domains.ml_math.prompts import (
    ML_MATH_SYSTEM_PROMPT,
    ML_MATH_INSTRUCTIONS,
)


BIO_TEMPLATES = {
    "marker_reference",
    "bio_method_definition",
    "bio_method_comparison",
    "deg_table_interpretation",
    "bio_image_interpretation",
    "target_validation",
    "bio_general",
    "rag_answer",
}

ML_TEMPLATES = {
    "ml_math",
    "figure_generation",
    "general",
}


MERMAID_EXAMPLE = "\n".join(
    [
        "```mermaid",
        "graph TD",
        "  A[개념 1] --> B[개념 2]",
        "```",
    ]
)


FINAL_ONLY_SYSTEM_RULES = "\n".join(
    [
        "출력 규칙:",
        "- 최종 사용자에게 보여줄 답변만 작성한다.",
        "- 내부 추론, 작성 계획, 초안, 자기 점검, constraint 확인 과정은 출력하지 않는다.",
        "- <think>, </think>, <|endoftext|>, <|im_start|>, <|im_end|> 같은 특수 토큰은 출력하지 않는다.",
        "- Drafting, Refining, Review against constraints, Table Content, Mermaid Design 같은 작성 과정 문구는 출력하지 않는다.",
        "- 검색 실패나 내부 context 상태를 사용자에게 말하지 않는다.",
        "- 답변은 한국어로 작성한다.",
    ]
)


STRICT_FINAL_ONLY_RETRY_INSTRUCTION = "\n".join(
    [
        "최종 답변만 작성한다.",
        "내부 추론, 작성 계획, 초안, 자기 점검, constraint 확인 과정은 절대 출력하지 않는다.",
        "<think>, </think>, Drafting, Refining, Review against constraints, Table Content, Mermaid Design 같은 문구를 출력하지 않는다.",
        "검색 실패나 내부 context 상태를 언급하지 않는다.",
        "한국어 본문만 작성한다.",
    ]
)


def join_sections(sections: List[str]) -> str:
    return "\n\n".join(
        section.strip()
        for section in sections
        if section and section.strip()
    ).strip()


def format_contexts(
    contexts: List[Dict[str, Any]],
) -> str:
    if not contexts:
        return ""

    lines: List[str] = []

    for i, ctx in enumerate(contexts, start=1):
        meta = ctx.get("metadata", {})
        header = (
            f"[Context {i} | "
            f"collection={ctx.get('collection')} | "
            f"source={meta.get('source_file')} | "
            f"page={meta.get('page')}]"
        )
        lines.append(f"{header}\n{ctx.get('text', '')}")

    return "\n\n".join(lines)


def format_artifacts(
    artifacts: List[Dict[str, Any]],
) -> str:
    if not artifacts:
        return "분석/관찰 결과 요약 JSON이 없습니다."

    return json.dumps(
        artifacts,
        ensure_ascii=False,
        indent=2,
    )


def extract_answer_and_usage(
    raw_response: Any,
) -> Tuple[str, Dict[str, Any]]:
    if isinstance(raw_response, str):
        return raw_response, {}

    if isinstance(raw_response, dict):
        answer = raw_response.get("message", {}).get("content", "")

        usage = {
            "total_duration": raw_response.get("total_duration"),
            "load_duration": raw_response.get("load_duration"),
            "prompt_eval_count": raw_response.get("prompt_eval_count"),
            "eval_count": raw_response.get("eval_count"),
            "eval_duration": raw_response.get("eval_duration"),
        }

        if usage["eval_count"] and usage["eval_duration"]:
            usage["tokens_per_sec"] = usage["eval_count"] / (
                usage["eval_duration"] / 1e9
            )
        else:
            usage["tokens_per_sec"] = None

        return answer, usage

    raise TypeError(f"Unexpected chat client response type: {type(raw_response)}")


class ChatService:
    def __init__(
        self,
        cfg: Dict[str, Any],
    ) -> None:
        self.cfg = cfg
        self.chat_client = make_chat_client(cfg)
        self.embed_client = make_embedding_client(cfg)
        self.vision_client = make_vision_client(cfg)

    def resolve_num_predict(
        self,
        request: ChatRequest,
        decision: PlannerDecision,
    ) -> int:
        answer_cfg = self.cfg.get("answer", {})

        if request.num_predict_override is not None:
            return int(request.num_predict_override)

        if decision.output_profile == "extra_long":
            return int(answer_cfg.get("extra_long_num_predict", 12000))

        if decision.output_profile == "long":
            return int(answer_cfg.get("long_num_predict", 8192))

        return int(answer_cfg.get("num_predict", 4096))

    def handle(
        self,
        request: ChatRequest,
    ) -> ChatResponse:
        decision = plan(
            request.question,
            request.attachments,
        )

        effective_num_predict = self.resolve_num_predict(
            request=request,
            decision=decision,
        )

        artifacts: List[Dict[str, Any]] = []

        debug_info: Dict[str, Any] = {
            "planner_decision": decision.__dict__,
            "output_profile": decision.output_profile,
            "num_predict": effective_num_predict,
            "requested_show_thinking": request.show_thinking,
        }

        table_attachments = [
            attachment
            for attachment in request.attachments
            if attachment.kind == "table"
        ]

        image_attachments = [
            attachment
            for attachment in request.attachments
            if attachment.kind == "image"
        ]

        if "interpret_deg_table" in decision.tools and table_attachments:
            thresholds = parse_deg_thresholds(
                request.question,
                self.cfg,
            )

            marker_path = self.cfg.get(
                "bio_interpretation",
                {},
            ).get(
                "marker_sets_path",
                "./domains/bio_experiment/marker_sets.yaml",
            )

            for attachment in table_attachments:
                artifacts.append(
                    interpret_deg_table(
                        table_path=attachment.path,
                        thresholds=thresholds,
                        marker_sets_path=marker_path,
                    )
                )

            debug_info["deg_thresholds"] = thresholds

        if "interpret_bio_image" in decision.tools and image_attachments:
            for attachment in image_attachments:
                artifacts.append(
                    interpret_bio_image(
                        image_path=attachment.path,
                        question=request.question,
                        vision_client=self.vision_client,
                        show_thinking=False,
                    )
                )

        contexts: List[Dict[str, Any]] = []

        if decision.requires_rag:
            contexts = retrieve(
                self.cfg,
                self.embed_client,
                request.question,
                decision.collections,
            )

        debug_info["retrieved_contexts"] = contexts
        debug_info["artifacts"] = artifacts

        system_prompt = self.select_system_prompt(
            decision.answer_template,
        )
        system_prompt = join_sections(
            [
                system_prompt,
                FINAL_ONLY_SYSTEM_RULES,
            ]
        )

        user_prompt = self.build_user_prompt(
            question=request.question,
            template=decision.answer_template,
            artifacts=artifacts,
            contexts=contexts,
        )

        raw_response = self.call_chat_client(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            show_thinking=False,
            num_predict=effective_num_predict,
        )

        answer, usage = extract_answer_and_usage(raw_response)
        answer = sanitize_model_answer(
            answer,
            remove_thinking=True,
        )

        retry_used = False
        retry_failed = False

        if needs_retry_answer(answer):
            retry_used = True

            retry_system_prompt = join_sections(
                [
                    system_prompt,
                    STRICT_FINAL_ONLY_RETRY_INSTRUCTION,
                ]
            )

            retry_user_prompt = join_sections(
                [
                    "/no_think",
                    STRICT_FINAL_ONLY_RETRY_INSTRUCTION,
                    user_prompt,
                ]
            )

            retry_num_predict = min(effective_num_predict, 1024)

            retry_raw_response = self.call_chat_client(
                system_prompt=retry_system_prompt,
                user_prompt=retry_user_prompt,
                show_thinking=False,
                num_predict=retry_num_predict,
            )

            retry_answer, retry_usage = extract_answer_and_usage(retry_raw_response)
            retry_answer = sanitize_model_answer(
                retry_answer,
                remove_thinking=True,
            )

            if not needs_retry_answer(retry_answer):
                answer = retry_answer
                usage = retry_usage
            else:
                retry_failed = True
                answer = (
                    "모델이 내부 thinking 또는 작성 계획만 생성하여 최종 답변을 추출하지 못했습니다. "
                    "Ollama의 thinking 비활성화 설정과 /no_think 적용 여부를 확인한 뒤 다시 실행해 주세요."
                )

        debug_info["usage"] = usage
        debug_info["retry_used"] = retry_used
        debug_info["retry_failed"] = retry_failed

        return ChatResponse(
            answer=answer,
            decision=decision,
            artifacts=artifacts,
            debug_info=debug_info,
        )

    def handle_streaming(
        self,
        request: ChatRequest,
        progress_callback: Optional[Any] = None,
    ) -> Generator[Dict[str, Any], None, None]:
        """Generator yielding SSE-style dicts: status / chunk / done / error."""

        def emit(msg: str) -> None:
            if progress_callback:
                progress_callback(msg)

        emit("질문 유형 분석 중...")
        decision = plan(request.question, request.attachments)
        effective_num_predict = self.resolve_num_predict(request, decision)

        artifacts: List[Dict[str, Any]] = []
        table_attachments = [a for a in request.attachments if a.kind == "table"]
        image_attachments = [a for a in request.attachments if a.kind == "image"]

        if "interpret_deg_table" in decision.tools and table_attachments:
            emit("DEG 테이블 분석 중...")
            thresholds = parse_deg_thresholds(request.question, self.cfg)
            marker_path = self.cfg.get("bio_interpretation", {}).get(
                "marker_sets_path", "./domains/bio_experiment/marker_sets.yaml"
            )
            for attachment in table_attachments:
                artifacts.append(
                    interpret_deg_table(
                        table_path=attachment.path,
                        thresholds=thresholds,
                        marker_sets_path=marker_path,
                    )
                )

        if "interpret_bio_image" in decision.tools and image_attachments:
            emit("이미지 분석 중...")
            for attachment in image_attachments:
                artifacts.append(
                    interpret_bio_image(
                        image_path=attachment.path,
                        question=request.question,
                        vision_client=self.vision_client,
                        show_thinking=False,
                    )
                )

        contexts: List[Dict[str, Any]] = []
        if decision.requires_rag:
            emit("관련 문서 검색 중...")
            contexts = retrieve(self.cfg, self.embed_client, request.question, decision.collections)

        system_prompt = join_sections(
            [self.select_system_prompt(decision.answer_template), FINAL_ONLY_SYSTEM_RULES]
        )
        user_prompt = self.build_user_prompt(
            question=request.question,
            template=decision.answer_template,
            artifacts=artifacts,
            contexts=contexts,
        )

        emit("답변 생성 중...")

        full_text = ""
        try:
            for chunk in self.chat_client.stream_chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                show_thinking=False,
                num_predict=effective_num_predict,
            ):
                full_text += chunk
                yield {"type": "chunk", "text": chunk}
        except Exception as exc:
            yield {"type": "error", "text": str(exc)}
            return

        answer = sanitize_model_answer(full_text, remove_thinking=True)

        if needs_retry_answer(answer):
            emit("답변 재생성 중...")
            retry_system_prompt = join_sections(
                [system_prompt, STRICT_FINAL_ONLY_RETRY_INSTRUCTION]
            )
            retry_user_prompt = join_sections(
                ["/no_think", STRICT_FINAL_ONLY_RETRY_INSTRUCTION, user_prompt]
            )
            retry_num_predict = min(effective_num_predict, 1024)
            try:
                retry_raw = self.call_chat_client(
                    system_prompt=retry_system_prompt,
                    user_prompt=retry_user_prompt,
                    show_thinking=False,
                    num_predict=retry_num_predict,
                )
                retry_answer, _ = extract_answer_and_usage(retry_raw)
                retry_answer = sanitize_model_answer(retry_answer, remove_thinking=True)
                if not needs_retry_answer(retry_answer):
                    answer = retry_answer
            except Exception:
                pass

        safe_artifacts = json.loads(json.dumps(artifacts, ensure_ascii=False, default=str))
        yield {
            "type": "done",
            "answer": answer,
            "decision": decision.__dict__,
            "artifacts": safe_artifacts,
        }

    def call_chat_client(
        self,
        system_prompt: str,
        user_prompt: str,
        show_thinking: bool,
        num_predict: int,
    ) -> Any:
        try:
            return self.chat_client.chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                show_thinking=show_thinking,
                num_predict=num_predict,
            )
        except TypeError as exc:
            if "num_predict" not in str(exc):
                raise

            return self.chat_client.chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                show_thinking=show_thinking,
            )

    @staticmethod
    def select_system_prompt(
        template: str,
    ) -> str:
        if template in BIO_TEMPLATES:
            return BIO_RESULT_SYSTEM_PROMPT

        return ML_MATH_SYSTEM_PROMPT

    @staticmethod
    def build_user_prompt(
        question: str,
        template: str,
        artifacts: List[Dict[str, Any]],
        contexts: List[Dict[str, Any]],
    ) -> str:
        context_text = format_contexts(contexts)
        context_section = ""

        if context_text:
            context_section = "로컬 근거 문서 검색 결과:\n" + context_text

        if template in BIO_TEMPLATES:
            instructions = get_bio_instructions(template)

            return join_sections(
                [
                    "사용자 질문:\n" + question,
                    "분석/관찰 결과 요약 JSON:\n" + format_artifacts(artifacts),
                    context_section,
                    "답변 지침:\n" + instructions,
                    "근거 문서 사용 지침:\n" + RAG_BIO_INSTRUCTIONS,
                    "\n".join(
                        [
                            "추가 지침:",
                            "- 위 JSON과 context를 모두 사용할 필요는 없다. 질문과 직접 관련 있는 정보만 사용한다.",
                            "- JSON의 수치와 threshold는 정확히 반영한다.",
                            "- 사용자가 실험 결과를 제공하지 않은 일반 marker/reference/method 질문이면 실험 결과 해석 템플릿을 사용하지 않는다.",
                            "- marker gene 또는 cell type marker 질문이면 cell type별 표 중심으로 답한다.",
                            "- method definition/comparison 질문이면 정의, 원리, workflow, 용어 차이를 중심으로 답한다.",
                            "- 이미지나 그래프가 제공된 경우에는 실제로 보이는 관찰과 생물학적 해석을 구분한다.",
                            "- DEG table이 제공된 경우에는 적용한 padj/log2FC/direction 기준을 먼저 명시한다.",
                            "- 내부 추론 과정, 초안, 자기 점검, 영어 planning 문구를 출력하지 않는다.",
                            "- <think>, </think>, <|endoftext|>, <|im_start|>, <|im_end|> 같은 특수 토큰을 출력하지 않는다.",
                            "- 최종 답변만 한국어로 작성한다.",
                        ]
                    ),
                ]
            )

        return join_sections(
            [
                "사용자 질문:\n" + question,
                context_section,
                "답변 지침:\n" + ML_MATH_INSTRUCTIONS,
                "\n".join(
                    [
                        "출력 형식:",
                        "- 답변은 바로 본문부터 시작한다.",
                        "- 사용자가 명시적으로 table 또는 표를 요청한 경우에만 markdown table을 포함한다.",
                        "- 사용자가 명시적으로 image, 그림, figure, diagram, 도식을 요청한 경우에만 Mermaid diagram을 포함한다.",
                        "- 요청하지 않은 경우 비교 표, Mermaid diagram을 자의적으로 추가하지 않는다.",
                        "- Mermaid는 반드시 아래와 같은 코드블록 형식으로 작성한다.",
                        "",
                        MERMAID_EXAMPLE,
                    ]
                ),
                "\n".join(
                    [
                        "추가 지침:",
                        "- 생물학 실험 결과 해석 템플릿을 사용하지 않는다.",
                        "- gene, cell type, pathway 중심의 답변 구조를 사용하지 않는다.",
                        "- 내부 추론 과정, 초안, 자기 점검, 영어 planning 문구를 출력하지 않는다.",
                        "- <think>, </think>, <|endoftext|>, <|im_start|>, <|im_end|> 같은 특수 토큰을 출력하지 않는다.",
                        "- 최종 답변만 한국어로 작성한다.",
                    ]
                ),
            ]
        )
