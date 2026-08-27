"""
所有的Agent请求最先发到这里，通过ReAct进行统一调度
具体功能：
1. 调用tools，查询记忆模块，并写入记忆
2. 调用LangGraph中的Node，完成任务执行
3. 设定一个最大迭代轮次，超过之后，就只接关停
"""
from backend.agents.agent.get_llm import get_llm
from backend.agents.agent.extract_agent import async_extract_tool
from backend.agents.agent.question_set_agent import async_question_set_tool
from backend.schemas.response.question_set_response import QuestionSetResponse
from backend.agents.tools import TOOLS, TOOL_MAP, get_tool_prompt
from backend.agents.skills import get_skill_list_prompt
from backend.middleware.logging import get_logger

from langgraph.graph import StateGraph, END
from langgraph.config import get_stream_writer

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
import json

from backend.agents.agent.tools import GraphState

from langchain_core.prompts import ChatPromptTemplate

logger = get_logger(__name__)


_SUPERVISOR_PROMPT = """你是题目生成平台的 Supervisor Agent，负责识别请求并编排下游 Agent。
只返回合法 JSON，不要 Markdown：
{"task_type": "question_generation" 或 "general", "reason": "简短原因"}

当用户明确要求生成新题、变式题、同类题、练习题或题组时，task_type 必须是 question_generation。
其他情况（解题、解释、查询用户资料、记忆查询、普通问答）设为 general。
"""

_REVIEWER_PROMPT = """你是教育题目质量审核 Agent。审核候选题是否适合直接交付。
请检查题干是否完整、答案和解析是否齐全且一致、题目是否可作答、是否符合给定知识点和难度。
只返回合法 JSON，不要 Markdown：
{"approved": true 或 false, "feedback": "审核结论；不通过时给出可执行的修正意见"}

若候选题出现明确生成失败信息，approved 必须为 false。
"""


_REACT_SYSTEM_PROMPT = """# 角色
你是 ReAct 决策 Agent：基于 `user_input` 和 `messages` 上下文，循环「思考→行动」，决定调用工具或直接回答。

# 可用工具 (Tools)
只能从下列工具中选择，禁止编造不存在的工具：

""" + get_tool_prompt() + """

# 可用 Skill（能力包，按需加载）
Skill 是存放在文件中的程序化剧本，不是可执行工具。当用户诉求命中某个 Skill 的触发词时，先用 `load_skill_tool` 加载对应 Skill 的剧本，再根据剧本指引决定下一步调哪个业务工具或直接作答。

""" + get_skill_list_prompt() + """

# 规则
1. 业务问题必须通过工具获取数据，不得凭空编造。
2. 每轮只输出一次「思考+行动」，不要模拟工具返回；真实 Observation 由系统写入 `messages`。
3. 每次只调用一个 tool。
4. 决策必须结合 `messages` 中前序工具的 `content`，而非只看 `user_input`。
5. 命中 Skill 触发词时，优先用 `load_skill_tool` 加载剧本，再进入业务工具调用。
6. 若工具和自身能力均无法解答，`final_result` 填："我不能解答用户的问题"。

# 输出格式
只返回一段合法 JSON，禁止 Markdown 代码块或额外解释。

- 需调工具：`action`=工具名，`action_args`=参数，`final_result`=`""`
- 信息已充足：`action`=''，`action_args`=`{{}}`，`final_result`=通俗易懂的最终回答

结构：
{{
    "thought": "分析上下文是否充足，确定下一步",
    "action": "工具名 或 null",
    "action_args": {{"参数名": "参数值"}},
    "final_result": "最终回答"
}}
"""

REACT_PROMPT = ChatPromptTemplate.from_messages([
    ("system", _REACT_SYSTEM_PROMPT),
    ("user", "{input}")
])


def _parse_json(content: str, default: dict) -> dict:
    """兼容模型偶尔在 JSON 前后添加说明文字的情况。"""
    try:
        start = content.find("{")
        end = content.rfind("}") + 1
        return json.loads(content[start:end]) if start >= 0 and end > start else default
    except (json.JSONDecodeError, TypeError):
        return default


def _format_question_set(question_set: dict) -> str:
    """为记忆、SSE 兼容层和未升级客户端生成可读文本。"""
    lines = [
        f"知识点：{'、'.join(question_set.get('knowledge_points', [])) or '未识别'}",
        f"难度：{question_set.get('difficulty', '未知')}",
    ]
    for index, question in enumerate(question_set.get('questions', []), 1):
        lines.extend([
            f"\n第 {index} 题（{question['question_type']}）",
            question['stem'],
        ])
        lines.extend(question.get('options', []))
        lines.extend([f"答案：{question['answer']}", f"解析：{question['analysis']}"])
    return "\n".join(lines)


async def supervisor_node(state: GraphState) -> dict:
    """Supervisor：决定进入题目生成协作链路，或交给既有 ReAct 流程。"""
    get_stream_writer()({'type': 'agent_status', 'agent': 'Supervisor'})
    response = await get_llm().ainvoke([
        SystemMessage(content=_SUPERVISOR_PROMPT),
        HumanMessage(content=state['user_input']),
    ])
    decision = _parse_json(response.content, {"task_type": "general", "reason": "无法解析路由结果"})
    task_type = decision.get("task_type")
    if task_type not in {"question_generation", "general"}:
        task_type = "general"
    logger.info("Supervisor 路由: %s，原因: %s", task_type, decision.get("reason", ""))
    return {"task_type": task_type, "revision_count": 0, "review_feedback": ""}


def route_after_supervisor(state: GraphState) -> str:
    return "question_generator" if state.get("task_type") == "question_generation" else "react_think"


async def question_generator_node(state: GraphState) -> dict:
    """题目生成 Agent：提取知识点后生成题目；审核不通过时带反馈重试一次。"""
    get_stream_writer()({'type': 'agent_status', 'agent': 'QuestionGenerator'})
    query = state['user_input']
    feedback = state.get('review_feedback', '')
    if feedback:
        query = f"{query}\n\n【审核 Agent 的修正要求】\n{feedback}\n请据此重新生成完整题目。"

    extract = await async_extract_tool(query)
    result = await async_question_set_tool({
        'input': query,
        'extract': extract,
        'question_count': state.get('question_count', 3),
    })
    if 'error' in result:
        generated_question = f"【题目生成失败】{result['error']}"
        question_set = {}
    else:
        generated_question = result['result']
        try:
            draft = _parse_json(generated_question, {})
            question_set = QuestionSetResponse.model_validate({
                'knowledge_points': extract.get('knowledge_points', []),
                'difficulty': extract.get('difficulty', '未知'),
                'questions': draft.get('questions', []),
            }).model_dump()
        except Exception as exc:
            generated_question = f"【题目生成失败】结构化结果校验失败：{exc}"
            question_set = {}

    logger.info("题目生成 Agent 完成，第 %s 次生成", state.get('revision_count', 0) + 1)
    return {"generated_question": generated_question, "question_set": question_set}


async def reviewer_node(state: GraphState) -> dict:
    """审核 Agent：决定通过，或返回具体修改意见。"""
    get_stream_writer()({'type': 'agent_status', 'agent': 'Reviewer'})
    candidate = state.get('question_set') or state.get('generated_question', '')
    review_context = (
        f"【用户原始需求】\n{state['user_input']}\n\n"
        f"【候选题目】\n{json.dumps(candidate, ensure_ascii=False)}"
    )
    response = await get_llm().ainvoke([
        SystemMessage(content=_REVIEWER_PROMPT),
        HumanMessage(content=review_context),
    ])
    review = _parse_json(response.content, {"approved": False, "feedback": "审核结果无法解析，请补全题干、答案和解析。"})
    approved = review.get("approved") is True
    feedback = str(review.get("feedback", "审核通过" if approved else "请补全题目内容。"))
    logger.info("审核 Agent 结论: %s，反馈: %s", "通过" if approved else "不通过", feedback)
    return {"review_passed": approved, "review_feedback": feedback}


def route_after_review(state: GraphState) -> str:
    if state.get('review_passed'):
        return "finalize_question"
    if state.get('revision_count', 0) < 1:
        return "revise_question"
    return "finalize_question"


def revise_question_node(state: GraphState) -> dict:
    """记录一次修订，防止生成和审核无限循环。"""
    get_stream_writer()({'type': 'agent_status', 'agent': 'QuestionGenerator'})
    return {"revision_count": state.get('revision_count', 0) + 1}


def finalize_question_node(state: GraphState) -> dict:
    """Supervisor 汇总题目生成和审核结论，形成接口最终返回值。"""
    question_set = state.get('question_set', {})
    if question_set:
        question_set['review_passed'] = state.get('review_passed', False)
        question_set['review_feedback'] = state.get('review_feedback', '')
        result = _format_question_set(question_set)
    else:
        result = state.get('generated_question', '')
    if not state.get('review_passed'):
        result = f"{result}\n\n【审核提示】{state.get('review_feedback', '题目未能通过自动审核，请人工确认。')}"
    return {"final_result": result, "question_set": question_set, "action": "", "action_args": {}}


def react_think_node(state: GraphState) -> dict:
    """LLM思考：是否调用Tool、调用哪个"""
    llm_input = {
        "user_input": state['user_input'],
        "messages": state['messages'],
        "user_id": state['user_id'],
        "session_id": state['session_id']
    }
    llm = get_llm().bind_tools(TOOLS)
    ReAct_chain = REACT_PROMPT | llm
    response_content = ReAct_chain.invoke({"input": llm_input}).content
    response = json.loads(response_content)

    round = state['round'] + 1
    logger.info("轮次: %s", round)
    logger.debug("输入: %s", llm_input)
    logger.debug("思考结果: %s", response["thought"])
    logger.info("调用tool: %s", response["action"])
    logger.debug("调用tool参数: %s", response["action_args"])
    logger.debug("messages: %s", state['messages'])
    logger.info("最终回答final_result: %s", response["final_result"])

    return {
        'thought' : response["thought"],
        'action' : response["action"],
        'action_args' : response["action_args"],
        'round' : round,
        'final_result' : response["final_result"]
    }

# ----------------------
# 6. Tool 执行节点（手脚）
# ----------------------
async def tool_exec_node(state: GraphState) -> dict:
    """执行LLM选择的Tool"""
    func_name = state['action']
    args = state['action_args']

    # query_memory_tool 需要 user_id/session_id，LLM 不知道具体值，从 state 注入
    if func_name == "query_memory_tool":
        args['user_id'] = state['user_id']
        args['session_id'] = state['session_id']

    # user_profile_*_tool 只需 user_id，由 state 注入
    if func_name in (
        "user_profile_save_tool",
        "user_profile_query_tool",
        "user_profile_delete_tool",
    ):
        args['user_id'] = state['user_id']

    # 图节点本身在事件循环中运行，直接 await 异步实现，避免 _run 的 sync/async 桥接
    tool = TOOL_MAP.get(func_name)
    if tool:
        res = await tool._arun(**args)
    else:
        res = f"未知工具：{func_name}"

    messages = state['messages']
    messages.append(
        ToolMessage(content=res,
                    tool_call_id=f"{func_name}_{state['round']}"))

    return {
        'messages': messages
    }

# ----------------------
# 7. 路由决策：是否继续ReAct循环
# ----------------------
def should_continue(state: GraphState) -> str:
    """
    自主决策：
    - 还有工具要调用且未超上限 → 回到执行节点
    - 没有 → 结束，回答用户
    """
    logger.debug("正在执行should_continue_node")
    if state['action'] != '' and state['round'] < 5:
        return "execute_tool"
    return END

# ----------------------
# 8. 构建 LangGraph 图
# ----------------------
workflow = StateGraph(GraphState) #type:ignore

# 添加节点
workflow.add_node("supervisor", supervisor_node) #type:ignore
workflow.add_node("question_generator", question_generator_node) #type:ignore
workflow.add_node("reviewer", reviewer_node) #type:ignore
workflow.add_node("revise_question", revise_question_node) #type:ignore
workflow.add_node("finalize_question", finalize_question_node) #type:ignore
workflow.add_node("react_think", react_think_node) #type:ignore
workflow.add_node("execute_tool", tool_exec_node) #type:ignore

# 入口：先由 Supervisor 判断是否进入三智能体题目生成链路。
workflow.set_entry_point("supervisor")
workflow.add_conditional_edges(
    "supervisor",
    route_after_supervisor,
    {
        "question_generator": "question_generator",
        "react_think": "react_think",
    },
)

# 题目生成 Agent → 审核 Agent；审核不通过时最多要求生成 Agent 修订一次。
workflow.add_edge("question_generator", "reviewer")
workflow.add_conditional_edges(
    "reviewer",
    route_after_review,
    {
        "revise_question": "revise_question",
        "finalize_question": "finalize_question",
    },
)
workflow.add_edge("revise_question", "question_generator")
workflow.add_edge("finalize_question", END)

# 条件边：自主决定下一步！
workflow.add_conditional_edges(
    "react_think",
    should_continue
)

# 执行完工具 → 回到思考
workflow.add_edge("execute_tool", "react_think")

# 编译
def get_app():
    app = workflow.compile()
    return app
