<template>
  <el-card>
    <template #header>
      <div class="filter-bar">
        <el-input v-model="keyword" placeholder="搜索工号 / 邮箱" clearable style="width: 240px"
                  @keyup.enter="query" @clear="query">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" :icon="Search" @click="query">查询</el-button>
        <el-button :icon="Refresh" @click="query">刷新</el-button>
        <el-button type="success" :icon="Plus" @click="openCreate">新增用户</el-button>
      </div>
    </template>

    <el-table :data="items" v-loading="loading" stripe>
      <el-table-column prop="username" label="工号" width="110" />
      <el-table-column prop="email" label="邮箱" min-width="170" />
      <el-table-column prop="iwk_ticket" label="IWK工单号" width="170" />
      <el-table-column label="角色" width="100">
        <template #default="{ row }">
          <el-tag :type="row.role === 'admin' ? 'danger' : 'info'">
            {{ row.role === 'admin' ? '管理员' : '普通用户' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="已用 Token" width="120">
        <template #default="{ row }">{{ row.used_tokens.toLocaleString() }}</template>
      </el-table-column>
      <el-table-column label="Token 配额" width="130">
        <template #default="{ row }">
          <el-tag v-if="!row.token_limit" type="info" effect="plain">不限制</el-tag>
          <el-tag v-else :type="row.used_tokens >= row.token_limit ? 'danger' : 'success'" effect="plain">
            {{ row.token_limit.toLocaleString() }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="并发上限" width="100">
        <template #default="{ row }">
          <el-tag v-if="!row.concurrency_limit" type="info" effect="plain">不限制</el-tag>
          <span v-else>{{ row.concurrency_limit }}</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.status === 'active' ? 'success' : 'danger'">
            {{ row.status === 'active' ? '正常' : '已停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="注册时间" width="160">
        <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="最近登录" width="160">
        <template #default="{ row }">{{ row.last_login_at ? fmtTime(row.last_login_at) : '从未' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="170" fixed="right">
        <template #default="{ row }">
          <el-popconfirm v-if="row.role !== 'admin'"
                         :title="row.status === 'active' ? '停用后该用户将无法登录和使用，确认？' : '确认启用该用户？'"
                         @confirm="toggleStatus(row)">
            <template #reference>
              <el-button :type="row.status === 'active' ? 'warning' : 'success'" link>
                {{ row.status === 'active' ? '停用' : '启用' }}
              </el-button>
            </template>
          </el-popconfirm>
          <el-button v-if="row.role !== 'admin'" type="primary" link @click="openQuota(row)">
            配额
          </el-button>
          <el-button v-if="row.role !== 'admin'" type="primary" link @click="resetPwd(row)">
            重置密码
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="pwdResultVisible" title="密码已重置" width="420px">
      <p>新密码：</p>
      <el-input :model-value="newPassword" readonly>
        <template #append>
          <el-button @click="copyPwd">复制</el-button>
        </template>
      </el-input>
      <p style="color:#909399;font-size:12px">请将新密码告知用户，并提醒其尽快修改。</p>
    </el-dialog>

    <el-dialog v-model="createVisible" title="新增用户" width="480px">
      <el-form :model="createForm" label-width="100px">
        <el-form-item label="工号账号" required>
          <el-input v-model="createForm.username" maxlength="5" placeholder="五位数字工号，如 52227" />
        </el-form-item>
        <el-form-item label="初始密码" required>
          <el-input v-model="createForm.password" type="password" show-password placeholder="至少 6 位" />
        </el-form-item>
        <el-form-item label="邮箱" required>
          <el-input v-model="createForm.email" placeholder="name@company.com" />
        </el-form-item>
        <el-form-item label="IWK工单号" required>
          <el-input v-model="createForm.iwk_ticket" placeholder="IWKREQ-年月日-四位数" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="quotaVisible" title="设置用户配额" width="460px">
      <p v-if="quotaRow">
        用户 <b>{{ quotaRow.username }}</b> 已用
        <b>{{ quotaRow.used_tokens.toLocaleString() }}</b> tokens
      </p>
      <el-form label-width="100px" style="margin-top: 12px">
        <el-form-item label="Token 上限">
          <el-input-number v-model="quotaValue" :min="0" :max="1000000000" :step="100000" />
        </el-form-item>
        <el-form-item label="并发上限">
          <el-input-number v-model="concValue" :min="0" :max="100" />
        </el-form-item>
      </el-form>
      <p style="color:#909399;font-size:12px">
        0 表示不限制；Token 达到上限或并发超限时，该用户经网关的调用会返回 429。
      </p>
      <template #footer>
        <el-button @click="quotaVisible = false">取消</el-button>
        <el-button type="primary" :loading="quotaSaving" @click="saveQuota">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Plus, Refresh, Search } from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import api from '../api'

const items = ref([])
const keyword = ref('')
const loading = ref(false)
const pwdResultVisible = ref(false)
const newPassword = ref('')
const createVisible = ref(false)
const creating = ref(false)
const createForm = ref({ username: '', password: '', email: '', iwk_ticket: '' })
const quotaVisible = ref(false)
const quotaRow = ref(null)
const quotaValue = ref(0)
const concValue = ref(0)
const quotaSaving = ref(false)

function openCreate() {
  createForm.value = { username: '', password: '', email: '', iwk_ticket: '' }
  createVisible.value = true
}

async function submitCreate() {
  const f = createForm.value
  if (!/^\d{5}$/.test(f.username)) {
    ElMessage.warning('账号必须为五位数字工号')
    return
  }
  if (!f.password || f.password.length < 6) {
    ElMessage.warning('初始密码至少 6 位')
    return
  }
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) {
    ElMessage.warning('邮箱格式不正确')
    return
  }
  if (!/^IWKREQ-\d{8}-\d{4}$/.test(f.iwk_ticket)) {
    ElMessage.warning('IWK工单号格式应为 IWKREQ-年月日-四位数')
    return
  }
  creating.value = true
  try {
    await api.post('/admin/users', f)
    ElMessage.success('用户已创建')
    createVisible.value = false
    query()
  } finally {
    creating.value = false
  }
}

function openQuota(row) {
  quotaRow.value = row
  quotaValue.value = row.token_limit || 0
  concValue.value = row.concurrency_limit || 0
  quotaVisible.value = true
}

async function saveQuota() {
  quotaSaving.value = true
  try {
    await api.patch(`/admin/users/${quotaRow.value.id}/token-limit`, { token_limit: quotaValue.value })
    await api.patch(`/admin/users/${quotaRow.value.id}/concurrency-limit`,
      { concurrency_limit: concValue.value })
    ElMessage.success('配额已保存')
    quotaVisible.value = false
    query()
  } finally {
    quotaSaving.value = false
  }
}

function fmtTime(ts) { return ts ? dayjs(ts * 1000).format('YYYY-MM-DD HH:mm:ss') : '-' }

async function query() {
  loading.value = true
  try {
    const { data } = await api.get('/admin/users', { params: { keyword: keyword.value } })
    items.value = data.items
  } finally {
    loading.value = false
  }
}

async function toggleStatus(row) {
  await api.patch(`/admin/users/${row.id}/status`, {
    status: row.status === 'active' ? 'disabled' : 'active',
  })
  ElMessage.success('操作成功')
  query()
}

async function resetPwd(row) {
  const { data } = await api.post(`/admin/users/${row.id}/reset-password`)
  newPassword.value = data.new_password
  pwdResultVisible.value = true
}

async function copyPwd() {
  await navigator.clipboard.writeText(newPassword.value)
  ElMessage.success('已复制')
}

onMounted(query)
</script>
