"""清库重建命令：删除 edu 库里的全部表，重新建表并导入种子数据。

用法（在 edu-service 目录下）::

    uv run python -m edu_service.seed.reset --yes
    uv run python -m edu_service.seed.reset --yes --today 2026-11-28   # 指定日期基准

在整体架构里的位置：
    种子里的日期都相对"导入当天"推算（见 cohorts.py），演示环境放几天后数据会"变旧"，
    用这个命令重新导入即可重新对齐；也用于模型字段改了之后重建表结构
    （启动时的 create_all 不会修改已有表）。

对应 SPEC：SPEC-03 §1.4 末尾（提供清库重建命令）。

⚠ 危险操作：会**删除库里所有数据**（包括学员在页面上新提交的退费单、工单）。
所以必须显式加 ``--yes``，不加就只打印提示、什么都不做。
"""

import argparse
from datetime import date

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from edu_service.database import Base, init_db
from edu_service.database import engine as default_engine
from edu_service.seed import seed_demo_data


def reset_demo_data(engine: Engine | None = None, today: date | None = None) -> dict[str, int]:
    """删除全部表 → 重新建表 → 导入种子数据，返回导入统计。

    参数:
        engine: 要重建的数据库引擎，默认是配置里的 edu 库。测试里传临时库的引擎，避免误删开发数据。
        today: 日期基准，默认当天。
    """
    from edu_service import models  # noqa: F401  确保所有模型已登记，drop_all 才知道有哪些表

    engine = engine or default_engine
    Base.metadata.drop_all(engine)
    init_db(engine)
    with Session(engine) as db:
        stats = seed_demo_data(db, today)
    return stats or {}


def main() -> None:
    parser = argparse.ArgumentParser(description="清库重建 edu 库并导入演示种子数据")
    parser.add_argument("--yes", action="store_true", help="确认删除库中全部数据（必须）")
    parser.add_argument("--today", type=date.fromisoformat, help="日期基准 YYYY-MM-DD，默认当天")
    args = parser.parse_args()
    if not args.yes:
        print("这会删除 edu 库里的全部数据并重新导入种子数据。确认请加 --yes 重新运行。")
        raise SystemExit(1)
    stats = reset_demo_data(today=args.today)
    print("已重建，导入统计：")
    for name, count in stats.items():
        print(f"  {name}: {count}")


if __name__ == "__main__":
    main()
