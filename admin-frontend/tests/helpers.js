/**
 * 测试辅助（管理端）：按"方法 路径 → 响应"表伪造 fetch；假 WebSocket；内存路由。
 */
import { vi } from 'vitest'
import { createRouter, createMemoryHistory } from 'vue-router'

/**
 * 安装假 fetch。
 * @param {Record<string, any|Function>} table 键 "METHOD 路径"（不含域名和查询串）；
 *   值为响应 JSON、`null`（204）、函数 (url, init) => JSON，或 {__status: 409, detail: '...'} 表示错误响应。
 */
export function mockFetch(table) {
  const f = vi.fn(async (url, init = {}) => {
    const u = new URL(url)
    const key = `${init.method || 'GET'} ${u.pathname}`
    if (!(key in table)) return { status: 404, ok: false, json: async () => ({ detail: 'not found: ' + key }) }
    const v = typeof table[key] === 'function' ? table[key](u, init) : table[key]
    if (v === null) return { status: 204, ok: true, json: async () => null }
    if (v && v.__status) return { status: v.__status, ok: false, json: async () => ({ detail: v.detail }) }
    return { status: 200, ok: true, json: async () => v }
  })
  vi.stubGlobal('fetch', f)
  return f
}

/** 假 WebSocket：记录实例与发出的帧，测试手动触发 open / message / close。 */
export class FakeWS {
  static instances = []
  constructor(url) {
    this.url = url
    this.sent = []
    FakeWS.instances.push(this)
  }
  send(d) { this.sent.push(d) }
  close() { this.onclose?.() }
  push(obj) { this.onmessage?.({ data: JSON.stringify(obj) }) }
}

export const makeRouter = (routes) => createRouter({ history: createMemoryHistory(), routes })
