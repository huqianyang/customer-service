"""Skill / Action / Tool 目录测试：定义完整、索引渲染格式、与护栏/提示词的耦合点。"""

from atguigu.agent.harness.rules.action import ACTION_CATALOG, ActionCode
from atguigu.agent.harness.rules.skill import SKILL_CATALOG, SkillCode
from atguigu.agent.harness.tools.catalog import TOOL_CATALOG, ToolCategory
from atguigu.agent.llm.prompt import build_system_prompt


def test_skill_catalog_has_all_8_skills_with_tools():
    """SPEC-05 §4 的 8 个 Skill 都在，且每个 Skill 的工具都在 TOOL_CATALOG 里登记过。"""
    assert set(SKILL_CATALOG.definitions) == set(SkillCode)
    assert len(SKILL_CATALOG.definitions) == 8
    tool_names = {t.name for t in TOOL_CATALOG.tools}
    for definition in SKILL_CATALOG.definitions.values():
        assert definition.tools, definition.skill_code
        assert set(definition.tools) <= tool_names, definition.skill_code


def test_skill_catalog_unknown_code_returns_none_not_raise():
    """SPEC-05 §5：不存在的 skill_code 不抛异常（load_skill 工具靠这个优雅处理模型编造的编码）。"""
    assert SKILL_CATALOG.get_definition("not_a_real_skill") is None


def test_skill_index_lists_every_skill_once():
    rendered = SKILL_CATALOG.render_index()
    for code in SkillCode:
        assert rendered.count(f"- {code}:") == 1


def test_action_catalog_has_all_10_actions():
    """SPEC-05 §7 的 10 个页面动作都在。"""
    assert set(ACTION_CATALOG.definitions) == set(ActionCode)
    assert len(ACTION_CATALOG.definitions) == 10


def test_action_catalog_unknown_code_returns_none():
    assert ACTION_CATALOG.get_definition("not_a_real_action") is None


def test_actions_with_resource_type_have_confirm_tools():
    """带 resource_type 的动作必须指定至少一个确认工具，否则护栏无法校验它。"""
    for definition in ACTION_CATALOG.definitions.values():
        if definition.resource_type is not None:
            assert definition.confirm_tools, definition.action_code


def test_apply_refund_path_template():
    action = ACTION_CATALOG.get_definition(ActionCode.APPLY_REFUND)
    assert action.build("ORDER_0002") == {
        "label": "申请退费",
        "description": "进入订单页面填写退费申请",
        "href": "/me/orders/ORDER_0002/refund",
    }


def test_action_without_resource_type_ignores_resource_id():
    """不需要资源编号的动作，即使传了 resource_id 也不会出现在 href 里。"""
    action = ACTION_CATALOG.get_definition(ActionCode.BROWSE_COURSES)
    assert action.build() == {"label": "浏览课程", "description": "进入课程列表", "href": "/courses"}


def test_tool_catalog_has_19_tools_with_categories():
    """17 BUSINESS + 1 GUIDANCE + 1 KNOWLEDGE。"""
    assert len(TOOL_CATALOG.tools) == 19
    counts: dict[str, int] = {}
    for name in TOOL_CATALOG.categories.values():
        counts[name] = counts.get(name, 0) + 1
    assert counts == {ToolCategory.BUSINESS: 17, ToolCategory.GUIDANCE: 1, ToolCategory.KNOWLEDGE: 1}
    assert TOOL_CATALOG.get_category("load_skill") == ToolCategory.GUIDANCE
    assert TOOL_CATALOG.get_category("search_knowledge") == ToolCategory.KNOWLEDGE
    assert TOOL_CATALOG.get_category("get_order") == ToolCategory.BUSINESS


def test_system_prompt_contains_all_indexes():
    """系统提示词里确实拼进了 Skill 索引和页面动作索引，模型才看得到有哪些可选项。"""
    prompt = build_system_prompt()
    assert "【可用 Skill】" in prompt and "【白名单页面动作】" in prompt
    assert f"- {SkillCode.REFUND_SERVICE}:" in prompt
    assert f"- {ActionCode.APPLY_REFUND}:" in prompt
    assert "只读" in prompt and "load_skill" in prompt
