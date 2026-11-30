<!--
  原型第 3 页：课程详情（路径 /courses/:id）。
  接口：GET /courses/{id}（含 modules）、GET /courses/{id}/cohorts（SPEC-02 §1.2）。
  班次表：已结课班次整行置灰、按钮禁用；录播班次显示"购买即学"、名额不限。
  "立即报名"只是占位：PRD 本期只做订单查询 / 取消 / 退费，不做报名下单（原型第 3 页标注）。
-->
<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { getCourse, listCohorts } from '../api.js'
import { money, dateOnly } from '../format.js'

const route = useRoute()
const course = ref(null)
const cohorts = ref([])
const tab = ref('cohorts')
const error = ref('')
const notice = ref('')

onMounted(async () => {
  try {
    // 课程信息和班次互不依赖，并行请求更快
    ;[course.value, cohorts.value] = await Promise.all([getCourse(route.params.id), listCohorts(route.params.id)])
  } catch (e) {
    error.value = e.message
  }
})

/** 录播班次没有固定开课日期（SPEC-02 §1.2：录播恒为 ongoing）。 */
const isRecorded = (c) => c.delivery_mode === 'online_recorded'
</script>

<template>
  <div class="page">
    <div v-if="error" class="alert err">{{ error }}</div>
    <template v-else-if="course">
      <div class="muted" style="margin-bottom: 8px">
        <router-link to="/courses">课程</router-link> › {{ course.category.l1 }} › {{ course.category.l2 }} › {{ course.category.l3 }}
      </div>
      <div class="grid" style="grid-template-columns: 360px 1fr">
        <div class="cover" style="height: 220px; font-size: 20px">{{ course.name }}</div>
        <div>
          <div class="h">{{ course.name }}</div>
          <div class="muted">{{ course.id }} · {{ course.product_name }}</div>
          <p>{{ course.description }}</p>
          <div class="row">
            <b style="font-size: 22px" data-testid="price">{{ money(course.sale_price) }}</b>
            <s class="muted">{{ money(course.original_price) }}</s>
            <span v-for="l in course.delivery_mode_labels" :key="l" class="tag">{{ l }}</span>
            <span class="muted">★ {{ course.avg_score }}</span>
          </div>
        </div>
      </div>

      <div class="tabs" style="margin-top: 20px">
        <span :class="{ on: tab === 'cohorts' }" @click="tab = 'cohorts'">可报名班次</span>
        <span :class="{ on: tab === 'modules' }" @click="tab = 'modules'">课程模块</span>
      </div>
      <div v-if="notice" class="alert" style="margin-bottom: 8px">{{ notice }}</div>

      <table v-if="tab === 'cohorts'" data-testid="cohort-table">
        <thead>
          <tr><th>班次</th><th>授课方式</th><th>开课 - 结课</th><th>班主任</th><th>名额</th><th></th></tr>
        </thead>
        <tbody>
          <tr v-for="c in cohorts" :key="c.id" :class="{ dim: c.status === 'finished' }">
            <td>{{ c.name }}</td>
            <td>{{ c.delivery_mode_label }}</td>
            <td>{{ isRecorded(c) ? '购买即学' : dateOnly(c.start_date) + ' ~ ' + dateOnly(c.end_date) }}</td>
            <td>{{ c.head_teacher_name || '—' }}</td>
            <td>{{ c.status === 'finished' ? '已结课' : isRecorded(c) ? '不限' : c.enrolled_count + '/' + c.capacity }}</td>
            <td>
              <button v-if="c.status === 'finished'" class="btn" disabled>已结课</button>
              <button v-else class="btn pri" @click="notice = '报名下单暂未开放（本期仅支持订单查询、取消和退费）'">立即报名</button>
            </td>
          </tr>
          <tr v-if="!cohorts.length"><td colspan="6" class="empty">暂无班次</td></tr>
        </tbody>
      </table>

      <table v-else data-testid="module-table">
        <thead><tr><th>阶段</th><th>模块</th><th>课时数</th><th>总学时</th></tr></thead>
        <tbody>
          <tr v-for="m in course.modules" :key="m.module_name + m.stage_no">
            <td>第 {{ m.stage_no }} 阶段</td><td>{{ m.module_name }}</td><td>{{ m.lesson_count }}</td><td>{{ m.total_hours }}</td>
          </tr>
          <tr v-if="!course.modules.length"><td colspan="4" class="empty">暂无模块信息</td></tr>
        </tbody>
      </table>
    </template>
    <div v-else class="empty">加载中…</div>
  </div>
</template>
