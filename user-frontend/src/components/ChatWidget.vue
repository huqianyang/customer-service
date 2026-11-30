<!--
  原型第 9 页：AI 客服浮窗（所有学员端页面右下角常驻，标注 F）。
  组成：右下角按钮（收起态）/ 聊天面板（展开态：左侧消息流 + 输入框 + 快捷问题，右侧"我的班次"卡片）。
  消息渲染（SPEC-02 §3.1 四种 reply_type，原型第 9 页标注 2）：
    ANSWER          文本 + 可选 page_action 按钮（点击跳转到白名单页面）
    CLARIFY         文本 + choices 候选卡片（点击以 type=object 消息发送）
    DECLINE         纯文本
    REQUEST_HANDOFF 文本；排队 / 接入状态由顶部标签和底部系统提示表达
    {kind:"error"}  AI 服务失败时的固定文案，红色显示
    HUMAN 角色      人工客服的文字回复
  状态与网络全部在 chatStore.js，本组件只负责显示和把用户操作转给 store。
-->
<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { chat, MODE_LABELS, openChat, closeChat, startChat, sendText, sendObject, resend } from '../chatStore.js'
import { listEnrollments } from '../api.js'

const router = useRouter()
const input = ref('')
const listEl = ref(null)
const cohorts = ref([]) // 侧栏"我的班次"

/** 快捷问题（原型标注 3）：点击即作为文字消息发送，降低首次使用门槛。 */
const QUICK = ['我的学习进度', '退费规则', '我的订单', '转人工']

onMounted(async () => {
  startChat() // 登录后就连上实时通道，窗口收起时也能收到客服消息
  try {
    cohorts.value = await listEnrollments()
  } catch {
    // 侧栏拿不到班次不影响聊天本身
  }
})

/** 新消息到来 / 展开窗口时滚动到底部。等 DOM 更新后再滚，否则高度还是旧的。 */
watch(
  () => [chat.messages.length, chat.waitingAI, chat.open],
  async () => {
    await nextTick()
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight
  },
)

function send() {
  const t = input.value
  input.value = ''
  sendText(t)
}

/**
 * 点击 AI 给出的页面动作按钮。
 * 只允许站内路径（以 / 开头且不是 //）：AI 输出已被后端白名单约束，这里再兜一层，防止被诱导跳到外站。
 */
function go(action) {
  if (typeof action.href === 'string' && /^\/(?!\/)/.test(action.href)) {
    router.push(action.href)
    closeChat() // 收起窗口，让学员看到跳转后的页面；点右下角按钮可随时回来
  }
}

/** 点候选卡片或侧栏班次卡片：以对象消息发送。 */
function pick(choice) {
  sendObject(choice)
}
function pickCohort(e) {
  sendObject({ object_type: 'cohort', object_id: e.cohort_id, label: `${e.course_name} · ${e.enroll_status_label}` })
}

/** 学员消息的显示文本：对象消息显示"[对象消息] 标签"（与原型一致）。 */
function userText(m) {
  return m.type === 'object' ? `[选择] ${m.content.label || m.content.object_id}` : m.content.text
}
</script>

<template>
  <div v-if="!chat.open" class="fab" data-testid="fab">
    <button class="btn pri" @click="openChat">
      💬 学习顾问<span v-if="chat.unread" style="margin-left: 6px; background: #fff; color: #e5484d; border-radius: 10px; padding: 0 6px">{{ chat.unread }}</span>
    </button>
  </div>

  <div v-else class="chat-panel" data-testid="panel">
    <div class="chat">
      <div class="chat-head">
        <span class="avatar"></span><b>学习顾问</b>
        <span class="tag" :class="MODE_LABELS[chat.mode]?.tone" style="margin-left: auto" data-testid="mode">{{ MODE_LABELS[chat.mode]?.text }}</span>
        <a data-testid="close" @click="closeChat">收起 ✕</a>
      </div>

      <div ref="listEl" class="msgs">
        <div class="welcome">
          Hi，我是你的学习顾问助手<br />
          <span class="muted">可以帮你查课程、报名状态、学习进度、作业考试、订单和退费</span>
        </div>
        <div v-if="chat.messages.length" class="sys"><span>— 以上是历史消息 —</span></div>

        <template v-for="m in chat.messages" :key="m.message_id">
          <!-- 学员自己的消息 -->
          <div v-if="m.role === 'USER'" class="msg me" data-testid="msg-user">
            <span class="avatar"></span>
            <div>
              <div class="bubble">{{ userText(m) }}</div>
              <div v-if="m.failed" class="muted" style="color: #e5484d">发送失败 · <a @click="resend(m)">重发</a></div>
            </div>
          </div>
          <!-- AI / 人工客服的消息 -->
          <div v-else class="msg" :data-testid="m.role === 'AI' ? 'msg-ai' : 'msg-human'">
            <span class="avatar"></span>
            <div>
              <div class="who">{{ m.role === 'HUMAN' ? '学习顾问（人工）' : '学习顾问 AI' }}</div>
              <div class="bubble">
                <span :style="m.content.kind === 'error' ? 'color:#e5484d' : ''">{{ m.content.text }}</span>
                <!-- ANSWER：页面动作按钮 -->
                <div v-if="m.content.page_action" class="action-card" data-testid="page-action" @click="go(m.content.page_action)">
                  <div>
                    <b>{{ m.content.page_action.label }}</b>
                    <div class="muted">{{ m.content.page_action.description }}</div>
                  </div>
                  <span>→</span>
                </div>
                <!-- CLARIFY：候选卡片 -->
                <div v-if="m.content.choices?.length" class="choices">
                  <button v-for="c in m.content.choices" :key="c.object_id" class="choice" data-testid="choice" @click="pick(c)">
                    <b>{{ c.object_id }}</b><br /><span class="muted">{{ c.label }}<template v-if="c.description"> · {{ c.description }}</template></span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </template>

        <div v-if="chat.waitingAI" class="typing" data-testid="typing">学习顾问 AI 正在输入…</div>
        <div v-if="chat.mode === 'QUEUED'" class="sys" data-testid="sys-queued"><span>排队中 · 学习顾问接入后会在这里回复你</span></div>
        <div v-if="chat.mode === 'HUMAN'" class="sys" data-testid="sys-human"><span>学习顾问已接入，你现在是和真人沟通</span></div>
      </div>

      <div v-if="chat.error" class="alert err" style="margin: 0 10px" data-testid="chat-error">{{ chat.error }}</div>
      <div class="quick">
        <span v-for="q in QUICK" :key="q" class="tag pick" data-testid="quick" @click="sendText(q)">{{ q }}</span>
      </div>
      <div class="composer">
        <input v-model="input" type="text" placeholder="输入你的问题，Enter 发送" maxlength="2000" data-testid="input" @keyup.enter="send" />
        <button class="btn pri" data-testid="send" @click="send">发送</button>
      </div>
    </div>

    <div class="side">
      <div class="h2">我的班次</div>
      <div v-if="!cohorts.length" class="muted">暂无班次</div>
      <div v-for="e in cohorts" :key="e.cohort_id" class="box click" style="margin-bottom: 8px; font-size: 12px" data-testid="side-cohort" @click="pickCohort(e)">
        {{ e.course_name }}<br /><span class="muted">{{ e.cohort_id }} · {{ e.enroll_status_label }}</span>
      </div>
      <div class="muted" style="margin-top: 8px">点击班次卡片可直接询问该班次</div>
    </div>
  </div>
</template>
