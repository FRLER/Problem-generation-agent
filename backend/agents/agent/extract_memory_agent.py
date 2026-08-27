"""
记忆精炼 Agent：将口语化对话列表转化为客观第三方记录，写入向量存档。
Prompt 从 backend/agents/skills/memory_refinement/SKILL.md 读取，实现单一事实源。
"""
import os
import json
from typing import Any

import dotenv
from langchain_core.messages import SystemMessage, HumanMessage

from backend.agents.agent.get_llm import get_llm
from backend.agents.skills import load_skill
from backend.core.single_tool import singleton_method

dotenv.load_dotenv('.env')


@singleton_method
def build_extract_memory_agent():
    """
    负责记忆精炼的智能体
    """
    extract_model = os.getenv('EXTRACT_MODEL')
    if not extract_model:
        agent = get_llm()
    else:
        agent = get_llm(model=extract_model)
    return agent


def _parse_refined_memories(content: str) -> list[dict[str, Any]]:
    """将模型的 JSON 文本标准化为向量归档需要的 text/tags 结构。"""
    try:
        start = content.find("[")
        end = content.rfind("]") + 1
        raw_items = json.loads(content[start:end]) if start >= 0 and end > start else []
    except (json.JSONDecodeError, TypeError):
        return []

    if not isinstance(raw_items, list):
        return []

    result: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        text = item.get("text") or item.get("memory")
        tags = item.get("tags", [])
        if not isinstance(text, str) or not text.strip():
            continue
        if not isinstance(tags, list):
            tags = []
        result.append({
            "text": text.strip(),
            "tags": [str(tag) for tag in tags if str(tag).strip()],
        })
    return result


def _fallback_refined_memories(memory: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """精炼模型异常时保留原始事实，避免记忆溢出导致对话记忆丢失。"""
    result: list[dict[str, Any]] = []
    for item in memory:
        item_memory = item.get("memory", {}) if isinstance(item, dict) else {}
        user_text = item_memory.get("user_memory", "") if isinstance(item_memory, dict) else ""
        model_text = item_memory.get("model_memory", "") if isinstance(item_memory, dict) else ""
        text = f"用户：{user_text}\n助手：{model_text}".strip()
        if text:
            result.append({"text": text, "tags": ["对话"]})
    return result


async def get_extract_memory(memory: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    调用记忆精炼智能体，精炼记忆
    :param memory: 原始短期记忆列表
    :return: 精炼后的记忆列表
    """
    system_body = load_skill("memory_refinement")
    llm = build_extract_memory_agent()
    try:
        response = await llm.ainvoke([
            SystemMessage(content=system_body),
            HumanMessage(content=json.dumps(memory, ensure_ascii=False)),
        ])
        refined = _parse_refined_memories(response.content)
        if refined:
            return refined
    except Exception:
        # 由调用方继续写入 fallback 记忆，保证一次归档失败不会中断主对话。
        pass
    return _fallback_refined_memories(memory)
