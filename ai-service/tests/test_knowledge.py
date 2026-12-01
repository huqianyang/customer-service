"""知识库服务测试：上传、列表、检索；A-A-07（非 PDF 拒绝）、A-A-08（真实规则 PDF 可检索）。"""

from pathlib import Path

import pypdf
import pytest

from atguigu.app.models.models import KnowledgeChunk
from atguigu.app.services.knowledge import KnowledgeService
from tests.conftest import auth_header

UPLOAD = "/api/v1/knowledge/upload"
LIST = "/api/v1/knowledge"

# docs/ 不进 git（只在本地保留），所以知识库 PDF 在别的机器上可能不存在——这类用例自动跳过
REFUND_PDF = Path(__file__).resolve().parents[2] / "docs" / "knowledge" / "课程退费规则.pdf"
skip_without_pdf = pytest.mark.skipif(not REFUND_PDF.exists(), reason="本机没有 docs/knowledge/课程退费规则.pdf")


def make_minimal_pdf(text: str | None = None) -> bytes:
    """造一份最小的合法 PDF 字节内容（不依赖 reportlab，没有真实文字层，extract_text 得到空串）。

    够用于测"存了一份文档、chunks=1、file_name 对"这类不关心具体文字内容的用例。
    """
    import io

    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


# ═════════════════ KnowledgeService 单元测试 ═════════════════


async def test_upload_and_list_roundtrip(session):
    service = KnowledgeService(session)
    chunks = await service.upload_pdf("规则.pdf", make_minimal_pdf())
    assert chunks == 1

    listed = await service.list_chunks()
    assert len(listed) == 1
    assert listed[0]["file_name"] == "规则.pdf"
    assert listed[0]["content"] == ""  # 空白页没有文字层


async def test_list_is_ordered_by_upload_time_descending(session):
    service = KnowledgeService(session)
    await service.upload_pdf("第一份.pdf", make_minimal_pdf())
    await service.upload_pdf("第二份.pdf", make_minimal_pdf())
    listed = await service.list_chunks()
    assert [c["file_name"] for c in listed] == ["第二份.pdf", "第一份.pdf"]


async def test_search_returns_all_content_with_tool_result_shape(session):
    """``search_knowledge`` 工具依赖的检索：本期返回全部内容，包成统一返回体。"""
    session.add(KnowledgeChunk(file_name="a.pdf", content="第一篇规则"))
    session.add(KnowledgeChunk(file_name="b.pdf", content="第二篇规则"))
    await session.commit()

    result = await KnowledgeService(session).search()
    assert result["success"] is True and result["code"] == "KNOWLEDGE_SEARCH_COMPLETED"
    assert sorted(result["data"]) == ["第一篇规则", "第二篇规则"]
    assert "2" in result["message"]


async def test_search_with_empty_knowledge_base(session):
    """没有任何知识文档时：success 仍为 true，data 为空列表，模型据此如实告知"暂无规则"。"""
    result = await KnowledgeService(session).search()
    assert result == {"success": True, "code": "KNOWLEDGE_SEARCH_COMPLETED", "message": "知识库暂无内容", "data": []}


async def test_search_without_request_session_opens_its_own(session):
    """``search_knowledge`` 工具调用时没有现成的请求级会话，KnowledgeService() 不传 session 也能查到数据
    （自己开一个短生命周期的会话，见服务里的说明）；前提是数据已经提交。"""
    session.add(KnowledgeChunk(file_name="a.pdf", content="规则内容"))
    await session.commit()

    result = await KnowledgeService().search()
    assert result["data"] == ["规则内容"]


# ═════════════════ 管理接口（A-A-07、A-A-08） ═════════════════


async def test_a_a_07_non_pdf_upload_is_rejected(api):
    """A-A-07：上传非 PDF → 400。"""
    files = {"file": ("规则.txt", b"hello", "text/plain")}
    r = await api.post(UPLOAD, headers={**auth_header("admin_001", "admin")}, files=files)
    assert r.status_code == 400


async def test_oversized_pdf_is_rejected(api):
    """超过 10MB 的 PDF 也要拒绝（不管内容是不是合法 PDF，先看大小）。"""
    files = {"file": ("大文件.pdf", b"%PDF-1.4\n" + b"0" * (10 * 1024 * 1024 + 1), "application/pdf")}
    r = await api.post(UPLOAD, headers=auth_header("admin_001", "admin"), files=files)
    assert r.status_code == 400


async def test_upload_and_list_via_api(api, session):
    """管理端"知识库"页：上传成功后能在列表里看到。"""
    files = {"file": ("测试规则.pdf", make_minimal_pdf(), "application/pdf")}
    r = await api.post(UPLOAD, headers=auth_header("admin_001", "admin"), files=files)
    assert r.status_code == 200
    assert r.json() == {"file_name": "测试规则.pdf", "chunks": 1}

    listed = (await api.get(LIST, headers=auth_header("admin_001", "admin"))).json()
    assert len(listed) == 1 and listed[0]["file_name"] == "测试规则.pdf"


@skip_without_pdf
async def test_a_a_08_upload_real_refund_policy_pdf(api):
    """A-A-08：上传 课程退费规则.pdf → chunks=1，列表可见，内容含"全额退费"。"""
    files = {"file": ("课程退费规则.pdf", REFUND_PDF.read_bytes(), "application/pdf")}
    r = await api.post(UPLOAD, headers=auth_header("admin_001", "admin"), files=files)
    assert r.status_code == 200 and r.json()["chunks"] == 1

    listed = (await api.get(LIST, headers=auth_header("admin_001", "admin"))).json()
    assert any("全额退费" in c["content"] for c in listed)


async def test_knowledge_endpoints_require_admin(api):
    """知识库接口只有管理员能用：学员、客服（这里没有 staff 角色，用 user 代表非 admin）403；不带令牌 401。"""
    assert (await api.get(LIST)).status_code == 401
    assert (await api.get(LIST, headers=auth_header("user_001", "user"))).status_code == 403


async def test_knowledge_upload_internal_token_not_required(api):
    """知识库上传是管理端直接调用的接口，不需要内部令牌（和 /internal/v1/agent/runs 不一样）。"""
    files = {"file": ("x.pdf", make_minimal_pdf(), "application/pdf")}
    r = await api.post(UPLOAD, headers=auth_header("admin_001", "admin"), files=files)  # 没带内部令牌头
    assert r.status_code == 200
