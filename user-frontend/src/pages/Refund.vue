<!--
  原型第 8 页：申请退费（路径 /me/orders/:id/refund）。AI 动作 apply_refund 直接落到本页。
  步骤：① 选明细（只有 refundable=true 可选，其余置灰并写明原因）② 选退费原因（4 个 refund_type）③ 补充说明（≤300 字）。
  金额：选中明细后调 GET /order-items/{id}/refund-quote 显示"预计退款"和公式（SPEC-02 §1.5，只计算不落库）。
        提交时不传金额，由服务端重新计算（apply_amount 不接受前端传入）。
  提交：POST /order-items/{id}/refund-requests，带 Idempotency-Key（SPEC-02 §0.3）：
        每选一个明细生成一个 key，提交失败重试复用同一个 key；换明细换 key（同一 key 用于不同操作服务端会返回 409）。
        成功（含 ALREADY_EXISTS）后跳回订单详情的退费记录区。这是写操作，只能学员在页面点击，AI 不能代提交。
  可用 query 预选：?item=ITEM_xxx 预选明细，?type=schedule_conflict 预选原因（对应原型标注"按对话里学员说的原因预选"）。
-->
<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getOrder, getRefundQuote, submitRefund, uuid } from '../api.js'
import { money } from '../format.js'

const route = useRoute()
const router = useRouter()
const order = ref(null)
const error = ref('')

const TYPES = [
  { value: 'personal_reason', label: '个人原因' },
  { value: 'course_unsatisfied', label: '课程不满意' },
  { value: 'schedule_conflict', label: '时间冲突' },
  { value: 'duplicate_purchase', label: '重复购买' },
]
const itemId = ref('')
const refundType = ref(TYPES.some((t) => t.value === route.query.type) ? route.query.type : 'personal_reason')
const reason = ref('')
const quote = ref(null)
const quoteError = ref('')
const submitting = ref(false)
let idemKey = uuid() // 当前明细对应的幂等键

onMounted(async () => {
  try {
    order.value = await getOrder(route.params.id)
    const items = order.value.items
    // 预选：query 指定且可退 > 第一个可退明细
    const want = items.find((i) => i.id === route.query.item && i.refundable) || items.find((i) => i.refundable)
    if (want) itemId.value = want.id
  } catch (e) {
    error.value = e.message
  }
})

/** 切换明细：换幂等键并重新预估金额。 */
watch(itemId, async (id) => {
  idemKey = uuid()
  quote.value = null
  quoteError.value = ''
  if (!id) return
  try {
    quote.value = await getRefundQuote(id)
  } catch (e) {
    quoteError.value = e.message
  }
})

const hasRefundable = computed(() => (order.value?.items || []).some((i) => i.refundable))
const canSubmit = computed(() => !!itemId.value && !!quote.value?.refundable && !submitting.value && reason.value.length <= 300)

/** 提交退费申请；成功后回订单详情的退费记录区。 */
async function submit() {
  submitting.value = true
  error.value = ''
  try {
    await submitRefund(itemId.value, { refund_type: refundType.value, reason: reason.value.trim() || undefined }, idemKey)
    router.push(`/me/orders/${route.params.id}?section=refunds`)
  } catch (e) {
    // REFUND_NOT_ALLOWED 等：message 即不可退原因；保留表单让学员看到原因
    error.value = e.message
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page" style="max-width: 720px">
    <div class="muted"><router-link :to="'/me/orders/' + route.params.id">← 订单 {{ route.params.id }}</router-link></div>
    <div class="h" style="margin-top: 8px">申请退费</div>
    <div v-if="error" class="alert err" style="margin-bottom: 12px" data-testid="error">{{ error }}</div>

    <template v-if="order">
      <div v-if="!hasRefundable" class="alert" data-testid="none">该订单当前没有可退费的明细，不能提交退费申请。</div>

      <div class="field">
        <label>1. 选择要退费的班次</label>
        <div
          v-for="i in order.items"
          :key="i.id"
          class="radio"
          :class="{ on: itemId === i.id, off: !i.refundable }"
          :data-testid="'item-' + i.id"
          @click="i.refundable && (itemId = i.id)"
        >
          <input type="radio" :checked="itemId === i.id" :disabled="!i.refundable" />
          <div>
            <b>{{ i.course_name }} · {{ i.cohort_name }}</b>
            <div class="muted">
              {{ i.id }} · 实付 {{ money(i.payable_amount) }}
              <template v-if="!i.refundable"> · 不可退：{{ i.refund_block_reason }}</template>
            </div>
          </div>
        </div>
      </div>

      <div class="field">
        <label>2. 退费原因</label>
        <div class="row wrap" style="gap: 8px">
          <span
            v-for="t in TYPES"
            :key="t.value"
            class="tag pick"
            :class="{ sel: refundType === t.value }"
            :data-testid="'type-' + t.value"
            @click="refundType = t.value"
            >{{ t.label }}</span
          >
        </div>
      </div>

      <div class="field">
        <label>3. 补充说明（选填）</label>
        <textarea v-model="reason" rows="3" maxlength="300" placeholder="请描述具体情况，最多 300 字" data-testid="reason"></textarea>
      </div>

      <div v-if="quote" class="alert" data-testid="quote">
        <template v-if="quote.refundable">
          预计退款 <b data-testid="quote-amount">{{ money(quote.apply_amount) }}</b> = {{ quote.formula }}。<br />
        </template>
        <template v-else>该明细不可退：{{ quote.refund_block_reason }}<br /></template>
        提交后 3 个工作日内审核，审核通过后 7 个工作日内原路退回，最终以审核结果为准（详见《课程退费规则》）。
      </div>
      <div v-if="quoteError" class="alert err">{{ quoteError }}</div>

      <div class="row" style="margin-top: 16px">
        <button class="btn pri" data-testid="submit" :disabled="!canSubmit" @click="submit">
          {{ submitting ? '提交中…' : '确认提交退费申请' }}
        </button>
        <router-link :to="'/me/orders/' + route.params.id" class="btn ghost">取消</router-link>
      </div>
    </template>
  </div>
</template>
