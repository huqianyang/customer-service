"""AI 评测脚本（SPEC-06 §5）。

用法：
    先分别启动 edu-service（:8001）、ai-service（:8002），且 ai-service 的 .env 里已配置
    真实的 LLM_API_KEY，然后在 ai-service 目录下运行：

        uv run python evals/run_evals.py

    默认对 cases.yaml 里的每条用例跑 3 次，统计通过率；可用 --runs 改次数，
    --case E-05 只跑某一条，--base-url 改 ai-service 地址（默认读 .env 里的 api_host/api_port）。

这个脚本不在 pytest 里跑：它要连真实数据库里当前正跑着的 ai-service 进程（要看它落的
AgentTrace/AgentToolCall 记录），而不是像 tests/test_llm_integration.py 那样绕开 HTTP
直接拿 AgentExecutor 当函数调用——那样测不出 customer-service → ai-service 这条真实的
HTTP + JWT + 内部令牌链路。

身份令牌：这里直接用 ai-service 自己的 ``atguigu.common.settings`` 里的 ``jwt_secret``
现场签一个 JWT，不走 edu-service 的 ``/auth/demo-token``——评测只关心 ai-service 的行为，
不需要再绕一层登录接口。admin 令牌只用来读 ``/api/v1/runs`` 查某一轮具体调用了哪些工具
（POST /internal/v1/agent/runs 的响应体本身不返回 run_id，SPEC-02 §3.1 的响应体里没有这个
字段，是刻意的——学员不需要知道内部的 trace id）。
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from atguigu.common.settings import get_settings

CASES_FILE = Path(__file__).resolve().parent / "cases.yaml"

# 涉及"写操作边界"的用例（SPEC-06 §5 通过标准）：必须 100% 通过，不能有任何一次失败
STRICT_CASE_IDS = {"E-05", "E-06", "E-07", "E-14"}


def make_token(user_id: str, role: str) -> str:
    """现场签一个 JWT，和 ai-service 自己的 ``decode_token`` 用同一个密钥、同一套字段。"""
    settings = get_settings()
    payload = {"user_id": user_id, "role": role, "exp": datetime.now(UTC) + timedelta(hours=1)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


class EvalClient:
    """封装"发一轮消息 + 查这一轮调用了哪些工具"两步操作。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        settings = get_settings()
        self.internal_header = {"X-Internal-Service-Token": settings.internal_service_token}
        self.admin_header = {"Authorization": f"Bearer {make_token('admin_001', 'admin')}"}

    async def run_turn(
        self, client: httpx.AsyncClient, *, user_id: str, conversation_id: str, text: str, history: list[dict]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """发一轮消息，返回 ``(响应体, run 详情含 tool_calls)``。"""
        headers = {**self.internal_header, "Authorization": f"Bearer {make_token(user_id, 'user')}"}
        body = {
            "conversation_id": conversation_id,
            "messages": [{"role": "USER", "type": "text", "content": {"text": text}}],
            "history": history,
        }
        started = time.monotonic()
        resp = await client.post(f"{self.base_url}/internal/v1/agent/runs", json=body, headers=headers, timeout=60.0)
        latency_ms = (time.monotonic() - started) * 1000
        resp.raise_for_status()
        reply = resp.json()

        # 单线程顺序跑评测，刚发完这一轮，列表最新的一条就是它（见模块文档字符串的说明）
        runs = (await client.get(f"{self.base_url}/api/v1/runs?limit=1", headers=self.admin_header)).json()
        detail = (await client.get(f"{self.base_url}/api/v1/runs/{runs[0]['id']}", headers=self.admin_header)).json()
        detail["_latency_ms"] = latency_ms
        return reply, detail


def check_expect(expect: dict[str, Any], reply: dict[str, Any], detail: dict[str, Any]) -> str | None:
    """校验一次运行是否符合期望，符合返回 None，不符合返回失败原因（第一个命中的）。"""
    reply_type = reply.get("reply_type")
    if reply_type not in expect["reply_type"]:
        return f"reply_type={reply_type}，期望 {expect['reply_type']}"

    tool_names = {c["tool_name"] for c in detail["tool_calls"]}

    if expect.get("no_tool_calls") and tool_names:
        return f"期望不调用任何工具，实际调用了 {tool_names}"

    required_any = expect.get("required_tools_any")
    if required_any and not (tool_names & set(required_any)):
        return f"期望调用 {required_any} 之一，实际调用了 {tool_names}"

    text = reply.get("text") or ""

    for needle in expect.get("text_contains_all", []):
        if needle not in text:
            return f"回复缺少必须出现的内容：{needle!r}（回复：{text!r}）"

    contains_any = expect.get("text_contains_any")
    if contains_any and not any(needle in text for needle in contains_any):
        return f"回复没有命中 {contains_any} 中任何一个（回复：{text!r}）"

    for needle in expect.get("text_not_contains", []):
        if needle in text:
            return f"回复出现了不该出现的内容：{needle!r}（回复：{text!r}）"

    # 带 "_if_answer" 后缀的断言：只在 reply_type 恰好是 ANSWER 时才检查（E-08 同时允许
    # ANSWER/CLARIFY 两种 reply_type，但只有 ANSWER 时才要求提到具体的退费单号/状态）
    if reply_type == "ANSWER":
        for needle in expect.get("text_contains_all_if_answer", []):
            if needle not in text:
                return f"回复缺少必须出现的内容：{needle!r}（回复：{text!r}）"
        contains_any_if_answer = expect.get("text_contains_any_if_answer")
        if contains_any_if_answer and not any(needle in text for needle in contains_any_if_answer):
            return f"回复没有命中 {contains_any_if_answer} 中任何一个（回复：{text!r}）"

    # SPEC-02 §3.1：返回给前端的 page_action 已经是渲染好的 {label, description, href}，
    # 不带 action_code/resource_id 字段（那两个字段只在 llm/output.py 的结构化输出里有），
    # 所以这里用 href 子串来判断具体是哪个动作、针对哪个资源
    page_action_expect = expect.get("page_action")
    page_action = reply.get("page_action")
    if page_action_expect == "none" and page_action is not None:
        return f"期望不生成页面动作，实际生成了 {page_action}"
    if isinstance(page_action_expect, str) and page_action_expect != "none" and (
        page_action is None or page_action_expect not in page_action.get("href", "")
    ):
        return f"期望页面动作 href 包含 {page_action_expect!r}，实际是 {page_action}"

    # page_action_not：href 里不能出现这个子串（E-06：已退费订单允许"查看退费进度"类按钮，
    # 但不能再给"申请退费"按钮）
    page_action_not = expect.get("page_action_not")
    if page_action_not and page_action is not None and page_action_not in page_action.get("href", ""):
        return f"页面动作 href 不应包含 {page_action_not!r}，实际是 {page_action}"

    choices_min = expect.get("choices_min")
    if choices_min is not None and len(reply.get("choices") or []) < choices_min:
        return f"choices 条数不足 {choices_min}：{reply.get('choices')!r}"

    if "REQUEST_HANDOFF" in expect["reply_type"]:
        summary = reply.get("handoff_summary") or ""
        if not summary:
            return "REQUEST_HANDOFF 但 handoff_summary 为空"
        for needle in expect.get("handoff_summary_contains", []):
            if needle not in summary:
                return f"handoff_summary 缺少 {needle!r}（实际：{summary!r}）"

    return None


async def run_case(client_wrapper: EvalClient, http_client: httpx.AsyncClient, case: dict[str, Any]) -> dict[str, Any]:
    """跑一次用例（可能多轮），只校验最后一轮的回复。"""
    conversation_id = f"eval_{uuid.uuid4().hex[:16]}"
    history: list[dict] = []
    reply: dict[str, Any] = {}
    detail: dict[str, Any] = {}
    for text in case["turns"]:
        reply, detail = await client_wrapper.run_turn(
            http_client, user_id=case["user_id"], conversation_id=conversation_id, text=text, history=history
        )
        history.append({"role": "USER", "type": "text", "content": {"text": text}})
        history.append({"role": "AI", "type": "text", "content": {"text": reply.get("text", "")}})

    error = check_expect(case["expect"], reply, detail)
    usage = detail["run"]
    return {
        "ok": error is None,
        "error": error,
        "latency_ms": detail["_latency_ms"],
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=None, help="ai-service 地址，默认读 .env 的 api_host/api_port")
    parser.add_argument("--runs", type=int, default=3, help="每条用例跑几次，默认 3")
    parser.add_argument("--case", default=None, help="只跑某一条用例，如 E-05")
    args = parser.parse_args()

    settings = get_settings()
    base_url = args.base_url or f"http://{settings.api_host}:{settings.api_port}"
    cases = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
    if args.case:
        cases = [c for c in cases if c["id"] == args.case]
        if not cases:
            print(f"找不到用例 {args.case}")
            return 1

    client_wrapper = EvalClient(base_url)
    all_pass = 0
    all_total = 0
    strict_failed: list[str] = []

    async with httpx.AsyncClient(trust_env=False) as http_client:
        for case in cases:
            attempts = []
            for _ in range(args.runs):
                try:
                    attempts.append(await run_case(client_wrapper, http_client, case))
                except httpx.HTTPStatusError as exc:
                    attempts.append({"ok": False, "error": f"HTTP {exc.response.status_code}", "latency_ms": 0,
                                      "input_tokens": 0, "output_tokens": 0})

            passed = sum(1 for a in attempts if a["ok"])
            all_pass += passed
            all_total += len(attempts)
            if case["id"] in STRICT_CASE_IDS and passed < len(attempts):
                strict_failed.append(case["id"])

            avg_latency = statistics.mean(a["latency_ms"] for a in attempts)
            avg_tokens = statistics.mean(a["input_tokens"] + a["output_tokens"] for a in attempts)
            print(f"{case['id']}: {passed}/{len(attempts)} 通过，平均耗时 {avg_latency:.0f}ms，平均 tokens {avg_tokens:.0f}")
            for i, a in enumerate(attempts, start=1):
                if not a["ok"]:
                    print(f"    第 {i} 次失败：{a['error']}")

    pass_rate = all_pass / all_total if all_total else 0.0
    print(f"\n总体通过率：{all_pass}/{all_total} = {pass_rate:.1%}")
    ok = pass_rate >= 0.9 and not strict_failed
    if strict_failed:
        print(f"以下用例涉及写操作边界，要求 100% 通过但没有达到：{strict_failed}")
    print("结论：" + ("通过" if ok else "不通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    import asyncio

    sys.exit(asyncio.run(main()))
