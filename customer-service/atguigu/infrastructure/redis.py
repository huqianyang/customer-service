"""Redis 客户端：实时推送的发布/订阅通道。

在整体架构里的位置：
    Realtime Worker 把事件 ``publish`` 到某个频道；每个 WebSocket 连接 ``subscribe`` 自己的频道，
    收到消息再转发给浏览器（SPEC-01 §4.2）。频道名就是推送目标：学员用 ``user_id``，客服统一用 ``staff``。

对应 SPEC：SPEC-01 §6.2、§8——地址来自配置 ``REDIS_URL``，不再像老师代码那样把 IP 写死在文件里。
"""

import redis.asyncio as redis

from atguigu.common.settings import get_settings

# decode_responses=True：Redis 收发的是字节，开启后自动在 str 和 bytes 之间转换，
# 这样 publish / pubsub 拿到的都是普通字符串，直接就是我们存的 JSON 文本。
# 客户端内部是连接池，创建时不连接，第一次使用才连；所以 Redis 没启动时 import 不会报错。
redis_client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
