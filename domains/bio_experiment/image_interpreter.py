from __future__ import annotations

from pathlib import Path
from typing import Dict, Any

from agent.clients import OllamaVisionClient


VISION_PROMPT = """
이 이미지는 생물학 실험 결과물일 수 있습니다. qRT-PCR 그래프, FACS plot, confocal/IF/DAPI 이미지, Western blot, ELISA/viability graph 중 어떤 유형인지 먼저 판단하세요.

다음 항목을 한국어로 관찰 중심으로 정리하세요.
1. 이미지 유형
2. 축/label/channel/marker/gate/condition 등 읽을 수 있는 정보
3. control과 test 사이의 주요 차이
4. 정량적으로 보이는 값이 있다면 값 그대로 요약
5. 단일 이미지/그래프만으로 단정할 수 없는 한계

내부 추론 과정이나 draft 문구를 출력하지 말고 최종 관찰 요약만 출력하세요.
""".strip()


def interpret_bio_image(
    image_path: str | Path,
    question: str,
    vision_client: OllamaVisionClient,
    show_thinking: bool = False,
) -> Dict[str, Any]:
    prompt = f"{VISION_PROMPT}\n\n사용자 질문:\n{question}"
    observation = vision_client.inspect_image(Path(image_path), prompt=prompt, show_thinking=show_thinking)
    return {
        "type": "bio_image_observation",
        "image_path": str(image_path),
        "vision_observation": observation,
        "notes": [
            "Vision observation is not a replacement for quantitative image analysis.",
            "For FACS, raw FCS re-gating was not performed.",
            "For microscopy, segmentation or intensity quantification was not performed.",
        ],
    }
