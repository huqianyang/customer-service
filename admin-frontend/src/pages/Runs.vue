<!--
  原型第 12 页：Run 审计（路径 /runs，仅 admin）。
  用于排查"AI 为什么这么答"以及护栏拦截原因（验收清单第 11 项）。
  接口（SPEC-02 §3.2）：
    左栏  GET /api/v1/runs?limit=50  → 最近的 Agent 运行列表，state = reply_type 或 FAILED
    右栏  GET /api/v1/runs/{id}      → run（prompt_version、outcome、tokens、validation_errors）+ tool_calls
  说明：validation_errors 来自 ai-service 护栏校验失败记录，每条形如 {attempt, error}；
        存在时用醒目提示框展示，方便管理员定位护栏拦截及重试经过。
-->
<script setup>
import { computed, onMounted, ref } from 'vue'
import { listRuns, getRun } from '../api.js'
import { num, runTone } from '../format.js'

const runs = ref([])
const stateFilter = ref('ALL')
const selectedId = ref('')
const detail = ref(null)
const loadingList = ref(false)
const loadingDetail = ref(false)
const listError = ref('')
const detailError = ref('')

const STATES = ['ALL', 'ANSWER', 'CLARIFY', 'DECLINE', 'REQUEST_HANDOFF', 'FAILED']

/** 按状态筛选后的列表。 */
const shownRuns = computed(() =>
  stateFilter.value === 'ALL' ? runs.value : runs.value.filter((r) => r.state === stateFilter.value),
)

/** 格式化 JSON 对象为易读字符串。 */
function pretty(v) {
  if (v === null || v === undefined) return 'null'
  return typeof v === 'string' ? v : JSON.stringify(v, null, 2)
}

/** 渲染单条护栏错误：兼容 {attempt, error} 对象与纯字符串两种形态。 */
function formatValidationError(e) {
  if (typeof e === 'string') return e
  if (e && typeof e === 'object') {
    const prefix = e.attempt !== undefined ? `第 ${e.attempt} 次尝试：` : ''
    return prefix + (e.error || JSON.stringify(e))
  }
  return String(e)
}

/** 加载 Run 列表，并自动选中第一条（若当前没有选中或选中项不在列表中）。 */
async function loadList() {
  loadingList.value = true
  listError.value = ''
  try {
    runs.value = await listRuns(50)
    if (runs.value.length && !runs.value.some((r) => r.id === selectedId.value)) {
      await select(runs.value[0].id)
    } else if (!runs.value.length) {
      selectedId.value = ''
      detail.value = null
    }
  } catch (e) {
    listError.value = e.message
  } finally {
    loadingList.value = false
  }
}

/** 加载单条 Run 的详情与工具调用审计记录。 */
async function select(id) {
  selectedId.value = id
  loadingDetail.value = true
  detailError.value = ''
  try {
    detail.value = await getRun(id)
  } catch (e) {
    detail.value = null
    detailError.value = e.message
  } finally {
    loadingDetail.value = false
  }
}

onMounted(loadList)
</script>

<template>
  <div class="page">
    <div class="row" style="margin-bottom: 16px">
      <div class="h" style="margin: 0">Run 审计</div>
      <div class="row" style="gap: 6px; margin-left: 12px">
        <span
          v-for="s in STATES"
          :key="s"
          class="tag"
          :class="{ ok: stateFilter === s }"
          style="cursor: pointer"
          :data-testid="'filter-' + s"
          @click="stateFilter = s"
          >{{ s === 'ALL' ? '全部' : s }}</span
        >
      </div>
      <button class="btn" style="margin-left: auto" :disabled="loadingList" data-testid="refresh" @click="loadList">
        {{ loadingList ? '加载中…' : '刷新' }}
      </button>
    </div>

    <div v-if="listError" class="alert err" style="margin-bottom: 12px">{{ listError }}</div>

    <div class="grid" style="grid-template-columns: 360px 1fr; align-items: start">
      <!-- 左侧：最近运行列表 -->
      <div class="box" style="padding: 0; overflow: hidden" data-testid="run-list">
        <div class="row" style="padding: 10px 14px; border-bottom: 1px solid var(--line)">
          <b>最近运行</b><span class="tag">{{ shownRuns.length }}</span>
        </div>
        <div v-if="!shownRuns.length" class="empty">暂无运行记录</div>
        <div
          v-for="r in shownRuns"
          :key="r.id"
          class="queue-item"
          :class="{ on: r.id === selectedId }"
          data-testid="run-item"
          @click="select(r.id)"
        >
          <div class="row" style="justify-content: space-between; gap: 8px">
            <b>{{ r.id }}</b>
            <span class="tag" :class="runTone(r.state)">{{ r.state }}</span>
          </div>
          <div class="muted">{{ r.conversation_id }} · {{ r.model_name }} · {{ num(r.latency_ms) }} ms</div>
          <div class="muted">tokens：输入 {{ num(r.input_tokens) }} / 输出 {{ num(r.output_tokens) }}</div>
        </div>
      </div>

      <!-- 右侧：Run 详情与工具调用审计 -->
      <div class="box" data-testid="run-detail">
        <div v-if="loadingDetail" class="empty">加载详情中…</div>
        <div v-else-if="detailError" class="alert err">{{ detailError }}</div>
        <template v-else-if="detail">
          <div class="row" style="margin-bottom: 4px">
            <div class="h2" style="margin: 0">Run 详情 · {{ detail.run.id }}</div>
            <span class="tag" :class="runTone(detail.run.state)">{{ detail.run.state }}</span>
          </div>
          <div class="muted">
            Prompt 版本 {{ detail.run.prompt_version }} · 输入 {{ num(detail.run.input_tokens) }} tokens · 输出
            {{ num(detail.run.output_tokens) }} tokens
          </div>

          <!-- 护栏拦截记录（SPEC-05 §8 / 验收清单第 11 项） -->
          <div v-if="detail.run.validation_errors?.length" class="alert" style="margin-top: 12px" data-testid="validation-errors">
            <b>护栏拦截记录（{{ detail.run.validation_errors.length }} 次）</b>
            <ul style="margin: 6px 0 0 18px; padding: 0">
              <li v-for="(err, idx) in detail.run.validation_errors" :key="idx">{{ formatValidationError(err) }}</li>
            </ul>
          </div>

          <div class="h2" style="margin-top: 14px">最终输出</div>
          <pre v-if="detail.run.outcome" data-testid="outcome">{{ pretty(detail.run.outcome) }}</pre>
          <div v-else class="muted" data-testid="outcome-empty">本次运行未生成最终输出（FAILED）</div>

          <div class="h2" style="margin-top: 14px">工具调用（{{ detail.tool_calls.length }}）</div>
          <div v-if="!detail.tool_calls.length" class="muted">本次运行未调用工具</div>
          <div
            v-for="c in detail.tool_calls"
            :key="c.tool_call_id"
            class="box"
            style="margin-bottom: 8px; padding: 10px"
            data-testid="tool-call"
          >
            <div class="row" style="justify-content: space-between">
              <b>{{ c.tool_name }}</b>
              <span class="muted">{{ num(c.latency_ms) }} ms</span>
            </div>
            <pre>{{ pretty(c.arguments) }}</pre>
          </div>
        </template>
        <div v-else class="empty">从左侧选择一次运行查看详情</div>
      </div>
    </div>
  </div>
</template>
