/**
 * AI 客服测试（M4.5，原型第 9 页；用户故事 1、2、3、8、9、10 的前端部分）。
 * 用假 WebSocket + 假 fetch 验证：历史加载、实时推送、去重、断线重连、乐观发送、四种回复的渲染与点击。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import ChatWidget from '../src/components/ChatWidget.vue'
import { chat, openChat, resetChat, sendText, sendObject, resend, mergeHistory, handleEvent, wsUrl, RECONNECT_MS } from '../src/chatStore.js'
import { mockFetch, ok, makeRouter } from './helpers.js'
import { saveSession, clearSession } from '../src/auth.js'

/** 假 WebSocket：记录实例和发出的帧，测试里手动触发 open / message / close。 */
class FakeWS {
  static instances = []
  constructor(url) {
    this.url = url
    this.sent = []
    FakeWS.instances.push(this)
  }
  send(d) { this.sent.push(d) }
  close() { this.onclose?.() }
  open() { this.onopen?.() }
  push(obj) { this.onmessage?.({ data: JSON.stringify(obj) }) }
}

const userMsg = (id, text) => ({ message_id: id, conversation_id: 'conv_1', role: 'USER', message_type: 'text', content: { text }, created_at: '2026-11-30T10:00:00+00:00' })
const aiMsg = (id, content) => ({ message_id: id, conversation_id: 'conv_1', role: 'AI', message_type: 'text', content, created_at: '2026-11-30T10:00:05+00:00' })
const history = (messages, mode = 'AI') => ({ conversation_id: 'conv_1', conversation_mode: mode, messages })
const evt = (m, mode = 'AI') => ({ event_type: 'message', conversation_mode: mode, ...m })

const ENROLLS = [
  { cohort_id: 'COHORT_0003', course_name: '通用编程入门班', enroll_status_label: '学习中' },
]

let posts
function setup(histories = [history([])]) {
  posts = []
  let n = 0
  return mockFetch({
    'GET /api/v1/chat/history': () => histories[Math.min(n++, histories.length - 1)],
    'POST /api/v1/chat/messages': (u, init) => { posts.push(JSON.parse(init.body)); return null },
    'GET /api/v1/me/enrollments': ok(ENROLLS),
  })
}

beforeEach(() => {
  FakeWS.instances = []
  vi.stubGlobal('WebSocket', FakeWS)
  resetChat()
  clearSession()
  saveSession({ access_token: 'JWT1', principal: { user_id: 'user_001' }, display_name: '李明' })
})
afterEach(() => {
  vi.useRealTimers()
  resetChat()
})

describe('mergeHistory', () => {
  it('wsUrl 支持完整地址与生产反向代理相对前缀', () => {
    expect(wsUrl('http://127.0.0.1:8000')).toBe('ws://127.0.0.1:8000/api/v1/realtime')
    expect(wsUrl('https://demo.example.com')).toBe('wss://demo.example.com/api/v1/realtime')
    expect(wsUrl('/customer')).toBe(window.location.origin.replace(/^http/, 'ws') + '/customer/api/v1/realtime')
    expect(wsUrl('')).toBe(window.location.origin.replace(/^http/, 'ws') + '/api/v1/realtime')
  })

  it('服务端为准，本地独有消息追加在后，同 id 不重复', () => {
    const local = [{ message_id: 'a', role: 'USER', type: 'text', content: { text: 'local-a' } }, { message_id: 'b', role: 'USER', type: 'text', content: {} }]
    const r = mergeHistory([userMsg('a', 'server-a')], local)
    expect(r.map((m) => m.message_id)).toEqual(['a', 'b'])
    expect(r[0].content.text).toBe('server-a')
  })
})

describe('chatStore 实时连接', () => {
  it('打开窗口：拉历史、连 WebSocket、连上后第一帧发 token；connected 事件触发补拉历史', async () => {
    const f = setup([history([userMsg('m1', '你好')]), history([userMsg('m1', '你好'), aiMsg('m2', { reply_type: 'ANSWER', text: '你好呀' })])])
    await openChat()
    expect(chat.messages).toHaveLength(1)
    expect(chat.open).toBe(true)
    const ws = FakeWS.instances[0]
    expect(ws.url).toBe('ws://127.0.0.1:8000/api/v1/realtime')
    ws.open()
    expect(JSON.parse(ws.sent[0])).toEqual({ token: 'JWT1' })
    ws.push({ event_type: 'connected' })
    await flushPromises()
    expect(chat.messages.map((m) => m.message_id)).toEqual(['m1', 'm2'])
    expect(f.mock.calls.filter(([u]) => u.includes('/chat/history'))).toHaveLength(2)
  })

  it('推送的消息追加显示；重复 message_id 被忽略；会话模式随推送更新', async () => {
    setup()
    await openChat()
    const ws = FakeWS.instances[0]
    ws.open()
    ws.push(evt(aiMsg('m2', { reply_type: 'REQUEST_HANDOFF', text: '已收到你的请求' }), 'QUEUED'))
    ws.push(evt(aiMsg('m2', { reply_type: 'REQUEST_HANDOFF', text: '已收到你的请求' }), 'QUEUED'))
    expect(chat.messages).toHaveLength(1)
    expect(chat.mode).toBe('QUEUED')
    ws.push(evt({ message_id: 'm3', conversation_id: 'conv_1', role: 'HUMAN', content: { text: '客服 agent_001 已经接入' } }, 'HUMAN'))
    expect(chat.mode).toBe('HUMAN')
    expect(chat.messages.at(-1).role).toBe('HUMAN')
  })

  it('断线 3 秒后重连；退出登录（resetChat）后不再重连', async () => {
    setup()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await openChat()
    FakeWS.instances[0].open()
    expect(chat.connected).toBe(true)
    FakeWS.instances[0].close()
    expect(chat.connected).toBe(false)
    vi.advanceTimersByTime(RECONNECT_MS - 1)
    expect(FakeWS.instances).toHaveLength(1)
    vi.advanceTimersByTime(1)
    expect(FakeWS.instances).toHaveLength(2)
    // 再次断线后立刻 reset：定时器被清掉
    FakeWS.instances[1].close()
    resetChat()
    vi.advanceTimersByTime(RECONNECT_MS * 2)
    expect(FakeWS.instances).toHaveLength(2)
  })
})

describe('chatStore 发送', () => {
  it('文字消息：乐观显示、POST 带 message_id / type / content；AI 回复到达后"正在输入"消失', async () => {
    setup()
    await openChat()
    await sendText('  我想退掉通用编程入门班  ')
    expect(posts[0]).toMatchObject({ type: 'text', content: { text: '我想退掉通用编程入门班' } })
    expect(posts[0].message_id).toBeTruthy()
    expect(chat.messages[0].role).toBe('USER')
    expect(chat.waitingAI).toBe(true)
    handleEvent(evt(aiMsg('ai1', { reply_type: 'ANSWER', text: 'ok' })))
    expect(chat.waitingAI).toBe(false)
  })

  it('空白消息不发送', async () => {
    setup()
    await openChat()
    await sendText('   ')
    expect(posts).toHaveLength(0)
  })

  it('用户故事 10：连发 3 条各自独立 id，页面只出现 1 条 AI 回复', async () => {
    setup()
    await openChat()
    await Promise.all([sendText('a'), sendText('b'), sendText('c')])
    expect(new Set(posts.map((p) => p.message_id)).size).toBe(3)
    handleEvent(evt(aiMsg('ai1', { reply_type: 'ANSWER', text: '合并回答' })))
    expect(chat.messages.filter((m) => m.role === 'AI')).toHaveLength(1)
    expect(chat.waitingAI).toBe(false)
  })

  it('发送失败标记 failed，重发复用同一个 message_id（服务端按 id 去重）', async () => {
    const f = setup()
    await openChat()
    let fail = true
    f.mockImplementation(async (url, init = {}) => {
      if (init.method === 'POST') {
        if (fail) throw new TypeError('offline')
        posts.push(JSON.parse(init.body))
        return { status: 204, ok: true, json: async () => null }
      }
      return { status: 200, ok: true, json: async () => history([]) }
    })
    await sendText('hello')
    const m = chat.messages[0]
    expect(m.failed).toBe(true)
    expect(chat.error).toContain('无法连接服务器')
    fail = false
    await resend(m)
    expect(posts).toHaveLength(1)
    expect(posts[0].message_id).toBe(m.message_id)
    expect(chat.messages).toHaveLength(1)
    expect(m.failed).toBe(false)
  })

  it('对象消息：type=object，content 含 object_type / object_id / label', async () => {
    setup()
    await openChat()
    await sendObject({ object_type: 'cohort', object_id: 'COHORT_0003', label: '通用编程入门班 · 学习中', description: 'x' })
    expect(posts[0]).toMatchObject({ type: 'object', content: { object_type: 'cohort', object_id: 'COHORT_0003', label: '通用编程入门班 · 学习中' } })
    expect(posts[0].content.description).toBeUndefined()
  })

  it('刷新页面后历史完整、无重复（用历史接口重建）', async () => {
    setup([history([userMsg('m1', 'q'), aiMsg('m2', { reply_type: 'ANSWER', text: 'a' })])])
    await openChat()
    handleEvent(evt(aiMsg('m2', { reply_type: 'ANSWER', text: 'a' })))
    expect(chat.messages.map((m) => m.message_id)).toEqual(['m1', 'm2'])
  })
})

describe('ChatWidget 渲染（四种回复）', () => {
  async function mountWidget(messages = [], mode = 'AI') {
    setup([history(messages, mode)])
    const router = makeRouter([{ path: '/', component: { template: '<i/>' } }, { path: '/me/orders/:id/refund', component: { template: '<i/>' } }])
    router.push('/')
    await router.isReady()
    const w = mount(ChatWidget, { global: { plugins: [router] } })
    await flushPromises()
    await w.get('[data-testid=fab] button').trigger('click')
    await flushPromises()
    return { w, router }
  }

  it('收起态显示按钮；展开后显示面板与侧栏班次', async () => {
    const { w } = await mountWidget()
    expect(w.find('[data-testid=panel]').exists()).toBe(true)
    expect(w.get('[data-testid=side-cohort]').text()).toContain('COHORT_0003')
    expect(w.get('[data-testid=mode]').text()).toBe('AI 服务中')
  })

  it('ANSWER + page_action：渲染按钮，点击跳转并收起窗口（用户故事 4 的入口）', async () => {
    const { w, router } = await mountWidget([
      userMsg('m1', '我想退掉通用编程入门班'),
      aiMsg('m2', { reply_type: 'ANSWER', text: '可以申请退费', page_action: { label: '申请退费', description: '进入订单页面填写退费申请', href: '/me/orders/ORDER_0002/refund' } }),
    ])
    expect(w.get('[data-testid=page-action]').text()).toContain('申请退费')
    await w.get('[data-testid=page-action]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/me/orders/ORDER_0002/refund')
    expect(chat.open).toBe(false)
  })

  it('page_action 的 href 指向外站时不跳转', async () => {
    const { w, router } = await mountWidget([aiMsg('m2', { reply_type: 'ANSWER', text: 'x', page_action: { label: '外链', description: '', href: 'https://evil.example.com' } })])
    await w.get('[data-testid=page-action]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/')
    expect(chat.open).toBe(true)
  })

  it('CLARIFY：候选卡片点击后以对象消息发送（用户故事 2）', async () => {
    const { w } = await mountWidget([
      aiMsg('m2', { reply_type: 'CLARIFY', text: '你目前有 3 个班次，想查哪一个？', choices: [
        { object_type: 'cohort', object_id: 'COHORT_0003', label: '通用编程入门班', description: '学习中' },
        { object_type: 'cohort', object_id: 'COHORT_0011', label: '雅思冲刺班', description: '学习中' },
      ] }),
    ])
    const choices = w.findAll('[data-testid=choice]')
    expect(choices).toHaveLength(2)
    await choices[0].trigger('click')
    await flushPromises()
    expect(posts[0]).toMatchObject({ type: 'object', content: { object_id: 'COHORT_0003' } })
    expect(w.find('[data-testid=msg-user]').text()).toContain('通用编程入门班')
  })

  it('DECLINE 为纯文本；error 类内容红色显示（用户故事 9）', async () => {
    const { w } = await mountWidget([
      aiMsg('m2', { reply_type: 'DECLINE', text: '这个问题超出了我的服务范围。' }),
      aiMsg('m3', { kind: 'error', text: 'AI 服务不可用，请稍后重试。' }),
    ])
    expect(w.text()).toContain('超出了我的服务范围')
    expect(w.find('[data-testid=page-action]').exists()).toBe(false)
    expect(w.html()).toContain('AI 服务不可用')
  })

  it('转人工：排队中标签与系统提示；人工接入后显示"人工"消息（用户故事 8）', async () => {
    const { w } = await mountWidget([aiMsg('m2', { reply_type: 'REQUEST_HANDOFF', text: '已收到你的请求，正在为你安排学习顾问，请稍候。', handoff_summary: 's' })], 'QUEUED')
    expect(w.get('[data-testid=mode]').text()).toContain('排队中')
    expect(w.find('[data-testid=sys-queued]').exists()).toBe(true)
    handleEvent(evt({ message_id: 'h1', conversation_id: 'conv_1', role: 'HUMAN', content: { text: '客服 agent_001 已经接入，请问有什么可以帮助你。' } }, 'HUMAN'))
    await flushPromises()
    expect(w.get('[data-testid=mode]').text()).toBe('人工服务中')
    expect(w.get('[data-testid=msg-human]').text()).toContain('学习顾问（人工）')
    expect(w.find('[data-testid=sys-human]').exists()).toBe(true)
  })

  it('快捷问题与侧栏班次卡片点击即发送；输入框 Enter 发送并清空', async () => {
    const { w } = await mountWidget()
    await w.findAll('[data-testid=quick]')[1].trigger('click')
    expect(posts[0].content.text).toBe('退费规则')
    await w.get('[data-testid=side-cohort]').trigger('click')
    expect(posts[1]).toMatchObject({ type: 'object', content: { object_id: 'COHORT_0003' } })
    await w.get('[data-testid=input]').setValue('转人工')
    await w.get('[data-testid=input]').trigger('keyup.enter')
    await flushPromises()
    expect(posts[2].content.text).toBe('转人工')
    expect(w.get('[data-testid=input]').element.value).toBe('')
  })

  it('窗口收起时收到回复：按钮显示未读数，展开后清零', async () => {
    const { w } = await mountWidget()
    await w.get('[data-testid=close]').trigger('click')
    handleEvent(evt(aiMsg('m9', { reply_type: 'ANSWER', text: 'hi' })))
    await flushPromises()
    expect(w.get('[data-testid=fab]').text()).toContain('1')
    await w.get('[data-testid=fab] button').trigger('click')
    expect(chat.unread).toBe(0)
  })
})
