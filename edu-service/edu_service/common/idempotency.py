"""幂等：保证"同一个写请求重复提交只生效一次"。

在整体架构里的位置：
    取消订单、提交退费、新建工单这三个写接口都用它（SPEC-02 §0.3）。
    学员网络卡顿连点两次、前端失败后自动重试、移动端重复触发，都不应该产生两份效果。

对应 SPEC：SPEC-02 §0.3、SPEC-03 ``idempotency_records`` 表。

工作方式：
    前端每次打开表单生成一个 uuid，作为请求头 ``Idempotency-Key`` 随请求发送（失败重试时复用同一个）。
    - 第一次收到这个 key：正常执行，把**完整响应**存进 idempotency_records，再返回；
    - 再次收到同一个 key（同一用户、同一操作、同一目标）：不再执行，直接返回第一次存下的响应，
      所以重试得到的结果和第一次**完全相同**（包括第一次是业务失败的情况）；
    - 同一个 key 被用于**另一个操作 / 另一个目标 / 另一个用户**：返回 HTTP 409，防止串用。
    - 没带 key：每次都正常执行，不记录（不保证幂等，只靠业务本身的约束兜底）。

"操作"的写法：``操作名:目标编号``，如 ``cancel_order:ORDER_0007``。
    把目标编号拼进操作里，是为了让"同一个 key 拿去取消另一个订单"也被识别成"另一个操作"（409），
    而不是错误地把第一个订单的结果返回给第二个订单。

并发：两个相同 key 的请求同时到达时，两边都会发现"没有记录"并执行；
    抢着写记录时主键（key）冲突，输的一方回滚自己的修改，改为读取赢家存下的响应并返回。
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Header, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from edu_service.models import IdempotencyRecord

# key 最长 160 字符，与数据库列一致（SPEC-03）；超长由路由的参数校验拦截
KEY_MAX_LENGTH = 160

# 幂等键请求头（SPEC-02 §0.3），所有支持幂等的写接口在参数里声明它即可。
# FastAPI 会把参数名里的下划线换成连字符，所以参数名写 ``idempotency_key`` 就对应 "Idempotency-Key"。
IdempotencyKey = Annotated[
    str | None,
    Header(max_length=KEY_MAX_LENGTH, description="幂等键，前端每次打开表单生成一个 uuid"),
]


def _find_record(db: Session, key: str) -> IdempotencyRecord | None:
    """按 key 查幂等记录。单独成函数，是为了测试里能模拟"并发时先查不到、后写冲突"的时序。"""
    return db.get(IdempotencyRecord, key)


def _replay_or_conflict(record: IdempotencyRecord, user_id: str, operation: str) -> dict:
    """已有记录：同用户同操作 → 返回第一次的响应；否则 409。"""
    if record.user_id != user_id or record.operation != operation:
        # 故意不透露这个 key 原本属于谁、做了什么
        raise HTTPException(
            status_code=409,
            detail="该 Idempotency-Key 已被用于其他操作，请换一个新的 key 重试。",
        )
    return record.response


def run_idempotent(
    db: Session,
    *,
    key: str | None,
    user_id: str,
    operation: str,
    action: Callable[[], dict],
) -> dict:
    """执行一个写操作，并按幂等规则处理重复请求。

    参数:
        db: 数据库会话。**本函数负责提交事务**，action 里只做修改和 flush，不要自己 commit。
        key: 请求头 ``Idempotency-Key``；None 表示调用方没带，直接执行。
        user_id: 当前学员。
        operation: ``操作名:目标编号``，见文件开头。
        action: 真正的业务处理，返回要给调用方的响应字典（统一返回体，含业务失败的情况）。
    返回: 响应字典——第一次执行的结果，或重复请求时存下的第一次结果。
    抛出: HTTP 409——key 已被其他用户 / 其他操作用过。
    """
    if key is None:
        result = action()
        db.commit()
        return result

    existing = _find_record(db, key)
    if existing is not None:
        return _replay_or_conflict(existing, user_id, operation)

    result = action()
    db.add(IdempotencyRecord(key=key, user_id=user_id, operation=operation, response=result))
    try:
        db.commit()  # 业务修改和幂等记录在同一个事务里：要么都生效，要么都不生效
    except IntegrityError:
        # 并发：别的请求抢先写入了同一个 key。放弃自己的修改，改为复用对方的结果
        db.rollback()
        winner = _find_record(db, key)
        if winner is None:  # 冲突的不是 key 而是别的约束，不是我们能处理的情形，原样抛出
            raise
        return _replay_or_conflict(winner, user_id, operation)
    return result
