<template>
  <div>
    <el-card class="page-card">
      <div class="filter-bar">
        <el-date-picker v-model="range" type="datetimerange" range-separator="至"
                        start-placeholder="开始时间" end-placeholder="结束时间"
                        value-format="x" style="width: 360px" @change="reload" />
        <el-select v-if="auth.isAdmin" v-model="username" filterable remote clearable
                   placeholder="工号筛选（可输入模糊匹配）" :remote-method="searchUsers"
                   :loading="userSearchLoading" style="width: 240px" @change="reload" @clear="reload">
          <el-option v-for="u in userOptions" :key="u" :label="u" :value="u" />
        </el-select>
        <el-button :icon="Refresh" @click="reload">刷新</el-button>
        <span class="hint">不选时间默认统计全部</span>
      </div>
    </el-card>

    <el-row :gutter="16">
      <el-col :span="6" v-for="card in cards" :key="card.label">
        <el-card class="stat-card">
          <div class="stat-icon" :style="{ background: card.bg }">
            <el-icon :size="22" color="#fff"><component :is="card.icon" /></el-icon>
          </div>
          <div>
            <div class="stat-value" :style="{ color: card.color }">{{ fmt(card.value) }}</div>
            <div class="stat-label">{{ card.label }}</div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card class="page-card" style="margin-top: 16px">
      <template #header>调用统计</template>
      <div ref="chartEl" style="height: 380px" v-loading="chartLoading" />
    </el-card>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch, nextTick } from 'vue'
import * as echarts from 'echarts'
import dayjs from 'dayjs'
import { Refresh } from '@element-plus/icons-vue'
import api from '../api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const range = ref(null)
const username = ref('')
const userOptions = ref([])
const userSearchLoading = ref(false)
const summary = ref({ total_calls: 0, total_tokens: 0, failed_calls: 0, connected_accounts: 0 })
const chartEl = ref()
const chartLoading = ref(false)
let chart = null

const cards = computed(() => [
  { label: '调用总数', value: summary.value.total_calls, icon: 'DataLine', bg: '#409eff', color: '#303133' },
  { label: 'Token 消耗', value: summary.value.total_tokens, icon: 'Coin', bg: '#67c23a', color: '#303133' },
  { label: '异常调用', value: summary.value.failed_calls, icon: 'WarningFilled', bg: '#f56c6c', color: summary.value.failed_calls > 0 ? '#f56c6c' : '#303133' },
  { label: '接入账号', value: summary.value.connected_accounts, icon: 'User', bg: '#e6a23c', color: '#303133' },
])

function fmt(n) {
  return Number(n || 0).toLocaleString('zh-CN')
}

function timeParams() {
  if (!range.value || range.value.length !== 2) return {}
  return { start: Math.floor(Number(range.value[0]) / 1000), end: Math.floor(Number(range.value[1]) / 1000) }
}

async function searchUsers(kw) {
  userSearchLoading.value = true
  try {
    const { data } = await api.get('/overview/users/options', { params: { keyword: kw || '' } })
    userOptions.value = data.items
  } finally {
    userSearchLoading.value = false
  }
}

async function loadSummary() {
  const { data } = await api.get('/overview/summary', {
    params: { ...timeParams(), username: auth.isAdmin ? username.value || undefined : undefined },
  })
  summary.value = data
}

async function loadChart() {
  chartLoading.value = true
  try {
    const { data } = await api.get('/overview/chart', {
      params: { ...timeParams(), username: auth.isAdmin ? username.value || undefined : undefined },
    })
    renderChart(data.series)
  } finally {
    chartLoading.value = false
  }
}

function renderChart(series) {
  if (!chart) return
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { data: ['成功调用', '异常调用', 'Token 消耗'] },
    grid: { left: 50, right: 60, top: 40, bottom: 30 },
    xAxis: { type: 'category', data: series.map((s) => s.label) },
    yAxis: [
      { type: 'value', name: '调用数', minInterval: 1 },
      { type: 'value', name: 'Token', axisLabel: { formatter: (v) => (v >= 10000 ? v / 1000 + 'k' : v) } },
    ],
    series: [
      { name: '成功调用', type: 'bar', stack: 'calls', barMaxWidth: 32, itemStyle: { color: '#409eff' },
        data: series.map((s) => s.calls - s.failed) },
      { name: '异常调用', type: 'bar', stack: 'calls', barMaxWidth: 32, itemStyle: { color: '#f56c6c' },
        data: series.map((s) => s.failed) },
      { name: 'Token 消耗', type: 'line', yAxisIndex: 1, smooth: true, itemStyle: { color: '#67c23a' },
        data: series.map((s) => s.tokens) },
    ],
  })
}

function reload() {
  loadSummary()
  loadChart()
}

function onResize() { chart?.resize() }

onMounted(async () => {
  await nextTick()
  chart = echarts.init(chartEl.value)
  window.addEventListener('resize', onResize)
  if (auth.isAdmin) searchUsers('')
  reload()
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  chart?.dispose()
})
watch(username, () => reload())
</script>

<style scoped>
.stat-card :deep(.el-card__body) { display: flex; align-items: center; gap: 14px; }
.stat-icon { width: 44px; height: 44px; border-radius: 10px; display: flex; align-items: center; justify-content: center; }
.hint { color: #909399; font-size: 12px; }
</style>
