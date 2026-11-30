/**
 * 登录状态（学员端）。
 *
 * 负责：把演示登录拿到的 JWT、用户 ID、显示名存进 localStorage（刷新页面不丢），
 * 并用 Vue 的 `reactive` 暴露给组件，登录 / 退出后顶部导航会自动更新。
 * 被 api.js（读 token 加请求头）、router.js（路由守卫）、App.vue（顶部导航）、聊天（WebSocket 鉴权）使用。
 * 对应 PRD 原型第 1 页"演示登录"：token 存 localStorage。
 */
import { reactive } from 'vue'

const STORAGE_KEY = 'edu_user_session'

/** 从 localStorage 读出上次的登录信息；没有或解析失败返回空会话。 */
function load() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw)
  } catch {
    // JSON 损坏等情况视为未登录，下面返回空会话
  }
  return { token: '', userId: '', displayName: '' }
}

/** 全局唯一的登录状态对象；组件里直接读 `session.token` 即可，有响应性。 */
export const session = reactive(load())

/**
 * 保存登录结果。
 * @param {object} resp edu-service `POST /auth/demo-token` 的响应（SPEC-02 §1.1）
 */
export function saveSession(resp) {
  session.token = resp.access_token
  session.userId = resp.principal.user_id
  session.displayName = resp.display_name
  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({ token: session.token, userId: session.userId, displayName: session.displayName }),
  )
}

/** 退出登录：清空内存和 localStorage。 */
export function clearSession() {
  session.token = ''
  session.userId = ''
  session.displayName = ''
  localStorage.removeItem(STORAGE_KEY)
}

/** 是否已登录（有 token 即认为已登录；token 过期时由接口 401 触发退出）。 */
export function isLoggedIn() {
  return !!session.token
}
