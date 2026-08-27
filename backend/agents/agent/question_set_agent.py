import os

from langchain_core.messages import SystemMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph

from backend.agents.agent.tools import GraphState
from backend.agents.agent.get_llm import get_llm
from backend.agents.skills import load_skill
from backend.agents.skills.skill_runner import run_validator
from backend.schemas.response.question_set_response import QuestionItem
from backend.core.single_tool import singleton_method

from dotenv import load_dotenv

load_dotenv()

# 比 Skill 的硬上限预留余量，避免模型的空格、转义字符等导致临界超长。
MAX_CHARS_PER_QUESTION = 800
MAX_OUTPUT_TOKENS_PER_QUESTION = 450


@singleton_method
def build_question_set_agent(
    question_count: int = 1,
    streaming: bool = False,
) -> CompiledStateGraph[GraphState] | None:
    """
    负责根据提取到的知识点和难度，生成题目
    """
    model = os.getenv('QUESTION_SET_MODEL')
    max_tokens = min(2200, MAX_OUTPUT_TOKENS_PER_QUESTION * question_count)
    if not model:
        agent = get_llm(streaming=streaming, max_tokens=max_tokens)
    else:
        agent = get_llm(model=model, streaming=streaming, max_tokens=max_tokens)
    return agent


def _build_generation_input(
    user_input: str,
    difficulty: str,
    knowledge_points: list,
    question_count: int,
) -> str:
    max_chars = MAX_CHARS_PER_QUESTION * question_count + 200
    return (
        f"请基于以下参考题目生成 {question_count} 道互不重复的变式题：{user_input}\n"
        f"知识点要求：{knowledge_points}\n"
        f"难度要求：{difficulty}\n\n"
        f"硬性限制：questions 数组必须恰好有 {question_count} 个元素；最终 JSON 总长度不得超过 {max_chars} 个字符；"
        "每道题的解析只保留 2～4 句关键步骤，禁止复述题目、长篇教学说明或 Markdown。"
    )


def _build_repair_input(result_text: str, reason: str, question_count: int) -> str:
    max_chars = MAX_CHARS_PER_QUESTION * question_count + 200
    return (
        "请修复下面的候选题 JSON。只输出修复后的一个合法 JSON 对象，不要 Markdown、不要解释。\n"
        f"修复原因：{reason}\n"
        f"questions 数组必须恰好有 {question_count} 道题；每道题必须保留题型、题干、选项、答案、解析；"
        f"总长度不得超过 {max_chars} 个字符；压缩解析为 2～4 句关键步骤，删除重复和无关内容。\n\n"
        f"候选 JSON：\n{result_text}"
    )


def _validate_result(result_text: str, question_count: int) -> tuple[bool, str]:
    max_chars = MAX_CHARS_PER_QUESTION * question_count + 200
    if len(result_text) > max_chars:
        return False, f"输出超长：{len(result_text)} 字（内部目标为 {max_chars} 字）"
    is_valid, reason = run_validator("question_variant", result_text)
    if not is_valid:
        return is_valid, reason
    try:
        questions = __import__("json").loads(result_text)["questions"]
        if len(questions) != question_count:
            return False, f"题目数量错误：要求 {question_count} 道，实际 {len(questions)} 道"
        for question in questions:
            QuestionItem.model_validate(question)
    except (KeyError, TypeError, ValueError) as exc:
        return False, f"题目结构校验失败：{exc}"
    return True, "OK"


def question_set_tool(text: dict) -> dict:
    """
    负责根据用户输入的题目和根据题目的知识点和难度，生成一个新题
    """
    try:
        user_input = text['input']
        difficulty = text['extract']['difficulty']
        knowledge_points = text['extract']['knowledge_points']
        question_count = max(1, min(5, int(text.get('question_count', 1))))

        enhanced_input = _build_generation_input(user_input, difficulty, knowledge_points, question_count)

        system_body = load_skill("question_variant")
        llm = build_question_set_agent(question_count=question_count)
        response = llm.invoke([
            SystemMessage(content=system_body),
            HumanMessage(content=enhanced_input),
        ])

        result_text = response.content
        is_valid, reason = _validate_result(result_text, question_count)
        if not is_valid:
            repaired = llm.invoke([
                SystemMessage(content=system_body),
                HumanMessage(content=_build_repair_input(result_text, reason, question_count)),
            ]).content
            result_text = repaired
            is_valid, reason = _validate_result(result_text, question_count)
        if not is_valid:
            return {'error': f"生成题目未通过校验：{reason}"}

        return {
            'result': result_text,
            'difficulty': difficulty,
            'knowledge_points': knowledge_points,
        }
    except Exception as e:
        return {'error': str(e)}


async def async_question_set_tool(text: dict) -> dict:
    try:
        user_input = text['input']
        difficulty = text['extract']['difficulty']
        knowledge_points = text['extract']['knowledge_points']
        question_count = max(1, min(5, int(text.get('question_count', 1))))

        enhanced_input = _build_generation_input(user_input, difficulty, knowledge_points, question_count)

        system_body = load_skill("question_variant")
        llm = build_question_set_agent(question_count=question_count, streaming=False)
        response = await llm.ainvoke([
            SystemMessage(content=system_body),
            HumanMessage(content=enhanced_input),
        ])

        result_text = response.content
        is_valid, reason = _validate_result(result_text, question_count)
        if not is_valid:
            repaired = await llm.ainvoke([
                SystemMessage(content=system_body),
                HumanMessage(content=_build_repair_input(result_text, reason, question_count)),
            ])
            result_text = repaired.content
            is_valid, reason = _validate_result(result_text, question_count)
        if not is_valid:
            return {'error': f"生成题目未通过校验：{reason}"}

        return {
            'result': result_text,
            'difficulty': difficulty,
            'knowledge_points': knowledge_points,
        }
    except Exception as e:
        return {'error': str(e)}
