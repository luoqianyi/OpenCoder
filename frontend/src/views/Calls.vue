<template>
  <div>
    <el-card class="page-card">
      <div class="filter-bar">
        <el-date-picker v-model="range" type="datetimerange" range-separator="至"
                        start-placeholder="开始时间" end-placeholder="结束时间"
                        value-format="x" style="width: 340px" />
        <el-select v-if="auth.isAdmin" v-model="username" filterable remote clearable
                   allow-create default-first-option
                   placeholder="工号（可输入模糊匹配）" :remote-method="searchUsers"
                   style="width: 200px">
          <el-option v-for="u in userOptions" :key="u" :label="u" :value="u" />
        </el-select>
        <el-select v-model="model" filterable clearable placeholder="模型" style="width: 180px">
          <el-option v-for="m in modelOptions" :key="m" :label="m" :value="m" />
        </el-select>
        <el-select v-model="status" clearable placeholder="状态" style="width: 120px">
          <el-option label="成功" value="success" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-input v-model="keyword" placeholder="请求内容关键词" clearable style="width: 200px"
                  @keyup.enter="query" />
        <el-button type="primary" :icon="Search" @click="query">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
    </el-card>

    <el-card>
      <template #header>
        <span>调用明细（共 <b style="color:#409eff">{{ total.toLocaleString('zh-CN') }}</b> 次调用）</span>
      </template>
      <el-table :data="items" v-loading="loading" stripe>
        <el-table-column label="时间" width="165">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column v-if="auth.isAdmin" prop="username" label="工号" width="90" />
        <el-table-column label="请求内容" min-width="280">
          <template #default="{ row }">
            <span class="ellipsis-cell" :title="row.request_preview" @click="openDetail(row)">
              {{ row.request_preview || '(空)' }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="model" label="调用模型" min-width="130" />
        <el-table-column label="调用次数" width="100" align="center">
          <template #default="{ row }">{{ row.call_count }}</template>
        </el-table-column>
        <el-table-column label="Token 消耗" width="150">
          <template #default="{ row }">
            <span class="mono">{{ row.prompt_tokens }} + {{ row.completion_tokens }}</span>
            <el-tag v-if="row.tokens_estimated" size="small" type="warning" style="margin-left:4px">估</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="请求任务耗时" width="120">
          <template #default="{ row }">{{ fmtDuration(row.duration_ms) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 'success' ? 'success' : 'danger'">
              {{ row.status === 'success' ? '成功' : '失败' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          </template>
        </el-table-column>
        <template #empty><el-empty description="暂无调用记录" /></template>
      </el-table>
      <div class="pager">
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="total"
                       layout="total, prev, pager, next, jumper" @current-change="load" />
      </div>
    </el-card>

    <el-drawer v-model="detailVisible" title="调用详情" size="560px">
      <div v-if="detail">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="时间">{{ fmtTime(detail.created_at) }}</el-descriptions-item>
          <el-descriptions-item label="工号">{{ detail.username }}</el-descriptions-item>
          <el-descriptions-item label="模型">{{ detail.model }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="detail.status === 'success' ? 'success' : 'danger'">
              {{ detail.status === 'success' ? '成功' : '失败' }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="Token 消耗">
            {{ detail.prompt_tokens }} + {{ detail.completion_tokens }} = {{ detail.total_tokens }}
            <el-tag v-if="detail.tokens_estimated" size="small" type="warning">估算值</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="请求任务耗时">{{ fmtDuration(detail.duration_ms) }}</el-descriptions-item>
          <el-descriptions-item label="调用次数">{{ detail.call_count }}</el-descriptions-item>
        </el-descriptions>
        <div v-if="detail.error_msg" style="margin-top: 12px">
          <el-alert type="error" :closable="false" :title="detail.error_msg" />
        </div>
        <div style="margin-top: 12px; font-weight: 600; font-size: 13px">请求内容：</div>
        <pre class="json-view" style="margin-top: 8px">{{ prettyContent }}</pre>
        <div style="margin-top: 12px; font-weight: 600; font-size: 13px">响应内容：</div>
        <pre class="json-view" style="margin-top: 8px">{{ detail.response_content || '(无)' }}</pre>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import api from '../api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const range = ref(null)
const username = ref('')
const model = ref('')
const status = ref('')
const keyword = ref('')
const userOptions = ref([])
const modelOptions = ref([])
const items = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const loading = ref(false)
const detailVisible = ref(false)
const detail = ref(null)

const prettyContent = computed(() => {
  if (!detail.value) return ''
  try {
    return JSON.stringify(JSON.parse(detail.value.request_content), null, 2)
  } catch {
    return detail.value.request_content
  }
})

function fmtTime(ts) { return dayjs(ts * 1000).format('YYYY-MM-DD HH:mm:ss') }
function fmtDuration(ms) {
  if (ms == null) return '-'
  return ms >= 1000 ? (ms / 1000).toFixed(1) + ' s' : ms + ' ms'
}

async function searchUsers(kw) {
  const { data } = await api.get('/overview/users/options', { params: { keyword: kw || '' } })
  userOptions.value = data.items
}

async function loadModels() {
  const { data } = await api.get('/calls/models')
  modelOptions.value = data.items
}

function params() {
  const p = {
    page: page.value, page_size: pageSize,
    model: model.value || undefined,
    status: status.value || undefined,
    keyword: keyword.value || undefined,
    username: auth.isAdmin ? username.value || undefined : undefined,
  }
  if (range.value?.length === 2) {
    p.start = Math.floor(Number(range.value[0]) / 1000)
    p.end = Math.floor(Number(range.value[1]) / 1000)
  }
  return p
}

async function load() {
  loading.value = true
  try {
    const { data } = await api.get('/calls', { params: params() })
    items.value = data.items
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function query() { page.value = 1; load() }
function reset() {
  range.value = null; username.value = ''; model.value = ''; status.value = ''; keyword.value = ''
  query()
}

async function openDetail(row) {
  const { data } = await api.get(`/calls/${row.id}`)
  detail.value = data
  detailVisible.value = true
}

onMounted(() => {
  load()
  loadModels()
  if (auth.isAdmin) searchUsers('')
})
</script>

<style scoped>
.pager { margin-top: 14px; display: flex; justify-content: flex-end; }
</style>
