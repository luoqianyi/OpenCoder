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
        <el-button type="primary" plain :icon="Upload" @click="openImport">批量增加用户</el-button>
        <el-button :icon="Download" @click="downloadTemplate">下载新增用户模板</el-button>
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
          <el-button v-if="row.role !== 'admin'" type="primary" link @click="openPwd(row)">
            修改密码
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="pwdVisible" title="修改密码" width="420px">
      <p v-if="pwdRow">正在修改用户 <b>{{ pwdRow.username }}</b> 的登录密码</p>
      <el-form label-width="100px" style="margin-top: 12px">
        <el-form-item label="新密码" required>
          <el-input v-model="pwdForm.new_password" type="password" show-password
                    placeholder="至少 6 位" />
        </el-form-item>
        <el-form-item label="确认新密码" required>
          <el-input v-model="pwdForm.confirm" type="password" show-password
                    placeholder="再次输入新密码" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdVisible = false">取消</el-button>
        <el-button type="primary" :loading="pwdSaving" @click="submitPwd">保存</el-button>
      </template>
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

    <el-dialog v-model="importVisible" title="批量增加用户" width="620px">
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 12px"
                title="请上传 .xlsx 文件：工号必填（五位数字），邮箱与 IWK工单号选填；初始密码统一为 123456。" />
      <div class="import-picker">
        <input ref="fileInput" type="file" accept=".xlsx" style="display: none"
               @change="onFileSelected" />
        <el-button :icon="Upload" @click="pickFile">选择 Excel 文件</el-button>
        <span class="import-file-name">{{ importFileName || '未选择文件' }}</span>
      </div>
      <p style="color:#909399;font-size:12px;margin: 8px 0 0">
        重复的工号（表格内重复、系统中已存在）会自动跳过；格式有误或插入失败的行会逐行回显原因，不影响其他行。
      </p>

      <div v-if="importResult" class="import-result">
        <el-alert :type="importResult.failed ? 'warning' : 'success'" :closable="false" show-icon
                  :title="`共 ${importResult.total} 行：成功 ${importResult.created}，跳过 ${importResult.skipped}，失败 ${importResult.failed}`" />
        <el-table v-if="importIssues.length" :data="importIssues" size="small" max-height="260"
                  style="margin-top: 10px">
          <el-table-column prop="row" label="行号" width="70" />
          <el-table-column prop="username" label="工号" width="110" />
          <el-table-column label="结果" width="80">
            <template #default="{ row }">
              <el-tag :type="row.status === 'skipped' ? 'info' : 'danger'" size="small">
                {{ row.status === 'skipped' ? '跳过' : '失败' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="reason" label="原因" min-width="200" />
        </el-table>
        <p v-else style="color:#67c23a;font-size:12px;margin: 10px 0 0">全部行均导入成功。</p>
      </div>

      <template #footer>
        <el-button @click="importVisible = false">关闭</el-button>
        <el-button type="primary" :loading="importing" @click="submitImport">开始导入</el-button>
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
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Download, Plus, Refresh, Search, Upload } from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import api from '../api'

const items = ref([])
const keyword = ref('')
const loading = ref(false)
const pwdVisible = ref(false)
const pwdRow = ref(null)
const pwdSaving = ref(false)
const pwdForm = ref({ new_password: '', confirm: '' })
const createVisible = ref(false)
const creating = ref(false)
const createForm = ref({ username: '', password: '', email: '', iwk_ticket: '' })
const importVisible = ref(false)
const importing = ref(false)
const importFile = ref(null)
const fileInput = ref(null)
const importResult = ref(null)
const importFileName = computed(() => importFile.value?.name || '')
const importIssues = computed(() =>
  (importResult.value?.items || []).filter((i) => i.status !== 'created'))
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

function openPwd(row) {
  pwdRow.value = row
  pwdForm.value = { new_password: '', confirm: '' }
  pwdVisible.value = true
}

async function submitPwd() {
  const f = pwdForm.value
  if (!f.new_password || f.new_password.length < 6) {
    ElMessage.warning('新密码至少 6 位')
    return
  }
  if (f.new_password.length > 64) {
    ElMessage.warning('新密码不能超过 64 位')
    return
  }
  if (f.new_password !== f.confirm) {
    ElMessage.warning('两次输入的新密码不一致')
    return
  }
  pwdSaving.value = true
  try {
    await api.patch(`/admin/users/${pwdRow.value.id}/password`, { new_password: f.new_password })
    ElMessage.success('密码已修改')
    pwdVisible.value = false
  } finally {
    pwdSaving.value = false
  }
}

function openImport() {
  importFile.value = null
  importResult.value = null
  importVisible.value = true
}

function pickFile() {
  fileInput.value.value = ''
  fileInput.value.click()
}

function onFileSelected(e) {
  importFile.value = e.target.files?.[0] || null
  importResult.value = null
}

async function submitImport() {
  if (!importFile.value) {
    ElMessage.warning('请先选择 Excel 文件')
    return
  }
  const fd = new FormData()
  fd.append('file', importFile.value)
  importing.value = true
  try {
    const { data } = await api.post('/admin/users/import', fd)
    importResult.value = data
    ElMessage.success(`导入完成：成功 ${data.created}，跳过 ${data.skipped}，失败 ${data.failed}`)
    query()
  } finally {
    importing.value = false
  }
}

async function downloadTemplate() {
  const { data } = await api.get('/admin/users/template', { responseType: 'blob' })
  const url = URL.createObjectURL(data)
  const a = document.createElement('a')
  a.href = url
  a.download = '新增用户模板.xlsx'
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

onMounted(query)
</script>

<style scoped>
.import-picker {
  display: flex;
  align-items: center;
  gap: 12px;
}

.import-file-name {
  color: #606266;
  font-size: 13px;
}

.import-result {
  margin-top: 14px;
}
</style>
