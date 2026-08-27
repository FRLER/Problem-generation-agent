"""调用已启动的后端服务，评测多智能体题目生成能力并生成报告。

示例（先启动 FastAPI 服务）：
python -m backend.evals.run_question_generation_eval \
  --username your_user --password your_password
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from backend.schemas.response.question_set_response import QuestionSetResponse


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_DATASET = ROOT_DIR / "question_generation.jsonl"
DEFAULT_RESULTS_DIR = ROOT_DIR / "results"


def load_dataset(path: Path) -> list[dict[str, Any]]:
    """读取 JSONL，并在运行前发现不完整样本。"""
    cases: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"第 {line_number} 行不是合法 JSON：{exc}") from exc
        required = {"id", "input", "question_count", "expected_task_type"}
        missing = required - case.keys()
        if missing:
            raise ValueError(f"第 {line_number} 行缺少字段：{', '.join(sorted(missing))}")
        cases.append(case)
    if not cases:
        raise ValueError("评测集不能为空")
    return cases


def _questions_complete(question_set: QuestionSetResponse) -> bool:
    return all(
        question.question_type.strip()
        and question.stem.strip()
        and question.answer.strip()
        and question.analysis.strip()
        for question in question_set.questions
    )


def evaluate_response(case: dict[str, Any], payload: dict[str, Any], latency_ms: float) -> dict[str, Any]:
    """只评测稳定、可自动验证的维度；不把模型主观质量伪装成客观分数。"""
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    question_set_raw = data.get("question_set") if isinstance(data, dict) else None
    result: dict[str, Any] = {
        "id": case["id"],
        "api_success": payload.get("code") == 200,
        "route_correct": data.get("task_type") == case["expected_task_type"],
        "question_set_valid": False,
        "count_correct": False,
        "content_complete": False,
        "knowledge_match": False,
        "review_passed": False,
        "revision_count": data.get("revision_count", 0),
        "latency_ms": round(latency_ms, 2),
        "error": "",
    }
    if not question_set_raw:
        result["error"] = "缺少 question_set"
        return result

    try:
        question_set = QuestionSetResponse.model_validate(question_set_raw)
    except Exception as exc:
        result["error"] = f"question_set 校验失败：{exc}"
        return result

    result["question_set_valid"] = True
    result["count_correct"] = len(question_set.questions) == case["question_count"]
    result["content_complete"] = _questions_complete(question_set)
    result["review_passed"] = question_set.review_passed

    expected_keywords = case.get("expected_knowledge_keywords", [])
    actual_knowledge = " ".join(question_set.knowledge_points)
    result["knowledge_match"] = not expected_keywords or any(
        keyword in actual_knowledge for keyword in expected_keywords
    )
    return result


async def get_access_token(client: httpx.AsyncClient, username: str, password: str) -> str:
    response = await client.post("/login/login", json={"username": username, "password": password})
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("登录接口未返回 access_token")
    return token


async def get_or_register_access_token(
    client: httpx.AsyncClient,
    username: str,
    password: str,
    register_if_missing: bool,
) -> str:
    try:
        return await get_access_token(client, username, password)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 401 or not register_if_missing:
            raise
    response = await client.post("/login/register", json={"username": username, "password": password})
    # 账号可能刚被其他评测进程创建；此时继续尝试登录即可。
    if response.status_code not in {200, 400}:
        response.raise_for_status()
    return await get_access_token(client, username, password)


async def run_case(
    client: httpx.AsyncClient,
    token: str,
    case: dict[str, Any],
    session_id: int,
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        response = await client.post(
            "/agent/analyse",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "session_id": session_id,
                "text": case["input"],
                "question_count": case["question_count"],
            },
        )
        latency_ms = (time.perf_counter() - started) * 1000
        response.raise_for_status()
        return evaluate_response(case, response.json(), latency_ms)
    except Exception as exc:
        latency_ms = (time.perf_counter() - started) * 1000
        return {
            "id": case["id"],
            "api_success": False,
            "route_correct": False,
            "question_set_valid": False,
            "count_correct": False,
            "content_complete": False,
            "knowledge_match": False,
            "review_passed": False,
            "revision_count": 0,
            "latency_ms": round(latency_ms, 2),
            "error": str(exc),
        }


def _rate(rows: list[dict[str, Any]], field: str) -> float:
    return round(sum(bool(row[field]) for row in rows) / len(rows) * 100, 1) if rows else 0.0


def write_reports(rows: list[dict[str, Any]], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = output_dir / f"question_generation_eval_{stamp}.csv"
    report_path = output_dir / f"question_generation_eval_{stamp}.md"

    fieldnames = list(rows[0].keys())
    with csv_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    failures = Counter()
    for row in rows:
        if row["error"]:
            failures[row["error"]] += 1
        else:
            for field, label in (
                ("route_correct", "Supervisor 路由错误"),
                ("count_correct", "题目数量不匹配"),
                ("content_complete", "题目字段不完整"),
                ("knowledge_match", "知识点不匹配"),
                ("review_passed", "审核未通过"),
            ):
                if not row[field]:
                    failures[label] += 1

    average_latency = round(sum(row["latency_ms"] for row in rows) / len(rows), 2)
    first_pass_rate = round(
        sum(row["review_passed"] and row["revision_count"] == 0 for row in rows) / len(rows) * 100,
        1,
    )
    report = [
        "# 多智能体题目生成评测报告",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 测试样本：{len(rows)} 条",
        f"- 路由准确率：{_rate(rows, 'route_correct')}%",
        f"- 结构化输出合格率：{_rate(rows, 'question_set_valid')}%",
        f"- 指定数量命中率：{_rate(rows, 'count_correct')}%",
        f"- 内容完整率：{_rate(rows, 'content_complete')}%",
        f"- 知识点匹配率：{_rate(rows, 'knowledge_match')}%",
        f"- 审核最终通过率：{_rate(rows, 'review_passed')}%",
        f"- 审核首次通过率：{first_pass_rate}%",
        f"- 平均响应时间：{average_latency} ms",
        "",
        "## 主要失败类型",
        "",
    ]
    if failures:
        report.extend(f"- {reason}：{count} 条" for reason, count in failures.most_common())
    else:
        report.append("- 无")
    report.append("")
    report_path.write_text("\n".join(report), encoding="utf-8")
    return csv_path, report_path


async def async_main(args: argparse.Namespace) -> int:
    cases = load_dataset(Path(args.dataset))
    async with httpx.AsyncClient(base_url=args.base_url.rstrip("/"), timeout=args.timeout) as client:
        token = await get_or_register_access_token(
            client, args.username, args.password, args.register_if_missing
        )
        rows = []
        # 保持串行，避免并发请求让模型、Redis 短期记忆和耗时指标互相干扰。
        base_session_id = int(time.time() * 1000)
        for index, case in enumerate(cases):
            row = await run_case(client, token, case, base_session_id + index)
            rows.append(row)
            print(f"[{index + 1}/{len(cases)}] {case['id']}: {'通过' if row['question_set_valid'] else '失败'}")

    csv_path, report_path = write_reports(rows, Path(args.output_dir))
    print(f"CSV：{csv_path}")
    print(f"报告：{report_path}")
    return 0 if all(row["api_success"] for row in rows) else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="多智能体题目生成评测")
    parser.add_argument("--username", required=True, help="已有测试账号")
    parser.add_argument("--password", required=True, help="测试账号密码")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--output-dir", default=str(DEFAULT_RESULTS_DIR))
    parser.add_argument("--timeout", type=float, default=180.0, help="单请求超时秒数")
    parser.add_argument("--register-if-missing", action="store_true", help="登录失败时自动注册测试账号")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(async_main(parse_args())))
    except Exception as exc:
        print(f"评测启动失败：{exc}", file=sys.stderr)
        sys.exit(2)
