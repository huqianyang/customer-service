<!--
  原型第 5 页：班次学习详情（路径 /me/enrollments/:cohortId）。AI 动作 open_enrollment_detail 落到本页。
  接口（SPEC-02 §1.3）：enrollments/{id}（报名信息）、enrollments/{id}/progress（顶部四张汇总卡）、
        homeworks / exams / video-history（三个标签页，切到对应标签才请求，减少无用调用）。
  重要：顶部数字直接取 progress 接口，与 AI 回答用同一口径，护栏会校验两者一致（原型标注 1）。
  与原型的差异：SPEC 没有"课次明细"接口，原型的"课次"标签改为"出勤"，展示出勤汇总。
-->
<script setup>
import { onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { getEnrollment, getProgress, listHomeworks, listExams, listVideoHistory } from '../api.js'
import { dateOnly, dateTime, statusTone } from '../format.js'

const route = useRoute()
const cohortId = route.params.cohortId
const enrollment = ref(null)
const progress = ref(null)
const error = ref('')

const tab = ref('attendance')
const TABS = [
  { key: 'attendance', label: '出勤' },
  { key: 'homeworks', label: '作业' },
  { key: 'exams', label: '考试' },
  { key: 'videos', label: '视频记录' },
]
// 各标签页的数据缓存：切回已加载过的标签不重复请求
const rows = ref({ homeworks: null, exams: null, videos: null })
const tabError = ref('')

onMounted(async () => {
  try {
    ;[enrollment.value, progress.value] = await Promise.all([getEnrollment(cohortId), getProgress(cohortId)])
  } catch (e) {
    error.value = e.message
  }
})

const LOADERS = { homeworks: listHomeworks, exams: listExams, videos: listVideoHistory }

/** 切换标签时按需加载明细。 */
watch(tab, async (t) => {
  if (t === 'attendance' || rows.value[t] !== null) return
  tabError.value = ''
  try {
    rows.value[t] = await LOADERS[t](cohortId)
  } catch (e) {
    tabError.value = e.message
  }
})
</script>

<template>
  <div class="page">
    <div class="muted"><router-link to="/me">← 我的学习</router-link></div>
    <div v-if="error" class="alert err" style="margin-top: 8px">{{ error }}</div>
    <template v-else-if="enrollment && progress">
      <div class="h" style="margin-top: 8px">
        {{ enrollment.course_name }} · {{ enrollment.cohort_name }}
        <span class="tag" :class="statusTone(enrollment.enroll_status)">{{ enrollment.enroll_status_label }}</span>
      </div>
      <div class="muted">
        {{ enrollment.cohort_id }} · 报名时间 {{ dateOnly(enrollment.enroll_at) }} · 班主任 {{ enrollment.head_teacher_name || '—' }}
      </div>

      <div class="grid g4" style="margin: 16px 0" data-testid="progress">
        <div class="box">
          <div class="muted">出勤</div>
          <b style="font-size: 22px">{{ progress.attendance.present_count }} / {{ progress.attendance.total_sessions }}</b>
          <div class="muted">缺勤 {{ progress.attendance.absent_count }} · 请假 {{ progress.attendance.leave_count }}</div>
        </div>
        <div class="box">
          <div class="muted">视频完成</div>
          <b style="font-size: 22px">{{ progress.video.completed_videos }} / {{ progress.video.total_videos }}</b>
          <div class="bar" style="margin-top: 6px"><i :style="{ width: progress.video.progress_percent + '%' }"></i></div>
        </div>
        <div class="box">
          <div class="muted">作业</div>
          <b style="font-size: 22px">{{ progress.homework.submitted_count }} / {{ progress.homework.total_homeworks }}</b>
          <div class="muted">已批改 {{ progress.homework.corrected_count }}</div>
        </div>
        <div class="box">
          <div class="muted">考试</div>
          <b style="font-size: 22px">{{ progress.exam.submitted_count }} / {{ progress.exam.total_exams }}</b>
          <div class="muted">最近成绩 {{ progress.exam.latest_score ?? '—' }}</div>
        </div>
      </div>

      <div class="tabs">
        <span v-for="t in TABS" :key="t.key" :class="{ on: tab === t.key }" :data-testid="'tab-' + t.key" @click="tab = t.key">{{ t.label }}</span>
      </div>
      <div v-if="tabError" class="alert err">{{ tabError }}</div>

      <table v-if="tab === 'attendance'" data-testid="attendance">
        <thead><tr><th>出勤</th><th>缺勤</th><th>请假</th><th>迟到</th><th>待上课</th><th>总课次</th></tr></thead>
        <tbody>
          <tr>
            <td>{{ progress.attendance.present_count }}</td><td>{{ progress.attendance.absent_count }}</td>
            <td>{{ progress.attendance.leave_count }}</td><td>{{ progress.attendance.late_count }}</td>
            <td>{{ progress.attendance.pending_count }}</td><td>{{ progress.attendance.total_sessions }}</td>
          </tr>
        </tbody>
      </table>

      <table v-else-if="tab === 'homeworks'" data-testid="homeworks">
        <thead><tr><th>作业</th><th>截止时间</th><th>状态</th><th>分数</th></tr></thead>
        <tbody>
          <tr v-for="h in rows.homeworks || []" :key="h.id">
            <td>{{ h.title }}</td><td>{{ dateTime(h.due_at) }}</td>
            <td><span class="tag" :class="statusTone(h.submit_status)">{{ h.submit_status_label }}</span></td>
            <td>{{ h.score ?? '—' }}</td>
          </tr>
          <tr v-if="rows.homeworks && !rows.homeworks.length"><td colspan="4" class="empty">暂无作业</td></tr>
        </tbody>
      </table>

      <table v-else-if="tab === 'exams'" data-testid="exams">
        <thead><tr><th>考试</th><th>考试时间</th><th>状态</th><th>成绩</th></tr></thead>
        <tbody>
          <tr v-for="x in rows.exams || []" :key="x.id">
            <td>{{ x.title }}</td><td>{{ dateTime(x.exam_at) }}</td>
            <td><span class="tag" :class="statusTone(x.submit_status)">{{ x.submit_status_label }}</span></td>
            <td>{{ x.score ?? '—' }}</td>
          </tr>
          <tr v-if="rows.exams && !rows.exams.length"><td colspan="4" class="empty">暂无考试</td></tr>
        </tbody>
      </table>

      <table v-else data-testid="videos">
        <thead><tr><th>视频</th><th>进度</th><th>最近观看</th></tr></thead>
        <tbody>
          <tr v-for="v in rows.videos || []" :key="v.video_title">
            <td>{{ v.video_title }}</td>
            <td style="width: 200px">
              <div class="bar"><i :style="{ width: v.progress_percent + '%' }"></i></div>
              <span class="muted">{{ v.progress_percent }}%{{ v.completed ? ' · 已看完' : '' }}</span>
            </td>
            <td>{{ dateTime(v.last_watched_at) }}</td>
          </tr>
          <tr v-if="rows.videos && !rows.videos.length"><td colspan="3" class="empty">暂无观看记录</td></tr>
        </tbody>
      </table>
    </template>
    <div v-else class="empty">加载中…</div>
  </div>
</template>
