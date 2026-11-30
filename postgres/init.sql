-- 首次初始化数据卷时自动执行（以超级用户 customer_service 身份）。
-- 业务库 edu 已由 compose 的 POSTGRES_DB 创建，这里建另外两个库。
CREATE DATABASE customer_service;
CREATE DATABASE ai_customer_service;

-- ai-service 的知识库向量检索需要 pgvector
\connect ai_customer_service
CREATE EXTENSION IF NOT EXISTS vector;
