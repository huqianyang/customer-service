"""种子数据①：课程目录（分类、课程、课程模块）。

在整体架构里的位置：
    演示环境的"商品目录"。读取 ``edu-service/seeds/`` 下从旧项目复制来的 3 个 CSV，
    导入 course_categories / courses / course_modules 三张表。
    后续的班次、订单、报名等演示数据（M1.4 步骤 4、M1.5）都建立在这些课程之上。

对应 SPEC：SPEC-03 §1.4 步骤 1–3、PRD §5 数据来源。

    步骤 1  dim_course_category.csv → course_categories  96 行，原样导入
    步骤 2  series.csv              → courses           219 行，原样导入；
                                                         description、avg_score 由本模块生成
    步骤 3  series_course.csv       → course_modules    657 行，按 series_code 关联到课程

设计要点：
    - 本模块只往会话里 add + flush，**不 commit**，由调用方决定提交时机
      （启动时一次性提交；测试里让外层事务整体回滚）。
    - 所有"随机"内容（评分）都由固定种子推出，同一份 CSV + 同一个种子，结果永远一样，
      这样测试可以写死期望值，演示环境每次重建也完全一致。
"""

import csv
import json
import random
from decimal import Decimal
from pathlib import Path

from sqlalchemy.orm import Session

from edu_service.models import Course, CourseCategory, CourseModule

# CSV 所在目录：edu-service/seeds/。本文件位于 edu-service/edu_service/seed/courses.py，
# 往上数三级（seed → edu_service → edu-service）就是工程根目录。
# 用相对本文件的路径而不是相对当前工作目录，这样从哪个目录启动服务都能找到。
SEEDS_DIR = Path(__file__).resolve().parents[2] / "seeds"


def read_csv(name: str) -> list[dict]:
    """读取 seeds 目录下的一个 CSV，返回"每行一个字典"的列表（键是表头列名）。

    参数:
        name: 文件名，如 ``series.csv``。

    注意两个细节：
    - ``encoding="utf-8-sig"``：兼容带 BOM 的 UTF-8（Windows 导出的 CSV 常见），无 BOM 时也正常；
    - ``newline=""``：csv 模块要求这样打开，才能正确处理单元格里的换行，
      并同时兼容 LF（分类表）和 CRLF（课程表、模块表）两种行尾。
    """
    with open(SEEDS_DIR / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def course_id_of(index: int) -> str:
    """第 index 门课（从 1 开始，按 series.csv 的行顺序）的课程 ID：``COURSE_0001``。

    SPEC-03 §1.3：种子数据的 ID 是 4 位顺序号。固定"按 CSV 行号"，
    是为了让 ``COURSE_0001 = 通用编程入门班`` 这样的固定场景在每次重建后都不变。
    """
    return f"COURSE_{index:04d}"


def _json_list(text: str) -> list:
    """把 CSV 单元格里的 JSON 数组文本解析成列表；空串（没有填）按空列表处理。

    例：``'["in_school_student", "job_seeker"]'`` → ``["in_school_student", "job_seeker"]``。
    CSV 里这几列存的就是 JSON 文本，直接解析后存进 JSONB 列即可，保留旧数据的原值。
    """
    text = text.strip()
    return json.loads(text) if text else []


def seed_categories(db: Session) -> int:
    """步骤 1：导入课程分类（96 行：一级 6 个、二级 17 个、三级 73 个）。

    返回: 导入的行数。

    必须"先父后子"插入：parent_code 是指向本表的外键，父分类不存在时子分类会违反外键。
    CSV 本身已是父在前，这里仍按层级排序一次，不依赖 CSV 的行顺序。
    sorted 是稳定排序，同一层级内保持 CSV 原顺序。
    """
    rows = sorted(read_csv("dim_course_category.csv"), key=lambda r: int(r["category_level"]))
    db.add_all(
        CourseCategory(
            code=r["category_code"],
            name=r["category_name"],
            level=int(r["category_level"]),
            # 一级分类的 parent 列是空串，要转成 None（数据库里存 NULL，而不是空字符串）
            parent_code=r["parent_category_code"] or None,
            sort_no=int(r["sort_no"]),
        )
        for r in rows
    )
    db.flush()  # 写入数据库（事务内），下一步的课程才能引用这些分类
    return len(rows)


def _avg_score(series_code: str, seed_random: int) -> Decimal:
    """为一门课生成评分，范围 4.2 ~ 4.9，保留 1 位小数（SPEC-03 §1.2：avg_score 造数 4.2–4.9）。

    随机数发生器的种子由"全局种子 + 课程编码"拼成：
    - 同一门课每次都得到同一个评分（可重复）；
    - 评分只取决于这门课自己，增删别的课程不会改变它（互不影响）。
    Python 对字符串种子的处理是确定的（不受 PYTHONHASHSEED 影响），跨机器、跨次运行一致。
    """
    rng = random.Random(f"{seed_random}-avg-{series_code}")
    tenths = rng.randint(42, 49)  # 用整数"十分位"再转小数，避免浮点数的精度误差
    return Decimal(tenths) / 10


def _description(course_row: dict, modules: list[dict]) -> str:
    """拼接课程简介（CSV 里没有这一列；SPEC-03 §1.2：按 产品线 + 课程名 + 模块名 拼接）。

    例：``计算机科学能力线 · 通用编程入门班。本课程共 3 个模块：A、B、C。``
    简介会被课程详情页展示，也是 AI 回答"这门课讲什么"时的事实来源，
    所以只用 CSV 里真实存在的信息拼，不编造内容。
    """
    names = "、".join(m["module_name"] for m in modules)
    return (
        f"{course_row['product_name']} · {course_row['series_name']}。"
        f"本课程共 {len(modules)} 个模块：{names}。"
    )


def seed_courses(db: Session, seed_random: int) -> int:
    """步骤 2：导入课程（219 行），ID 按 CSV 行号生成 COURSE_0001…。

    参数:
        db: 数据库会话。
        seed_random: 造数随机种子（配置项 SEED_RANDOM），用于生成评分。
    返回: 导入的行数。
    """
    series = read_csv("series.csv")

    # 先把模块按课程编码分组，生成简介时要用到每门课的模块名
    modules_by_series: dict[str, list[dict]] = {}
    for m in read_csv("series_course.csv"):
        modules_by_series.setdefault(m["series_code"], []).append(m)

    courses = []
    for index, r in enumerate(series, start=1):
        modules = modules_by_series[r["series_code"]]
        courses.append(
            Course(
                id=course_id_of(index),
                series_code=r["series_code"],
                name=r["series_name"],
                product_code=r["product_code"],
                product_name=r["product_name"],
                category_l1=r["category_level1_code"],
                category_l2=r["category_level2_code"],
                category_l3=r["category_level3_code"],
                delivery_modes=_json_list(r["delivery_mode_codes"]),
                # 适合人群三列保留 CSV 原值（编码形式，如 in_school_student），不做翻译
                target_learning_goals=_json_list(r["target_learning_goal_codes"]),
                target_identities=_json_list(r["target_learner_identity_codes"]),
                target_grades=_json_list(r["target_grade_codes"]),
                # 价格用 Decimal(字符串)：直接由文本构造，不经过 float，保证金额精确
                sale_price=Decimal(r["sale_price"]),
                original_price=Decimal(r["original_price"]),
                description=_description(r, modules),
                avg_score=_avg_score(r["series_code"], seed_random),
                status=r["sale_status_code"],  # 全部为 on_sale
            )
        )
    db.add_all(courses)
    db.flush()  # 写入后，课程模块才能引用 course_id
    return len(courses)


def seed_modules(db: Session) -> int:
    """步骤 3：导入课程模块（657 行，每门课 3 个），按 series_code 关联到课程。

    返回: 导入的行数。
    """
    # series_code → 课程 ID 的映射，来源和步骤 2 一致（同一份 CSV、同样的行号规则）
    course_id_by_series = {
        r["series_code"]: course_id_of(i) for i, r in enumerate(read_csv("series.csv"), start=1)
    }
    rows = read_csv("series_course.csv")
    db.add_all(
        CourseModule(
            course_id=course_id_by_series[r["series_code"]],
            module_code=r["module_code"],
            module_name=r["module_name"],
            stage_no=int(r["stage_no"]),
            lesson_count=int(r["lesson_count"]),
            total_hours=int(r["total_hours"]),
        )
        for r in rows
    )
    db.flush()
    return len(rows)


def seed_course_catalog(db: Session, seed_random: int) -> dict[str, int]:
    """依次执行步骤 1–3，返回各表导入的行数，如 ``{"categories": 96, "courses": 219, "modules": 657}``。

    顺序不能变：分类 → 课程 → 模块，每一步都依赖上一步写入的外键目标。
    """
    return {
        "categories": seed_categories(db),
        "courses": seed_courses(db, seed_random),
        "modules": seed_modules(db),
    }
