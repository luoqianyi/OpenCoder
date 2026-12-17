<template>
  <div>
    <el-alert v-if="!info.upstream_configured && auth.isAdmin" type="warning" :closable="false"
              title="尚未配置上游模型服务，请先前往 系统设置 配置内网 LLM 服务地址与模型列表"
              style="margin-bottom: 16px" />

    <el-card id="desktop-install" class="page-card">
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
      <div class="hint" style="margin-top: 6px">
        安装完成后自动将 <code>opencode-cli</code> 复制为 <code>opencode</code>，并把其所在的
        <code>resources</code> 目录加入用户环境变量 PATH，重新打开终端即可使用 <code>opencode</code> 命令。
      </div>
    </el-card>

    <el-card class="page-card" style="margin-top: 16px">
      <template #header>IDE 插件下载</template>
      <div class="plugin-row">
        <div class="plugin-item">
          <div class="plugin-title">VS Code 插件版</div>
          <div class="plugin-desc">
            sst-dev.opencode：在 VS Code 中使用 OpenCode<br />
            推荐版本：VS Code 1.97.2
          </div>
          <el-button type="primary" plain :icon="Download"
                     :disabled="!info.vscode_plugin.available"
                     @click="downloadPlugin('vscode')">
            {{ info.vscode_plugin.available
              ? `下载 VS Code 插件（${pluginSize(info.vscode_plugin.size)}）`
              : '插件未就绪（联系管理员）' }}
          </el-button>
        </div>
        <div class="plugin-item">
          <div class="plugin-title">IDEA 插件版</div>
          <div class="plugin-desc">
            OpenCode UI：在 IntelliJ IDEA 中使用 OpenCode<br />
            推荐版本：IntelliJ IDEA 2024
          </div>
          <el-button type="primary" plain :icon="Download"
                     :disabled="!info.idea_plugin.available"
                     @click="downloadPlugin('idea')">
            {{ info.idea_plugin.available
              ? `下载 IDEA 插件（${pluginSize(info.idea_plugin.size)}）`
              : '插件未就绪（联系管理员）' }}
          </el-button>
        </div>
      </div>
      <div class="hint" style="margin-top: 12px">
        插件依赖 OpenCode 桌面版，请先完成上方桌面版安装再安装插件；下载插件后设备将标记为对应安装方式。
      </div>
    </el-card>

    <el-card class="page-card" style="margin-top: 16px">
      <template #header>卸载指引</template>
      <el-steps :active="3" align-center style="margin: 4px 0 16px">
        <el-step title="1. 关闭桌面端" description="卸载会先自动结束 OpenCode 进程" />
        <el-step title="2. 运行一键卸载脚本" description="自动定位安装目录并调用官方卸载程序（静默）" />
        <el-step title="3. 清理对话与配置" description="自动删除对话数据、配置目录和桌面端状态" />
      </el-steps>
      <div class="btn-row">
        <el-button type="danger" plain size="large" :icon="Delete" @click="downloadUninstall">
          下载一键卸载脚本
        </el-button>
      </div>
      <div class="hint">
        脚本会先自动注销本设备（从「接入情况」移除），再结束 OpenCode 进程并静默卸载，
        最后删除对话数据与配置：<code>%USERPROFILE%\.local\share\opencode</code>、
        <code>%USERPROFILE%\.config\opencode</code>、<code>%APPDATA%\ai.opencode.desktop</code>。
        删除后不可恢复，请提前备份需要的配置；如需先预览，可设置 <code>OC_UNINSTALL_DRYRUN=1</code>。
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
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Download, MagicStick } from '@element-plus/icons-vue'
import api from '../api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const info = ref({
  gateway_url: '',
  exe_available: false,
  exe_size: 0,
  vscode_plugin: { available: false, size: 0 },
  idea_plugin: { available: false, size: 0 },
  models: [],
  upstream_configured: false,
  reg_token_days: 7,
})

function authHeader() {
  return { authorization: `Bearer ${localStorage.getItem('oc_token')}` }
}

function pluginSize(size) {
  if (!size) return '0 MB'
  return size >= 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${(size / 1024).toFixed(0)} KB`
}

async function downloadScript() {
  const resp = await fetch('/api/desktop/setup-script', { headers: authHeader() })
  if (!resp.ok) return
  const blob = await resp.blob()
  triggerSave(blob, 'opencode-setup.bat')
}

async function downloadPlugin(mode) {
  try {
    await ElMessageBox.confirm(
      '请先行下载 OpenCode 桌面版。IDE 插件依赖桌面版本地服务，未安装桌面版时插件无法正常使用。',
      '安装提示',
      {
        confirmButtonText: '前往下载桌面版',
        cancelButtonText: '继续下载插件',
        distinguishCancelAndClose: true,
        type: 'warning',
      },
    )
    document.getElementById('desktop-install')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    return
  } catch (action) {
    if (action !== 'cancel') return
  }

  const resp = await fetch(`/api/desktop/plugin/${mode}`, { headers: authHeader() })
  if (!resp.ok) {
    let detail = '插件下载失败'
    try {
      const data = await resp.json()
      if (data.detail) detail = data.detail
    } catch {}
    ElMessage.error(detail)
    return
  }
  const matched = resp.headers.get('X-Device-Matched')
  const filename = mode === 'vscode' ? 'sst-dev.opencode-1.0.1.vsix' : 'OpenCode_UI-1.1.0.zip'
  triggerSave(await resp.blob(), filename)
  if (matched === '0') {
    ElMessage.warning('插件已下载；未检测到已接入的桌面版设备，请先安装 OpenCode 桌面版后再安装插件。')
  } else {
    ElMessage.success('插件已开始下载')
  }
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
.plugin-row { display: flex; gap: 16px; flex-wrap: wrap; }
.plugin-item {
  flex: 1; min-width: 260px; padding: 16px; border: 1px solid #ebeef5;
  border-radius: 8px; text-align: center;
}
.plugin-title { font-size: 15px; font-weight: 600; margin-bottom: 6px; }
.plugin-desc { color: #909399; font-size: 12px; margin-bottom: 12px; }
</style>
