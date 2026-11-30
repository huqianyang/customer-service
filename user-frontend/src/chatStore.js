/**
 * 聊天状态与实时连接（学员端），对应原型第 9 页和 SPEC-02 §2.1 / §2.4。
 *
 * 职责：
 *  1. 打开聊天窗口时拉历史（GET /chat/history），建立 WebSocket（WS /api/v1/realtime）接收 AI / 人工客服的消息；
 *  2. 发送文字消息和"点选卡片"对象消息（POST /chat/messages，204）；
 *  3. 断线 3 秒后自动重连，重连成功后再拉一次历史补齐漏掉的消息，并按 message_id 去重（SPEC-02 §2.4）。
 *
 * 几个关键约定：
 *  - 服务端不会把学员自己发的消息再推回学员（推送规则表），所以发送时本地先显示（乐观更新），
 *    之后历史接口返回同一个 message_id，会用服务端版本替换本地版本，不会重复。
 *  - 消息顺序以"到达顺序 / 服务端历史顺序"为准，不按客户端时间排序，避免本机时钟与服务器不一致导致错序。
 *  - 刷新页面后历史完整、无重复（验收清单最后一项）：历史是服务端权威版本，WebSocket 补充的消息按 id 去重。
 */
import { reactive } from 'vue'
import { fetchChatHistory, sendChatMessage, uuid, CUSTOMER_URL } from './api.js'
import { session } from './auth.js'

/** 重连间隔（毫秒），SPEC-02 §2.4 规定 3s。 */
export const RECONNECT_MS = 3000

/** 会话模式 → 展示文案与标签颜色（原型第 9 页标注 1）。CLOSED 表示旧会话已超时关闭，下一条消息会自动新开会话，对学员仍显示 AI 服务。 */
export const MODE_LABELS = {
  AI: { text: 'AI 服务中', tone: '' },
  QUEUED: { text: '排队中，请稍候', tone: 'warn' },
  HUMAN: { text: '人工服务中', tone: 'warn' },
  CLOSED: { text: 'AI 服务中', tone: '' },
}

/** 全局聊天状态：组件直接读取即可（reactive 有响应性）。 */
export const chat = reactive({
  open: false, // 浮窗是否展开
  messages: [], // 消息列表，元素见 normalize()
  mode: 'AI', // 会话模式 AI / QUEUED / HUMAN / CLOSED
  conversationId: '',
  connected: false, // WebSocket 是否已连通
  waitingAI: false, // 学员刚发完消息、AI 还没回复：显示"正在输入…"
  unread: 0, // 窗口收起时收到的新回复条数，浮窗按钮上显示数字
  error: '',
})

let ws = null // 当前 WebSocket
let wantConnected = false // 是否应该保持连接（退出登录 / 关闭后为 false，不再重连）
let reconnectTimer = null

/**
 * 把服务端消息（历史接口或 WebSocket）统一成前端结构。
 * @param {object} m 服务端消息：message_id / role / message_type 或 type / content / created_at
 */
export function normalize(m) {
  return {
    message_id: m.message_id,
    role: m.role, // USER / AI / HUMAN
    type: m.message_type || m.type || 'text',
    content: m.content || {},
    created_at: m.created_at,
    failed: false,
  }
}

/**
 * 用服务端历史（权威）合并本地消息。
 * 规则：以服务端历史为准，保持其顺序；本地独有且未失败的消息（刚发出、服务端还没落库返回的）追加在后面。
 * @param {Array} server 历史接口返回的 messages
 * @param {Array} local 当前本地消息
 */
export function mergeHistory(server, local) {
  const serverMsgs = server.map(normalize)
  const ids = new Set(serverMsgs.map((m) => m.message_id))
  return [...serverMsgs, ...local.filter((m) => !ids.has(m.message_id))]
}

/** 追加一条消息，已存在（同 message_id）则忽略——WebSocket 重复推送 / 与历史重叠时去重。 */
export function addMessage(msg) {
  if (chat.messages.some((m) => m.message_id === msg.message_id)) return
  chat.messages.push(msg)
}

/** 拉取历史并合并；失败只记录错误，不影响已有消息。 */
export async function loadHistory() {
  try {
    const h = await fetchChatHistory()
    chat.conversationId = h.conversation_id
    chat.mode = h.conversation_mode
    chat.messages = mergeHistory(h.messages, chat.messages)
    // 历史里最后一条如果是学员自己的，说明 AI 还在处理（刷新页面后仍显示"正在输入"）
    const last = chat.messages.at(-1)
    chat.waitingAI = chat.mode === 'AI' && last?.role === 'USER' && !last.failed
    chat.error = ''
  } catch (e) {
    chat.error = e.message
  }
}

/**
 * 把 customer-service 的地址换成 ws(s) 地址。
 * - 本地开发：CUSTOMER_URL 是完整地址（如 http://127.0.0.1:8000），直接把 http 换成 ws；
 * - 生产同源部署：CUSTOMER_URL 是相对前缀（如 /customer 或空串），拼在 window.location.origin 后面再换协议。
 */
export function wsUrl(base = CUSTOMER_URL) {
  const full = base.startsWith('http') ? base : window.location.origin + base
  return full.replace(/^http/, 'ws') + '/api/v1/realtime'
}

/** 处理 WebSocket 推来的一个事件（SPEC-02 §2.4 事件格式）。 */
export function handleEvent(ev) {
  if (ev.event_type === 'connected') {
    // 刚连上（含断线重连）：补一次历史，防止断线期间漏消息
    loadHistory()
    return
  }
  if (ev.event_type !== 'message') return
  addMessage(normalize(ev))
  if (ev.conversation_mode) chat.mode = ev.conversation_mode
  if (ev.conversation_id) chat.conversationId = ev.conversation_id
  // AI 或人工客服有回复了，不再显示"正在输入"
  if (ev.role === 'AI' || ev.role === 'HUMAN') {
    chat.waitingAI = false
    if (!chat.open) chat.unread++
  }
}

/** 建立 WebSocket：连上后第一帧必须发 {"token": JWT} 完成鉴权，鉴权失败服务端以 1008 关闭。 */
function connect() {
  if (!wantConnected || !session.token) return
  ws = new WebSocket(wsUrl())
  ws.onopen = () => {
    ws.send(JSON.stringify({ token: session.token }))
    chat.connected = true
  }
  ws.onmessage = (e) => {
    try {
      handleEvent(JSON.parse(e.data))
    } catch {
      // 非 JSON 帧忽略
    }
  }
  ws.onclose = () => {
    chat.connected = false
    ws = null
    // 仍需保持连接就 3 秒后重连（SPEC-02 §2.4）
    if (wantConnected) reconnectTimer = setTimeout(connect, RECONNECT_MS)
  }
  ws.onerror = () => ws?.close()
}

/** 启动聊天：拉历史并建立连接，已启动则什么都不做。登录后的页面一加载就调用，这样窗口收起时也能收到客服消息。 */
export async function startChat() {
  if (wantConnected) return
  wantConnected = true
  await loadHistory()
  connect()
}

/** 展开聊天窗口（必要时先启动），并清零未读数。 */
export async function openChat() {
  chat.open = true
  chat.unread = 0
  await startChat()
}

/** 收起窗口（连接保持，这样后台仍能收到客服消息）。 */
export function closeChat() {
  chat.open = false
}

/** 退出登录时彻底断开并清空状态，避免下一个账号看到上一个账号的消息。 */
export function resetChat() {
  wantConnected = false
  clearTimeout(reconnectTimer)
  ws?.close()
  ws = null
  Object.assign(chat, { open: false, messages: [], mode: 'AI', conversationId: '', connected: false, waitingAI: false, unread: 0, error: '' })
}

/**
 * 发送一条消息（乐观更新）。
 * @param {'text'|'object'} type
 * @param {object} content 文字消息 {text}；对象消息 {object_type, object_id, label}
 * @param {string} [messageId] 重发失败消息时复用原 id，服务端按 id 去重（SPEC-02 §2.1）
 */
async function send(type, content, messageId = uuid()) {
  const existing = chat.messages.find((m) => m.message_id === messageId)
  if (existing) existing.failed = false
  else addMessage({ message_id: messageId, role: 'USER', type, content, created_at: new Date().toISOString(), failed: false })
  chat.error = ''
  // 只有 AI 模式才会有 AI 回复；排队 / 人工模式消息直接给客服，不显示"正在输入"
  chat.waitingAI = chat.mode === 'AI' || chat.mode === 'CLOSED'
  try {
    await sendChatMessage({ message_id: messageId, type, content })
  } catch (e) {
    const m = chat.messages.find((x) => x.message_id === messageId)
    if (m) m.failed = true
    chat.waitingAI = false
    chat.error = e.message
  }
}

/** 发文字消息；空白内容不发。 */
export function sendText(text) {
  const t = text.trim()
  if (!t) return Promise.resolve()
  return send('text', { text: t.slice(0, 2000) })
}

/** 点选候选卡片 / 侧栏班次卡片：以对象消息发送（SPEC-02 §2.1）。 */
export function sendObject(obj) {
  return send('object', { object_type: obj.object_type, object_id: obj.object_id, label: obj.label })
}

/** 重发发送失败的消息。 */
export function resend(msg) {
  return send(msg.type, msg.content, msg.message_id)
}

