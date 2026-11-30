/**
 * 接口封装（管理端）：对 edu-service（:8001）、customer-service（:8000）、ai-service（:8002）的 HTTP 调用。
 *
 * 与学员端 api.js 的区别：
 *  - 多一个 AI_URL（运行观测、Run 审计、知识库都在 ai-service，仅 admin 可访问，SPEC-01 §5.2）；
 *  - customer-service / ai-service / admin 汇总接口返回的是普通 JSON，不是 ToolResult，所以不需要"解包"；
 *  - 支持 multipart 上传（知识库上传 PDF）：body 是 FormData 时不能手动设 Content-Type，
 *    浏览器会自动带上带 boundary 的 multipart 头。
 * 401 → 清登录态并回登录页；409（如工单已被别人接入）的 detail 会作为 ApiError.message 抛出。
 */
import { session, clearSession } from './auth.js'

/** 三个后端地址；`??` 允许部署时设成空串走同源反向代理。 */
export const EDU_URL = import.meta.env.VITE_EDU_SERVICE_URL ?? 'http://127.0.0.1:8001'
export const CUSTOMER_URL = import.meta.env.VITE_CUSTOMER_SERVICE_URL ?? 'http://127.0.0.1:8000'
export const AI_URL = import.meta.env.VITE_AI_SERVICE_URL ?? 'http://127.0.0.1:8002'

/** 接口失败：message 给人看；status 为 HTTP 状态码（409 表示冲突，如被他人抢先接入）。 */
export class ApiError extends Error {
  constructor(message, { status = 0, code = '' } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

let onUnauthorized = () => {}
/** 由 router.js 注册：401 时跳转登录页。 */
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn
}

/**
 * 底层请求。
 * @param {string} base 服务地址
 * @param {string} path 路径
 * @param {object} opts method / params / body（对象转 JSON；FormData 原样发送）/ auth（默认 true）
 * @returns {Promise<any>} JSON；204 或空响应体返回 null
 */
export async function request(base, path, opts = {}) {
  const { method = 'GET', params, body, auth = true } = opts

  let url = base + path
  if (params) {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.append(k, v)
    }
    const s = qs.toString()
    if (s) url += '?' + s
  }

  const headers = {}
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData
  if (body !== undefined && !isForm) headers['Content-Type'] = 'application/json'
  if (auth && session.token) headers['Authorization'] = `Bearer ${session.token}`

  let res
  try {
    res = await fetch(url, { method, headers, body: body === undefined ? undefined : isForm ? body : JSON.stringify(body) })
  } catch {
    throw new ApiError('无法连接服务器，请检查服务是否已启动', { code: 'NETWORK_ERROR' })
  }

  // 204 无内容；customer-service 的 accept / reply / resolve 返回 200 空体，这里一并兼容
  let json = null
  if (res.status !== 204) {
    try {
      json = await res.json()
    } catch {
      // 空体或非 JSON
    }
  }

  if (!res.ok) {
    if (res.status === 401 && auth) {
      clearSession()
      onUnauthorized()
    }
    let msg = json?.detail ?? json?.message ?? `请求失败（HTTP ${res.status}）`
    if (typeof msg !== 'string') msg = '请求参数不合法'
    throw new ApiError(msg, { status: res.status })
  }
  return json
}

// ---------------------------------------------------------------- 登录（edu-service，公开接口）

/** 演示登录：role 必须与账号前缀一致（agent_ → staff，admin_ → admin），否则 403。 */
export const demoLogin = (userId, role) =>
  request(EDU_URL, '/api/v1/auth/demo-token', { method: 'POST', body: { user_id: userId, role }, auth: false })

// ---------------------------------------------------------------- 客服工作台（customer-service，staff，SPEC-02 §2.2）

export const listHandoffs = () => request(CUSTOMER_URL, '/api/v1/handoffs')
export const getHandoffMessages = (id) => request(CUSTOMER_URL, `/api/v1/handoffs/${encodeURIComponent(id)}/messages`)
export const acceptHandoff = (id) => request(CUSTOMER_URL, `/api/v1/handoffs/${encodeURIComponent(id)}/accept`, { method: 'POST' })
export const replyHandoff = (id, text) =>
  request(CUSTOMER_URL, `/api/v1/handoffs/${encodeURIComponent(id)}/messages`, { method: 'POST', body: { text } })
export const resolveHandoff = (id) => request(CUSTOMER_URL, `/api/v1/handoffs/${encodeURIComponent(id)}/resolve`, { method: 'POST' })

// ---------------------------------------------------------------- 运行观测（admin，三个服务各一个指标接口）

export const fetchCustomerMetrics = () => request(CUSTOMER_URL, '/api/v1/admin/metrics')
export const fetchAiMetrics = () => request(AI_URL, '/api/v1/admin/metrics')
export const fetchEduSummary = () => request(EDU_URL, '/api/v1/admin/summary')

// ---------------------------------------------------------------- Run 审计与知识库（ai-service，admin，SPEC-02 §3.2）

export const listRuns = (limit = 50) => request(AI_URL, '/api/v1/runs', { params: { limit } })
export const getRun = (id) => request(AI_URL, `/api/v1/runs/${encodeURIComponent(id)}`)
export const listKnowledge = () => request(AI_URL, '/api/v1/knowledge')

/** 上传知识库 PDF（multipart，字段名 file）。非 PDF 后端返回 400。 */
export function uploadKnowledge(file) {
  const form = new FormData()
  form.append('file', file)
  return request(AI_URL, '/api/v1/knowledge/upload', { method: 'POST', body: form })
}
