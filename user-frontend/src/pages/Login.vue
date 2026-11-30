<!--
  原型第 1 页：演示登录（路径 /）。
  流程：打开页面 → GET /demo/users 列出演示学员 → 选一个 → POST /auth/demo-token 拿 JWT → 存 localStorage → 跳课程列表。
  学习顾问 / 管理员不在这里登录，请访问管理端 5174。
-->
<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fetchDemoUsers, demoLogin } from '../api.js'
import { saveSession } from '../auth.js'

const router = useRouter()
const users = ref([])
const selected = ref('')
const error = ref('')
const loading = ref(false)

onMounted(async () => {
  try {
    users.value = await fetchDemoUsers()
    if (users.value.length) selected.value = users.value[0].id // 默认选中第一个，减少一步点击
  } catch (e) {
    error.value = e.message
  }
})

/** 点击"进入平台"：用选中的账号换 token 并跳转。 */
async function enter() {
  if (!selected.value) return
  loading.value = true
  error.value = ''
  try {
    saveSession(await demoLogin(selected.value))
    router.push('/courses')
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div style="display: grid; place-items: center; min-height: 100vh">
    <div class="box" style="width: 420px">
      <div class="logo" style="text-align: center; margin-bottom: 16px">在线学习平台</div>
      <div class="h" style="text-align: center">演示登录</div>
      <div class="field">
        <label>选择演示学员</label>
        <div
          v-for="u in users"
          :key="u.id"
          class="radio"
          :class="{ on: selected === u.id }"
          :data-testid="'user-' + u.id"
          @click="selected = u.id"
        >
          <input type="radio" :checked="selected === u.id" />
          <div>
            <b>{{ u.name }}</b>
            <span class="muted"> {{ u.id }} · {{ u.enrollment_count }} 个班次</span>
          </div>
        </div>
      </div>
      <div v-if="error" class="alert err" style="margin-bottom: 12px">{{ error }}</div>
      <button class="btn pri" style="width: 100%" :disabled="!selected || loading" data-testid="enter" @click="enter">
        {{ loading ? '登录中…' : '进入平台' }}
      </button>
      <p class="muted" style="text-align: center; margin-top: 12px">学习顾问 / 管理员请访问管理端 5174</p>
    </div>
  </div>
</template>
