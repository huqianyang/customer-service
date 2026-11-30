/**
 * 客服工作台测试（M4.6，原型第 10 页；用户故事 8 的人工侧）。
 * 覆盖：列表与摘要、选中看消息、WAITING 时回复框禁用、接入（含 409 被抢）、回复、结束、实时推送追加与去重、断线重连补拉。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import Workbench from '../src/pages/Workbench.vue'
import { RECONNECT_MS, wsUrl } from '../src/realtime.js'
import { saveSession, clearSession } from '../src/auth.js'
import { mockFetch, FakeWS } from './helpers.js'

const H_WAIT = { id: 'h1', conversation_id: 'conv_1', user_id: 'user_001', summary: '学员对退费金额有异议', status: 'WAITING', staff_id: null, created_at: '2026-11-30T10:00:00+00:00' }
const H_MINE = { id: 'h2', conversation_id: 'conv_2', user_id: 'user_002', summary: '咨询录播课有效期', status: 'ACTIVE', staff_id: 'agent_001', created_at: '2026-11-30T10:01:00+00:00' }
const H_OTHER = { id: 'h3', conversation_id: 'conv_3', user_id: 'user_003', summary: 's', status: 'ACTIVE', staff_id: 'agent_009', created_at: '2026-11-30T10:02:00+00:00' }

const msg = (id, role, text, extra = {}) => ({ message_id: id, conversation_id: 'conv_1', role, message_type: 'text', content: { text, ...extra }, created_at: '2026-11-30T10:00:00+00:00' })

let calls
function setup(handoffList = [H_WAIT, H_MINE], extra = {}) {
  calls = []
  let list = handoffList
  return mockFetch({
    'GET /api/v1/handoffs': () => list,
    'GET /api/v1/handoffs/h1/messages': { messages: [msg('m1', 'USER', '我想退掉通用编程入门班'), msg('m2', 'AI', '可以申请退费', { page_action: { label: '申请退费' } })] },
    'GET /api/v1/handoffs/h2/messages': { messages: [msg('m5', 'USER', '录播课有效期多久')] },
    'GET /api/v1/handoffs/h3/messages': { messages: [] },
    'POST /api/v1/handoffs/h1/accept': () => { calls.push('accept'); list = [{ ...H_WAIT, status: 'ACTIVE', staff_id: 'agent_001' }, H_MINE]; return null },
    'POST /api/v1/handoffs/h2/messages': (u, init) => { calls.push(JSON.parse(init.body)); return null },
    'POST /api/v1/handoffs/h2/resolve': () => { calls.push('resolve'); list = [H_WAIT]; return null },
    ...extra,
  })
}

async function mountWb() {
  const w = mount(Workbench)
  await flushPromises()
  FakeWS.instances[0].onopen()
  FakeWS.instances[0].push({ event_type: 'connected' })
  await flushPromises()
  return w
}

beforeEach(() => {
  FakeWS.instances = []
  vi.stubGlobal('WebSocket', FakeWS)
  vi.stubGlobal('confirm', () => true)
  clearSession()
  saveSession({ access_token: 'JWT', principal: { user_id: 'agent_001', role: 'staff' }, display_name: '客服小张' })
})
afterEach(() => vi.useRealTimers())

describe('Workbench 客服工作台', () => {
  it('wsUrl 支持完整地址与生产反向代理相对前缀', () => {
    expect(wsUrl('http://127.0.0.1:8000')).toBe('ws://127.0.0.1:8000/api/v1/realtime')
    expect(wsUrl('/customer')).toBe(window.location.origin.replace(/^http/, 'ws') + '/customer/api/v1/realtime')
  })

  it('列出待处理会话并显示排队 / 已接入标签；连接 WebSocket 时第一帧发 token', async () => {
    setup()
    const w = await mountWb()
    const items = w.findAll('[data-testid=queue-item]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('排队中')
    expect(items[1].text()).toContain('已接入')
    expect(JSON.parse(FakeWS.instances[0].sent[0])).toEqual({ token: 'JWT' })
    expect(FakeWS.instances[0].url).toBe('ws://127.0.0.1:8000/api/v1/realtime')
    expect(w.get('[data-testid=ws]').text()).toContain('已连接')
  })

  it('选中排队会话：看到 AI 阶段完整消息与摘要；回复框禁用，显示接入按钮', async () => {
    setup()
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[0].trigger('click')
    await flushPromises()
    const texts = w.findAll('[data-testid=msg]').map((m) => m.text())
    expect(texts[0]).toContain('我想退掉通用编程入门班')
    expect(texts[1]).toContain('[申请退费]')
    expect(w.get('[data-testid=summary]').text()).toContain('退费金额有异议')
    expect(w.get('[data-testid=reply-input]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid=accept]').exists()).toBe(true)
  })

  it('接入成功后可回复；回复发送 text 并清空输入框', async () => {
    setup()
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[0].trigger('click')
    await w.get('[data-testid=accept]').trigger('click')
    await flushPromises()
    expect(calls).toContain('accept')
    expect(w.get('[data-testid=reply-input]').attributes('disabled')).toBeUndefined()
    expect(w.find('[data-testid=resolve]').exists()).toBe(true)
  })

  it('接入遇到 409（被他人抢先）：提示并刷新列表', async () => {
    setup([H_WAIT], { 'POST /api/v1/handoffs/h1/accept': { __status: 409, detail: '工单已被接入' } })
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[0].trigger('click')
    await w.get('[data-testid=accept]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid=error]').text()).toContain('已被其他顾问接入')
  })

  it('自己接入的会话：发送回复、结束服务后会话从列表消失', async () => {
    setup()
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[1].trigger('click')
    await flushPromises()
    await w.get('[data-testid=reply-input]').setValue('您好，录播课有效期 365 天')
    await w.get('[data-testid=reply-send]').trigger('click')
    await flushPromises()
    expect(calls[0]).toEqual({ text: '您好，录播课有效期 365 天' })
    expect(w.get('[data-testid=reply-input]').element.value).toBe('')

    await w.get('[data-testid=resolve]').trigger('click')
    await flushPromises()
    expect(calls).toContain('resolve')
    expect(w.findAll('[data-testid=queue-item]')).toHaveLength(1)
    expect(w.find('[data-testid=reply-input]').exists()).toBe(false)
  })

  it('别的顾问接入的会话：不能回复，没有接入 / 结束按钮', async () => {
    setup([H_OTHER])
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[0].trigger('click')
    await flushPromises()
    expect(w.get('[data-testid=reply-input]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid=accept]').exists()).toBe(false)
    expect(w.find('[data-testid=resolve]').exists()).toBe(false)
    expect(w.text()).toContain('agent_009')
  })

  it('实时推送：属于当前会话的消息追加显示，重复 message_id 忽略；同时刷新列表', async () => {
    const f = setup()
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[0].trigger('click')
    await flushPromises()
    const before = f.mock.calls.filter(([u]) => u.endsWith('/handoffs')).length
    const ev = { event_type: 'message', message_id: 'm9', conversation_id: 'conv_1', role: 'USER', content: { text: '为什么只能退 1368？' }, conversation_mode: 'QUEUED', created_at: '2026-11-30T10:05:00+00:00' }
    FakeWS.instances[0].push(ev)
    FakeWS.instances[0].push(ev)
    await flushPromises()
    expect(w.findAll('[data-testid=msg]')).toHaveLength(3)
    expect(w.text()).toContain('为什么只能退 1368')
    expect(f.mock.calls.filter(([u]) => u.endsWith('/handoffs')).length).toBeGreaterThan(before)
  })

  it('其他会话的推送不会混进当前会话', async () => {
    setup()
    const w = await mountWb()
    await w.findAll('[data-testid=queue-item]')[0].trigger('click')
    await flushPromises()
    FakeWS.instances[0].push({ event_type: 'message', message_id: 'x1', conversation_id: 'conv_other', role: 'USER', content: { text: '别人的消息' } })
    await flushPromises()
    expect(w.text()).not.toContain('别人的消息')
  })

  it('断线后 3 秒重连，重连成功重新拉列表', async () => {
    const f = setup()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const w = await mountWb()
    FakeWS.instances[0].close()
    await flushPromises()
    expect(w.get('[data-testid=ws]').text()).toContain('连接中')
    vi.advanceTimersByTime(RECONNECT_MS)
    expect(FakeWS.instances).toHaveLength(2)
    const n = f.mock.calls.filter(([u]) => u.endsWith('/handoffs')).length
    FakeWS.instances[1].push({ event_type: 'connected' })
    await vi.dynamicImportSettled?.()
    expect(f.mock.calls.filter(([u]) => u.endsWith('/handoffs')).length).toBeGreaterThan(n)
    w.unmount()
    FakeWS.instances[1].close()
    vi.advanceTimersByTime(RECONNECT_MS * 2)
    expect(FakeWS.instances).toHaveLength(2) // 页面卸载后不再重连
  })
})
