"""SPEC-06 用例覆盖核对：edu-service 负责的用例编号，每一个都必须在测试代码里出现。

对应：开发计划 M1.11"补齐 SPEC-06 §2.1、2.2、3.1 全部用例"。
    §2.1 退费规则 U-RF-01 ~ 10；§2.2 订单状态汇总 U-OS-01 ~ 06；§3.1 edu-service 接口 A-E-01 ~ 19。

做法：从 SPEC-06 里读出这三节的用例编号，再到 tests/ 下的源码里搜——用例的函数名
（``test_a_e_05_...``）或说明文字（``A-E-05：...``）里出现了编号，就算有对应测试。
这样以后 SPEC 里新增了用例编号而忘了写测试，这里会立刻红。

注意：``docs/`` 目录没有进 git（本地保留），文档不存在时（比如在服务器镜像、别的电脑上）本测试自动跳过。
"""

import re
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
# tests/ → edu-service/ → 仓库根目录 → docs/spec/06-测试规格.md
SPEC_FILE = TESTS_DIR.parents[1] / "docs" / "spec" / "06-测试规格.md"

pytestmark = pytest.mark.skipif(not SPEC_FILE.exists(), reason="docs/ 不在仓库里，本机没有 SPEC-06 文档")


def spec_case_ids() -> list[str]:
    """读出 SPEC-06 里 edu-service 负责的全部用例编号：U-RF-xx、U-OS-xx（§2.1、§2.2）和 A-E-xx（§3.1）。

    U-OS 在 SPEC 里没有逐条列编号（只写了"共 6 条 U-OS-01~06"），所以单独展开。
    """
    text = SPEC_FILE.read_text(encoding="utf-8")
    ids = set(re.findall(r"\bU-RF-\d{2}\b", text)) | set(re.findall(r"\bA-E-\d{2}\b", text))
    ids |= {f"U-OS-{n:02d}" for n in range(1, 7)}
    return sorted(ids)


def all_test_source() -> str:
    """除本文件外的全部测试源码（本文件里的编号不能算覆盖自己）。"""
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in TESTS_DIR.glob("test_*.py")
        if p.name != Path(__file__).name
    )


def test_spec_lists_the_expected_number_of_cases():
    """防呆：SPEC 里确实读到了 U-RF 10 条、U-OS 6 条、A-E 19 条，没有因为文档改版而读空。"""
    ids = spec_case_ids()
    assert len([i for i in ids if i.startswith("U-RF")]) == 10
    assert len([i for i in ids if i.startswith("U-OS")]) == 6
    assert len([i for i in ids if i.startswith("A-E")]) == 19


@pytest.mark.parametrize("case_id", spec_case_ids() if SPEC_FILE.exists() else [])
def test_every_spec_case_has_a_test(case_id):
    """每个用例编号都能在测试代码里找到：既认 ``A-E-05`` 写法，也认函数名里的 ``a_e_05``。"""
    source = all_test_source()
    pattern = case_id.replace("-", r"[-_]")
    assert re.search(pattern, source, re.IGNORECASE), f"SPEC-06 的用例 {case_id} 没有对应的测试"
