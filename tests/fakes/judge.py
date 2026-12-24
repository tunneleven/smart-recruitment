"""T07 — Giám khảo giả trả nhãn lập sẵn, không gọi dịch vụ."""

import json
from collections.abc import Sequence

from tests.fakes.llm import FakeLLM


def fake_judge(grades: Sequence[int], *, model: str = "fake-a") -> FakeLLM:
    """T07 — Mỗi lượt trả nhãn trong kịch bản rồi lặp nhãn cuối."""
    return FakeLLM(
        {
            "label_judge": [
                json.dumps({"grade": grade, "reason": "Bằng chứng fixture."})
                for grade in grades
            ]
        },
        model=model,
        tokens_in=30,
        tokens_out=12,
    )
