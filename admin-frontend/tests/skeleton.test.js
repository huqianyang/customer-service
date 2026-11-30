/**
 * 管理端骨架测试（M4.6）：接口封装、登录页、路由角色守卫、格式化。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import Login from '../src/pages/Login.vue'
import { request, uploadKnowledge, setUnauthorizedHandler, EDU_URL, AI_URL } from '../src/api.js'
import { session, saveSession, clearSession, homeOf } from '../src/auth.js'
import { routes, guard } from '../src/router.js'
import { dateTime, ago, num, runTone } from '../src/format.js'
import { mockFetch, makeRouter } from './helpers.js'
import { createRouter, createMemoryHistory } from 'vue-router'

beforeEach(() => {
  localStorage.clear()
  clearSession()
  vi.restoreAllMocks()
})

describe('api', () => {
  it('带 Bearer token；409 的 detail 作为错误信息，status 保留', async () => {
    saveSession({ access_token: 'T', principal: { user_id: 'agent_001', role: 'staff' }, display_name: '客服' })
    const f = mockFetch({ 'POST /api/v1/handoffs/h1/accept': { __status: 409, detail: '工单已被接入' } })
    const err = await request('http://x', '/api/v1/handoffs/h1/accept', { method: 'POST' }).catch((e) => e)
    expect(err.status).toBe(409)
    expect(err.message).toBe('工单已被接入')
    expect(f.mock.calls[0][1].headers.Authorization).toBe('Bearer T')
  })

  it('200 空响应体（accept / reply / resolve）按 null 处理，不报错', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ status: 200, ok: true, json: async () => { throw new Error('empty') } })))
    expect(await request('http://x', '/p', { method: 'POST' })).toBeNull()
  })

  it('401 清登录态并回调', async () => {
    saveSession({ access_token: 'T', principal: { user_id: 'admin_001', role: 'admin' }, display_name: '管理员' })
    const h = vi.fn()
    setUnauthorizedHandler(h)
    mockFetch({ 'GET /x': { __status: 401, detail: 'Invalid or expired access token' } })
    await expect(request('http://x', '/x')).rejects.toMatchObject({ status: 401 })
    expect(session.token).toBe('')
    expect(h).toHaveBeenCalled()
  })

  it('上传知识库：FormData 里字段名是 file，且不手动设置 Content-Type', async () => {
    const f = mockFetch({ 'POST /api/v1/knowledge/upload': { file_name: 'a.pdf', chunks: 3 } })
    const file = new File(['%PDF'], 'a.pdf', { type: 'application/pdf' })
    const r = await uploadKnowledge(file)
    expect(r.chunks).toBe(3)
    const [url, init] = f.mock.calls[0]
    expect(url).toBe(AI_URL + '/api/v1/knowledge/upload')
    expect(init.body.get('file').name).toBe('a.pdf')
    expect(init.headers['Content-Type']).toBeUndefined()
  })
})

describe('Login', () => {
  async function doLogin(accountId) {
    const f = mockFetch({
      'POST /api/v1/auth/demo-token': (u, init) => {
        const b = JSON.parse(init.body)
        return { access_token: 'JWT', principal: { user_id: b.user_id, role: b.role }, display_name: '名字' }
      },
    })
    const router = makeRouter([{ path: '/', component: Login }, { path: '/workbench', component: { template: '<i/>' } }, { path: '/monitor', component: { template: '<i/>' } }])
    const w = mount(Login, { global: { plugins: [router] } })
    await w.get(`[data-testid=acc-${accountId}]`).trigger('click')
    await w.get('[data-testid=enter]').trigger('click')
    await flushPromises()
    return { f, router }
  }

  it('顾问账号带 role=staff 登录并进工作台', async () => {
    const { f, router } = await doLogin('agent_001')
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({ user_id: 'agent_001', role: 'staff' })
    expect(f.mock.calls[0][0]).toBe(EDU_URL + '/api/v1/auth/demo-token')
    expect(router.currentRoute.value.path).toBe('/workbench')
    expect(session.role).toBe('staff')
  })

  it('管理员账号带 role=admin 登录并进运行观测', async () => {
    const { router } = await doLogin('admin_001')
    expect(router.currentRoute.value.path).toBe('/monitor')
    expect(session.role).toBe('admin')
  })

  it('登录失败显示错误', async () => {
    mockFetch({ 'POST /api/v1/auth/demo-token': { __status: 403, detail: 'role 不符' } })
    const w = mount(Login, { global: { plugins: [makeRouter([{ path: '/', component: Login }])] } })
    await w.get('[data-testid=enter]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('role 不符')
  })
})

describe('路由角色守卫', () => {
  // 使用 router.js 导出的真实 guard 和真实路由表，只把 history 换成内存版
  async function navigate(path) {
    const router = createRouter({ history: createMemoryHistory(), routes })
    router.beforeEach(guard)
    await router.push(path)
    return router.currentRoute.value.path
  }

  it('未登录访问任何受保护页面 → 登录页', async () => {
    expect(await navigate('/workbench')).toBe('/')
  })
  it('staff 访问工作台放行', async () => {
    saveSession({ access_token: 'T', principal: { user_id: 'agent_001', role: 'staff' }, display_name: 'x' })
    expect(await navigate('/workbench')).toBe('/workbench')
  })
  it('登录页对任何人公开', async () => {
    expect(await navigate('/')).toBe('/')
  })
  it('homeOf', () => {
    expect(homeOf('admin')).toBe('/monitor')
    expect(homeOf('staff')).toBe('/workbench')
  })
})

describe('format', () => {
  it('ago / num / runTone / dateTime', () => {
    const now = new Date('2026-11-30T12:00:00Z').getTime()
    expect(ago('2026-11-30T11:59:50Z', now)).toBe('刚刚')
    expect(ago('2026-11-30T11:50:00Z', now)).toBe('10 分钟前')
    expect(ago('2026-11-30T09:00:00Z', now)).toBe('3 小时前')
    expect(ago('2026-11-27T12:00:00Z', now)).toBe('3 天前')
    expect(num(1280000)).toBe('1,280,000')
    expect(num(null)).toBe('—')
    expect(runTone('ANSWER')).toBe('ok')
    expect(runTone('FAILED')).toBe('bad')
    expect(runTone('DECLINE')).toBe('warn')
    expect(dateTime(null)).toBe('—')
  })
})
