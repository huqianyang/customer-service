/**
 * 登录状态（管理端）。与学员端的区别：多存一个 role（staff / admin），
 * 因为两种角色能看到的页面不同（SPEC-01 §5.2 权限矩阵）：
 *   staff（学习顾问）→ 客服工作台；admin（管理员）→ 运行观测 / Run 审计 / 知识库。
 */
import { reactive } from 'vue'

const STORAGE_KEY = 'edu_admin_session'

function load() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw)
  } catch {
    // 损坏的存储视为未登录
  }
  return { token: '', userId: '', role: '', displayName: '' }
}

/** 全局登录状态（响应式）。 */
export const session = reactive(load())

/** 保存登录结果。resp 为 `POST /auth/demo-token` 响应：principal.role 即 staff / admin。 */
export function saveSession(resp) {
  session.token = resp.access_token
  session.userId = resp.principal.user_id
  session.role = resp.principal.role
  session.displayName = resp.display_name
  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({ token: session.token, userId: session.userId, role: session.role, displayName: session.displayName }),
  )
}

export function clearSession() {
  session.token = ''
  session.userId = ''
  session.role = ''
  session.displayName = ''
  localStorage.removeItem(STORAGE_KEY)
}

export const isLoggedIn = () => !!session.token

/** 各角色登录后的首页。 */
export const homeOf = (role) => (role === 'admin' ? '/monitor' : '/workbench')
