/**
 * 接口封装测试（M4.1）：用假的 fetch 验证请求头、查询参数、ToolResult 解包、401 处理。
 * 不需要启动任何后端。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { request, tool, ApiError, setUnauthorizedHandler, EDU_URL } from '../src/api.js'
import { session, saveSession, clearSession } from '../src/auth.js'

/** 构造一个假的 fetch 响应。 */
function fakeResponse(status, body) {
  return { status, ok: status >= 200 && status < 300, json: async () => body }
}

beforeEach(() => {
  localStorage.clear()
  clearSession()
  vi.restoreAllMocks()
})

describe('request', () => {
  it('已登录时带 Authorization 头；空参数不进查询串', async () => {
    saveSession({ access_token: 'T1', principal: { user_id: 'user_001' }, display_name: '李明' })
    const f = vi.fn().mockResolvedValue(fakeResponse(200, { ok: 1 }))
    vi.stubGlobal('fetch', f)
    await request(EDU_URL, '/x', { params: { query: '编程', category: '', page: undefined } })
    const [url, init] = f.mock.calls[0]
    expect(url).toBe(EDU_URL + '/x?query=%E7%BC%96%E7%A8%8B')
    expect(init.headers.Authorization).toBe('Bearer T1')
  })

  it('204 返回 null', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(fakeResponse(204, null)))
    expect(await request(EDU_URL, '/x', { method: 'POST', body: {} })).toBeNull()
  })

  it('401：清登录态并触发跳转回调，抛 ApiError', async () => {
    saveSession({ access_token: 'T1', principal: { user_id: 'user_001' }, display_name: '李明' })
    const handler = vi.fn()
    setUnauthorizedHandler(handler)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(fakeResponse(401, { detail: 'Invalid or expired access token' })))
    await expect(request(EDU_URL, '/x')).rejects.toMatchObject({ status: 401 })
    expect(session.token).toBe('')
    expect(handler).toHaveBeenCalled()
  })

  it('网络失败抛 NETWORK_ERROR', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('failed')))
    await expect(request(EDU_URL, '/x')).rejects.toMatchObject({ code: 'NETWORK_ERROR' })
  })

  it('422 的 detail 是数组时给出通用提示', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(fakeResponse(422, { detail: [{ msg: 'bad' }] })))
    await expect(request(EDU_URL, '/x')).rejects.toThrow('请求参数不合法')
  })
})

describe('tool（ToolResult 解包）', () => {
  it('success=true 返回 data 与 code', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(fakeResponse(200, { success: true, code: 'ALREADY_EXISTS', message: 'm', data: { a: 1 } })))
    const r = await tool('/x')
    expect(r.data).toEqual({ a: 1 })
    expect(r.code).toBe('ALREADY_EXISTS')
  })

  it('success=false 抛带业务码的 ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(fakeResponse(200, { success: false, code: 'REFUND_NOT_ALLOWED', message: '已退费', data: null })))
    const err = await tool('/x').catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.code).toBe('REFUND_NOT_ALLOWED')
    expect(err.message).toBe('已退费')
  })
})
