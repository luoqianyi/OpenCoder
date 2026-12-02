<template>
  <el-card>
    <template #header>
      <div class="filter-bar">
        <el-input v-model="keyword" placeholder="搜索主机名 / IP / 工号" clearable style="width: 260px"
                  @keyup.enter="reload" @clear="reload">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" :icon="Search" @click="reload">查询</el-button>
        <el-button :icon="Refresh" @click="reload">刷新</el-button>
        <span class="hint">在 OpenCode软件下载 页面运行一键配置脚本后，设备将自动出现在此处</span>
      </div>
    </template>

    <el-table :data="items" v-loading="loading" stripe>
      <el-table-column prop="hostname" label="主机名" min-width="140" />
      <el-table-column prop="ip" label="主机 IP" min-width="130" />
      <el-table-column prop="username" label="工号" width="100" />
      <el-table-column label="安装方式" min-width="220">
        <template #default="{ row }">
          <el-tag v-for="mode in modesOf(row)" :key="mode" :type="modeTag(mode)"
                  effect="plain" class="mode-tag">{{ modeLabel(mode) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.online ? 'success' : 'info'" effect="dark">
            {{ row.online ? '在线' : '离线' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="注册时间" width="170">
        <template #default="{ row }">{{ fmtTime(row.registered_at) }}</template>
      </el-table-column>
      <el-table-column label="最近活跃" width="170">
        <template #default="{ row }">{{ row.last_active_at ? fmtTime(row.last_active_at) : '从未' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="100" fixed="right">
        <template #default="{ row }">
          <el-popconfirm title="删除后该设备需重新运行配置脚本接入，确认删除？" @confirm="remove(row)">
            <template #reference>
              <el-button type="danger" link>删除</el-button>
            </template>
          </el-popconfirm>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="暂无接入设备" />
      </template>
    </el-table>
  </el-card>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import api from '../api'

const items = ref([])
const keyword = ref('')
const loading = ref(false)

const MODE_LABELS = { desktop: '桌面版', vscode: 'VS Code 插件版', idea: 'IDEA 插件版' }
const MODE_TAG_TYPES = { desktop: 'primary', vscode: 'success', idea: 'warning' }

function modesOf(row) {
  const raw = row.install_modes
  if (Array.isArray(raw)) return raw.length ? raw : ['desktop']
  if (typeof raw === 'string' && raw) return raw.split(',').filter(Boolean)
  return ['desktop']
}

function modeLabel(mode) {
  return MODE_LABELS[mode] || '桌面版'
}

function modeTag(mode) {
  return MODE_TAG_TYPES[mode] || 'info'
}

function fmtTime(ts) {
  return ts ? dayjs(ts * 1000).format('YYYY-MM-DD HH:mm:ss') : '-'
}

async function reload() {
  loading.value = true
  try {
    const { data } = await api.get('/devices', { params: { keyword: keyword.value } })
    items.value = data.items
  } finally {
    loading.value = false
  }
}

async function remove(row) {
  await api.delete(`/devices/${row.id}`)
  ElMessage.success('已删除')
  reload()
}

onMounted(reload)
</script>

<style scoped>
.hint { color: #909399; font-size: 12px; }
.mode-tag { margin-right: 6px; margin-bottom: 2px; }
</style>
