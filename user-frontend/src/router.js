/**
 * 路由表与登录守卫（学员端）。路径以原型图第 1–9 页和 SPEC-05 §6 页面动作白名单为准：
 * AI 生成的按钮 href（如 `/me/orders/ORDER_0002/refund`）直接用这里的路径跳转，所以路径不能随意改。
 *
 * 使用 `() => import(...)` 懒加载：每个页面单独打包，首屏只加载用到的页面。
 */
import { createRouter, createWebHistory } from 'vue-router'
import { isLoggedIn } from './auth.js'
import { setUnauthorizedHandler } from './api.js'
import { openChat, resetChat } from './chatStore.js'

export const routes = [
  { path: '/', name: 'login', component: () => import('./pages/Login.vue'), meta: { public: true } },
  { path: '/courses', component: () => import('./pages/Courses.vue') },
  { path: '/courses/:id', component: () => import('./pages/CourseDetail.vue') },
  { path: '/me', component: () => import('./pages/Learning.vue') },
  { path: '/me/enrollments/:cohortId', component: () => import('./pages/CohortDetail.vue') },
  { path: '/me/orders', component: () => import('./pages/Orders.vue') },
  { path: '/me/orders/:id', component: () => import('./pages/OrderDetail.vue') },
  { path: '/me/orders/:id/refund', component: () => import('./pages/Refund.vue') },
  { path: '/me/tickets', component: () => import('./pages/Tickets.vue') },
  // ROUTES_INSERT
  // /chat：原型第 9 页的路径，含义是"打开右下角聊天浮窗"，打开后留在课程列表
  { path: '/chat', beforeEnter: () => { openChat(); return '/courses' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export const router = createRouter({ history: createWebHistory(), routes })

/**
 * 全局前置守卫：
 *  - 未登录访问非公开页面 → 回登录页；
 *  - 已登录访问登录页 → 不拦截（允许切换演示账号）。
 */
router.beforeEach((to) => {
  if (!to.meta.public && !isLoggedIn()) return { name: 'login' }
})

// 接口返回 401（token 过期）时，api.js 已清掉登录态，这里负责跳回登录页
setUnauthorizedHandler(() => {
  resetChat()
  router.push({ name: 'login' })
})
