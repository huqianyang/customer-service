<!--
  原型第 13 页：知识库管理（路径 /knowledge，仅 admin）。
  用于上传规则 PDF（docs/knowledge/*.pdf）并查看已入库文档，支撑 AI 的 policy_service 技能检索（用户故事 7）。
  接口（SPEC-02 §3.2）：
    GET  /api/v1/knowledge         → [{"id", "file_name", "content", "created_at"}]
    POST /api/v1/knowledge/upload  → multipart file（仅 PDF，≤10MB）→ {"file_name", "chunks"}
  交互：支持点击"选择文件"或拖拽 PDF 到上传区；前端先校验后缀和大小（≤10MB），后端也会二次校验（非 PDF 返回 400）。
-->
<script setup>
import { onMounted, ref } from 'vue'
import { listKnowledge, uploadKnowledge } from '../api.js'
import { dateTime } from '../format.js'

const MAX_BYTES = 10 * 1024 * 1024 // 10MB（SPEC-02 §3.2）
const PREVIEW_LEN = 120 // 默认预览字数，太长可点击展开

const items = ref([])
const expanded = ref({}) // id → 是否展开全文
const dragging = ref(false)
const uploading = ref(false)
const loading = ref(false)
const error = ref('')
const notice = ref('')
const fileInput = ref(null)

/** 加载已入库知识列表。 */
async function load() {
  loading.value = true
  error.value = ''
  try {
    items.value = await listKnowledge()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

/** 校验并上传单个 PDF 文件；成功后刷新列表。 */
async function handleFile(file) {
  if (!file) return
  error.value = ''
  notice.value = ''
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    error.value = '仅支持上传 PDF 文件（.pdf）'
    return
  }
  if (file.size > MAX_BYTES) {
    error.value = '文件超过 10MB 限制'
    return
  }
  uploading.value = true
  try {
    const res = await uploadKnowledge(file)
    notice.value = `上传成功：${res.file_name}（共入库 ${res.chunks} 个片段）`
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    uploading.value = false
    // 清空 input 值，允许重新选择同一个文件名再次上传
    if (fileInput.value) fileInput.value.value = ''
  }
}

function onPick(e) {
  handleFile(e.target.files?.[0])
}

function onDrop(e) {
  dragging.value = false
  handleFile(e.dataTransfer?.files?.[0])
}

/** 内容截断预览。 */
function preview(item) {
  const text = item.content || ''
  if (expanded.value[item.id] || text.length <= PREVIEW_LEN) return text
  return text.slice(0, PREVIEW_LEN) + '…'
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="h">知识库</div>

    <!-- 上传区：支持拖拽与点击选择 -->
    <div
      class="drop"
      :class="{ over: dragging }"
      data-testid="dropzone"
      @dragover.prevent="dragging = true"
      @dragleave="dragging = false"
      @drop.prevent="onDrop"
    >
      <input ref="fileInput" type="file" accept=".pdf,application/pdf" style="display: none" data-testid="file-input" @change="onPick" />
      <div>
        把规则 PDF 拖到这里，或
        <button class="btn" :disabled="uploading" data-testid="pick-btn" @click="fileInput?.click()">
          {{ uploading ? '上传解析中…' : '选择文件' }}
        </button>
      </div>
      <div class="muted" style="margin-top: 6px">仅支持 PDF（≤10MB）· 上传后自动解析文本入库</div>
    </div>

    <div v-if="error" class="alert err" style="margin-top: 12px" data-testid="error">{{ error }}</div>
    <div v-if="notice" class="alert okk" style="margin-top: 12px" data-testid="notice">{{ notice }}</div>

    <div class="row" style="margin: 20px 0 8px">
      <div class="h2" style="margin: 0">已入库知识（{{ items.length }}）</div>
      <button class="btn ghost" style="margin-left: auto" :disabled="loading" @click="load">刷新</button>
    </div>

    <table data-testid="knowledge-table">
      <thead>
        <tr><th style="width: 220px">文件名</th><th>内容预览</th><th style="width: 160px">入库时间</th></tr>
      </thead>
      <tbody>
        <tr v-for="k in items" :key="k.id" data-testid="knowledge-row">
          <td><b>{{ k.file_name }}</b></td>
          <td class="muted">
            {{ preview(k) }}
            <a
              v-if="(k.content || '').length > PREVIEW_LEN"
              style="margin-left: 6px"
              data-testid="toggle-expand"
              @click="expanded[k.id] = !expanded[k.id]"
              >{{ expanded[k.id] ? '收起' : '展开' }}</a
            >
          </td>
          <td>{{ dateTime(k.created_at) }}</td>
        </tr>
        <tr v-if="!loading && !items.length"><td colspan="3" class="empty">暂无已入库文档，请先上传规则 PDF</td></tr>
      </tbody>
    </table>
  </div>
</template>
