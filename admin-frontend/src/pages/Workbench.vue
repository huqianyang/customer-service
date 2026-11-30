<!--
  原型第 10 页：客服工作台（路径 /workbench，staff）。用户故事 8 的人工侧。
  三栏布局：
    左  待处理会话列表  GET /handoffs（排队中 WAITING + 已接入 ACTIVE，按时间升序）
    中  会话消息        GET /handoffs/{id}/messages（含 AI 阶段完整上下文）+ 回复框 POST /handoffs/{id}/messages
    右  工单信息        AI 摘要、学员、接入 POST /accept / 结束 POST /resolve
  实时：订阅 WebSocket staff 频道（realtime.js）：有新消息就刷新列表，正在看的会话直接追加消息；
        断线重连后重新拉列表和当前会话，补齐漏掉的内容。
  关键规则（SPEC-02 §2.2、SPEC-04 §3）：
    - 只有 ACTIVE 且接入人是自己才能回复，否则回复框禁用（后端同样会校验并返回 409）；
    - 接入遇到 409 = 被别的顾问抢先，提示并刷新列表；
    - 顾问自己的回复和结束语不会推给顾问，所以回复成功后主动重拉一次会话消息。
  与原型的差异：原型右侧"学员快捷信息"（订单/班次）需要顾问读取学员业务数据，SPEC 权限矩阵里 /me、/orders 只允许学员本人访问，
  本期不做。
-->
<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { listHandoffs, getHandoffMessages, acceptHandoff, replyHandoff, resolveHandoff } from '../api.js'
import { startRealtime } from '../realtime.js'
import { session } from '../auth.js'
import { ago } from '../format.js'

const handoffs = ref([])
const selectedId = ref('')
const messages = ref([])
const connected = ref(false)
const error = ref('')
const notice = ref('')
const replyText = ref('')
const busy = ref(false)
const msgsEl = ref(null)

const selected = computed(() => handoffs.value.find((h) => h.id === selectedId.value) || null)
/** 能回复：已接入且接入人是自己（SPEC-02 §2.2 调整说明）。 */
const canReply = computed(() => selected.value?.status === 'ACTIVE' && selected.value.staff_id === session.userId)
const statusText = (s) => (s === 'WAITING' ? '排队中' : '已接入')
const roleText = { USER: '学员', AI: 'AI', HUMAN: '顾问（人工）' }

/** 刷新待处理列表；当前选中的工单若已结束（不在列表里）则取消选中。 */
async function loadList() {
  try {
    handoffs.value = await listHandoffs()
    if (selectedId.value && !selected.value) {
      selectedId.value = ''
      messages.value = []
    }
  } catch (e) {
    error.value = e.message
  }
}

/** 拉取当前选中会话的消息并滚到底部。 */
async function loadMessages() {
  if (!selectedId.value) return
  try {
    const r = await getHandoffMessages(selectedId.value)
    messages.value = r.messages
    scrollBottom()
  } catch (e) {
    error.value = e.message
  }
}

function scrollBottom() {
  // 等 DOM 更新后再滚动
  setTimeout(() => {
    if (msgsEl.value) msgsEl.value.scrollTop = msgsEl.value.scrollHeight
  }, 0)
}

async function select(h) {
  selectedId.value = h.id
  notice.value = ''
  error.value = ''
  await loadMessages()
}

/** 接入：WAITING → ACTIVE。409 表示被别人抢先。 */
async function accept() {
  busy.value = true
  error.value = ''
  try {
    await acceptHandoff(selectedId.value)
    notice.value = '已接入，可以开始回复学员'
  } catch (e) {
    error.value = e.status === 409 ? '该会话已被其他顾问接入或已结束' : e.message
  } finally {
    busy.value = false
    await loadList()
    await loadMessages()
  }
}

/** 发送回复。成功后重拉消息（顾问自己的回复不会通过 WebSocket 推给顾问）。 */
async function reply() {
  const text = replyText.value.trim()
  if (!text || !canReply.value) return
  busy.value = true
  error.value = ''
  try {
    await replyHandoff(selectedId.value, text)
    replyText.value = ''
    await loadMessages()
  } catch (e) {
    error.value = e.message
    await loadList() // 状态可能已变化（如被结束），刷新让界面与服务端一致
  } finally {
    busy.value = false
  }
}

/** 结束服务：会话切回 AI，学员会收到结束语。 */
async function resolve() {
  if (!window.confirm('确定结束本次人工服务吗？结束后会话将切回 AI。')) return
  busy.value = true
  error.value = ''
  try {
    await resolveHandoff(selectedId.value)
    notice.value = '服务已结束'
    selectedId.value = ''
    messages.value = []
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
    await loadList()
  }
}

/** WebSocket 事件：刷新列表；若属于当前会话则追加（按 message_id 去重）。 */
function onRealtime(ev) {
  loadList()
  if (selected.value && ev.conversation_id === selected.value.conversation_id) {
    if (!messages.value.some((m) => m.message_id === ev.message_id)) {
      messages.value.push({ message_id: ev.message_id, role: ev.role, message_type: 'text', content: ev.content, created_at: ev.created_at })
      scrollBottom()
    }
  }
}

let stop = () => {}
onMounted(() => {
  loadList()
  stop = startRealtime({
    onMessage: onRealtime,
    // 每次（重新）连上都补拉一次，防止断线期间漏事件
    onConnected: () => {
      loadList()
      loadMessages()
    },
    onStatus: (ok) => (connected.value = ok),
  })
})
onUnmounted(() => stop())
</script>

<template>
  <div class="work">
    <!-- 左：待处理会话 -->
    <div class="queue" data-testid="queue">
      <div class="row" style="padding: 10px 12px; border-bottom: 1px solid var(--line)">
        <b>待处理会话</b><span class="tag">{{ handoffs.length }}</span>
        <span class="tag" :class="connected ? 'ok' : 'bad'" style="margin-left: auto" data-testid="ws">{{ connected ? '实时已连接' : '连接中…' }}</span>
      </div>
      <div v-if="!handoffs.length" class="empty">暂无待处理会话</div>
      <div
        v-for="h in handoffs"
        :key="h.id"
        class="queue-item"
        :class="{ on: h.id === selectedId }"
        data-testid="queue-item"
        @click="select(h)"
      >
        <div class="row" style="justify-content: space-between; gap: 8px">
          <b>{{ h.user_id }}</b>
          <span class="tag" :class="h.status === 'WAITING' ? 'warn' : 'ok'">{{ statusText(h.status) }}</span>
        </div>
        <div class="muted">{{ h.summary }}</div>
        <div class="muted">{{ ago(h.created_at) }}</div>
      </div>
    </div>

    <!-- 中：会话 -->
    <div class="conv">
      <template v-if="selected">
        <div class="chat-head"><b>{{ selected.user_id }}</b><span class="muted">{{ selected.conversation_id }}</span></div>
        <div ref="msgsEl" class="msgs" data-testid="msgs">
          <div v-for="m in messages" :key="m.message_id" class="msg" :class="{ staff: m.role === 'HUMAN' }" data-testid="msg">
            <div class="who">{{ roleText[m.role] || m.role }}</div>
            <div class="bubble">
              {{ m.message_type === 'object' ? '[选择] ' + (m.content.label || m.content.object_id) : m.content.text }}
              <template v-if="m.content.page_action"> [{{ m.content.page_action.label }}]</template>
            </div>
          </div>
        </div>
        <div v-if="error" class="alert err" style="margin: 0 10px" data-testid="error">{{ error }}</div>
        <div v-if="notice" class="alert okk" style="margin: 0 10px">{{ notice }}</div>
        <div class="composer">
          <input
            v-model="replyText"
            type="text"
            maxlength="2000"
            :disabled="!canReply || busy"
            :placeholder="canReply ? '输入回复内容，Enter 发送' : '接入后才能回复'"
            data-testid="reply-input"
            @keyup.enter="reply"
          />
          <button class="btn pri" :disabled="!canReply || busy || !replyText.trim()" data-testid="reply-send" @click="reply">发送</button>
        </div>
      </template>
      <div v-else class="empty">从左侧选择一个会话</div>
    </div>

    <!-- 右：工单信息 -->
    <div class="side">
      <template v-if="selected">
        <div class="h2">工单信息</div>
        <div class="muted">AI 摘要</div>
        <p data-testid="summary">{{ selected.summary }}</p>
        <div class="muted">学员</div>
        <p>{{ selected.user_id }}</p>
        <div class="muted">状态</div>
        <p>{{ statusText(selected.status) }}<template v-if="selected.staff_id">（{{ selected.staff_id }}）</template></p>
        <button v-if="selected.status === 'WAITING'" class="btn pri" style="width: 100%" :disabled="busy" data-testid="accept" @click="accept">接入</button>
        <button
          v-else-if="selected.staff_id === session.userId"
          class="btn danger"
          style="width: 100%"
          :disabled="busy"
          data-testid="resolve"
          @click="resolve"
        >
          结束服务
        </button>
        <div v-else class="muted">该会话由 {{ selected.staff_id }} 处理</div>
      </template>
    </div>
  </div>
</template>
