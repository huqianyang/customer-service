<!--
  原型第 4 页：我的学习（路径 /me）。AI 动作 browse_enrollments 落到本页。
  接口：GET /me/learning-summary（顶部统计）、GET /me/enrollments（班次卡片）（SPEC-02 §1.3）。
  说明：原型里"最近连续学习 12 天"在接口里没有对应字段，改为展示接口提供的"最近学习"班次与时间。
-->
<script setup>
import { onMounted, ref } from 'vue'
import { getLearningSummary, listEnrollments } from '../api.js'
import { dateTime, statusTone } from '../format.js'

const summary = ref(null)
const enrollments = ref([])
const error = ref('')

onMounted(async () => {
  try {
    ;[summary.value, enrollments.value] = await Promise.all([getLearningSummary(), listEnrollments()])
  } catch (e) {
    error.value = e.message
  }
})
</script>

<template>
  <div class="page">
    <div v-if="error" class="alert err">{{ error }}</div>
    <template v-else>
      <div v-if="summary" class="grid g4" style="margin-bottom: 20px" data-testid="summary">
        <div class="box kpi"><div class="num">{{ summary.enrollment_count }}</div><div class="muted">已报名班次</div></div>
        <div class="box kpi"><div class="num">{{ summary.active_count }}</div><div class="muted">学习中</div></div>
        <div class="box kpi"><div class="num">{{ summary.completed_count }}</div><div class="muted">已完成</div></div>
        <div class="box kpi">
          <div class="num" style="font-size: 16px; line-height: 38px">{{ dateTime(summary.last_study_at) }}</div>
          <div class="muted">最近学习{{ summary.last_study_cohort_name ? '：' + summary.last_study_cohort_name : '' }}</div>
        </div>
      </div>

      <div class="h2">我的班次</div>
      <div v-if="!enrollments.length" class="empty">你还没有报名任何班次，去<router-link to="/courses">课程</router-link>看看吧</div>
      <div class="grid g3">
        <router-link
          v-for="e in enrollments"
          :key="e.cohort_id"
          :to="'/me/enrollments/' + e.cohort_id"
          class="box click"
          style="color: inherit; text-decoration: none"
          data-testid="enrollment-card"
        >
          <div class="row" style="justify-content: space-between">
            <b>{{ e.course_name }}</b>
            <span class="tag" :class="statusTone(e.enroll_status)">{{ e.enroll_status_label }}</span>
          </div>
          <div class="muted">{{ e.cohort_name }} · {{ e.delivery_mode_label }}</div>
          <div style="margin: 10px 0 4px" class="muted">学习进度 {{ e.progress_percent }}%</div>
          <div class="bar"><i :style="{ width: e.progress_percent + '%' }"></i></div>
        </router-link>
      </div>
    </template>
  </div>
</template>
