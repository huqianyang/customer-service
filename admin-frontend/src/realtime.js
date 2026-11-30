/**
 * 实时连接（管理端工作台）：订阅 customer-service 的 WebSocket，顾问频道 `staff`（SPEC-02 §2.4）。
 *
 * 连接流程：connect → 第一帧发 {"token": JWT} → 收到 {"event_type":"connected"} 视为就绪。
 * 断线 3 秒自动重连；每次（重新）连上都会回调 onConnected，调用方据此重新拉列表补齐漏掉的事件。
 * admin 角色服务端会以 1008 拒绝连接，所以只有 staff 才应该调用本模块。
 */
import { session } from './auth.js'
import { CUSTOMER_URL } from './api.js'

/** 重连间隔（毫秒），SPEC-02 §2.4。 */
export const RECONNECT_MS = 3000

/**
 * http(s) 地址换成 ws(s)：
 * - 本地开发：CUSTOMER_URL 是完整地址（http://127.0.0.1:8000）；
 * - 生产同源部署：CUSTOMER_URL 是相对前缀（如 /customer 或空串），拼在 window.location.origin 后面。
 */
export function wsUrl(base = CUSTOMER_URL) {
  const full = base.startsWith('http') ? base : window.location.origin + base
  return full.replace(/^http/, 'ws') + '/api/v1/realtime'
}

/**
 * 建立并保持实时连接。
 * @param {object} handlers onMessage(event)：每个 message 事件；onConnected()：每次就绪；onStatus(bool)：连接状态变化
 * @returns {() => void} 停止函数：关闭连接并不再重连（页面离开时调用）
 */
export function startRealtime({ onMessage, onConnected, onStatus }) {
  let ws = null
  let stopped = false
  let timer = null

  function connect() {
    if (stopped || !session.token) return
    ws = new WebSocket(wsUrl())
    ws.onopen = () => ws.send(JSON.stringify({ token: session.token }))
    ws.onmessage = (e) => {
      let ev
      try {
        ev = JSON.parse(e.data)
      } catch {
        return
      }
      if (ev.event_type === 'connected') {
        onStatus?.(true)
        onConnected?.()
      } else if (ev.event_type === 'message') {
        onMessage?.(ev)
      }
    }
    ws.onclose = () => {
      onStatus?.(false)
      ws = null
      if (!stopped) timer = setTimeout(connect, RECONNECT_MS)
    }
    ws.onerror = () => ws?.close()
  }

  connect()
  return () => {
    stopped = true
    clearTimeout(timer)
    ws?.close()
  }
}
