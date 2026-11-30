/**
 * 订单与退费页测试（M4.4，原型第 6、7、8 页，用户故事 4、5、6 的页面部分）。
 * 重点：不可退时按钮置灰并写原因；退费幂等键；提交不带金额；成功后跳退费记录区；取消订单幂等。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import Orders from '../src/pages/Orders.vue'
import OrderDetail from '../src/pages/OrderDetail.vue'
import Refund from '../src/pages/Refund.vue'
import Tickets from '../src/pages/Tickets.vue'
import { mockFetch, ok, fail, makeRouter } from './helpers.js'
import { saveSession, clearSession } from '../src/auth.js'

const ITEM_OK = { id: 'ITEM_0021', cohort_id: 'COHORT_0003', course_name: '通用编程入门班', cohort_name: '2026 冬季直播 1 班', item_status: 'paid', item_status_label: '已支付', payable_amount: 2280, refundable: true, refund_block_reason: null }
const ORDER_PAID = { id: 'ORDER_0002', order_status: 'paid', order_status_label: '已支付', total_amount: 2280, created_at: '2026-11-02T10:21:00+08:00', items: [ITEM_OK] }
const ORDER_PENDING = { id: 'ORDER_0007', order_status: 'pending', order_status_label: '待支付', total_amount: 3280, created_at: '2026-11-27T10:00:00+08:00', items: [{ ...ITEM_OK, id: 'ITEM_0070', course_name: '系统编程实战班', item_status: 'pending', refundable: false, refund_block_reason: '订单未支付' }] }
const ORDER_REFUNDED = { id: 'ORDER_0003', order_status: 'refunded', order_status_label: '已退费', total_amount: 1980, created_at: '2026-08-20T10:00:00+08:00', items: [{ ...ITEM_OK, id: 'ITEM_0030', course_name: '数值分析编程班', item_status: 'refunded', item_status_label: '已退费', refundable: false, refund_block_reason: '该明细已退费' }] }
const QUOTE = { item_id: 'ITEM_0021', refundable: true, refund_block_reason: null, apply_amount: 1368, rule: 'started_by_sessions', formula: '2280.00 × 未上课次 12 ÷ 总课次 20' }

beforeEach(() => {
  clearSession()
  saveSession({ access_token: 'T', principal: { user_id: 'user_001' }, display_name: '李明' })
  vi.restoreAllMocks()
})

const stub = { template: '<i/>' }

describe('Orders 订单列表', () => {
  async function mountOrders(extra = {}) {
    const f = mockFetch({ 'GET /api/v1/orders': ok([ORDER_PAID, ORDER_PENDING, ORDER_REFUNDED]), ...extra })
    const router = makeRouter([{ path: '/me/orders', component: Orders }, { path: '/me/orders/:id', component: stub }])
    const w = mount(Orders, { global: { plugins: [router] } })
    await flushPromises()
    return { w, f }
  }

  it('页签筛选：待支付 / 退费', async () => {
    const { w } = await mountOrders()
    expect(w.findAll('tbody tr')).toHaveLength(3)
    await w.get('[data-testid=tab-pending]').trigger('click')
    expect(w.findAll('tbody tr')).toHaveLength(1)
    expect(w.text()).toContain('ORDER_0007')
    await w.get('[data-testid=tab-refund]').trigger('click')
    expect(w.text()).toContain('ORDER_0003')
    expect(w.text()).not.toContain('ORDER_0007')
  })

  it('只有待支付订单有"取消"；取消成功后刷新，带 Idempotency-Key', async () => {
    vi.stubGlobal('confirm', () => true)
    const { w, f } = await mountOrders({ 'POST /api/v1/orders/ORDER_0007/cancel': ok({ ...ORDER_PENDING, order_status: 'cancelled' }) })
    expect(w.findAll('[data-testid=cancel]')).toHaveLength(1)
    await w.get('[data-testid=cancel]').trigger('click')
    await flushPromises()
    const call = f.mock.calls.find(([u]) => u.endsWith('/cancel'))
    expect(call[1].headers['Idempotency-Key']).toBeTruthy()
    expect(w.text()).toContain('已取消')
    // 取消后重新拉了一次列表
    expect(f.mock.calls.filter(([u]) => u.endsWith('/orders'))).toHaveLength(2)
  })

  it('取消失败时显示服务端说明，不刷新', async () => {
    vi.stubGlobal('confirm', () => true)
    const { w } = await mountOrders({ 'POST /api/v1/orders/ORDER_0007/cancel': fail('ORDER_NOT_CANCELLABLE', '订单当前状态为已支付，不能取消') })
    await w.get('[data-testid=cancel]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('不能取消')
  })

  it('取消订单时点"取消确认框"的否：不发请求', async () => {
    vi.stubGlobal('confirm', () => false)
    const { w, f } = await mountOrders()
    await w.get('[data-testid=cancel]').trigger('click')
    expect(f.mock.calls.some(([u]) => u.endsWith('/cancel'))).toBe(false)
  })
})

describe('OrderDetail 订单详情', () => {
  async function mountDetail(order, refunds = []) {
    mockFetch({
      [`GET /api/v1/orders/${order.id}`]: ok(order),
      [`GET /api/v1/orders/${order.id}/payments`]: ok([{ id: 'PAY_0002', order_id: order.id, amount: 2280, channel: 'wechat', channel_label: '微信支付', payment_status: 'success', payment_status_label: '已支付', paid_at: '2026-11-02T10:21:00' }]),
      'GET /api/v1/refund-requests': ok(refunds),
    })
    const router = makeRouter([{ path: '/me/orders/:id', component: OrderDetail }, { path: '/me/orders', component: stub }, { path: '/me/orders/:id/refund', component: stub }])
    router.push(`/me/orders/${order.id}`)
    await router.isReady()
    const w = mount(OrderDetail, { global: { plugins: [router] } })
    await flushPromises()
    return { w, router }
  }

  it('可退订单：按钮可用，点击进入退费页；支付记录与空退费记录', async () => {
    const { w, router } = await mountDetail(ORDER_PAID)
    expect(w.get('[data-testid=apply-refund]').attributes('disabled')).toBeUndefined()
    expect(w.get('[data-testid=payments]').text()).toContain('微信支付')
    expect(w.get('[data-testid=refunds]').text()).toContain('暂无退费申请')
    await w.get('[data-testid=apply-refund]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/me/orders/ORDER_0002/refund')
  })

  it('已退费订单：按钮置灰并显示服务端给的原因（用户故事 5）', async () => {
    const { w } = await mountDetail(ORDER_REFUNDED)
    expect(w.get('[data-testid=apply-refund]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid=block-reason]').text()).toContain('该明细已退费')
  })

  it('显示退费记录（用户故事 6）', async () => {
    const rf = { id: 'RF_0012', order_id: 'ORDER_0002', order_item_id: 'ITEM_0021', course_name: '通用编程入门班', refund_type: 'schedule_conflict', refund_type_label: '时间冲突', reason: '', apply_amount: 1368, refund_status: 'pending', refund_status_label: '待审核', created_at: '2026-11-30T10:00:00' }
    const { w } = await mountDetail(ORDER_PAID, [rf])
    const t = w.get('[data-testid=refund-RF_0012]').text()
    expect(t).toContain('¥1368.00')
    expect(t).toContain('待审核')
  })
})

describe('Refund 申请退费', () => {
  async function mountRefund(table = {}, query = '') {
    const f = mockFetch({
      'GET /api/v1/orders/ORDER_0002': ok(ORDER_PAID),
      'GET /api/v1/order-items/ITEM_0021/refund-quote': ok(QUOTE),
      ...table,
    })
    const router = makeRouter([{ path: '/me/orders/:id/refund', component: Refund }, { path: '/me/orders/:id', component: stub }])
    router.push('/me/orders/ORDER_0002/refund' + query)
    await router.isReady()
    const w = mount(Refund, { global: { plugins: [router] } })
    await flushPromises()
    return { w, f, router }
  }

  it('默认选中可退明细并显示预估金额与公式（与 AI 回答一致的 ¥1368.00）', async () => {
    const { w } = await mountRefund()
    expect(w.get('[data-testid=quote-amount]').text()).toBe('¥1368.00')
    expect(w.get('[data-testid=quote]').text()).toContain('未上课次 12 ÷ 总课次 20')
    expect(w.get('[data-testid=submit]').attributes('disabled')).toBeUndefined()
  })

  it('用户故事 4：提交带幂等键、不带金额；成功后跳订单详情的退费记录区', async () => {
    const { w, f, router } = await mountRefund({
      'POST /api/v1/order-items/ITEM_0021/refund-requests': ok({ refund_request: { id: 'RF_0012' }, ticket: { id: 'TK_0031' } }),
    }, '?type=schedule_conflict')
    // query 预选了"时间冲突"
    expect(w.get('[data-testid=type-schedule_conflict]').classes()).toContain('sel')
    await w.get('[data-testid=reason]').setValue('工作调整没时间上课')
    await w.get('[data-testid=submit]').trigger('click')
    await flushPromises()
    const [, init] = f.mock.calls.find(([u, i]) => i?.method === 'POST')
    expect(init.headers['Idempotency-Key']).toBeTruthy()
    expect(JSON.parse(init.body)).toEqual({ refund_type: 'schedule_conflict', reason: '工作调整没时间上课' })
    expect(router.currentRoute.value.fullPath).toBe('/me/orders/ORDER_0002?section=refunds')
  })

  it('提交失败（REFUND_NOT_ALLOWED）：显示原因并留在本页；重试复用同一个幂等键', async () => {
    const { w, f, router } = await mountRefund({
      'POST /api/v1/order-items/ITEM_0021/refund-requests': fail('REFUND_NOT_ALLOWED', '该明细已有进行中的退费申请'),
    })
    await w.get('[data-testid=submit]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid=error]').text()).toContain('已有进行中')
    expect(router.currentRoute.value.path).toBe('/me/orders/ORDER_0002/refund')
    await w.get('[data-testid=submit]').trigger('click')
    await flushPromises()
    const keys = f.mock.calls.filter(([, i]) => i?.method === 'POST').map(([, i]) => i.headers['Idempotency-Key'])
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBe(keys[1])
  })

  it('无可退明细：显示提示且提交按钮禁用；不可退明细置灰并写原因', async () => {
    mockFetch({ 'GET /api/v1/orders/ORDER_0003': ok(ORDER_REFUNDED) })
    const router = makeRouter([{ path: '/me/orders/:id/refund', component: Refund }, { path: '/me/orders/:id', component: stub }])
    router.push('/me/orders/ORDER_0003/refund')
    await router.isReady()
    const w = mount(Refund, { global: { plugins: [router] } })
    await flushPromises()
    expect(w.find('[data-testid=none]').exists()).toBe(true)
    expect(w.get('[data-testid=submit]').attributes('disabled')).toBeDefined()
    const row = w.get('[data-testid=item-ITEM_0030]')
    expect(row.classes()).toContain('off')
    expect(row.text()).toContain('该明细已退费')
  })
})

describe('Tickets 我的工单', () => {
  it('列出工单，高优先级标红', async () => {
    mockFetch({ 'GET /api/v1/service-tickets': ok([{ id: 'TK_0031', ticket_type_label: '退费', priority: 'high', priority_label: '高', title: '课程退费工单', content: 'c', ticket_status: 'pending', ticket_status_label: '待处理', created_at: '2026-11-30T10:00:00' }]) })
    const w = mount(Tickets)
    await flushPromises()
    expect(w.text()).toContain('课程退费工单')
    expect(w.find('.tag.bad').text()).toBe('高')
  })
})
