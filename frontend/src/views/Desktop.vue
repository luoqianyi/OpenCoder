<template>
  <div>
    <el-alert v-if="!info.upstream_configured && auth.isAdmin" type="warning" :closable="false"
              title="尚未配置上游模型服务，请先前往 系统设置 配置内网 LLM 服务地址与模型列表"
              style="margin-bottom: 16px" />

    <el-card class="page-card">
      <template #header>接入指引</template>
      <el-steps :active="3" align-center style="margin: 8px 0 20px">
        <el-step title="1. 下载并运行一键脚本" description="自动下载安装包、注册本机设备、写入网关配置" />
        <el-step title="2. 自动安装即纳管" description="脚本静默安装并校验设备令牌，安装完成即已纳管" />
        <el-step title="3. 开始使用" description="脚本自动启动桌面端，选择 IWK 内网大模型" />
      </el-steps>

      <div class="btn-row">
        <el-button type="primary" size="large" :icon="MagicStick"
                   :disabled="!info.exe_available" @click="downloadScript">
          {{ info.exe_available ? '下载一键安装并纳管脚本' : '安装包未就绪（联系管理员）' }}
        </el-button>
      </div>
      <div class="hint">
        脚本运行时自动下载 {{ (info.exe_size / 1024 / 1024).toFixed(0) }} MB 安装包并静默安装，无需单独下载；
        有效期 {{ info.reg_token_days }} 天，期间可重复运行（重装/换机后重新下载）。
      </div>
      <div class="hint" style="margin-top: 6px">
        安装后会注册配置自动同步：管理员更新模型、系统提示词、Skills、MCP 后，
        客户端在登录时与每 10 分钟自动拉取最新配置（重启桌面端后生效）；系统提示词同时经网关即时生效。
      </div>
    </el-card>

    <el-card class="page-card" style="margin-top: 16px">
      <template #header>卸载指引</template>
      <el-steps :active="3" align-center style="margin: 4px 0 16px">
        <el-step title="1. 关闭桌面端" description="卸载会先自动结束 OpenCode 进程" />
        <el-step title="2. 运行一键卸载脚本" description="自动定位安装目录并调用官方卸载程序（静默）" />
        <el-step title="3. 清理（可选）" description="删除配置目录，并在接入情况中移除本设备" />
      </el-steps>
      <div class="btn-row">
        <el-button type="danger" plain size="large" :icon="Delete" @click="downloadUninstall">
          下载一键卸载脚本
        </el-button>
      </div>
      <div class="hint">
        脚本会先自动注销本设备（从「接入情况」移除），再结束 OpenCode 进程并静默卸载；
        如需先预览（不执行），可在运行前设置环境变量 <code>OC_UNINSTALL_DRYRUN=1</code>。
        配置文件默认保留在 <code>%USERPROFILE%\.config\opencode</code>，可按需手动删除。
      </div>
    </el-card>

    <el-row :gutter="16" style="margin-top: 16px">
      <el-col :span="12">
        <el-card>
          <template #header>网关地址</template>
          <div class="mono gateway-url">{{ info.gateway_url }}</div>
          <div class="hint" style="margin-top: 8px">
            由配置脚本自动写入 opencode.json，无需手动填写。所有模型调用经管理端网关转发与计量。
          </div>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card>
          <template #header>可用模型</template>
          <template v-if="info.models.length">
            <el-tag v-for="m in info.models" :key="m.id" style="margin: 0 8px 8px 0" size="large">
              {{ m.id }}<span v-if="m.name && m.name !== m.id">（{{ m.name }}）</span>
            </el-tag>
          </template>
          <el-empty v-else description="管理员尚未配置模型" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { Delete, MagicStick } from '@element-plus/icons-vue'
import api from '../api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const info = ref({ gateway_url: '', exe_available: false, exe_size: 0, models: [], upstream_configured: false, reg_token_days: 7 })

function authHeader() {
  return { authorization: `Bearer ${localStorage.getItem('oc_token')}` }
}

async function downloadScript() {
  const resp = await fetch('/api/desktop/setup-script', { headers: authHeader() })
  if (!resp.ok) return
  const blob = await resp.blob()
  triggerSave(blob, 'opencode-setup.bat')
}

async function downloadUninstall() {
  const resp = await fetch('/api/desktop/uninstall-script', { headers: authHeader() })
  if (!resp.ok) return
  const blob = await resp.blob()
  triggerSave(blob, 'uninstall-opencode.bat')
}

function triggerSave(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

onMounted(async () => {
  const { data } = await api.get('/desktop/info')
  info.value = data
})
</script>

<style scoped>
.btn-row { display: flex; gap: 16px; justify-content: center; margin-bottom: 12px; }
.hint { color: #909399; font-size: 12px; text-align: center; }
.gateway-url { font-size: 15px; word-break: break-all; padding: 8px; background: #f6f8fa; border-radius: 6px; }
</style>
