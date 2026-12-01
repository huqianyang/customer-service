"""管理接口：运行观测、Run 审计、知识库。

对应 SPEC：SPEC-02 §3.2。全部要求管理员角色。
"""

from fastapi import APIRouter, HTTPException, UploadFile

from atguigu.app.dependencies import AdminDep, AdminServiceDep, KnowledgeServiceDep

router = APIRouter(prefix="/api/v1", tags=["AI 观测与知识库"])

MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024  # 10MB（SPEC-02 §3.2）


@router.get("/admin/metrics")
async def get_admin_metrics(admin_service: AdminServiceDep, _: AdminDep) -> dict:
    """AI 运行指标：次数、平均耗时、输入/输出 token 总量。管理端"运行观测"页使用。"""
    return await admin_service.get_metrics()


@router.get("/runs")
async def list_runs(admin_service: AdminServiceDep, _: AdminDep, limit: int = 50) -> list[dict]:
    """最近的运行列表。管理端"Run 审计"页左侧列表使用。"""
    return await admin_service.list_runs(limit)


@router.get("/runs/{run_id}")
async def get_run(run_id: str, admin_service: AdminServiceDep, _: AdminDep) -> dict:
    """一次运行的最终输出和每次工具调用的参数、耗时。Run 不存在返回 404。"""
    run = await admin_service.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run 不存在")
    return run


@router.get("/knowledge")
async def list_knowledge(knowledge_service: KnowledgeServiceDep, _: AdminDep) -> list[dict]:
    """已入库的全部知识文档列表。管理端"知识库"页使用。"""
    return await knowledge_service.list_chunks()


@router.post("/knowledge/upload")
async def upload_knowledge(knowledge_service: KnowledgeServiceDep, _: AdminDep, file: UploadFile) -> dict:
    """上传规则 PDF，解析文本后入库（SPEC-02 §3.2：仅 PDF、≤10MB）。"""
    if not (file.content_type == "application/pdf" or (file.filename or "").lower().endswith(".pdf")):
        raise HTTPException(status_code=400, detail="只允许上传 PDF 文件")
    pdf_bytes = await file.read()
    if len(pdf_bytes) > MAX_PDF_SIZE_BYTES:
        raise HTTPException(status_code=400, detail="文件大小不能超过 10MB")
    chunks = await knowledge_service.upload_pdf(file.filename or "未命名.pdf", pdf_bytes)
    return {"file_name": file.filename, "chunks": chunks}
