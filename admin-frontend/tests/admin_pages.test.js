/**
 * 管理端观测页测试（M4.7，原型第 11–13 页）：
 *  - Monitor：三组指标（customer / ai / edu）并行加载、单个服务挂掉不拖垮其余两组；
 *  - Runs：列表加载、状态筛选、选中看详情与工具调用审计、护栏拦截记录（validation_errors）展示（验收清单第 11 项）；
 *  - Knowledge：已入库知识列表、长内容展开/收起、PDF 上传（含非 PDF 拦截与刷新列表）；
 *  - 角色守卫：staff 访问 /monitor 重定向回 /workbench；admin 访问 /workbench 重定向回 /monitor。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import Monitor from '../src/pages/Monitor.vue'
import Runs from '../src/pages/Runs.vue'
import Knowledge from '../src/pages/Knowledge.vue'
import { routes, guard } from '../src/router.js'
import { saveSession, clearSession } from '../src/auth.js'
import { mockFetch } from './helpers.js'

beforeEach(() => {
  clearSession()
  saveSession({ access_token: 'ADMIN_JWT', principal: { user_id: 'admin_001', role: 'admin' }, display_name: '管理员' })
  vi.restoreAllMocks()
})

describe('Monitor 运行观测（原型第 11 页）', () => {
  it('并行拉取三个服务指标并渲染非空数字', async () => {
    const f = vi.fn(async (url) => {
      if (url.startsWith('http://127.0.0.1:8000')) {
        return { status: 200, ok: true, json: async () => ({ conversations: 120, handoffs: 15, queued: 3, human: 2 }) }
      }
      if (url.startsWith('http://127.0.0.1:8002')) {
        return { status: 200, ok: true, json: async () => ({ agent_runs: 486, average_latency_ms: 3420, input_tokens: 1280000, output_tokens: 96000 }) }
      }
      return { status: 200, ok: true, json: async () => ({ courses: 219, orders: 1342, refund_requests: 87, service_tickets: 64, generated_at: '2026-11-30T10:00:00Z' }) }
    })
    vi.stubGlobal('fetch', f)

    const w = mount(Monitor)
    await flushPromises()
    expect(w.get('[data-testid=kpi-customer]').text()).toContain('120')
    expect(w.get('[data-testid=kpi-customer]').text()).toContain('15')
    expect(w.get('[data-testid=kpi-ai]').text()).toContain('486')
    expect(w.get('[data-testid=kpi-ai]').text()).toContain('3,420 ms')
    expect(w.get('[data-testid=kpi-ai]').text()).toContain('1,280,000')
    expect(w.get('[data-testid=kpi-edu]').text()).toContain('219')
    expect(w.get('[data-testid=kpi-edu]').text()).toContain('1,342')
  })

  it('单个服务失败时只该区域报错，其余两组指标正常展示', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => {
        if (url.startsWith('http://127.0.0.1:8002')) throw new TypeError('down')
        if (url.startsWith('http://127.0.0.1:8000')) {
          return { status: 200, ok: true, json: async () => ({ conversations: 10, handoffs: 1, queued: 0, human: 0 }) }
        }
        return { status: 200, ok: true, json: async () => ({ courses: 219, orders: 8, refund_requests: 4, service_tickets: 5, generated_at: '2026-11-30T10:00:00Z' }) }
      }),
    )

    const w = mount(Monitor)
    await flushPromises()
    expect(w.get('[data-testid=err-ai]').text()).toContain('无法连接服务器')
    expect(w.get('[data-testid=kpi-customer]').text()).toContain('10')
    expect(w.get('[data-testid=kpi-edu]').text()).toContain('219')
  })
})

describe('Runs Run 审计（原型第 12 页）', () => {
  const RUN_LIST = [
    { id: 'trace_1', conversation_id: 'conv_1', state: 'ANSWER', model_name: 'deepseek-chat', latency_ms: 3120, input_tokens: 2310, output_tokens: 186 },
    { id: 'trace_2', conversation_id: 'conv_2', state: 'FAILED', model_name: 'deepseek-chat', latency_ms: 9500, input_tokens: 1200, output_tokens: 90 },
  ]
  const DETAIL_1 = {
    run: {
      id: 'trace_1',
      state: 'ANSWER',
      prompt_version: 'edu-support-v1',
      outcome: { reply_type: 'ANSWER', text: '可以申请退费', page_action: { label: '申请退费', href: '/me/orders/ORDER_0002/refund' } },
      input_tokens: 2310,
      output_tokens: 186,
      validation_errors: [{ attempt: 1, error: '未加载技能前不能调用业务工具' }],
    },
    tool_calls: [
      { tool_call_id: 'tc_1', tool_name: 'load_skill', arguments: { skill_code: 'refund_service' }, latency_ms: 2 },
      { tool_call_id: 'tc_2', tool_name: 'get_order', arguments: { order_id: 'ORDER_0002' }, latency_ms: 31 },
    ],
  }
  const DETAIL_2 = {
    run: {
      id: 'trace_2',
      state: 'FAILED',
      prompt_version: 'edu-support-v1',
      outcome: null,
      input_tokens: 1200,
      output_tokens: 90,
      validation_errors: [{ attempt: 1, error: '订单 ORDER_0003 当前没有可退费的明细' }],
    },
    tool_calls: [],
  }

  it('默认加载第一条详情：展示输出、工具调用和护栏拦截记录（验收清单第 11 项）', async () => {
    mockFetch({
      'GET /api/v1/runs': RUN_LIST,
      'GET /api/v1/runs/trace_1': DETAIL_1,
      'GET /api/v1/runs/trace_2': DETAIL_2,
    })
    const w = mount(Runs)
    await flushPromises()
    expect(w.findAll('[data-testid=run-item]')).toHaveLength(2)
    expect(w.get('[data-testid=validation-errors]').text()).toContain('第 1 次尝试：未加载技能前不能调用业务工具')
    expect(w.get('[data-testid=outcome]').text()).toContain('/me/orders/ORDER_0002/refund')
    const calls = w.findAll('[data-testid=tool-call]')
    expect(calls).toHaveLength(2)
    expect(calls[0].text()).toContain('load_skill')
    expect(calls[1].text()).toContain('ORDER_0002')

    // 切换到 FAILED 记录
    await w.findAll('[data-testid=run-item]')[1].trigger('click')
    await flushPromises()
    expect(w.find('[data-testid=outcome-empty]').exists()).toBe(true)
    expect(w.get('[data-testid=validation-errors]').text()).toContain('ORDER_0003')
  })

  it('按状态标签筛选 Run 列表', async () => {
    mockFetch({ 'GET /api/v1/runs': RUN_LIST, 'GET /api/v1/runs/trace_1': DETAIL_1 })
    const w = mount(Runs)
    await flushPromises()
    await w.get('[data-testid=filter-FAILED]').trigger('click')
    expect(w.findAll('[data-testid=run-item]')).toHaveLength(1)
    expect(w.get('[data-testid=run-item]').text()).toContain('trace_2')
  })
})

describe('Knowledge 知识库（原型第 13 页）', () => {
  const LONG = '第一条 适用范围。'.repeat(25)
  const DOCS = [{ id: 'k1', file_name: '课程退费规则.pdf', content: LONG, created_at: '2026-11-28T10:02:00+08:00' }]

  it('列出已入库文档，支持长内容展开/收起', async () => {
    mockFetch({ 'GET /api/v1/knowledge': DOCS })
    const w = mount(Knowledge)
    await flushPromises()
    expect(w.findAll('[data-testid=knowledge-row]')).toHaveLength(1)
    expect(w.text()).toContain('课程退费规则.pdf')
    expect(w.get('[data-testid=toggle-expand]').text()).toBe('展开')
    await w.get('[data-testid=toggle-expand]').trigger('click')
    expect(w.get('[data-testid=toggle-expand]').text()).toBe('收起')
  })

  it('非 PDF 文件在前端拦截并提示，不发请求', async () => {
    const f = mockFetch({ 'GET /api/v1/knowledge': [] })
    const w = mount(Knowledge)
    await flushPromises()
    const bad = new File(['hello'], 'notes.txt', { type: 'text/plain' })
    await w.get('[data-testid=dropzone]').trigger('drop', { dataTransfer: { files: [bad] } })
    await flushPromises()
    expect(w.get('[data-testid=error]').text()).toContain('仅支持上传 PDF')
    expect(f.mock.calls.some(([, i]) => i?.method === 'POST')).toBe(false)
  })

  it('拖拽 PDF 上传成功，显示入库片段数并刷新列表', async () => {
    let list = []
    mockFetch({
      'GET /api/v1/knowledge': () => list,
      'POST /api/v1/knowledge/upload': () => {
        list = DOCS
        return { file_name: '课程退费规则.pdf', chunks: 4 }
      },
    })
    const w = mount(Knowledge)
    await flushPromises()
    const pdf = new File(['%PDF-1.4'], '课程退费规则.pdf', { type: 'application/pdf' })
    await w.get('[data-testid=dropzone]').trigger('drop', { dataTransfer: { files: [pdf] } })
    await flushPromises()
    expect(w.get('[data-testid=notice]').text()).toContain('共入库 4 个片段')
    expect(w.findAll('[data-testid=knowledge-row]')).toHaveLength(1)
  })
})

describe('角色隔离守卫（M4.7 补齐）', () => {
  async function nav(path) {
    const router = createRouter({ history: createMemoryHistory(), routes })
    router.beforeEach(guard)
    await router.push(path)
    return router.currentRoute.value.path
  }

  it('staff 访问 /monitor /runs /knowledge 一律重定向回 /workbench', async () => {
    saveSession({ access_token: 'T', principal: { user_id: 'agent_001', role: 'staff' }, display_name: '客服' })
    expect(await nav('/monitor')).toBe('/workbench')
    expect(await nav('/runs')).toBe('/workbench')
    expect(await nav('/knowledge')).toBe('/workbench')
  })

  it('admin 访问 /workbench 重定向回 /monitor；访问 /runs /knowledge 放行', async () => {
    saveSession({ access_token: 'T', principal: { user_id: 'admin_001', role: 'admin' }, display_name: '管理员' })
    expect(await nav('/workbench')).toBe('/monitor')
    expect(await nav('/runs')).toBe('/runs')
    expect(await nav('/knowledge')).toBe('/knowledge')
  })
})
