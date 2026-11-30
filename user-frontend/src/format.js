/**
 * 展示格式化工具（学员端）：金额、日期、状态标签配色。
 *
 * 纯函数、无副作用，方便单元测试（tests/format.test.js）。
 * 金额口径见 SPEC-02 §0.4：后端给 JSON number，前端统一显示 2 位小数。
 */

/** 金额：2280 → "¥2280.00"；空值显示 "—"。 */
export function money(v) {
  if (v === null || v === undefined || v === '') return '—'
  return '¥' + Number(v).toFixed(2)
}

/** 日期：取 ISO 字符串前 10 位（YYYY-MM-DD）；空值显示 "—"。 */
export function dateOnly(v) {
  return v ? String(v).slice(0, 10) : '—'
}

/** 日期时间：2026-11-02T10:21:00+08:00 → "2026-11-02 10:21"（按浏览器本地时区显示）。 */
export function dateTime(v) {
  if (!v) return '—'
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return String(v)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

/**
 * 状态码 → 标签颜色类（对应 styles.css 的 .tag.ok / .warn / .bad，空串为灰色）。
 * 只做配色，文字一律用后端给的 xxx_label（SPEC-02 §0.4），前端不自己翻译状态。
 */
export function statusTone(code) {
  const ok = ['paid', 'active', 'ongoing', 'completed', 'present', 'corrected', 'approved', 'refunded', 'resolved', 'on_sale', 'success']
  const warn = ['pending', 'upcoming', 'submitted', 'late', 'leave', 'processing', 'WAITING', 'QUEUED']
  const bad = ['rejected', 'failed', 'absent', 'cancelled', 'not_submitted', 'FAILED']
  if (ok.includes(code)) return 'ok'
  if (warn.includes(code)) return 'warn'
  if (bad.includes(code)) return 'bad'
  return ''
}

/** 授课方式筛选项（SPEC-02 §1.2 delivery_mode 取值）。 */
export const DELIVERY_MODES = [
  { value: 'online_live', label: '直播' },
  { value: 'online_recorded', label: '录播' },
  { value: 'offline_face_to_face', label: '面授' },
]

/**
 * 一级分类（课程列表的筛选标签）。
 * SPEC 没有"分类列表"接口，而 `category` 参数要传一级分类 code，
 * 所以这里按种子数据 dim_course_category.csv 的 6 个一级分类写死（SPEC-03 §1.4）。
 */
export const CATEGORIES = [
  { code: 'computer_science', name: '计算机' },
  { code: 'mathematics', name: '数学' },
  { code: 'exam_prep', name: '考试与升学' },
  { code: 'management', name: '管理' },
  { code: 'enterprise_training', name: '企业培训' },
  { code: 'campus_growth', name: '校园成长' },
]
