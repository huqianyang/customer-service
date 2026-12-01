"""知识库服务：上传 PDF、列表查询、给 ``search_knowledge`` 工具用的检索。

在整体架构里的位置：
    管理端"知识库"页调用 ``upload_pdf`` / ``list_chunks``（routers/admin.py）；
    ``search_knowledge`` 工具（harness/tools/definitions.py）调用 ``search``。

对应 SPEC：SPEC-02 §3.2、SPEC-05 §5（policy_service 的唯一工具）。

本期检索策略：**返回全部知识内容**，不做向量相似度匹配——知识文档只有两份（退费规则、
学习服务规则），全文塞给模型也不会超预算，模型自己从全文里找答案。P1 才启用
``knowledge_chunks.embedding`` 做向量检索（SPEC-03 §3 已建好列，本期不写入、不查询）。
"""

from io import BytesIO

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from atguigu.app.models.enums import ToolResultCode
from atguigu.app.models.models import KnowledgeChunk
from atguigu.infrastructure.db import async_session_factory


class KnowledgeService:
    """PDF 知识文档的入库、列表、检索。

    ``session`` 可选：管理端接口（上传、列表）通过 FastAPI 依赖注入传入请求级会话；
    ``search_knowledge`` 工具在 Agent 推理过程中调用，没有现成的请求级会话，
    不传时 ``search`` 会自己开一个短生命周期的会话（同 harness/tools/executor.py 的做法）。
    """

    def __init__(self, session: AsyncSession | None = None):
        self.session = session

    async def upload_pdf(self, file_name: str, pdf_bytes: bytes) -> int:
        """解析 PDF 并整篇存入一行 ``knowledge_chunks``。

        参数:
            file_name: 原始文件名，展示用。
            pdf_bytes: PDF 的原始字节内容。
        返回: 本次新增的切片数（本期一份 PDF = 一个切片，恒为 1）。
        """
        reader = PdfReader(BytesIO(pdf_bytes))
        content = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        # pypdf 解析某些中文字体（如本项目知识库 PDF 用的 SimHei）时，偶尔会在提取的文字里
        # 混入 NUL（\x00）字节——这是该字体文件本身的某些字形映射缺失导致的，不影响其余文字。
        # PostgreSQL 的 text 列直接拒绝写入 NUL 字节，这里统一清掉，不让它中断入库。
        content = content.replace("\x00", "")
        self.session.add(KnowledgeChunk(file_name=file_name, content=content))
        await self.session.commit()
        return 1

    async def list_chunks(self) -> list[dict]:
        """已入库的全部知识，按上传时间倒序（管理端"知识库"页展示用）。"""
        stmt = select(KnowledgeChunk).order_by(KnowledgeChunk.created_at.desc())
        records = (await self.session.scalars(stmt)).all()
        return [
            {"id": c.id, "file_name": c.file_name, "content": c.content, "created_at": c.created_at.isoformat()}
            for c in records
        ]

    async def search(self) -> dict:
        """``search_knowledge`` 工具的实现：返回全部知识内容，包成 edu-service 同款的统一返回体。

        没有知识文档时返回空列表（success 仍为 true），由模型据此如实告知"暂无相关规则"。
        """
        stmt = select(KnowledgeChunk.content).order_by(KnowledgeChunk.created_at.desc())
        if self.session is not None:
            contents = list((await self.session.scalars(stmt)).all())
        else:
            async with async_session_factory() as session:
                contents = list((await session.scalars(stmt)).all())
        return {
            "success": True,
            "code": ToolResultCode.KNOWLEDGE_SEARCH_COMPLETED,
            "message": f"已找到 {len(contents)} 篇知识文档" if contents else "知识库暂无内容",
            "data": contents,
        }
