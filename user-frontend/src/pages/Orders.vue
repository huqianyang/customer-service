<!--
  原型第 6 页：我的订单（路径 /me/orders）。AI 动作 browse_orders 落到本页。
  接口：GET /orders（SPEC-02 §1.4）；待支付订单可取消 POST /orders/{id}/cancel（幂等）。
  状态筛选在前端做（订单量小，接口一次返回全部）："退费"页签 = 已退费 + 部分退费。
  取消是写操作，只能由学员在此点击触发，AI 不调用（SPEC-02 §1.4）。
-->
<script setup>
import { computed, onMounted, ref } from 'vue'
import { listOrders, cancelOrder, uuid } from '../api.js'
import { money, dateOnly, statusTone } from '../format.js'

const orders = ref([])
const error = ref('')
const notice = ref('')
const loading = ref(true)

/** 页签 → 该页签包含的订单状态（null 表示全部）。状态码见原型第 6 页标注。 */
const TABS = [
  { key: 'all', label: '全部', statuses: null },
  { key: 'pending', label: '待支付', statuses: ['pending'] },
  { key: 'paid', label: '已支付', statuses: ['paid'] },
  { key: 'completed', label: '已完成', statuses: ['completed'] },
  { key: 'refund', label: '退费', statuses: ['partial_refunded', 'refunded'] },
]
const tab = ref('all')

const shown = computed(() => {
  const t = TABS.find((x) => x.key === tab.value)
  return t.statuses ? orders.value.filter((o) => t.statuses.includes(o.order_status)) : orders.value
})

async function load() {
  try {
    orders.value = await listOrders()
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}
onMounted(load)

// 每个订单一个幂等键：取消失败（如网络抖动）后重试复用同一个 key，服务端不会重复处理（SPEC-02 §0.3）
const cancelKeys = {}

/** 取消待支付订单。成功或"已经是取消状态"（ALREADY_CANCELLED）都刷新列表。 */
async function cancel(o) {
  if (!window.confirm(`确定取消订单 ${o.id} 吗？`)) return
  notice.value = ''
  error.value = ''
  cancelKeys[o.id] ??= uuid()
  try {
    const r = await cancelOrder(o.id, cancelKeys[o.id])
    notice.value = r.code === 'ALREADY_CANCELLED' ? `订单 ${o.id} 已经是取消状态` : `订单 ${o.id} 已取消`
    await load()
  } catch (e) {
    // ORDER_NOT_CANCELLABLE 等业务失败：message 里写明了当前状态
    error.value = e.message
  }
}
</script>

<template>
  <div class="page">
    <div class="tabs">
      <span v-for="t in TABS" :key="t.key" :class="{ on: tab === t.key }" :data-testid="'tab-' + t.key" @click="tab = t.key">{{ t.label }}</span>
    </div>
    <div v-if="error" class="alert err" style="margin-bottom: 8px">{{ error }}</div>
    <div v-if="notice" class="alert okk" style="margin-bottom: 8px">{{ notice }}</div>
    <div v-if="loading" class="empty">加载中…</div>
    <table v-else data-testid="order-table">
      <thead><tr><th>订单号</th><th>课程</th><th>金额</th><th>下单时间</th><th>状态</th><th></th></tr></thead>
      <tbody>
        <tr v-for="o in shown" :key="o.id" :data-testid="'order-' + o.id">
          <td>{{ o.id }}</td>
          <td>{{ o.items.map((i) => i.course_name).join('、') }}</td>
          <td>{{ money(o.total_amount) }}</td>
          <td>{{ dateOnly(o.created_at) }}</td>
          <td><span class="tag" :class="statusTone(o.order_status)">{{ o.order_status_label }}</span></td>
          <td>
            <router-link :to="'/me/orders/' + o.id">详情</router-link>
            <template v-if="o.order_status === 'pending'"> · <a data-testid="cancel" @click="cancel(o)">取消</a></template>
          </td>
        </tr>
        <tr v-if="!shown.length"><td colspan="6" class="empty">暂无订单</td></tr>
      </tbody>
    </table>
  </div>
</template>
