<!--
  我的工单（路径 /me/tickets）。AI 动作 view_tickets 落到本页（SPEC-05 §6）。
  接口：GET /service-tickets（SPEC-02 §1.6）。含退费提交后自动生成的高优先级工单。
  新建工单是 P1 功能，本期只做列表。
-->
<script setup>
import { onMounted, ref } from 'vue'
import { listTickets } from '../api.js'
import { dateTime, statusTone } from '../format.js'

const tickets = ref([])
const error = ref('')
const loading = ref(true)

onMounted(async () => {
  try {
    tickets.value = await listTickets()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="page">
    <div class="h">我的工单</div>
    <div v-if="error" class="alert err">{{ error }}</div>
    <div v-else-if="loading" class="empty">加载中…</div>
    <table v-else data-testid="ticket-table">
      <thead><tr><th>工单号</th><th>类型</th><th>标题</th><th>优先级</th><th>状态</th><th>创建时间</th></tr></thead>
      <tbody>
        <tr v-for="t in tickets" :key="t.id">
          <td>{{ t.id }}</td><td>{{ t.ticket_type_label }}</td>
          <td>{{ t.title }}<div class="muted">{{ t.content }}</div></td>
          <td><span class="tag" :class="t.priority === 'high' ? 'bad' : ''">{{ t.priority_label }}</span></td>
          <td><span class="tag" :class="statusTone(t.ticket_status)">{{ t.ticket_status_label }}</span></td>
          <td>{{ dateTime(t.created_at) }}</td>
        </tr>
        <tr v-if="!tickets.length"><td colspan="6" class="empty">暂无工单</td></tr>
      </tbody>
    </table>
  </div>
</template>
