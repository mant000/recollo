from __future__ import annotations

import re

from .schemas import IntentRoute


CHINESE_GREETING_PATTERNS = (
    "你好",
    "您好",
    "在吗",
    "嗨",
)

ENGLISH_GREETING_WORDS = {"hello", "hi", "hey"}

WORKSPACE_STATUS_PATTERNS = (
    "看到上传",
    "看到文档",
    "看到文件",
    "能看到",
    "可以看到",
    "有哪些文档",
    "有哪些文件",
    "上传的文档",
    "上传的文件",
    "当前文档",
    "当前文件",
)

KNOWLEDGE_VERBS = (
    "多少",
    "要求",
    "核对",
    "说明",
    "总结",
    "分析",
    "依据",
    "为什么",
    "怎么",
    "列出",
    "比较",
    "what",
    "why",
    "how",
    "summarize",
    "compare",
)


def route_intent(question: str) -> IntentRoute:
    text = normalize(question)
    if not text:
        return IntentRoute(
            intent="empty",
            should_use_knowledge_pipeline=False,
            confidence=1.0,
            reason="empty_input",
        )

    if looks_like_workspace_status(text):
        return IntentRoute(
            intent="workspace_status",
            should_use_knowledge_pipeline=False,
            confidence=0.88,
            reason="workspace_visibility_or_inventory_question",
        )

    if looks_like_smalltalk(text):
        return IntentRoute(
            intent="smalltalk",
            should_use_knowledge_pipeline=False,
            confidence=0.84,
            reason="short_greeting_or_social_turn",
        )

    return IntentRoute(
        intent="ask_knowledge",
        should_use_knowledge_pipeline=True,
        confidence=0.72,
        reason="default_to_grounded_knowledge_pipeline",
    )


def normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def looks_like_workspace_status(text: str) -> bool:
    compact = compact_text(text)
    if not any(pattern in compact for pattern in WORKSPACE_STATUS_PATTERNS):
        return False
    if any(verb in compact for verb in KNOWLEDGE_VERBS) and not any(pattern in compact for pattern in ("看到", "上传", "当前", "有哪些")):
        return False
    return True


def looks_like_smalltalk(text: str) -> bool:
    if len(text) > 32:
        return False
    compact = compact_text(text)
    if any(pattern in compact for pattern in CHINESE_GREETING_PATTERNS):
        return True
    words = re.findall(r"[a-z]+", text)
    return bool(words and words[0] in ENGLISH_GREETING_WORDS and len(words) <= 4)


def compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text)
