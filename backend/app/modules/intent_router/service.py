from __future__ import annotations

from .schemas import IntentRoute


def route_intent(question: str) -> IntentRoute:
    return IntentRoute(
        intent="model_decides",
        should_use_knowledge_pipeline=True,
        confidence=1.0,
        reason="所有问题交由模型根据问题和文件夹文档理解文件自行判断",
    )
