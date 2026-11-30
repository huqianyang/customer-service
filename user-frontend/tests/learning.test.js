/**
 * 学习页测试（M4.3，原型第 4、5 页，用户故事 3 的页面部分）。
 * 重点：班次详情页顶部数字必须来自 progress 接口（与 AI 回答同口径）；明细标签切换时才请求。
 */
import { describe, it, expect, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import Learning from '../src/pages/Learning.vue'
import CohortDetail from '../src/pages/CohortDetail.vue'
import { mockFetch, ok, makeRouter } from './helpers.js'
import { saveSession, clearSession } from '../src/auth.js'

const ENROLL = {
  cohort_id: 'COHORT_0003', cohort_name: '2026 冬季直播 1 班', course_id: 'COURSE_0001', course_name: '通用编程入门班',
  delivery_mode: 'online_live', delivery_mode_label: '直播', enroll_status: 'active', enroll_status_label: '学习中',
  enroll_at: '2026-11-02T10:21:00+08:00', completed_at: null, order_id: 'ORDER_0002', order_item_id: 'ITEM_0021',
  progress_percent: 35, head_teacher_name: '张老师', start_date: '2026-12-15', end_date: '2027-02-28',
}
const PROGRESS = {
  cohort_id: 'COHORT_0003',
  attendance: { total_sessions: 20, present_count: 7, absent_count: 1, leave_count: 0, late_count: 0, pending_count: 12 },
  video: { total_videos: 26, completed_videos: 9, progress_percent: 35 },
  homework: { total_homeworks: 8, submitted_count: 5, corrected_count: 4 },
  exam: { total_exams: 3, submitted_count: 1, latest_score: 86 },
}

beforeEach(() => {
  clearSession()
  saveSession({ access_token: 'T', principal: { user_id: 'user_001' }, display_name: '李明' })
})

describe('Learning 我的学习', () => {
  it('统计卡片与班次卡片', async () => {
    mockFetch({
      'GET /api/v1/me/learning-summary': ok({ enrollment_count: 3, active_count: 2, completed_count: 1, last_study_at: '2026-11-28T10:00:00', last_study_cohort_name: '雅思冲刺班' }),
      'GET /api/v1/me/enrollments': ok([ENROLL, { ...ENROLL, cohort_id: 'COHORT_0011', progress_percent: 62 }]),
    })
    const router = makeRouter([{ path: '/me', component: Learning }, { path: '/me/enrollments/:cohortId', component: { template: '<i/>' } }])
    const w = mount(Learning, { global: { plugins: [router] } })
    await flushPromises()
    const kpi = w.get('[data-testid=summary]').text()
    expect(kpi).toContain('3')
    expect(kpi).toContain('雅思冲刺班')
    const cards = w.findAll('[data-testid=enrollment-card]')
    expect(cards).toHaveLength(2)
    expect(cards[0].text()).toContain('学习进度 35%')
    expect(cards[0].attributes('href')).toBe('/me/enrollments/COHORT_0003')
  })

  it('没有报名时给出引导', async () => {
    mockFetch({
      'GET /api/v1/me/learning-summary': ok({ enrollment_count: 0, active_count: 0, completed_count: 0, last_study_at: null, last_study_cohort_name: null }),
      'GET /api/v1/me/enrollments': ok([]),
    })
    const router = makeRouter([{ path: '/me', component: Learning }, { path: '/courses', component: { template: '<i/>' } }])
    const w = mount(Learning, { global: { plugins: [router] } })
    await flushPromises()
    expect(w.text()).toContain('还没有报名')
  })
})

describe('CohortDetail 班次学习详情', () => {
  async function mountDetail() {
    const f = mockFetch({
      'GET /api/v1/me/enrollments/COHORT_0003': ok(ENROLL),
      'GET /api/v1/me/enrollments/COHORT_0003/progress': ok(PROGRESS),
      'GET /api/v1/me/homeworks': ok([{ id: 'H1', cohort_id: 'COHORT_0003', title: '第一次作业', due_at: '2026-11-10T00:00:00', submit_status: 'corrected', submit_status_label: '已批改', score: 90 }]),
      'GET /api/v1/me/exams': ok([]),
      'GET /api/v1/me/video-history': ok([{ cohort_id: 'COHORT_0003', video_title: '环境搭建', progress_percent: 100, completed: true, last_watched_at: '2026-11-20T09:00:00' }]),
    })
    const router = makeRouter([{ path: '/me/enrollments/:cohortId', component: CohortDetail }, { path: '/me', component: { template: '<i/>' } }])
    router.push('/me/enrollments/COHORT_0003')
    await router.isReady()
    const w = mount(CohortDetail, { global: { plugins: [router] } })
    await flushPromises()
    return { w, f }
  }

  it('顶部四张汇总卡的数字与 progress 接口一致（出勤 7/20、视频 9/26、作业 5/8、考试 1/3 最近 86）', async () => {
    const { w } = await mountDetail()
    const t = w.get('[data-testid=progress]').text()
    expect(t).toContain('7 / 20')
    expect(t).toContain('缺勤 1')
    expect(t).toContain('9 / 26')
    expect(t).toContain('5 / 8')
    expect(t).toContain('已批改 4')
    expect(t).toContain('1 / 3')
    expect(t).toContain('最近成绩 86')
  })

  it('明细标签按需加载：切到作业才请求 homeworks，再切回不重复请求', async () => {
    const { w, f } = await mountDetail()
    const count = (p) => f.mock.calls.filter(([u]) => u.includes(p)).length
    expect(count('/me/homeworks')).toBe(0)
    await w.get('[data-testid=tab-homeworks]').trigger('click')
    await flushPromises()
    expect(count('/me/homeworks')).toBe(1)
    expect(w.get('[data-testid=homeworks]').text()).toContain('第一次作业')
    expect(f.mock.calls.find(([u]) => u.includes('/me/homeworks'))[0]).toContain('cohort_id=COHORT_0003')
    await w.get('[data-testid=tab-videos]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid=videos]').text()).toContain('已看完')
    await w.get('[data-testid=tab-homeworks]').trigger('click')
    await flushPromises()
    expect(count('/me/homeworks')).toBe(1)
  })

  it('考试为空时显示空状态', async () => {
    const { w } = await mountDetail()
    await w.get('[data-testid=tab-exams]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid=exams]').text()).toContain('暂无考试')
  })
})
