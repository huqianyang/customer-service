#!/usr/bin/env python3
"""部署后的冒烟测试：不依赖任何第三方库（只用 Python 标准库），在服务器上直接运行。

对应：开发计划 M1.13 / M2.7 阶段部署的验收——
    阶段 1：edu-service 健康、能查到 ORDER_0002；
    阶段 2：customer-service 健康，用测试脚本跑通"发消息 → 收到回复 → 转人工 → 接入 → 结束"。

用法（在服务器上，服务都只绑 127.0.0.1，所以要在本机运行）::

    python3 deploy/smoke.py                 # 检查全部
    python3 deploy/smoke.py --skip-chat     # 只做健康检查，不跑聊天流程

退出码：0 全部通过；1 有失败（失败原因打印在标准输出里）。

聊天流程用演示账号 user_002 和 agent_001，通过 edu-service 的 demo-token 登录（不需要知道 JWT 密钥）。
会在 user_002 的聊天记录里留下几条"冒烟测试"消息；流程结束时会把转人工工单结束掉，
会话回到 AI 模式，不影响之后正常使用。脚本可以重复运行：开头先清理上次可能残留的工单。
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

EDU = "http://127.0.0.1:8001"
CUSTOMER = "http://127.0.0.1:8000"
USER_WEB = "http://127.0.0.1:8010"
ADMIN_WEB = "http://127.0.0.1:8011"
SMOKE_USER = "user_002"
SMOKE_STAFF = "agent_001"


def call(method: str, url: str, *, token: str | None = None, body: dict | None = None, timeout: float = 10):
    """发一个 HTTP 请求，返回 (状态码, JSON 或 None)。连接失败返回 (0, None)。"""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw) if raw else None
        except ValueError:
            return exc.code, None
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return 0, None


def wait_until(check, timeout: float, interval: float = 0.5):
    """反复调用 check()，直到返回真值或超时；返回最后一次的结果。"""
    deadline = time.monotonic() + timeout
    result = check()
    while not result and time.monotonic() < deadline:
        time.sleep(interval)
        result = check()
    return result


def step(message: str) -> None:
    print(f"  ✓ {message}", flush=True)


def fail(message: str) -> None:
    print(f"  ✗ 失败：{message}", flush=True)
    sys.exit(1)


def login(user_id: str, role: str) -> str:
    status, body = call("POST", f"{EDU}/api/v1/auth/demo-token", body={"user_id": user_id, "role": role})
    if status != 200:
        fail(f"demo-token 登录 {user_id} 失败（HTTP {status}）")
    return body["access_token"]


def check_health(name: str, base: str, expected_service: str, wait: float) -> None:
    ok = wait_until(lambda: call("GET", f"{base}/health")[0] == 200, wait)
    if not ok:
        fail(f"{name} 的 /health 在 {wait:.0f} 秒内没有就绪（{base}）")
    _, body = call("GET", f"{base}/health")
    if body != {"status": "ok", "service": expected_service}:
        fail(f"{name} 的 /health 返回了意料之外的内容：{body}")
    step(f"{name} 健康检查通过")


def check_edu() -> None:
    """edu-service：能登录、能查到固定场景订单 ORDER_0002（SPEC-03 必备场景）。"""
    token = login("user_001", "user")
    status, body = call("GET", f"{EDU}/api/v1/orders/ORDER_0002", token=token)
    if status != 200 or not body.get("success"):
        fail(f"查询 ORDER_0002 失败：HTTP {status} {body}")
    item = body["data"]["items"][0]
    if item["id"] != "ITEM_0021":
        fail(f"ORDER_0002 的明细不是 ITEM_0021：{item['id']}")
    step(f"edu-service 业务数据正常：ORDER_0002 {body['data']['order_status_label']}，明细 {item['id']}")


def history(user_token: str) -> dict:
    status, body = call("GET", f"{CUSTOMER}/api/v1/chat/history", token=user_token)
    if status != 200:
        fail(f"拉取聊天历史失败：HTTP {status}")
    return body


def send(user_token: str, text: str) -> None:
    body = {"message_id": f"smoke_{time.time_ns()}", "type": "text", "content": {"text": text}}
    status, _ = call("POST", f"{CUSTOMER}/api/v1/chat/messages", token=user_token, body=body)
    if status != 204:
        fail(f"发送消息失败：HTTP {status}")


def count_ai_messages(user_token: str) -> int:
    return sum(1 for m in history(user_token)["messages"] if m["role"] == "AI")


def clean_leftover_handoffs(staff_token: str) -> None:
    """清理上次冒烟可能残留的、属于冒烟账号的未结束工单，保证脚本可重复运行。"""
    status, handoffs = call("GET", f"{CUSTOMER}/api/v1/handoffs", token=staff_token)
    if status != 200:
        fail(f"查询工单列表失败：HTTP {status}")
    for h in handoffs:
        if h["user_id"] != SMOKE_USER:
            continue
        if h["status"] == "WAITING":
            call("POST", f"{CUSTOMER}/api/v1/handoffs/{h['id']}/accept", token=staff_token)
        call("POST", f"{CUSTOMER}/api/v1/handoffs/{h['id']}/resolve", token=staff_token)
        step(f"清理了上次残留的工单 {h['id']}")


def check_chat_flow() -> None:
    """发消息 → AI 回复 → 转人工（排队）→ 客服接入 → 客服回复 → 结束 → 回到 AI 模式。"""
    user = login(SMOKE_USER, "user")
    staff = login(SMOKE_STAFF, "staff")
    clean_leftover_handoffs(staff)

    before = count_ai_messages(user)
    send(user, "冒烟测试：你好")
    if not wait_until(lambda: count_ai_messages(user) > before, 20):
        fail("发送消息后 20 秒内没有收到 AI 回复（AI Worker 或 AI 服务可能没有工作）")
    step("发消息后收到了 AI 回复")

    send(user, "冒烟测试：我要转人工")

    def find_waiting():
        _, handoffs = call("GET", f"{CUSTOMER}/api/v1/handoffs", token=staff)
        return next((h for h in handoffs or [] if h["user_id"] == SMOKE_USER and h["status"] == "WAITING"), None)

    handoff = wait_until(find_waiting, 20)
    if not handoff:
        fail("发送\"转人工\"后 20 秒内工作台没有出现排队中的工单")
    if history(user)["conversation_mode"] != "QUEUED":
        fail("转人工后会话模式不是 QUEUED")
    step(f"转人工成功：工单 {handoff['id']} 排队中，会话模式 QUEUED")

    base = f"{CUSTOMER}/api/v1/handoffs/{handoff['id']}"
    if call("POST", f"{base}/accept", token=staff)[0] != 200:
        fail("客服接入失败")
    if history(user)["conversation_mode"] != "HUMAN":
        fail("客服接入后会话模式不是 HUMAN")
    if call("POST", f"{base}/messages", token=staff, body={"text": "冒烟测试：客服回复"})[0] != 200:
        fail("客服回复失败")
    if call("POST", f"{base}/resolve", token=staff)[0] != 200:
        fail("客服结束工单失败")
    final = history(user)
    if final["conversation_mode"] != "AI":
        fail("结束工单后会话没有回到 AI 模式")
    human_texts = [m["content"]["text"] for m in final["messages"] if m["role"] == "HUMAN"]
    if "冒烟测试：客服回复" not in human_texts:
        fail("学员的聊天记录里没有客服的回复")
    step("客服接入 → 回复 → 结束，会话回到 AI 模式，学员历史里能看到客服消息")


def check_nginx(wait: float) -> None:
    """阶段 4：检查 nginx 托管的两个前端首页（8010 / 8011）及同源反向代理是否正常。"""
    def fetch_html(url: str) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except Exception:
            return 0, ""

    if not wait_until(lambda: fetch_html(f"{USER_WEB}/")[0] == 200, wait):
        fail(f"学员端 nginx 在 {wait:.0f} 秒内没有就绪（{USER_WEB}）")
    status_u, html_u = fetch_html(f"{USER_WEB}/")
    status_a, html_a = fetch_html(f"{ADMIN_WEB}/")
    if status_u != 200 or "<div id=\"app\">" not in html_u:
        fail(f"学员端首页异常（HTTP {status_u}）")
    if status_a != 200 or "<div id=\"app\">" not in html_a:
        fail(f"管理端首页异常（HTTP {status_a}）")
    # 检查 SPA history 路由兜底（刷新二级路由返回 index.html）
    if fetch_html(f"{USER_WEB}/courses")[0] != 200 or fetch_html(f"{ADMIN_WEB}/monitor")[0] != 200:
        fail("nginx SPA 路由兜底失败（/courses 或 /monitor 非 200）")
    # 检查同源反向代理：/edu/health、/customer/health、/ai/health
    for label, url in [
        ("学员端 /edu/health", f"{USER_WEB}/edu/health"),
        ("学员端 /customer/health", f"{USER_WEB}/customer/health"),
        ("管理端 /edu/health", f"{ADMIN_WEB}/edu/health"),
        ("管理端 /customer/health", f"{ADMIN_WEB}/customer/health"),
        ("管理端 /ai/health", f"{ADMIN_WEB}/ai/health"),
    ]:
        st, body = call("GET", url)
        if st != 200 or not isinstance(body, dict) or body.get("status") != "ok":
            fail(f"nginx 反向代理检查失败：{label} -> HTTP {st} {body}")
    step("nginx 双前端（8010 / 8011）、SPA 路由兜底与 /edu /customer /ai 反向代理全部通过")


def main() -> None:
    # 不依赖终端的编码：Windows 的 GBK 终端打不出 ✓ ✗，会让本该"干净失败"的地方抛异常。
    # 统一把输出设成 UTF-8（无法编码的字符用 ? 代替），在哪里运行都一样。
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="部署后冒烟测试")
    parser.add_argument("--skip-chat", action="store_true", help="只做健康检查，不跑聊天流程")
    parser.add_argument("--skip-nginx", action="store_true", help="跳过 nginx（8010/8011）检查")
    parser.add_argument("--wait", type=float, default=60, help="等待服务就绪的最长秒数")
    args = parser.parse_args()

    print("冒烟测试开始")
    check_health("edu-service", EDU, "edu-service", args.wait)
    check_edu()
    check_health("customer-service", CUSTOMER, "customer-service", args.wait)
    if not args.skip_chat:
        check_chat_flow()
    if not args.skip_nginx:
        check_nginx(args.wait)
    print("冒烟测试全部通过")


if __name__ == "__main__":
    main()
