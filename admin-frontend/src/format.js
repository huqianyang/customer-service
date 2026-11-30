/**
 * 展示格式化（管理端）：日期时间、相对时间、数字千分位、状态配色。纯函数，便于测试。
 */

/** 日期时间："2026-11-30 10:02"（浏览器本地时区）；空值 "—"。 */
export function dateTime(v) {
  if (!v) return '—'
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return String(v)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

/**
 * 相对时间："刚刚 / N 分钟前 / N 小时前 / N 天前"，用于待处理会话列表。
 * @param {string} v ISO 时间
 * @param {number} [now] 当前时间戳（测试时注入）
 */
export function ago(v, now = Date.now()) {
  if (!v) return '—'
  const diff = Math.max(0, now - new Date(v).getTime())
  const min = Math.floor(diff / 60000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  if (min < 60 * 24) return `${Math.floor(min / 60)} 小时前`
  return `${Math.floor(min / 1440)} 天前`
}

/** 数字千分位：1280000 → "1,280,000"；空值（后端失败）显示 "—"。 */
export function num(v) {
  if (v === null || v === undefined) return '—'
  return Number(v).toLocaleString('en-US')
}

/** Run 状态配色：ANSWER 绿、FAILED 红、其余（CLARIFY / DECLINE / REQUEST_HANDOFF）黄。 */
export function runTone(state) {
  if (state === 'ANSWER') return 'ok'
  if (state === 'FAILED') return 'bad'
  return 'warn'
}
