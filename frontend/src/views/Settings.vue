<template>
  <div>
    <el-alert type="info" :closable="false" style="margin-bottom: 16px"
              title="此处配置内网 LLM 供应商（OpenAI 兼容接口）。每个供应商维护自己提供的模型，桌面端请求只会在声明了该模型的供应商之间分流。"
              v-if="!form.upstreams.length" />
    <el-alert v-else type="success" :closable="false" style="margin-bottom: 16px"
              :title="`当前已配置 ${form.upstreams.length} 个供应商，其中 ${enabledCount} 个启用，共 ${modelSummary.length} 个模型`" />

    <el-row :gutter="16">
      <el-col :span="16">
        <el-card>
          <template #header>供应商与模型</template>
          <el-form :model="form" label-width="130px">
            <el-form-item label="供应商">
              <div style="width: 100%">
                <div v-for="(u, i) in form.upstreams" :key="u.id" class="provider-card">
                  <div class="provider-head">
                    <el-input v-model="u.name" placeholder="供应商名称" style="width: 160px" />
                    <el-tooltip content="启用/停用该供应商">
                      <el-switch v-model="u.enabled" />
                    </el-tooltip>
                    <span class="hint">权重</span>
                    <el-input-number v-model="u.weight" :min="1" :max="100" :controls="false"
                                     style="width: 80px" />
                    <el-button type="danger" :icon="Minus" circle size="small"
                               @click="form.upstreams.splice(i, 1)" />
                  </div>
                  <div class="up-row">
                    <el-input v-model="u.base_url" placeholder="http://10.0.0.5:8000/v1"
                              style="flex: 1" />
                    <el-input v-model="u.api_key" type="password" show-password style="width: 180px"
                              :placeholder="u.api_key_set ? '已配置（留空不改）' : 'API Key（可选）'" />
                  </div>
                  <div class="models-title">
                    <span>提供的模型</span>
                    <div class="models-actions">
                      <span class="hint">模型ID需与供应商一致</span>
                      <el-button size="small" :icon="Search" :loading="probingId === u.id"
                                 :disabled="!!probingId && probingId !== u.id"
                                 @click="discoverModels(u)">
                        探索模型
                      </el-button>
                    </div>
                  </div>
                  <div v-for="(m, j) in u.models" :key="j" class="model-row">
                    <el-input v-model="m.id" placeholder="模型ID，如 deepseek-v3" style="width: 45%" />
                    <el-input v-model="m.name" placeholder="显示名（可选）" style="width: 35%" />
                    <el-button type="danger" :icon="Minus" circle size="small"
                               @click="u.models.splice(j, 1)" />
                  </div>
                  <el-button size="small" :icon="Plus" @click="u.models.push({ id: '', name: '' })">
                    添加模型
                  </el-button>
                </div>
                <el-button size="small" :icon="Plus" @click="addUpstream">添加供应商</el-button>
                <div class="hint" style="text-align: left; margin-top: 6px">
                  同一模型ID可以出现在多个供应商（视为副本），请求会在这些供应商之间按权重分流，
                  连接失败或 5xx 时自动故障转移；没有供应商声明的模型不会被调用。
                </div>
              </div>
            </el-form-item>
            <el-form-item label="对外网关地址">
              <el-input v-model="form.gateway_public_url"
                        placeholder="留空则自动使用当前访问地址（多网卡/域名场景可指定）" />
            </el-form-item>
            <el-form-item label="在线判定阈值">
              <el-input-number v-model="form.online_threshold_minutes" :min="1" :max="1440" />
              <span style="margin-left: 8px; color: #909399; font-size: 12px">分钟内有调用视为在线</span>
            </el-form-item>
            <el-form-item label="全局并发上限">
              <el-input-number v-model="form.global_max_concurrency" :min="0" :max="1000" />
              <span style="margin-left: 8px; color: #909399; font-size: 12px">
                0 表示不限制；超出时网关返回 429
              </span>
            </el-form-item>
            <el-form-item>
              <el-button @click="testConn" :loading="testing">测试连接</el-button>
              <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
            </el-form-item>
          </el-form>
        </el-card>
      </el-col>
      <el-col :span="8">
        <el-card>
          <template #header>模型汇总（自动生成）</template>
          <div v-for="m in modelSummary" :key="m.id" class="summary-row">
            <div>
              <div class="summary-id">{{ m.id }}</div>
              <div class="hint">{{ m.name }}</div>
            </div>
            <el-tag :type="m.enabled ? 'success' : 'info'" effect="plain" size="small">
              {{ m.enabled }} / {{ m.providers }} 个供应商
            </el-tag>
          </div>
          <el-empty v-if="!modelSummary.length" description="尚未配置模型" :image-size="60" />
          <div class="hint" style="text-align: left">
            全局模型列表由启用供应商的模型自动汇总，无需单独维护；客户端只会收到这里的模型。
          </div>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Minus, Plus, Search } from '@element-plus/icons-vue'
import api from '../api'

const form = reactive({
  upstreams: [],
  gateway_public_url: '',
  online_threshold_minutes: 30,
  global_max_concurrency: 0,
})
const saving = ref(false)
const testing = ref(false)
const probingId = ref('')

const enabledCount = computed(() => form.upstreams.filter((u) => u.enabled).length)
const modelSummary = computed(() => {
  const map = new Map()
  for (const u of form.upstreams) {
    for (const m of u.models || []) {
      const mid = (m.id || '').trim()
      if (!mid) continue
      const item = map.get(mid) || {
        id: mid,
        name: (m.name || '').trim() || mid,
        providers: 0,
        enabled: 0,
      }
      item.providers += 1
      if (u.enabled) item.enabled += 1
      if ((!item.name || item.name === item.id) && (m.name || '').trim()) {
        item.name = m.name.trim()
      }
      map.set(mid, item)
    }
  }
  return [...map.values()].sort((a, b) => a.id.localeCompare(b.id))
})

function addUpstream() {
  form.upstreams.push({
    id: 'u' + Date.now(),
    name: '供应商' + (form.upstreams.length + 1),
    base_url: '',
    api_key: '',
    api_key_set: false,
    weight: 1,
    enabled: true,
    models: [{ id: '', name: '' }],
  })
}

async function load() {
  const { data } = await api.get('/admin/settings')
  if (data.upstreams?.length) {
    form.upstreams = data.upstreams.map((u) => ({
      ...u,
      api_key: '',
      models: (u.models || []).map((m) => ({ ...m })),
    }))
  } else if (data.upstream_base_url) {
    form.upstreams = [{
      id: 'default',
      name: '默认供应商',
      base_url: data.upstream_base_url,
      api_key: '',
      api_key_set: data.upstream_api_key_set,
      weight: 1,
      enabled: true,
      models: (data.models || []).map((m) => ({ ...m })),
    }]
  } else {
    form.upstreams = []
  }
  form.gateway_public_url = data.gateway_public_url
  form.online_threshold_minutes = data.online_threshold_minutes
  form.global_max_concurrency = data.global_max_concurrency || 0
}

async function discoverModels(u) {
  const base = (u.base_url || '').trim().replace(/\/$/, '')
  if (!base) {
    ElMessage.warning('请先填写供应商地址')
    return
  }
  probingId.value = u.id
  try {
    const { data } = await api.post('/admin/upstream-models', {
      base_url: base,
      api_key: u.api_key || '',
      upstream_id: u.id,
    })
    if (!data.ok) {
      ElMessage.error(data.message || '模型探索失败')
      return
    }
    const existing = new Set((u.models || []).map((m) => (m.id || '').trim()).filter(Boolean))
    let added = 0
    for (const m of data.models || []) {
      if (!m.id || existing.has(m.id)) continue
      u.models.push({ id: m.id, name: m.name || m.id })
      existing.add(m.id)
      added += 1
    }
    // 去掉此前留下的空白模型行，避免探索后保存时被“模型ID不能为空”拦住
    u.models = u.models.filter((m) => (m.id || '').trim() || (m.name || '').trim())
    if (!(data.models || []).length) {
      ElMessage.warning('上游未返回任何模型')
    } else if (!added) {
      ElMessage.success(`发现 ${data.models.length} 个模型，均已存在`)
    } else {
      ElMessage.success(`发现 ${data.models.length} 个模型，新增 ${added} 个`)
    }
  } finally {
    probingId.value = ''
  }
}

function buildPayload() {
  const upstreams = form.upstreams.map((u) => ({
    ...u,
    name: (u.name || '').trim(),
    base_url: (u.base_url || '').trim().replace(/\/$/, ''),
    models: (u.models || [])
      .map((m) => ({ id: (m.id || '').trim(), name: (m.name || '').trim() }))
      .filter((m) => m.id),
  }))
  return {
    ...form,
    upstreams,
    // 兼容旧字段
    upstream_base_url: upstreams.find((u) => u.base_url)?.base_url || '',
  }
}

function validate() {
  if (!form.upstreams.length) {
    ElMessage.warning('请至少配置一个供应商')
    return false
  }
  if (form.upstreams.some((u) => !(u.base_url || '').trim())) {
    ElMessage.warning('请填写所有供应商的服务地址')
    return false
  }
  if (form.upstreams.some((u) => (u.models || []).some((m) => !(m.id || '').trim()))) {
    ElMessage.warning('模型ID不能为空')
    return false
  }
  if (!enabledCount.value) {
    ElMessage.warning('请至少启用一个供应商')
    return false
  }
  if (form.upstreams.some((u) => u.enabled && !(u.models || []).some((m) => (m.id || '').trim()))) {
    ElMessage.warning('请为启用的供应商至少配置一个模型')
    return false
  }
  return true
}

async function save() {
  if (!validate()) return
  saving.value = true
  try {
    await api.put('/admin/settings', buildPayload())
    ElMessage.success('设置已保存')
    load()
  } finally {
    saving.value = false
  }
}

async function testConn() {
  if (!validate()) return
  testing.value = true
  try {
    await api.put('/admin/settings', buildPayload())
    const { data } = await api.post('/admin/gateway-test')
    data.ok ? ElMessage.success(data.message) : ElMessage.error(data.message)
  } finally {
    testing.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.provider-card {
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
  margin-bottom: 12px;
  background: #fafbfc;
}
.provider-head { display: flex; gap: 10px; align-items: center; margin-bottom: 8px; }
.up-row { display: flex; gap: 6px; margin-bottom: 8px; align-items: center; }
.model-row { display: flex; gap: 6px; margin-bottom: 8px; align-items: center; }
.models-title {
  display: flex; justify-content: space-between; align-items: center;
  font-size: 13px; font-weight: 600; margin: 4px 0 8px;
}
.models-actions { display: flex; align-items: center; gap: 10px; font-weight: 400; }
.summary-row {
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 0; border-bottom: 1px dashed #ebeef5;
}
.summary-id { font-size: 13px; font-weight: 600; word-break: break-all; }
.hint { color: #909399; font-size: 12px; margin-top: 2px; }
</style>
