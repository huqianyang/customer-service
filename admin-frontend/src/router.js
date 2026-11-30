/**
 * 路由与角色守卫（管理端）。路径以原型图第 10–13 页为准：
 *   /workbench（staff）  /monitor、/runs、/knowledge（admin）  / 为登录页。
 * 守卫规则（SPEC-01 §5.2）：未登录 → 登录页；角色不符 → 跳回该角色自己的首页（避免调接口出现 403）。
 */
import { createRouter, createWebHistory } from 'vue-router'
import { session, isLoggedIn, homeOf } from './auth.js'
import { setUnauthorizedHandler } from './api.js'

export const routes = [
  { path: '/', name: 'login', component: () => import('./pages/Login.vue'), meta: { public: true } },
  { path: '/workbench', component: () => import('./pages/Workbench.vue'), meta: { role: 'staff' } },
  { path: '/monitor', component: () => import('./pages/Monitor.vue'), meta: { role: 'admin' } },
  { path: '/runs', component: () => import('./pages/Runs.vue'), meta: { role: 'admin' } },
  { path: '/knowledge', component: () => import('./pages/Knowledge.vue'), meta: { role: 'admin' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export const router = createRouter({ history: createWebHistory(), routes })

/**
 * 全局前置守卫（单独导出，方便测试）。返回重定向目标；返回 undefined 表示放行。
 * @param {object} to 目标路由
 */
export function guard(to) {
  if (to.meta.public) return
  if (!isLoggedIn()) return { name: 'login' }
  if (to.meta.role && to.meta.role !== session.role) return homeOf(session.role)
}
router.beforeEach(guard)

// 接口 401（token 过期）：api.js 已清登录态，这里回登录页
setUnauthorizedHandler(() => router.push({ name: 'login' }))
