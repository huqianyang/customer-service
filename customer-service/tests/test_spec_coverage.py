"""SPEC-06 用例覆盖核对：customer-service 负责的用例编号，每一个都必须在测试代码里出现。

对应：开发计划 M2.6"补齐 SPEC-06 §3.2、§4 全部用例"。
    §3.2 接口 A-C-01 ~ A-C-11；§4 链路 F-01 ~ F-07。

做法：从 SPEC-06 里读出这两节的用例编号，再到 tests/ 下的源码里搜——用例的函数名
（``test_a_c_05_...``）或说明文字（``A-C-05：...``）里出现了编号，就算有对应测试。
SPEC 里新增了用例编号而忘了写测试，这里会立刻变红。

注意：``docs/`` 目录没有进 git（本地保留），文档不存在时本测试自动跳过。
"""

import re
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
# tests/ → customer-service/ → 仓库根目录 → docs/spec/06-测试规格.md
SPEC_FILE = TESTS_DIR.parents[1] / "docs" / "spec" / "06-测试规格.md"

pytestmark = pytest.mark.skipif(not SPEC_FILE.exists(), reason="docs/ 不在仓库里，本机没有 SPEC-06 文档")


def spec_case_ids() -> list[str]:
    """读出 SPEC-06 里 customer-service 负责的用例编号：A-C-xx（§3.2）和 F-xx（§4）。"""
    text = SPEC_FILE.read_text(encoding="utf-8")
    return sorted(set(re.findall(r"\bA-C-\d{2}\b", text)) | set(re.findall(r"\bF-\d{2}\b", text)))


def all_test_source() -> str:
    """除本文件外的全部测试源码（本文件里的编号不能算覆盖自己）。"""
    return "\n".join(
        p.read_text(encoding="utf-8") for p in TESTS_DIR.glob("test_*.py") if p.name != Path(__file__).name
    )


def test_spec_lists_the_expected_number_of_cases():
    """防呆：SPEC 里确实读到了 A-C 11 条、F 7 条，没有因为文档改版而读空。"""
    ids = spec_case_ids()
    assert len([i for i in ids if i.startswith("A-C")]) == 11
    assert len([i for i in ids if i.startswith("F-")]) == 7


@pytest.mark.parametrize("case_id", spec_case_ids() if SPEC_FILE.exists() else [])
def test_every_spec_case_has_a_test(case_id):
    """每个用例编号都能在测试代码里找到：既认 ``A-C-05`` 写法，也认函数名里的 ``a_c_05``。"""
    pattern = case_id.replace("-", r"[-_]")
    assert re.search(pattern, all_test_source(), re.IGNORECASE), f"SPEC-06 的用例 {case_id} 没有对应的测试"
