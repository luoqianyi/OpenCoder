<template>
  <div>
    <el-card class="page-card">
      <div class="filter-bar">
        <el-date-picker v-model="range" type="datetimerange" range-separator="至"
                        start-placeholder="开始时间" end-placeholder="结束时间"
                        value-format="x" style="width: 340px" />
        <el-select v-model="action" filterable clearable placeholder="操作类型" style="width: 200px">
          <el-option v-for="a in actionOptions" :key="a" :label="a" :value="a" />
        </el-select>
        <el-input v-model="username" placeholder="操作人" clearable style="width: 160px"
                  @keyup.enter="query" />
        <el-button type="primary" :icon="Search" @click="query">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </el-card>

    <el-card>
      <el-table :data="items" v-loading="loading" stripe>
        <el-table-column label="时间" width="165">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column prop="username" label="操作人" width="120" />
        <el-table-column prop="action" label="操作" width="180">
          <template #default="{ row }">
            <el-tag :type="actionTag(row.action)" effect="plain">{{ row.action }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="detail" label="操作详情" min-width="300" show-overflow-tooltip />
        <el-table-column prop="ip" label="来源 IP" width="140" />
        <template #empty><el-empty description="暂无审计日志" /></template>
      </el-table>
      <div class="pager">
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="total"
                       layout="total, prev, pager, next, jumper" @current-change="load" />
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import api from '../api'

const range = ref(null)
const action = ref('')
const username = ref('')
const actionOptions = ref([])
const items = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const loading = ref(false)

function fmtTime(ts) { return dayjs(ts * 1000).format('YYYY-MM-DD HH:mm:ss') }

function actionTag(a) {
  if (a.includes('FAILED')) return 'danger'
  if (a === 'CLIENT_CONFIG_MODIFIED') return 'danger'
  if (a === 'LOGIN' || a === 'REGISTER' || a === 'USER_CREATE') return 'success'
  if (a.startsWith('USER') || a === 'SETTINGS_UPDATE' || a === 'DEVICE_DELETE') return 'warning'
  return 'info'
}

async function load() {
  loading.value = true
  try {
    const p = {
      page: page.value, page_size: pageSize,
      action: action.value || undefined,
      username: username.value || undefined,
    }
    if (range.value?.length === 2) {
      p.start = Math.floor(Number(range.value[0]) / 1000)
      p.end = Math.floor(Number(range.value[1]) / 1000)
    }
    const { data } = await api.get('/admin/audit-logs', { params: p })
    items.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function query() { page.value = 1; load() }
function reset() { range.value = null; action.value = ''; username.value = ''; query() }

onMounted(async () => {
  load()
  const { data } = await api.get('/admin/audit-actions')
  actionOptions.value = data.items
})
</script>

<style scoped>
.pager { margin-top: 14px; display: flex; justify-content: flex-end; }
</style>
