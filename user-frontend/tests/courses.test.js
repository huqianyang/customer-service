/**
 * 课程页测试（M4.2，原型第 2、3 页，用户故事 1 的页面部分）。
 */
import { describe, it, expect, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import Courses from '../src/pages/Courses.vue'
import CourseDetail from '../src/pages/CourseDetail.vue'
import { mockFetch, ok, makeRouter } from './helpers.js'
import { saveSession, clearSession } from '../src/auth.js'

const COURSE = {
  id: 'COURSE_0001', name: '通用编程入门班', product_name: '计算机科学能力线',
  category: { l1: '计算机', l2: '编程语言', l3: '通用程序设计' },
  delivery_modes: ['online_live', 'online_recorded'], delivery_mode_labels: ['直播', '录播'],
  sale_price: 2280, original_price: 3280, avg_score: 4.8, description: '入门课程', status: 'on_sale',
}
const COHORTS = [
  { id: 'C1', name: '2026 冬季直播 1 班', delivery_mode: 'online_live', delivery_mode_label: '直播', start_date: '2026-12-15', end_date: '2027-02-28', head_teacher_name: '张老师', capacity: 50, enrolled_count: 32, status: 'upcoming' },
  { id: 'C2', name: '录播自学班', delivery_mode: 'online_recorded', delivery_mode_label: '录播', start_date: '2026-01-01', end_date: '2026-12-31', head_teacher_name: null, capacity: 0, enrolled_count: 0, status: 'ongoing' },
  { id: 'C3', name: '2026 秋季直播 2 班', delivery_mode: 'online_live', delivery_mode_label: '直播', start_date: '2026-09-01', end_date: '2026-11-30', head_teacher_name: '李老师', capacity: 50, enrolled_count: 50, status: 'finished' },
]

beforeEach(() => {
  clearSession()
  saveSession({ access_token: 'T', principal: { user_id: 'user_001' }, display_name: '李明' })
})

describe('Courses 列表页', () => {
  it('进入页面查询并展示卡片；点分类和授课方式会带上筛选参数', async () => {
    const f = mockFetch({ 'GET /api/v1/courses': ok([COURSE]) })
    const router = makeRouter([{ path: '/', component: Courses }, { path: '/courses/:id', component: { template: '<i/>' } }])
    const w = mount(Courses, { global: { plugins: [router] } })
    await flushPromises()
    expect(w.findAll('[data-testid=course-card]')).toHaveLength(1)
    expect(w.text()).toContain('¥2280.00')
    expect(w.text()).toContain('直播 / 录播')

    await w.get('[data-testid=cat-computer_science]').trigger('click')
    await w.get('[data-testid=mode-online_live]').trigger('click')
    await flushPromises()
    const last = new URL(f.mock.calls.at(-1)[0])
    expect(last.searchParams.get('category')).toBe('computer_science')
    expect(last.searchParams.get('delivery_mode')).toBe('online_live')

    // 再点一次授课方式 = 取消筛选
    await w.get('[data-testid=mode-online_live]').trigger('click')
    await flushPromises()
    expect(new URL(f.mock.calls.at(-1)[0]).searchParams.has('delivery_mode')).toBe(false)
  })

  it('搜索关键词回车触发查询；无结果显示空状态', async () => {
    const f = mockFetch({ 'GET /api/v1/courses': (u) => ok(u.searchParams.get('query') === '编程' ? [COURSE] : []) })
    const router = makeRouter([{ path: '/', component: Courses }])
    const w = mount(Courses, { global: { plugins: [router] } })
    await flushPromises()
    expect(w.find('[data-testid=empty]').exists()).toBe(true)
    await w.get('[data-testid=query]').setValue('编程')
    await w.get('[data-testid=query]').trigger('keyup.enter')
    await flushPromises()
    expect(f.mock.calls.at(-1)[0]).toContain('query=')
    expect(w.findAll('[data-testid=course-card]')).toHaveLength(1)
  })
})

describe('CourseDetail 详情页', () => {
  async function mountDetail() {
    mockFetch({
      'GET /api/v1/courses/COURSE_0001': ok({ ...COURSE, modules: [{ module_name: '基础语法', stage_no: 1, lesson_count: 10, total_hours: 20 }] }),
      'GET /api/v1/courses/COURSE_0001/cohorts': ok(COHORTS),
    })
    const router = makeRouter([{ path: '/courses/:id', component: CourseDetail }, { path: '/courses', component: { template: '<i/>' } }])
    router.push('/courses/COURSE_0001')
    await router.isReady()
    const w = mount(CourseDetail, { global: { plugins: [router] } })
    await flushPromises()
    return w
  }

  it('展示价格、班次表：录播显示购买即学，已结课置灰且按钮禁用', async () => {
    const w = await mountDetail()
    expect(w.get('[data-testid=price]').text()).toBe('¥2280.00')
    const rows = w.findAll('[data-testid=cohort-table] tbody tr')
    expect(rows).toHaveLength(3)
    expect(rows[0].text()).toContain('32/50')
    expect(rows[1].text()).toContain('购买即学')
    expect(rows[1].text()).toContain('不限')
    expect(rows[2].classes()).toContain('dim')
    expect(rows[2].get('button').attributes('disabled')).toBeDefined()
  })

  it('切换到课程模块标签', async () => {
    const w = await mountDetail()
    await w.findAll('.tabs span')[1].trigger('click')
    expect(w.get('[data-testid=module-table]').text()).toContain('基础语法')
  })

  it('课程不存在时显示后端的错误说明', async () => {
    mockFetch({
      'GET /api/v1/courses/X': { success: false, code: 'COURSE_NOT_FOUND', message: '课程不存在', data: null },
      'GET /api/v1/courses/X/cohorts': { success: false, code: 'COURSE_NOT_FOUND', message: '课程不存在', data: null },
    })
    const router = makeRouter([{ path: '/courses/:id', component: CourseDetail }])
    router.push('/courses/X')
    await router.isReady()
    const w = mount(CourseDetail, { global: { plugins: [router] } })
    await flushPromises()
    expect(w.text()).toContain('课程不存在')
  })
})
