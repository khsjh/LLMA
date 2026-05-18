from __future__ import annotations

from typing import List
import re

from agent.models import Attachment, PlannerDecision


BIO_TERMS = [
    "fibrosis", "lung fibrosis",
    "ipf", "tgf", "tgfb", "tgf-beta",
    "fn1", "col1a1", "acta2",
    "deg", "differential", "log2fc", "padj", "fdr",
    "qpcr", "qrt-pcr", "real-time pcr", "real time pcr",
    "rt-pcr", "pcr", "facs", "flow cytometry",
    "confocal", "dapi", "immunofluorescence",
    "western blot", "elisa",
]

MARKER_GENERIC_TERMS = [
    "markers", "marker", "마커"
]

MARKER_REFERENCE_TERMS = [
    "marker gene", "cell type marker", "celltype marker", "cell marker",
    "마커 유전자", "세포 마커",
    "세포별", "세포 유형", "세포 타입", "각 cell type",
    "각 세포", "대표 유전자", "대표 마커",
]

DEG_TERMS = [
    "deg", "de table", "differential expression",
    "differentially expressed", "log2fc",
    "log2foldchange", "avg_log2fc",
    "padj", "fdr", "p_val", "p_adj", "qvalue",
]

BIO_METHOD_TERMS = [
    "qpcr", "qrt-pcr", "real-time pcr", "real time pcr", "rt-pcr",
    "pcr", "facs", "flow cytometry", "confocal", "confocal microscopy",
    "immunofluorescence", "if staining", "western blot", "elisa",
]

COMPARISON_TERMS = [
    "비교", "차이", "다른 점",
    "구분", "vs", "versus", "compare", "difference",
]

DEFINITION_TERMS = [
    "뭐야", "무엇",
    "정의", "설명",
    "원리", "개념",
    "알려줘", "what is",
    "define", "definition",
    "principle", "explain",
]

RESULT_VISUAL_TERMS = [
    "그래프", "graph",
    "plot", "image",
    "이미지", "figure",
    "그림", "첨부",
    "attached", "결과",
    "result", "해석",
    "봐줘", "판독",
]

FIGURE_GENERATION_TERMS = [
    "그림", "그려줘",
    "도식", "figure",
    "diagram", "image로",
    "이미지로", "시각화",
    "visualize", "table과 image",
    "표와 그림",
]

ML_TERMS = [
    "linear regression", "logistic regression",
    "cnn", "rnn", "ann", "dnn", "neural network",
    "artificial neural network", "deep neural network",
    "convolutional neural network", "recurrent neural network",
    "machine learning", "deep learning", "gradient",
    "svm", "pca", "k-means",
]

DRUG_TERMS = [
    "drug",
    "target",
    "druggability",
    "moa",
    "biomarker",
    "candidate",
    "validation",
    "신약",
    "타겟",
    "표적",
    "바이오마커",
]

PDF_TERMS = [
    "pdf",
    "문서",
    "논문",
    "업로드",
    "첨부",
    "자료",
    "page",
    "페이지",
]

LONG_OUTPUT_TERMS = [
    "요약",
    "summary",
    "summarize",
    "정리",
    "보고서",
    "리포트",
    "report",
    "문헌고찰",
    "literature review",
    "review",
    "초안",
    "draft",
    "작성",
    "write",
    "pdf 요약",
    "pdf summary",
]

EXTRA_LONG_OUTPUT_TERMS = [
    "종합 보고서",
    "상세 보고서",
    "comprehensive report",
    "full report",
    "detailed report",
    "매우 자세",
    "아주 자세",
    "long-form",
    "논문 형식",
    "manuscript",
    "proposal",
    "전체 문서",
    "여러 문서",
]

BRIEF_OUTPUT_TERMS = [
    "간단",
    "간략",
    "짧게",
    "brief",
    "short",
    "quick",
    "요점만",
    "핵심만",
]


def _contains_any(text: str, terms: List[str]) -> bool:
    lower = text.lower()
    return any(term.lower() in lower for term in terms)


def select_output_profile(question: str) -> str:
    lower = question.lower()

    if _contains_any(lower, BRIEF_OUTPUT_TERMS):
        return "default"

    if _contains_any(lower, EXTRA_LONG_OUTPUT_TERMS):
        return "extra_long"

    if _contains_any(lower, LONG_OUTPUT_TERMS):
        return "long"

    return "default"


def plan(
    question: str,
    attachments: List[Attachment],
) -> PlannerDecision:
    lower = question.lower()
    kinds = {attachment.kind for attachment in attachments}

    domains: List[str] = []
    data_types: List[str] = []
    collections: List[str] = []
    tools: List[str] = []

    intent = "general_question"
    answer_template = "general"
    requires_vision = False
    requires_rag = False
    output_profile = select_output_profile(question)

    has_table_attachment = "table" in kinds
    has_image_attachment = "image" in kinds

    has_deg_terms = _contains_any(lower, DEG_TERMS)
    has_marker_reference_terms = (_contains_any(lower, MARKER_REFERENCE_TERMS)
            or (_contains_any(lower, MARKER_GENERIC_TERMS)
                and _contains_any(lower, CELL_TYPE_CONTEXT_TERMS)
                )
            )
    has_bio_method_terms = _contains_any(lower, BIO_METHOD_TERMS)
    has_comparison_terms = _contains_any(lower, COMPARISON_TERMS)
    has_definition_terms = _contains_any(lower, DEFINITION_TERMS)
    has_result_visual_terms = _contains_any(lower, RESULT_VISUAL_TERMS)
    has_figure_generation_terms = _contains_any(lower, FIGURE_GENERATION_TERMS)
    has_ml_terms = _contains_any(lower, ML_TERMS)
    has_drug_terms = _contains_any(lower, DRUG_TERMS)
    has_pdf_terms = _contains_any(lower, PDF_TERMS)
    has_bio_terms = _contains_any(lower, BIO_TERMS)

    if has_table_attachment or has_deg_terms:
        domains.extend(["bio_experiment", "omics_analysis"])
        data_types.append("deg_table")
        collections.extend(["omics", "biology", "drug_discovery"])
        tools.append("interpret_deg_table")
        intent = "result_interpretation"
        answer_template = "deg_table_interpretation"
        requires_rag = True

    elif has_image_attachment:
        domains.append("bio_experiment")
        data_types.append("bio_image_or_graph")
        collections.extend(["experiment_methods", "biology", "drug_discovery"])
        tools.append("interpret_bio_image")
        intent = "result_interpretation"
        answer_template = "bio_image_interpretation"
        requires_vision = True
        requires_rag = True

    elif has_marker_reference_terms:
        domains.append("bio_experiment")
        data_types.append("marker_reference")
        collections.extend(["biology", "omics", "experiment_methods"])
        intent = "marker_reference"
        answer_template = "marker_reference"
        requires_rag = True

    elif has_bio_method_terms and has_comparison_terms:
        domains.append("bio_experiment")
        data_types.append("bio_method")
        collections.extend(["experiment_methods", "biology"])
        intent = "method_comparison"
        answer_template = "bio_method_comparison"
        requires_rag = True

    elif has_bio_method_terms and has_definition_terms:
        domains.append("bio_experiment")
        data_types.append("bio_method")
        collections.extend(["experiment_methods", "biology"])
        intent = "method_definition"
        answer_template = "bio_method_definition"
        requires_rag = True

    elif has_figure_generation_terms and has_ml_terms:
        domains.append("ml_math")
        data_types.append("generated_figure_request")
        collections.append("ml_math")
        intent = "figure_generation"
        answer_template = "ml_math"
        requires_rag = False
        requires_vision = False

    elif has_bio_method_terms and has_result_visual_terms:
        domains.append("bio_experiment")
        data_types.append("bio_image_or_graph")
        collections.extend(["experiment_methods", "biology", "drug_discovery"])
        intent = "result_interpretation"
        answer_template = "bio_image_interpretation"
        requires_vision = False
        requires_rag = True

    elif has_drug_terms:
        domains.append("drug_discovery")
        collections.extend(["drug_discovery", "biology"])
        intent = "target_or_drug_discovery_interpretation"
        answer_template = "target_validation"
        requires_rag = True

    elif has_pdf_terms:
        collections.extend(["biology", "omics", "drug_discovery", "experiment_methods", "ml_math"])
        requires_rag = True
        intent = "document_question"
        answer_template = "rag_answer"

    elif has_bio_terms:
        domains.append("bio_experiment")
        collections.extend(["biology", "experiment_methods"])
        intent = "bio_question"
        answer_template = "bio_general"
        requires_rag = True

    elif has_ml_terms:
        domains.append("ml_math")
        collections.append("ml_math")
        intent = "ml_math_explanation"
        answer_template = "ml_math"
        requires_rag = False

    else:
        domains.append("general")
        collections.append("ml_math")
        intent = "general_question"
        answer_template = "general"

    domains = list(dict.fromkeys(domains))
    data_types = list(dict.fromkeys(data_types))
    collections = list(dict.fromkeys(collections))
    tools = list(dict.fromkeys(tools))

    return PlannerDecision(
        domains=domains,
        intent=intent,
        data_types=data_types,
        collections=collections,
        tools=tools,
        answer_template=answer_template,
        requires_rag=requires_rag,
        requires_vision=requires_vision,
        reason="Automatic planner based on question terms and attachment types.",
        confidence=0.80,
        output_profile=output_profile,
    )


THRESHOLD_PATTERNS = {
    "padj": re.compile(
        r"(?:padj|adjusted p(?:-value)?|fdr|qvalue|q-value)\s*(?:[<≤=]|기준|이하|under)?\s*(0?\.\d+|\d+\.\d+)",
        re.I,
    ),
    "pvalue": re.compile(
        r"(?:pvalue|p-value|p_val|p value)\s*(?:[<≤=]|기준|이하|under)?\s*(0?\.\d+|\d+\.\d+)",
        re.I,
    ),
    "abs_log2fc": re.compile(
        r"(?:abs\s*\(?log2fc\)?|absolute\s+log2fc|log2fc\s*절대값|절대값\s*log2fc)\s*(?:[>≥=]|기준|이상|over)?\s*(\d+(?:\.\d+)?)",
        re.I,
    ),
    "log2fc_gt": re.compile(
        r"(?:log2fc|log2foldchange|avg_log2fc)\s*(?:>|≥|이상|초과)\s*(\-?\d+(?:\.\d+)?)",
        re.I,
    ),
    "log2fc_lt": re.compile(
        r"(?:log2fc|log2foldchange|avg_log2fc)\s*(?:<|≤|이하|미만)\s*(\-?\d+(?:\.\d+)?)",
        re.I,
    ),
    "top_n": re.compile(
        r"(?:top|상위)\s*(\d+)",
        re.I,
    ),
}


def parse_deg_thresholds(
    question: str,
    cfg: dict,
) -> dict:
    deg_cfg = cfg.get("bio_interpretation", {}).get("deg", {})

    parsed = {
        "padj_threshold": deg_cfg.get("default_padj_threshold", 0.05),
        "pvalue_threshold": deg_cfg.get("default_pvalue_threshold"),
        "abs_log2fc_threshold": deg_cfg.get("default_abs_log2fc_threshold", 1.0),
        "log2fc_gt": None,
        "log2fc_lt": None,
        "direction": deg_cfg.get("default_direction", "both"),
        "top_n": deg_cfg.get("top_n", 30),
    }

    q = question.lower()

    for key, pattern in THRESHOLD_PATTERNS.items():
        match = pattern.search(question)

        if not match:
            continue

        value = float(match.group(1)) if key != "top_n" else int(match.group(1))

        if key == "padj":
            parsed["padj_threshold"] = value
        elif key == "pvalue":
            parsed["pvalue_threshold"] = value
        elif key == "abs_log2fc":
            parsed["abs_log2fc_threshold"] = value
        elif key == "log2fc_gt":
            parsed["log2fc_gt"] = value
            parsed["abs_log2fc_threshold"] = None
            parsed["direction"] = "up"
        elif key == "log2fc_lt":
            parsed["log2fc_lt"] = value
            parsed["abs_log2fc_threshold"] = None
            parsed["direction"] = "down"
        elif key == "top_n":
            parsed["top_n"] = value

    if any(term in q for term in ["upregulated", "up-regulated", "상향", "증가", "양수", "positive"]):
        parsed["direction"] = "up"

        if (
            parsed["log2fc_gt"] is None
            and parsed["abs_log2fc_threshold"] is not None
            and "절대" not in q
            and "abs" not in q
        ):
            parsed["log2fc_gt"] = 0.0

    if any(term in q for term in ["downregulated", "down-regulated", "하향", "감소", "음수", "negative"]):
        parsed["direction"] = "down"

        if (
            parsed["log2fc_lt"] is None
            and parsed["abs_log2fc_threshold"] is not None
            and "절대" not in q
            and "abs" not in q
        ):
            parsed["log2fc_lt"] = 0.0

    return parsed
