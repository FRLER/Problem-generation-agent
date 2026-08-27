import json

from backend.evals.run_question_generation_eval import evaluate_response, load_dataset


def _payload(question_count: int = 2) -> dict:
    questions = [
        {
            "question_type": "填空题",
            "stem": f"计算 {index}+1。",
            "options": [],
            "answer": str(index + 1),
            "analysis": "根据加法运算直接计算即可。",
        }
        for index in range(1, question_count + 1)
    ]
    return {
        "code": 200,
        "data": {
            "task_type": "question_generation",
            "revision_count": 0,
            "question_set": {
                "knowledge_points": ["一元一次方程"],
                "difficulty": "简单",
                "questions": questions,
                "review_passed": True,
                "review_feedback": "审核通过",
            },
        },
    }


def test_load_dataset_has_cases():
    cases = load_dataset(__import__("pathlib").Path("backend/evals/question_generation.jsonl"))
    assert len(cases) >= 5


def test_evaluate_response_records_all_core_metrics():
    case = {
        "id": "test-001",
        "question_count": 2,
        "expected_task_type": "question_generation",
        "expected_knowledge_keywords": ["一元一次方程"],
    }
    result = evaluate_response(case, _payload(), 123.4)
    assert result["route_correct"]
    assert result["question_set_valid"]
    assert result["count_correct"]
    assert result["content_complete"]
    assert result["knowledge_match"]


def test_evaluate_response_detects_wrong_question_count():
    case = {"id": "test-002", "question_count": 3, "expected_task_type": "question_generation"}
    result = evaluate_response(case, _payload(question_count=2), 10.0)
    assert result["question_set_valid"]
    assert not result["count_correct"]
