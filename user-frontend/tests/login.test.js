/**
 * 登录页与路由守卫测试（M4.1，对应原型第 1 页）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import Login from '../src/pages/Login.vue'
import { session, clearSession, isLoggedIn } from '../src/auth.js'

const USERS = [
  { id: 'user_001', name: '李明', learner_identity: '职场人', enrollment_count: 3 },
  { id: 'user_002', name: '王芳', learner_identity: '在校生', enrollment_count: 1 },
]

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: Login },
      { path: '/courses', component: { template: '<div>courses</div>' } },
    ],
  })
}

beforeEach(() => {
  localStorage.clear()
  clearSession()
})

describe('Login', () => {
  it('列出演示学员并默认选中第一个；点击进入后保存 token 并跳课程列表', async () => {
    const f = vi.fn(async (url) => {
      if (url.endsWith('/demo/users')) return { status: 200, ok: true, json: async () => USERS }
      return {
        status: 200,
        ok: true,
        json: async () => ({ access_token: 'JWT', principal: { user_id: 'user_001', role: 'user' }, display_name: '李明' }),
      }
    })
    vi.stubGlobal('fetch', f)
    const router = makeRouter()
    router.push('/')
    await router.isReady()
    const w = mount(Login, { global: { plugins: [router] } })
    await flushPromises()
    expect(w.text()).toContain('李明')
    expect(w.text()).toContain('3 个班次')

    await w.get('[data-testid=enter]').trigger('click')
    await flushPromises()
    // 登录请求的 body 必须带 role=user
    const loginCall = f.mock.calls.find(([u]) => u.endsWith('/auth/demo-token'))
    expect(JSON.parse(loginCall[1].body)).toEqual({ user_id: 'user_001', role: 'user' })
    expect(session.token).toBe('JWT')
    expect(isLoggedIn()).toBe(true)
    expect(router.currentRoute.value.path).toBe('/courses')
  })

  it('选择第二个学员', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ status: 200, ok: true, json: async () => USERS })))
    const router = makeRouter()
    const w = mount(Login, { global: { plugins: [router] } })
    await flushPromises()
    await w.get('[data-testid=user-user_002]').trigger('click')
    expect(w.get('[data-testid=user-user_002]').classes()).toContain('on')
  })

  it('后端不可用时显示错误提示', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('x')))
    const w = mount(Login, { global: { plugins: [makeRouter()] } })
    await flushPromises()
    expect(w.text()).toContain('无法连接服务器')
  })
})
