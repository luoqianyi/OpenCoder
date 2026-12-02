<template>
  <el-container class="layout">
    <el-aside width="220px" class="aside">
      <div class="logo">
        <span class="logo-mark">OC</span>
        <span class="logo-text">OpenCode 管理端</span>
      </div>
      <el-menu :default-active="activeMenu" router background-color="#001529"
               text-color="#a6adb4" active-text-color="#ffffff" class="menu">
        <el-menu-item index="/overview"><el-icon><DataLine /></el-icon>总览</el-menu-item>
        <el-menu-item index="/devices"><el-icon><Monitor /></el-icon>接入情况</el-menu-item>
        <el-menu-item index="/calls"><el-icon><Document /></el-icon>调用明细</el-menu-item>
        <el-menu-item index="/desktop"><el-icon><Download /></el-icon>OpenCode软件下载</el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/distribution"><el-icon><MagicStick /></el-icon>配置下发</el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/audit"><el-icon><Tickets /></el-icon>审计日志</el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/users"><el-icon><User /></el-icon>用户管理</el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/settings"><el-icon><Setting /></el-icon>系统设置</el-menu-item>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="header">
        <div class="header-title">{{ route.meta.title || '' }}</div>
        <el-dropdown @command="onUserCommand">
          <span class="user-chip">
            <el-icon><UserFilled /></el-icon>
            {{ auth.user?.username }}
            <el-tag v-if="auth.isAdmin" size="small" type="danger" effect="plain">管理员</el-tag>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="password">修改密码</el-dropdown-item>
              <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </el-header>
      <el-main class="main">
        <router-view />
      </el-main>
    </el-container>

    <el-dialog v-model="pwdVisible" title="修改密码" width="420px">
      <el-form :model="pwdForm" label-width="90px">
        <el-form-item label="原密码">
          <el-input v-model="pwdForm.old_password" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="pwdForm.new_password" type="password" show-password placeholder="至少6位" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdVisible = false">取消</el-button>
        <el-button type="primary" :loading="pwdLoading" @click="submitPwd">确定</el-button>
      </template>
    </el-dialog>
  </el-container>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const activeMenu = computed(() => '/' + (route.path.split('/')[1] || 'overview'))

const pwdVisible = ref(false)
const pwdLoading = ref(false)
const pwdForm = reactive({ old_password: '', new_password: '' })

function onUserCommand(cmd) {
  if (cmd === 'logout') {
    auth.logout()
    router.push('/login')
  } else if (cmd === 'password') {
    pwdForm.old_password = ''
    pwdForm.new_password = ''
    pwdVisible.value = true
  }
}

async function submitPwd() {
  if (!pwdForm.old_password || !pwdForm.new_password) {
    ElMessage.warning('请填写完整')
    return
  }
  if (pwdForm.new_password.length < 6) {
    ElMessage.warning('新密码至少6位')
    return
  }
  pwdLoading.value = true
  try {
    await api.post('/auth/change-password', pwdForm)
    ElMessage.success('密码已修改')
    pwdVisible.value = false
  } finally {
    pwdLoading.value = false
  }
}
</script>

<style scoped>
.layout { height: 100%; }
.aside { background: #001529; display: flex; flex-direction: column; }
.logo {
  height: 60px; display: flex; align-items: center; justify-content: center; gap: 8px;
  color: #fff; font-weight: 600; font-size: 16px;
}
.logo-mark {
  background: #409eff; color: #fff; border-radius: 6px; width: 28px; height: 28px;
  display: inline-flex; align-items: center; justify-content: center; font-size: 13px; font-weight: 700;
}
.menu { border-right: none; flex: 1; }
.header {
  background: #fff; display: flex; align-items: center; justify-content: space-between;
  border-bottom: 1px solid #e4e7ed; height: 60px;
}
.header-title { font-size: 16px; font-weight: 600; }
.user-chip { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; color: #303133; }
.main { padding: 16px; overflow: auto; }
</style>
