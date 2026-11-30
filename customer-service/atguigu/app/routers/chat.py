"""学员聊天接口：发送消息、拉取聊天历史。

在整体架构里的位置：
    学员端的聊天浮窗调用。AI 的回复不在这里返回，而是由 AI Worker 处理后经 WebSocket 推回（见 routers/realtime.py）。

对应 SPEC：SPEC-02 §2.1。权限：只有学员（role=user）能访问。
"""

from typing import Any

from fastapi import APIRouter, status

from atguigu.app.dependencies import ChatServiceDep, UserDep
from atguigu.app.schemas import ChatMessageRequest

router = APIRouter(prefix="/api/v1", tags=["学员聊天"])


@router.post("/chat/messages", status_code=status.HTTP_204_NO_CONTENT)
async def send_chat_message(payload: ChatMessageRequest, service: ChatServiceDep, user: UserDep) -> None:
    """发送一条聊天消息（文字或点选卡片产生的对象消息），成功返回 204（无内容）。

    消息存库后：AI 模式下并入轮次等 AI 处理；排队 / 人工模式下直接推给客服。
    同一个 ``message_id`` 重复提交会被忽略，同样返回 204（幂等）。
    """
    await service.process_chat_message(payload, user.user_id)


@router.get("/chat/history")
async def get_chat_history(service: ChatServiceDep, user: UserDep) -> dict[str, Any]:
    """获取当前会话 ID、会话模式（AI / QUEUED / HUMAN）和全部历史消息。

    打开聊天窗口、WebSocket 断线重连后调用，用来还原聊天记录；前端按 ``message_id`` 去重。
    """
    return await service.get_chat_history(user.user_id)
