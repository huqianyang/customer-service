<!--
  原型第 11 页：运行观测（路径 /monitor，仅 admin）。
  同时向三个后端拉取运行指标（SPEC-02 §1.8、§2.3、§3.2）：
    1. customer-service  GET /api/v1/admin/metrics  → 会话总数、转人工工单、排队中、人工服务中
    2. ai-service        GET /api/v1/admin/metrics  → Agent 运行次数、平均耗时、输入/输出 tokens
    3. edu-service       GET /api/v1/admin/summary  → 课程、订单、退费申请、服务工单、统计时间
  容错策略：使用 Promise.allSettled 并行拉取，任何一个服务暂时不可用时，另外两个服务的指标依然正常显示，
  失败的那个服务单独显示错误提示，不拖垮整个页面。
-->
<script setup>
import { onMounted, reactive, ref } from 'vue'
import { fetchCustomerMetrics, fetchAiMetrics, fetchEduSummary } from '../api.js'
import { num, dateTime } from '../format.js'

const loading = ref(false)
// 三组数据与各自的错误信息分开存放，彼此独立展示
const customer = reactive({ data: null, error: '' })
const ai = reactive({ data: null, error: '' })
const edu = reactive({ data: null, error: '' })

/** 并行拉取三组指标；单组失败不影响其他组。 */
async function load() {
  loading.value = true
  const [rCust, rAi, rEdu] = await Promise.allSettled([fetchCustomerMetrics(), fetchAiMetrics(), fetchEduSummary()])

  const apply = (slot, res) => {
    if (res.status === 'fulfilled') {
      slot.data = res.value
      slot.error = ''
    } else {
      slot.data = null
      slot.error = res.reason?.message || '加载失败'
    }
  }
  apply(customer, rCust)
  apply(ai, rAi)
  apply(edu, rEdu)
  loading.value = false
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="row" style="margin-bottom: 16px">
      <div class="h" style="margin: 0">运行观测</div>
      <span v-if="edu.data?.generated_at" class="muted">业务统计时间：{{ dateTime(edu.data.generated_at) }}</span>
      <button class="btn" style="margin-left: auto" :disabled="loading" data-testid="refresh" @click="load">
        {{ loading ? '刷新中…' : '刷新指标' }}
      </button>
    </div>

    <!-- 1. 对话服务 customer-service -->
    <div class="h2">对话服务 customer-service</div>
    <div v-if="customer.error" class="alert err" data-testid="err-customer">customer-service 指标加载失败：{{ customer.error }}</div>
    <div v-else class="grid g4" data-testid="kpi-customer">
      <div class="box kpi"><div class="num">{{ num(customer.data?.conversations) }}</div><div class="muted">会话总数</div></div>
      <div class="box kpi"><div class="num">{{ num(customer.data?.handoffs) }}</div><div class="muted">转人工工单</div></div>
      <div class="box kpi"><div class="num">{{ num(customer.data?.queued) }}</div><div class="muted">排队中</div></div>
      <div class="box kpi"><div class="num">{{ num(customer.data?.human) }}</div><div class="muted">人工服务中</div></div>
    </div>

    <!-- 2. AI 服务 ai-service -->
    <div class="h2" style="margin-top: 20px">AI 服务 ai-service</div>
    <div v-if="ai.error" class="alert err" data-testid="err-ai">ai-service 指标加载失败：{{ ai.error }}</div>
    <div v-else class="grid g4" data-testid="kpi-ai">
      <div class="box kpi"><div class="num">{{ num(ai.data?.agent_runs) }}</div><div class="muted">Agent 运行次数</div></div>
      <div class="box kpi">
        <div class="num">{{ ai.data ? num(ai.data.average_latency_ms) + ' ms' : '—' }}</div>
        <div class="muted">平均耗时</div>
      </div>
      <div class="box kpi"><div class="num">{{ num(ai.data?.input_tokens) }}</div><div class="muted">输入 tokens</div></div>
      <div class="box kpi"><div class="num">{{ num(ai.data?.output_tokens) }}</div><div class="muted">输出 tokens</div></div>
    </div>

    <!-- 3. 业务服务 edu-service -->
    <div class="h2" style="margin-top: 20px">业务服务 edu-service</div>
    <div v-if="edu.error" class="alert err" data-testid="err-edu">edu-service 汇总加载失败：{{ edu.error }}</div>
    <div v-else class="grid g4" data-testid="kpi-edu">
      <div class="box kpi"><div class="num">{{ num(edu.data?.courses) }}</div><div class="muted">课程</div></div>
      <div class="box kpi"><div class="num">{{ num(edu.data?.orders) }}</div><div class="muted">订单</div></div>
      <div class="box kpi"><div class="num">{{ num(edu.data?.refund_requests) }}</div><div class="muted">退费申请</div></div>
      <div class="box kpi"><div class="num">{{ num(edu.data?.service_tickets) }}</div><div class="muted">服务工单</div></div>
    </div>
  </div>
</template>
