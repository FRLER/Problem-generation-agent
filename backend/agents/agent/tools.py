import os
from typing import TypedDict,Any

from dotenv import load_dotenv
from langchain_core.messages import ToolMessage

load_dotenv()

class react_format(TypedDict):
    thought : list[str]
    action: list[str]
    action_args: list[str]
    observation: list[str]
    round : int

class input_format(TypedDict):
    input: str
    memory: dict[str,list[dict[str,Any]]]

"""
重构一下GraphState的格式和代码
{
    'user_input' : str,
    
    user_id : int,
    session_id : int,
    
    'thought' : str
    'action' : str,
    'action_args' : ,
    'messages' : list[ToolMessage]，  #用于存前几轮的observation
    'round' : int,
    
    final_result : str
}
"""


class GraphState(TypedDict):
    """多智能体工作流的状态定义"""

    user_input: str

    user_id: int
    session_id: int
    question_count: int

    thought: str
    action: str
    action_args: dict
    messages: list[ToolMessage]  # 用于存前几轮的observation
    round: int

    final_result: str

    # 多智能体题目生成链路的协作状态。非题目生成请求可忽略这些字段。
    task_type: str
    generated_question: str
    question_set: dict
    review_feedback: str
    review_passed: bool
    revision_count: int



model = os.getenv('MODEL_NAME')
api_key = os.getenv('API_KEY')
base_url = os.getenv('API_URL')












