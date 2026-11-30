<!--
  根组件（管理端）：顶栏 + 左侧导航 + 内容区（原型 adminTop / adminNav）。
  左侧导航按角色显示：staff 只有"客服工作台"；admin 有"运行观测 / Run 审计 / 知识库"。
  登录页不显示外壳。工作台需要占满高度，所以内容区不加内边距，由各页面自己处理。
-->
<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { session, clearSession } from './auth.js'

const route = useRoute()
const router = useRouter()

/** 导航项：roles 指定哪些角色可见（与 router.js 的 meta.role 一致）。 */
const NAV = [
  { to: '/workbench', label: '客服工作台', role: 'staff' },
  { to: '/monitor', label: '运行观测', role: 'admin' },
  { to: '/runs', label: 'Run 审计', role: 'admin' },
  { to: '/knowledge', label: '知识库', role: 'admin' },
]
const items = computed(() => NAV.filter((n) => n.role === session.role))
const roleText = computed(() => (session.role === 'admin' ? '管理员 admin' : '学习顾问 staff'))

function logout() {
  clearSession()
  router.push({ name: 'login' })
}
</script>

<template>
  <template v-if="!route.meta.public">
    <header class="topbar">
      <div class="logo">在线学习平台</div>
      <b>客服管理后台</b>
      <div class="user">
        <span class="avatar"></span>{{ session.displayName }}（{{ session.userId }}）
        <a data-testid="logout" @click="logout">退出</a>
      </div>
    </header>
    <div class="admin">
      <nav class="admin-nav">
        <div class="muted" style="padding: 0 18px 8px">{{ roleText }}</div>
        <router-link v-for="n in items" :key="n.to" :to="n.to" :class="{ on: route.path === n.to }">{{ n.label }}</router-link>
      </nav>
      <main><router-view /></main>
    </div>
  </template>
  <router-view v-else />
</template>
