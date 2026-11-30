<template>
  <div>
    <el-alert type="info" :closable="false" style="margin-bottom: 16px"
              title="此处内容会在用户运行一键安装脚本时下发到其本机 OpenCode 配置：系统提示词写入 AGENTS.md，Skill 写入 skills/<名称>/SKILL.md，MCP 合并进 opencode.json 的 mcp.servers。" />

    <el-card>
      <el-tabs v-model="tab">
        <el-tab-pane label="系统提示词" name="prompt">
          <el-input v-model="form.system_prompt" type="textarea" :rows="16"
                    placeholder="例如：你是公司内部研发助手，回答使用中文，涉及代码时遵循团队规范……" />
          <div class="hint">下发为 <code>~/.config/opencode/AGENTS.md</code>，并自动加入配置的 instructions 列表。</div>
        </el-tab-pane>

        <el-tab-pane label="Skills" name="skills">
          <div class="toolbar">
            <el-button type="primary" :icon="Plus" @click="addSkill">新增 Skill</el-button>
          </div>
          <el-empty v-if="!form.skills.length" description="尚未配置 Skill" :image-size="70" />
          <el-card v-for="(s, i) in form.skills" :key="i" shadow="never" class="item-card">
            <template #header>
              <div class="item-head">
                <span>Skill {{ i + 1 }}</span>
                <el-button type="danger" link @click="form.skills.splice(i, 1)">删除</el-button>
              </div>
            </template>
            <el-form label-width="90px">
              <el-form-item label="名称">
                <el-input v-model="s.name" placeholder="仅字母/数字/下划线/短横线，如 code-review" style="width: 320px" />
              </el-form-item>
              <el-form-item label="描述">
                <el-input v-model="s.description" placeholder="一句话说明用途，会写入 SKILL.md frontmatter" />
              </el-form-item>
              <el-form-item label="内容">
                <el-input v-model="s.content" type="textarea" :rows="8" placeholder="Skill 正文（Markdown）" />
              </el-form-item>
            </el-form>
          </el-card>
        </el-tab-pane>

        <el-tab-pane label="MCP" name="mcps">
          <div class="toolbar">
            <el-button type="primary" :icon="Plus" @click="addMcp">新增 MCP</el-button>
          </div>
          <el-empty v-if="!form.mcps.length" description="尚未配置 MCP" :image-size="70" />
          <el-card v-for="(m, i) in form.mcps" :key="i" shadow="never" class="item-card">
            <template #header>
              <div class="item-head">
                <span>MCP {{ i + 1 }}</span>
                <el-button type="danger" link @click="form.mcps.splice(i, 1)">删除</el-button>
              </div>
            </template>
            <el-form label-width="90px">
              <el-form-item label="名称">
                <el-input v-model="m.name" placeholder="服务名，作为 mcp.servers 的键" style="width: 320px" />
              </el-form-item>
              <el-form-item label="配置 JSON">
                <el-input v-model="m.configText" type="textarea" :rows="8"
                          placeholder='例如 {"type": "remote", "url": "https://mcp.example.com/mcp"}' />
              </el-form-item>
            </el-form>
          </el-card>
          <div class="hint">
            配置需为 JSON 对象，例如本地服务：<code>{"type":"local","command":["npx","-y","some-mcp"]}</code>
          </div>
        </el-tab-pane>
      </el-tabs>

      <div class="footer">
        <el-button type="primary" :loading="saving" @click="save">保存并生效（下次安装/重跑脚本时下发）</el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import api from '../api'

const tab = ref('prompt')
const saving = ref(false)
const form = reactive({ system_prompt: '', skills: [], mcps: [] })

async function load() {
  const { data } = await api.get('/admin/settings')
  form.system_prompt = data.system_prompt || ''
  form.skills = (data.skills || []).map((s) => ({ ...s }))
  form.mcps = (data.mcps || []).map((m) => ({ name: m.name, configText: JSON.stringify(m.config, null, 2) }))
}

function addSkill() {
  form.skills.push({ name: '', description: '', content: '' })
}

function addMcp() {
  form.mcps.push({ name: '', configText: '{\n  "type": "remote",\n  "url": ""\n}' })
}

async function save() {
  const skills = []
  for (const s of form.skills) {
    if (!s.name.trim()) {
      ElMessage.warning('Skill 名称不能为空')
      return
    }
    skills.push({ name: s.name.trim(), description: s.description || '', content: s.content || '' })
  }
  const mcps = []
  for (const m of form.mcps) {
    if (!m.name.trim()) {
      ElMessage.warning('MCP 名称不能为空')
      return
    }
    let cfg
    try {
      cfg = JSON.parse(m.configText || '{}')
    } catch {
      ElMessage.error(`MCP ${m.name} 的配置不是合法 JSON`)
      return
    }
    if (!cfg || typeof cfg !== 'object' || Array.isArray(cfg) || !Object.keys(cfg).length) {
      ElMessage.error(`MCP ${m.name} 的配置必须是非空 JSON 对象`)
      return
    }
    mcps.push({ name: m.name.trim(), config: cfg })
  }

  saving.value = true
  try {
    await api.put('/admin/settings', {
      system_prompt: form.system_prompt,
      skills,
      mcps,
    })
    ElMessage.success('配置已保存，用户下次安装或重跑脚本时生效')
    load()
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.toolbar { margin-bottom: 12px; }
.item-card { margin-bottom: 12px; }
.item-head { display: flex; justify-content: space-between; align-items: center; }
.hint { color: #909399; font-size: 12px; margin-top: 8px; }
.footer { margin-top: 16px; text-align: right; }
</style>
