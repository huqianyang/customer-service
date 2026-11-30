/**
 * 测试辅助：按"路径 → 响应"表伪造 fetch，让页面测试不依赖后端。
 */
import { vi } from 'vitest'
import { createRouter, createMemoryHistory } from 'vue-router'

/** 业务接口成功响应（ToolResult）。 */
export const ok = (data, code = 'OK', message = 'ok') => ({ success: true, code, message, data, retryable: false })
/** 业务接口失败响应。 */
export const fail = (code, message) => ({ success: false, code, message, data: null, retryable: false })

/**
 * 安装假 fetch。
 * @param {Record<string, any|Function>} table 键为 "METHOD 路径"（路径不含域名和查询串，如 "GET /api/v1/courses"），
 *   值为响应 JSON，或函数 (url, init) => 响应 JSON。找不到的路径返回 404。
 * @returns 假 fetch（vi.fn），可检查 mock.calls
 */
export function mockFetch(table) {
  const f = vi.fn(async (url, init = {}) => {
    const u = new URL(url)
    const key = `${init.method || 'GET'} ${u.pathname}`
    if (!(key in table)) return { status: 404, ok: false, json: async () => ({ detail: 'not found: ' + key }) }
    const v = typeof table[key] === 'function' ? table[key](u, init) : table[key]
    if (v === null) return { status: 204, ok: true, json: async () => null }
    return { status: 200, ok: true, json: async () => v }
  })
  vi.stubGlobal('fetch', f)
  return f
}

/** 建一个内存路由（测试里不操作真实地址栏）。 */
export function makeRouter(routes) {
  return createRouter({ history: createMemoryHistory(), routes })
}
