-- ═══════════════════════════════════════════════════════════════════
-- PostgreSQL 初始化脚本（对应 SPEC-01 §7.1、SPEC-03 开头、开发计划 M0.2）
--
-- 执行时机：compose 里 postgres 容器的【数据卷第一次创建】时自动执行一次，
--          执行身份是超级用户 customer_service（即 POSTGRES_USER）。
--          数据卷已存在时不会再执行；要重新执行需删卷：docker compose down -v（会清空数据！）。
--
-- 三个后端各用一个独立的库，互不共享表：
--   edu                  业务库，edu-service 使用  → 由 compose 的 POSTGRES_DB 自动创建，这里不用建
--   customer_service     对话库，customer-service 使用
--   ai_customer_service  智能体库，ai-service 使用（含知识库向量）
-- ═══════════════════════════════════════════════════════════════════

CREATE DATABASE customer_service;
CREATE DATABASE ai_customer_service;

-- 切换到 ai_customer_service 库（\connect 是 psql 的元命令，不是 SQL 语句）。
-- 扩展是"按库安装"的，必须先连到目标库再 CREATE EXTENSION。
\connect ai_customer_service

-- pgvector：提供 vector 数据类型和向量相似度检索，ai-service 的知识库（M3.7）依赖它。
-- IF NOT EXISTS 让脚本可以安全地重复执行。
CREATE EXTENSION IF NOT EXISTS vector;
