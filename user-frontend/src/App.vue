<!--
  根组件（学员端）：顶部导航 + 路由出口 + 右下角 AI 客服入口。
  对应原型图的公共部分 userTop / fab：课程 · 我的学习 · 我的订单 · 我的工单，右侧显示当前学员，可退出。
  登录页（meta.public）不显示导航和客服浮窗。
-->
<script setup>
import { useRoute, useRouter } from 'vue-router'
import { session, clearSession } from './auth.js'
import { resetChat } from './chatStore.js'
import ChatWidget from './components/ChatWidget.vue'

const route = useRoute()
const router = useRouter()

/**
 * 导航项与高亮规则。不用 router-link 自带的前缀匹配，因为 "/me"（我的学习）是 "/me/orders"（我的订单）的前缀，
 * 会导致两项同时高亮；班次详情页 /me/enrollments/x 则应归属"我的学习"（与原型一致）。
 */
const NAV = [
  { to: '/courses', label: '课程', match: (p) => p.startsWith('/courses') },
  { to: '/me', label: '我的学习', match: (p) => p === '/me' || p.startsWith('/me/enrollments') },
  { to: '/me/orders', label: '我的订单', match: (p) => p.startsWith('/me/orders') },
  { to: '/me/tickets', label: '我的工单', match: (p) => p.startsWith('/me/tickets') },
]

/** 退出登录：清登录态并回登录页。 */
function logout() {
  resetChat() // 断开 WebSocket、清空消息，避免下一个账号看到上一个账号的对话
  clearSession()
  router.push({ name: 'login' })
}
</script>

<template>
  <template v-if="!route.meta.public">
    <header class="topbar">
      <div class="logo">在线学习平台</div>
      <nav class="nav">
        <router-link v-for="n in NAV" :key="n.to" :to="n.to" :class="{ 'router-link-active': n.match(route.path) }">{{ n.label }}</router-link>
      </nav>
      <div class="user">
        <span class="avatar"></span>{{ session.displayName }}（{{ session.userId }}）
        <a @click="logout">退出</a>
      </div>
    </header>
  </template>
  <router-view :key="route.fullPath" />
  <!-- AI 客服浮窗：登录后的所有页面都有（原型标注 F） -->
  <ChatWidget v-if="!route.meta.public" />
</template>
