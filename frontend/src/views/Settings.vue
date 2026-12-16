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
                    <el-input v-model="m.id" placeholder="模型ID，如 deepseek-v3" style="width: 38%" />
                    <el-input v-model="m.name" placeholder="显示名（可选）" style="width: 28%" />
                    <el-tag v-if="capSummary(m)" size="small" effect="plain">{{ capSummary(m) }}</el-tag>
                    <el-button size="small" @click="openCap(u, j)">能力配置</el-button>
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
            <el-form-item label="明细保留天数">
              <el-input-number v-model="form.call_retention_days" :min="0" :max="3650" />
              <span style="margin-left: 8px; color: #909399; font-size: 12px">
                0 表示不清理；超过天数的调用明细会被自动删除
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
              <div class="hint" v-if="capSummary(m)">{{ capSummary(m) }}</div>
            </div>
            <div>
              <el-tag :type="m.enabled ? 'success' : 'info'" effect="plain" size="small">
                {{ m.enabled }} / {{ m.providers }} 个供应商
              </el-tag>
              <div v-if="m.conflict" class="hint" style="color: #e6a23c">
                多供应商能力配置不一致，以首个启用供应商为准
              </div>
            </div>
          </div>
          <el-empty v-if="!modelSummary.length" description="尚未配置模型" :image-size="60" />
          <div class="hint" style="text-align: left">
            全局模型列表由启用供应商的模型自动汇总，无需单独维护；客户端只会收到这里的模型。
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-dialog v-model="capVisible" title="模型能力配置" width="760px" destroy-on-close>
      <el-alert type="info" :closable="false" style="margin-bottom: 12px"
                title="这里的配置会原样写入各用户 opencode.json 的 provider.iwk.models，客户端约 10 分钟内自动同步生效。" />
      <el-tabs v-model="capTab" :before-leave="beforeTabLeave">
        <el-tab-pane label="可视化" name="visual">
          <el-form label-width="120px">
            <el-form-item label="模型ID">
              <el-input v-model="capModel.id" style="width: 260px" />
            </el-form-item>
            <el-form-item label="显示名">
              <el-input v-model="capModel.name" style="width: 260px" placeholder="留空则使用模型ID" />
            </el-form-item>
            <el-form-item label="图片输入">
              <el-switch v-model="imageOn" />
              <span class="hint" style="margin-left: 10px">
                开启后下发 attachment 与 modalities.input=image
              </span>
            </el-form-item>
            <el-form-item label="思考模式">
              <el-switch v-model="reasoningOn" />
              <span class="hint" style="margin-left: 10px">
                开启后桌面端才提供思考；强度档位需在下方配置
              </span>
            </el-form-item>
            <el-form-item label="思考强度档位">
              <div style="width: 100%">
                <div v-for="(v, k) in variantRows" :key="k" class="variant-row">
                  <el-input v-model="v.name" placeholder="档位名，如 low" style="width: 150px" />
                  <el-select v-model="v.effort" placeholder="reasoningEffort" clearable
                             style="width: 170px">
                    <el-option v-for="e in EFFORT_OPTIONS" :key="e" :label="e" :value="e" />
                  </el-select>
                  <el-tag v-if="Object.keys(v.extra || {}).length" size="small" type="warning"
                          effect="plain">含自定义键</el-tag>
                  <el-button type="danger" :icon="Minus" circle size="small"
                             @click="variantRows.splice(k, 1)" />
                </div>
                <el-button size="small" :icon="Plus" @click="addVariant">添加档位</el-button>
                <div class="hint">
                  档位作为 variants 下发；reasoningEffort 会被转成请求体的 reasoning_effort，
                  档位内的其他键原样透传。
                </div>
              </div>
            </el-form-item>
            <el-form-item label="上下文窗口">
              <el-input-number v-model="contextLimit" :min="0" :step="1000" :controls="false"
                               style="width: 180px" />
              <span class="hint" style="margin-left: 10px">token 数，0 表示不限制（同时关闭自动压缩）</span>
            </el-form-item>
            <el-form-item label="最大输出">
              <el-input-number v-model="outputLimit" :min="0" :step="1000" :controls="false"
                               style="width: 180px" />
              <span class="hint" style="margin-left: 10px">token 数，0 表示按客户端默认 32000</span>
            </el-form-item>
            <el-form-item label="温度">
              <el-switch v-model="temperatureOn" />
              <span class="hint" style="margin-left: 10px">开启后桌面端显示温度调节</span>
            </el-form-item>
            <el-form-item label="网关温度">
              <el-input-number v-model="gwTemperature" :min="0" :max="2" :step="0.1"
                               :precision="2" :controls="false" style="width: 180px" />
              <span class="hint" style="margin-left: 10px">
                留空不覆盖；填写后网关转发前强制写入请求体 temperature，客户端无法调整
              </span>
            </el-form-item>
            <el-form-item label="网关 top_p">
              <el-input-number v-model="gwTopP" :min="0" :max="1" :step="0.05"
                               :precision="2" :controls="false" style="width: 180px" />
              <span class="hint" style="margin-left: 10px">留空不覆盖；同上，强制写入请求体 top_p</span>
            </el-form-item>
          </el-form>
        </el-tab-pane>
        <el-tab-pane label="原始 JSON" name="raw">
          <el-input v-model="capRaw" type="textarea" :rows="16" spellcheck="false"
                    @input="capRawDirty = true" />
          <div class="hint">
            编辑整份模型配置（id 必填，未知字段原样下发；x_gateway 仅网关使用、不会写入客户端）。
            若此处有改动，应用时以原始 JSON 为准。
          </div>
        </el-tab-pane>
      </el-tabs>
      <template #footer>
        <el-button @click="capVisible = false">取消</el-button>
        <el-button type="primary" @click="applyCap">应用</el-button>
      </template>
    </el-dialog>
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
  call_retention_days: 0,
})
const saving = ref(false)
const testing = ref(false)
const probingId = ref('')

const EFFORT_OPTIONS = ['minimal', 'low', 'medium', 'high']

const enabledCount = computed(() => form.upstreams.filter((u) => u.enabled).length)
const modelSummary = computed(() => {
  const map = new Map()
  for (const u of form.upstreams) {
    for (const m of u.models || []) {
      const mid = (m.id || '').trim()
      if (!mid) continue
      const sig = JSON.stringify({ ...m, id: mid })
      const item = map.get(mid) || {
        id: mid,
        name: (m.name || '').trim() || mid,
        providers: 0,
        enabled: 0,
        sig,
        conflict: false,
      }
      if (item.sig !== sig) item.conflict = true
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

// ---------- 模型能力配置（可视化 + 原始 JSON） ----------
const capVisible = ref(false)
const capTab = ref('visual')
const capModel = ref({ id: '', name: '' })
const capRaw = ref('')
const capRawDirty = ref(false)
const variantRows = ref([])
const capTarget = ref(null)

function capSummary(m) {
  const parts = []
  if (m.attachment === true || (m.modalities?.input || []).includes('image')) parts.push('图片')
  if (m.reasoning) {
    const names = Object.keys(m.variants || {})
    parts.push(names.length ? `思考(${names.join('/')})` : '思考')
  }
  const ctx = m.limit?.context
  if (ctx) parts.push(`${Math.round(ctx / 1000)}K`)
  if (m.temperature) parts.push('温度')
  const gw = m.x_gateway || {}
  if (typeof gw.temperature === 'number') parts.push(`网关温度${gw.temperature}`)
  if (typeof gw.top_p === 'number') parts.push(`top_p${gw.top_p}`)
  return parts.join(' · ')
}

function rebuildVariantRows() {
  const variants = capModel.value?.variants || {}
  variantRows.value = Object.entries(variants).map(([name, raw]) => {
    const body = raw && typeof raw === 'object' ? raw : {}
    const effort = typeof body.reasoningEffort === 'string' ? body.reasoningEffort : ''
    const extra = { ...body }
    if (effort) delete extra.reasoningEffort
    return { name, effort, extra }
  })
}

function syncRaw() {
  capRaw.value = JSON.stringify(capModel.value, null, 2)
  capRawDirty.value = false
}

function parseRaw() {
  let obj
  try {
    obj = JSON.parse(capRaw.value)
  } catch (e) {
    ElMessage.error(`JSON 解析失败：${e.message}`)
    return false
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    ElMessage.error('模型配置必须是 JSON 对象')
    return false
  }
  capModel.value = obj
  rebuildVariantRows()
  capRawDirty.value = false
  return true
}

function beforeTabLeave(activeName, oldActiveName) {
  if (activeName === 'raw') {
    syncRaw()
    return true
  }
  if (oldActiveName === 'raw' && capRawDirty.value) return parseRaw()
  return true
}

function openCap(u, j) {
  capTarget.value = { u, j }
  capModel.value = JSON.parse(JSON.stringify(u.models[j] || { id: '', name: '' }))
  rebuildVariantRows()
  syncRaw()
  capTab.value = 'visual'
  capVisible.value = true
}

function addVariant() {
  variantRows.value.push({ name: '', effort: '', extra: {} })
}

function setLimit(key, val) {
  const m = capModel.value
  const n = Number(val) || 0
  const limit = { ...(m.limit || {}) }
  if (n > 0) limit[key] = n
  else delete limit[key]
  if (Object.keys(limit).length) m.limit = limit
  else delete m.limit
}

const imageOn = computed({
  get: () => {
    const m = capModel.value || {}
    return m.attachment === true || (m.modalities?.input || []).includes('image')
  },
  set: (v) => {
    const m = capModel.value
    if (v) {
      m.attachment = true
      const input = Array.from(new Set([...(m.modalities?.input || ['text']), 'image']))
      m.modalities = { ...(m.modalities || {}), input }
    } else {
      delete m.attachment
      if (m.modalities?.input) {
        const input = m.modalities.input.filter((x) => x !== 'image')
        const mods = { ...m.modalities }
        if (input.length) mods.input = input
        else delete mods.input
        if (Object.keys(mods).length) m.modalities = mods
        else delete m.modalities
      }
    }
  },
})

const reasoningOn = computed({
  get: () => capModel.value?.reasoning === true,
  set: (v) => {
    if (v) capModel.value.reasoning = true
    else delete capModel.value.reasoning
  },
})

const temperatureOn = computed({
  get: () => capModel.value?.temperature === true,
  set: (v) => {
    if (v) capModel.value.temperature = true
    else delete capModel.value.temperature
  },
})

const contextLimit = computed({
  get: () => capModel.value?.limit?.context ?? 0,
  set: (v) => setLimit('context', v),
})

const outputLimit = computed({
  get: () => capModel.value?.limit?.output ?? 0,
  set: (v) => setLimit('output', v),
})

function setGateway(key, val) {
  const m = capModel.value
  const gw = { ...(m.x_gateway || {}) }
  const n = val === null || val === undefined || val === '' ? null : Number(val)
  if (n === null || Number.isNaN(n)) delete gw[key]
  else gw[key] = n
  if (Object.keys(gw).length) m.x_gateway = gw
  else delete m.x_gateway
}

const gwTemperature = computed({
  get: () => capModel.value?.x_gateway?.temperature ?? null,
  set: (v) => setGateway('temperature', v),
})

const gwTopP = computed({
  get: () => capModel.value?.x_gateway?.top_p ?? null,
  set: (v) => setGateway('top_p', v),
})

function applyCap() {
  if (capTab.value === 'raw' && capRawDirty.value && !parseRaw()) return
  const m = { ...capModel.value }
  const variants = {}
  for (const r of variantRows.value) {
    const name = (r.name || '').trim()
    if (!name) continue
    const body = { ...(r.extra || {}) }
    if (r.effort) body.reasoningEffort = r.effort
    variants[name] = body
  }
  if (Object.keys(variants).length) m.variants = variants
  else delete m.variants
  m.id = (m.id || '').trim()
  m.name = (m.name || '').trim()
  if (!m.id) {
    ElMessage.warning('模型ID不能为空')
    return
  }
  const { u, j } = capTarget.value
  u.models[j] = m
  capVisible.value = false
}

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
  form.call_retention_days = data.call_retention_days || 0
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
    // 保留模型能力字段（attachment/reasoning/limit/modalities/variants 等）
    models: (u.models || [])
      .map((m) => ({ ...m, id: (m.id || '').trim(), name: (m.name || '').trim() }))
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
.variant-row { display: flex; gap: 6px; margin-bottom: 8px; align-items: center; }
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
