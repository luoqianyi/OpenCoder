<template>
  <div class="auth-wrap">
    <el-card class="auth-card">
      <div class="auth-title">
        <span class="logo-mark">OC</span>
        OpenCode 管理端
      </div>
      <el-form :model="form" @keyup.enter="submit">
        <el-form-item>
          <el-input v-model="form.username" placeholder="账号（五位工号 / 管理员）" size="large">
            <template #prefix><el-icon><User /></el-icon></template>
          </el-input>
        </el-form-item>
        <el-form-item>
          <el-input v-model="form.password" type="password" show-password placeholder="密码" size="large">
            <template #prefix><el-icon><Lock /></el-icon></template>
          </el-input>
        </el-form-item>
        <el-button type="primary" size="large" style="width: 100%" :loading="loading" @click="submit">
          登 录
        </el-button>
        <div class="auth-links">账号由管理员统一分配，如需开通请联系管理员</div>
      </el-form>
    </el-card>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const auth = useAuthStore()
const form = reactive({ username: '', password: '' })
const loading = ref(false)

async function submit() {
  if (!form.username || !form.password) {
    ElMessage.warning('请输入账号和密码')
    return
  }
  loading.value = true
  try {
    await auth.login(form.username, form.password)
    ElMessage.success('登录成功')
    router.push('/overview')
  } catch (err) {
    // 登录页的 401 由 axios 拦截器静默处理（避免提示“登录已失效”），这里单独提示账号密码错误
    if (err.response?.status === 401) {
      ElMessage.error(err.response?.data?.detail || '账号或密码错误')
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.auth-wrap {
  height: 100%; display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #1f3a5f 0%, #0f1f38 100%);
}
.auth-card { width: 400px; padding: 12px 8px; }
.auth-title {
  display: flex; align-items: center; justify-content: center; gap: 10px;
  font-size: 20px; font-weight: 600; margin-bottom: 24px; color: #303133;
}
.logo-mark {
  background: #409eff; color: #fff; border-radius: 8px; width: 34px; height: 34px;
  display: inline-flex; align-items: center; justify-content: center; font-size: 15px; font-weight: 700;
}
.auth-links { margin-top: 14px; text-align: center; font-size: 12px; color: #909399; }
</style>
