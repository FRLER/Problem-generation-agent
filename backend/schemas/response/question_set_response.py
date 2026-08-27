from pydantic import BaseModel, Field


class QuestionItem(BaseModel):
    """前后端共用的一道题的数据合同。"""

    question_type: str = Field(description="题型，例如选择题、填空题或解方程")
    stem: str = Field(description="题干")
    options: list[str] = Field(default_factory=list, description="选项；非选择题为空数组")
    answer: str = Field(description="答案")
    analysis: str = Field(description="解析")


class QuestionSetResponse(BaseModel):
    """题目生成 Agent 产出的结构化结果。"""

    knowledge_points: list[str] = Field(default_factory=list)
    difficulty: str = "未知"
    questions: list[QuestionItem] = Field(min_length=1)
    review_passed: bool = False
    review_feedback: str = ""
