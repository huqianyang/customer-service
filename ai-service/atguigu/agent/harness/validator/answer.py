"""文本事实校验：ANSWER 回复里出现的编号、数值、状态词必须能在工具证据里找到出处。

在整体架构里的位置：被 validator.py 在校验 ANSWER 时调用，是整套护栏里"防止模型编造事实"
的核心一环——哪怕模型加载了对的 Skill、调用了对的工具，只要回复文字里夹带了工具没有
支撑的数字或编号，也要打回去重答。

对应 SPEC：SPEC-05 §8.2。
"""

import re

from atguigu.agent.harness.rules.skill import SkillCode
from atguigu.agent.harness.validator.validator import ValidateOutputError
from atguigu.app.models.models import AgentToolCall
from atguigu.common.utils import normalize_resource_id

# 资源编号：课程/班次/订单/明细/退费单/工单/支付/作业/考试的前缀（忽略大小写，归一化后比对）
RESOURCE_ID_RE = re.compile(
    r"\b(?:COURSE|COHORT|ORDER|ITEM|RF|TK|PAY|HW|EX)_[A-Z0-9_]+\b", re.IGNORECASE
)

# 数值：后面跟着量词的数字才当作"业务数值"校验，裸数字（比如举例说"3 步"里的 3 不带量词时）不管
NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|门|个|节|次|课次|分|%|天)")

# 分数形式："7/20" 这种，出勤、视频进度常用这种写法（SPEC-02 §1.3 示例）
FRACTION_RE = re.compile(r"(\d+)\s*/\s*(\d+)")

# 状态词映射：按中文词长倒序匹配，避免"退费"把"已退费"里的子串先匹配掉（SPEC-05 §8.2）
STATUS_CODE_MAP: dict[str, str] = {
    "待支付": "pending",
    "学习中": "active",
    "已支付": "paid",
    "已退费": "refunded",
    "已完成": "completed",
    "部分退费": "partial_refunded",
    "已取消": "cancelled",
    "待审核": "pending",
    "已通过": "approved",
    "已拒绝": "rejected",
    "已退款": "refunded",
    "处理中": "in_progress",
    "待处理": "pending",
    "已关闭": "closed",
    "出勤": "present",
    "缺勤": "absent",
    "请假": "leave",
    "迟到": "late",
    "已批改": "corrected",
    "未提交": "not_submitted",
}
# 状态词字面校验只对"edu-service 成对返回 xxx_status + xxx_status_label"的资源
# （订单/明细/退费/工单）才成立——码值本身会原样出现在工具返回数据里，字面校验才有意义。
#
# 背景（M3 评测集 E-04 跑真实模型后发现的真实 SPEC-05 §8.2 问题，已与用户确认过）：
# get_study_progress 的返回体（attendance/video/homework/exam，SPEC-02 §1.3）从头到尾
# 都是汇总计数（present_count、completed_videos、corrected_count、submitted_count…），
# 没有任何一个字段是"码 + 标签"成对出现的，所以这个工具的证据里永远不会出现
# "completed"/"present"/"corrected" 这些码值字符串——哪怕模型如实地说"视频已完成 9 个"
# "阶段测验已批改"，也会被这条规则误判成"编造事实"。
# 因此：**本轮唯一的业务证据来源是 get_study_progress 时，整段跳过状态词字面校验**，
# 改用后面的"数字/分数必须有依据"校验这类事实（"7/20""9 个"这些数字本身仍然会被查）。
# 其余资源（订单/明细/退费/工单）只要本轮调用过对应工具，状态词检查照常生效。
_PROGRESS_ONLY_TOOL = "get_study_progress"

# 倒序排好，匹配时先试长词，命中就不用再看短词（避免"已退费"先被"退费"误伤——这里中文词里
# 没有互为子串的短词，但保留这个顺序是为了防止以后加词时踩到同样的坑）
_STATUS_ITEMS = sorted(STATUS_CODE_MAP.items(), key=lambda item: -len(item[0]))

# 知识库支撑的规则性数值：policy_service 回答"退费规则是什么"这类纯规则性问题时常说
# "7 天内全额退"，这个数字来自知识库 PDF 原文，不会以数值类型出现在 search_knowledge 的
# 返回值里（PDF 整篇是一段字符串，_collect_evidence 只会把它整段收进 evidence_texts，
# 不会单独抽出"7"这个数字），所以单独放行，但只在本轮确实调用过 search_knowledge 时才放行
KNOWLEDGE_BACKED_PHRASES = frozenset({"7天", "10%", "50%", "3个工作日", "7个工作日"})


def validate_answer(
    text: str, successful_calls: list[AgentToolCall], knowledge_used: bool, skill_code: str | None
) -> None:
    """校验 ANSWER 文本里的事实都有工具依据。

    参数:
        text: 模型给学员看的回复文字。
        successful_calls: 本轮成功的 BUSINESS 工具调用（已由 validator.py 筛好）。
        knowledge_used: 本轮是否调用过 search_knowledge（放行规则性数值要用到）。
        skill_code: 本轮加载的 Skill 编码；用来豁免 policy_service 的状态词校验。
    抛出: ``ValidateOutputError``——列出所有缺少依据的值，供模型据此修正重答。
    """
    evidence_numbers, evidence_texts = _collect_evidence(successful_calls)
    unsupported: list[str] = []

    for raw_id in {m.group(0) for m in RESOURCE_ID_RE.finditer(text)}:
        normalized = normalize_resource_id(raw_id)
        if normalized not in evidence_texts:
            unsupported.append(normalized)

    stripped_text = text.replace(" ", "")  # "7 天"和"7天"都要能命中规则白名单
    # 把证据字符串也去掉空格存一份：edu-service 的 refund_block_reason 这类说明性文字
    # （如"录播课视频学习进度已超过 50%，按规则不予退费"）本身就带着数字，_collect_evidence
    # 只把它整句收进 evidence_texts、不会单独抽出其中的"50"存进 evidence_numbers——
    # M3 评测集 E-07 发现：旧版只认 evidence_numbers，会把这种"数字写在证据原文里，
    # 但没被结构化成独立数值字段"的情况也误判成"编造数字"
    stripped_evidence_texts = [t.replace(" ", "") for t in evidence_texts]
    for m in NUMBER_RE.finditer(text):
        raw_number = m.group(1)
        value = float(raw_number)
        if value in evidence_numbers:
            continue
        full_match = m.group(0).replace(" ", "")
        if any(full_match in t for t in stripped_evidence_texts):
            continue
        if knowledge_used and any(phrase.startswith(raw_number) and phrase in stripped_text for phrase in KNOWLEDGE_BACKED_PHRASES):
            continue
        unsupported.append(raw_number)

    for a, b in FRACTION_RE.findall(text):
        for part in (a, b):
            if float(part) not in evidence_numbers:
                unsupported.append(part)

    # 两种情况整段跳过状态词字面校验（见上面 _PROGRESS_ONLY_TOOL 和类注释的说明）：
    #   - policy_service 技能：证据是知识库原文，不是业务工具返回的 xxx_status 码值
    #   - 本轮唯一的业务证据来源是 get_study_progress：这个工具的返回体里没有任何
    #     "码 + 标签"字段，字面校验对它天然不成立
    only_progress_evidence = bool(successful_calls) and all(
        call.tool_name == _PROGRESS_ONLY_TOOL for call in successful_calls
    )
    if skill_code != SkillCode.POLICY_SERVICE and not only_progress_evidence:
        for label, code in _STATUS_ITEMS:
            if (label in text or code in text) and code not in evidence_texts:
                unsupported.append(code)

    if unsupported:
        # 去重但保持出现顺序，错误信息里不要重复罗列同一个值
        seen = dict.fromkeys(unsupported)
        raise ValidateOutputError(
            f"回复中的业务事实缺少工具支持：{'、'.join(seen)}，请仅根据工具返回结果回答"
        )


def _collect_evidence(successful_calls: list[AgentToolCall]) -> tuple[set[float], set[str]]:
    """从成功工具调用的参数和返回数据里递归收集"证据"。

    收集规则（SPEC-05 §8.2）：字符串进 ``evidence_texts``（先按资源编号规则归一化一次，
    保证和回复文本里归一化后的编号能对上）；数字进 ``evidence_numbers``；
    列表本身的长度也放进 ``evidence_numbers``（支撑"找到 3 门课程"这种统计性陈述）。
    """
    numbers: set[float] = set()
    texts: set[str] = set()

    def collect(value: object) -> None:
        if isinstance(value, dict):
            for v in value.values():
                collect(v)
        elif isinstance(value, list):
            numbers.add(float(len(value)))
            for item in value:
                collect(item)
        elif isinstance(value, str):
            texts.add(value)
            texts.add(normalize_resource_id(value))
        elif isinstance(value, bool):
            pass  # bool 是 int 的子类，放在 int 分支前先排除，避免 True/False 混进数值证据
        elif isinstance(value, int | float):
            numbers.add(float(value))

    for call in successful_calls:
        collect(call.arguments)
        collect((call.result or {}).get("data"))

    return numbers, texts
