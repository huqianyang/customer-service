/**
 * 接口封装（学员端）：所有对 edu-service（:8001）和 customer-service（:8000）的 HTTP 调用都在这里。
 *
 * 为什么集中放在一个文件：页面组件只关心"调哪个业务接口"，不用重复写 fetch、请求头、错误处理。
 * 约定见 SPEC-02 §0：
 *  - 除登录相关接口外都要带 `Authorization: Bearer <JWT>`；
 *  - edu-service 业务接口一律 HTTP 200 + ToolResult（success / code / message / data），
 *    业务失败看 success=false，不看 HTTP 状态码；
 *  - 写接口带 `Idempotency-Key`，同一个 key 重复提交只会生效一次；
 *  - 401 表示 token 过期或缺失，这里统一清掉登录态并跳回登录页。
 * 没有使用 axios 等库（SPEC-01 §3：原生 fetch，无 UI 库）。
 */
import { session, clearSession } from './auth.js'

/**
 * 两个后端的地址。用 `??` 而不是 `||`：部署时可以把变量设成空字符串，表示"同源相对路径"（走 nginx 反向代理）。
 */
export const EDU_URL = import.meta.env.VITE_EDU_SERVICE_URL ?? 'http://127.0.0.1:8001'
export const CUSTOMER_URL = import.meta.env.VITE_CUSTOMER_SERVICE_URL ?? 'http://127.0.0.1:8000'

/**
 * 接口调用失败时抛出的错误。
 * 属性：message 给人看的说明；status HTTP 状态码（业务失败时为 200）；code 业务码（如 REFUND_NOT_ALLOWED）。
 */
export class ApiError extends Error {
  constructor(message, { status = 0, code = '', data = null } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.data = data
  }
}

/** 401 时的回调：由 router.js 注册，用来跳转登录页（避免 api.js 反向依赖路由）。 */
let onUnauthorized = () => {}
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn
}

/**
 * 底层请求函数。
 * @param {string} base 服务地址（EDU_URL 或 CUSTOMER_URL）
 * @param {string} path 路径，如 `/api/v1/courses`
 * @param {object} opts method / params（查询参数，空值自动忽略）/ body（对象，自动转 JSON）/ headers / auth（默认 true）
 * @returns {Promise<any>} 解析后的 JSON；204 返回 null
 * @throws {ApiError} HTTP 非 2xx（detail 作为 message）
 */
export async function request(base, path, opts = {}) {
  const { method = 'GET', params, body, headers = {}, auth = true } = opts

  // 拼查询字符串：跳过 undefined / null / 空串，避免 `?query=` 这类无意义参数
  let url = base + path
  if (params) {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.append(k, v)
    }
    const s = qs.toString()
    if (s) url += '?' + s
  }

  const h = { ...headers }
  if (body !== undefined) h['Content-Type'] = 'application/json'
  if (auth && session.token) h['Authorization'] = `Bearer ${session.token}`

  let res
  try {
    res = await fetch(url, { method, headers: h, body: body !== undefined ? JSON.stringify(body) : undefined })
  } catch {
    // fetch 只有网络层失败（服务没启动、跨域被拒）才会 reject
    throw new ApiError('无法连接服务器，请检查服务是否已启动', { status: 0, code: 'NETWORK_ERROR' })
  }

  if (res.status === 204) return null

  let json = null
  try {
    json = await res.json()
  } catch {
    // 响应体不是 JSON（如网关 502 页面），下面按状态码报错
  }

  if (!res.ok) {
    if (res.status === 401 && auth) {
      clearSession()
      onUnauthorized()
    }
    // FastAPI 的错误体是 {"detail": "..."}；422 校验错误的 detail 是数组，这里统一转成字符串
    let msg = json?.detail ?? json?.message ?? `请求失败（HTTP ${res.status}）`
    if (typeof msg !== 'string') msg = '请求参数不合法'
    throw new ApiError(msg, { status: res.status, code: json?.code ?? '' })
  }
  return json
}

/**
 * 调 edu-service 业务接口并解开 ToolResult（SPEC-02 §0.2）。
 * @returns {Promise<{data:any, code:string, message:string}>} success=true 时的结果（含 ALREADY_EXISTS 这类"成功但有提示"的码）
 * @throws {ApiError} success=false 时抛出，code 为业务码，message 为服务端给的中文说明
 */
export async function tool(path, opts = {}) {
  const r = await request(EDU_URL, '/api/v1' + path, opts)
  if (!r.success) throw new ApiError(r.message || '操作失败', { status: 200, code: r.code, data: r.data })
  return { data: r.data, code: r.code, message: r.message }
}

/** 只要 data 的简写。 */
async function toolData(path, opts) {
  return (await tool(path, opts)).data
}

// ---------------------------------------------------------------- 认证与演示（SPEC-02 §1.1）

/** 演示学员列表（公开接口，返回普通数组）。 */
export const fetchDemoUsers = () => request(EDU_URL, '/api/v1/demo/users', { auth: false })

/** 演示登录换 JWT（公开接口）。 */
export const demoLogin = (userId) =>
  request(EDU_URL, '/api/v1/auth/demo-token', { method: 'POST', body: { user_id: userId, role: 'user' }, auth: false })

// ---------------------------------------------------------------- 课程（SPEC-02 §1.2）

export const searchCourses = (params) => toolData('/courses', { params })
export const getCourse = (id) => toolData(`/courses/${encodeURIComponent(id)}`)
export const listCohorts = (courseId) => toolData(`/courses/${encodeURIComponent(courseId)}/cohorts`)

// ---------------------------------------------------------------- 我的学习（SPEC-02 §1.3）

export const getLearningSummary = () => toolData('/me/learning-summary')
export const listEnrollments = () => toolData('/me/enrollments')
export const getEnrollment = (cohortId) => toolData(`/me/enrollments/${encodeURIComponent(cohortId)}`)
export const getProgress = (cohortId) => toolData(`/me/enrollments/${encodeURIComponent(cohortId)}/progress`)
export const listHomeworks = (cohortId) => toolData('/me/homeworks', { params: { cohort_id: cohortId } })
export const listExams = (cohortId) => toolData('/me/exams', { params: { cohort_id: cohortId } })
export const listVideoHistory = (cohortId) => toolData('/me/video-history', { params: { cohort_id: cohortId } })

// ---------------------------------------------------------------- 订单与退费（SPEC-02 §1.4、§1.5）

export const listOrders = () => toolData('/orders')
export const getOrder = (id) => toolData(`/orders/${encodeURIComponent(id)}`)
export const listPayments = (id) => toolData(`/orders/${encodeURIComponent(id)}/payments`)

/** 取消订单（幂等写接口）。返回完整 ToolResult 结果，页面据 code 区分 OK / ALREADY_CANCELLED。 */
export const cancelOrder = (id, idemKey) =>
  tool(`/orders/${encodeURIComponent(id)}/cancel`, { method: 'POST', headers: { 'Idempotency-Key': idemKey } })

export const getRefundQuote = (itemId) => toolData(`/order-items/${encodeURIComponent(itemId)}/refund-quote`)

/** 提交退费申请（幂等写接口）。apply_amount 由服务端计算，这里不传（SPEC-02 §1.5）。 */
export const submitRefund = (itemId, body, idemKey) =>
  tool(`/order-items/${encodeURIComponent(itemId)}/refund-requests`, {
    method: 'POST',
    body,
    headers: { 'Idempotency-Key': idemKey },
  })

export const listRefunds = (orderId) => toolData('/refund-requests', { params: { order_id: orderId } })

// ---------------------------------------------------------------- 工单（SPEC-02 §1.6）

export const listTickets = () => toolData('/service-tickets')

// ---------------------------------------------------------------- 聊天（customer-service，SPEC-02 §2.1）

export const fetchChatHistory = () => request(CUSTOMER_URL, '/api/v1/chat/history')

/** 发送聊天消息（204 无返回体）。message 形如 {message_id, type, content}。 */
export const sendChatMessage = (message) =>
  request(CUSTOMER_URL, '/api/v1/chat/messages', { method: 'POST', body: message })

/** 生成幂等键 / 消息 ID：优先用浏览器自带 randomUUID，不支持时（非 https 的旧环境）退化为随机串。 */
export function uuid() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16)
  })
}
