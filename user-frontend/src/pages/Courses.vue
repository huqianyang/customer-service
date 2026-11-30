<!--
  原型第 2 页：课程列表（路径 /courses）。
  接口：GET /courses?query=&category=&delivery_mode=（SPEC-02 §1.2），最多返回 20 条。
  交互：搜索框回车 / 点"搜索"、点一级分类标签、点授课方式标签都会重新查询；点课程卡片进入详情页。
-->
<script setup>
import { onMounted, ref } from 'vue'
import { searchCourses } from '../api.js'
import { CATEGORIES, DELIVERY_MODES, money } from '../format.js'

const query = ref('')
const category = ref('') // 空串 = 全部
const mode = ref('') // 空串 = 不限授课方式
const courses = ref([])
const loading = ref(false)
const error = ref('')

/** 按当前筛选条件查询；空条件由 api.js 自动忽略。 */
async function load() {
  loading.value = true
  error.value = ''
  try {
    courses.value = await searchCourses({
      query: query.value.trim(),
      category: category.value,
      delivery_mode: mode.value,
    })
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

/** 点击已选中的标签再点一次 = 取消选择，回到"全部 / 不限"。 */
function pickCategory(code) {
  category.value = code
  load()
}
function pickMode(v) {
  mode.value = mode.value === v ? '' : v
  load()
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="row" style="margin-bottom: 16px">
      <input
        v-model="query"
        type="text"
        style="width: 360px"
        placeholder="搜索课程名称 / 方向，例如：编程"
        data-testid="query"
        @keyup.enter="load"
      />
      <button class="btn" data-testid="search" @click="load">搜索</button>
      <span class="muted" style="margin-left: auto" data-testid="count">共 {{ courses.length }} 门课程（最多显示 20 门）</span>
    </div>
    <div class="row wrap" style="margin-bottom: 16px; gap: 8px">
      <span class="tag pick" :class="{ sel: category === '' }" data-testid="cat-all" @click="pickCategory('')">全部</span>
      <span
        v-for="c in CATEGORIES"
        :key="c.code"
        class="tag pick"
        :class="{ sel: category === c.code }"
        :data-testid="'cat-' + c.code"
        @click="pickCategory(c.code)"
        >{{ c.name }}</span
      >
      <span class="muted" style="margin-left: 16px">授课方式：</span>
      <span
        v-for="m in DELIVERY_MODES"
        :key="m.value"
        class="tag pick"
        :class="{ sel: mode === m.value }"
        :data-testid="'mode-' + m.value"
        @click="pickMode(m.value)"
        >{{ m.label }}</span
      >
    </div>

    <div v-if="error" class="alert err">{{ error }}</div>
    <div v-else-if="loading" class="empty">加载中…</div>
    <div v-else-if="!courses.length" class="empty" data-testid="empty">没有找到符合条件的课程，换个关键词试试</div>
    <div v-else class="grid g4">
      <router-link
        v-for="c in courses"
        :key="c.id"
        :to="'/courses/' + c.id"
        class="box click"
        style="color: inherit; text-decoration: none"
        data-testid="course-card"
      >
        <div class="cover">{{ c.name }}</div>
        <div style="margin-top: 8px"><b>{{ c.name }}</b></div>
        <div class="muted">{{ c.category.l1 }} › {{ c.category.l2 }} · {{ c.delivery_mode_labels.join(' / ') }}</div>
        <div class="row" style="justify-content: space-between; margin-top: 6px">
          <b>{{ money(c.sale_price) }}</b>
          <span class="muted">★ {{ c.avg_score }}</span>
        </div>
      </router-link>
    </div>
  </div>
</template>
