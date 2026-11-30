<!--
  原型第 7 页：订单详情（路径 /me/orders/:id）。AI 动作 open_order_detail 落到本页；
  view_refunds 带 `?section=refunds`，加载完成后自动滚动到"退费记录"区（原型标注 2）。
  接口：GET /orders/{id}、/orders/{id}/payments、/refund-requests?order_id=（SPEC-02 §1.4–1.5）。
  "申请退费"按钮：订单里至少一个明细 refundable=true 才可用，否则置灰并提示原因；
  是否可退完全以服务端的 refundable / refund_block_reason 为准，前端不自己判断（SPEC-02 §1.4）。
-->
<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getOrder, listPayments, listRefunds } from '../api.js'
import { money, dateTime, statusTone } from '../format.js'

const route = useRoute()
const router = useRouter()
const order = ref(null)
const payments = ref([])
const refunds = ref([])
const error = ref('')

onMounted(async () => {
  try {
    const id = route.params.id
    ;[order.value, payments.value, refunds.value] = await Promise.all([getOrder(id), listPayments(id), listRefunds(id)])
    // 等 DOM 渲染出退费记录区后再滚动，否则找不到元素
    await nextTick()
    if (route.query.section === 'refunds') document.getElementById('refunds')?.scrollIntoView?.({ behavior: 'smooth' })
  } catch (e) {
    error.value = e.message
  }
})

/** 可退费的明细（refundable=true）。 */
const refundable = computed(() => (order.value?.items || []).filter((i) => i.refundable))

/** 按钮置灰时的提示：取第一个明细的不可退原因。 */
const blockReason = computed(() => (order.value?.items || []).find((i) => i.refund_block_reason)?.refund_block_reason || '当前没有可退费的明细')
</script>

<template>
  <div class="page">
    <div class="muted"><router-link to="/me/orders">← 我的订单</router-link></div>
    <div v-if="error" class="alert err" style="margin-top: 8px">{{ error }}</div>
    <template v-else-if="order">
      <div class="row" style="margin: 8px 0 16px">
        <div class="h" style="margin: 0">订单 {{ order.id }}</div>
        <span class="tag" :class="statusTone(order.order_status)">{{ order.order_status_label }}</span>
        <button
          class="btn"
          style="margin-left: auto"
          data-testid="apply-refund"
          :disabled="!refundable.length"
          :title="refundable.length ? '' : blockReason"
          @click="router.push(`/me/orders/${order.id}/refund`)"
        >
          申请退费
        </button>
      </div>
      <div v-if="!refundable.length" class="muted" style="margin: -8px 0 12px" data-testid="block-reason">不能申请退费：{{ blockReason }}</div>

      <div class="grid" style="grid-template-columns: 2fr 1fr">
        <div class="box">
          <div class="h2">订单明细</div>
          <table>
            <thead><tr><th>明细</th><th>课程 / 班次</th><th>实付</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="i in order.items" :key="i.id">
                <td>{{ i.id }}</td>
                <td>{{ i.course_name }} · {{ i.cohort_name }}</td>
                <td>{{ money(i.payable_amount) }}</td>
                <td>
                  <span class="tag" :class="statusTone(i.item_status)">{{ i.item_status_label }}</span>
                  <div v-if="!i.refundable && i.refund_block_reason" class="muted">{{ i.refund_block_reason }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="box" data-testid="payments">
          <div class="h2">支付记录</div>
          <div v-if="!payments.length" class="muted">暂无支付记录</div>
          <div v-for="p in payments" :key="p.id" style="margin-bottom: 8px">
            <div class="muted">{{ dateTime(p.paid_at) }} · {{ p.channel_label }}</div>
            <b>{{ money(p.amount) }}</b> <span class="tag" :class="statusTone(p.payment_status)">{{ p.payment_status_label }}</span>
          </div>
        </div>
      </div>

      <div id="refunds" class="box" style="margin-top: 16px" data-testid="refunds">
        <div class="h2">退费记录</div>
        <p v-if="!refunds.length" class="muted">该订单暂无退费申请。</p>
        <table v-else>
          <thead><tr><th>退费单</th><th>课程</th><th>原因</th><th>申请金额</th><th>状态</th><th>申请时间</th></tr></thead>
          <tbody>
            <tr v-for="r in refunds" :key="r.id" :data-testid="'refund-' + r.id">
              <td>{{ r.id }}</td><td>{{ r.course_name }}</td><td>{{ r.refund_type_label }}</td>
              <td>{{ money(r.apply_amount) }}</td>
              <td><span class="tag" :class="statusTone(r.refund_status)">{{ r.refund_status_label }}</span></td>
              <td>{{ dateTime(r.created_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <div v-else class="empty">加载中…</div>
  </div>
</template>
