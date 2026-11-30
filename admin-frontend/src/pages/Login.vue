<!--
  管理端登录页（路径 /）。顾问和管理员都用演示账号登录：
    agent_001 → 角色 staff（学习顾问，进客服工作台）
    admin_001 → 角色 admin（管理员，进运行观测）
  调用 edu-service POST /auth/demo-token（SPEC-02 §1.1）：role 必须与账号前缀一致，否则 403。
  edu-service 的 demo/users 只列学员账号，所以这两个管理账号在这里写死（种子数据 SPEC-03 固定账号）。
-->
<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { demoLogin } from '../api.js'
import { saveSession, homeOf } from '../auth.js'

const router = useRouter()
const ACCOUNTS = [
  { id: 'agent_001', role: 'staff', title: '学习顾问', desc: '客服工作台：接入排队会话、回复学员' },
  { id: 'admin_001', role: 'admin', title: '管理员', desc: '运行观测、Run 审计、知识库管理' },
]
const selected = ref(ACCOUNTS[0].id)
const error = ref('')
const loading = ref(false)

async function enter() {
  const acc = ACCOUNTS.find((a) => a.id === selected.value)
  loading.value = true
  error.value = ''
  try {
    saveSession(await demoLogin(acc.id, acc.role))
    router.push(homeOf(acc.role))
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
      <div class="h" style="text-align: center">客服管理后台 · 演示登录</div>
      <div
        v-for="a in ACCOUNTS"
        :key="a.id"
        class="radio"
        :class="{ on: selected === a.id }"
        :data-testid="'acc-' + a.id"
        @click="selected = a.id"
      >
        <input type="radio" :checked="selected === a.id" />
        <div><b>{{ a.title }}</b> <span class="muted">{{ a.id }}</span><div class="muted">{{ a.desc }}</div></div>
      </div>
      <div v-if="error" class="alert err" style="margin-bottom: 12px">{{ error }}</div>
      <button class="btn pri" style="width: 100%" :disabled="loading" data-testid="enter" @click="enter">
        {{ loading ? '登录中…' : '进入后台' }}
      </button>
      <p class="muted" style="text-align: center; margin-top: 12px">学员请访问学员端 5173</p>
    </div>
  </div>
</template>
