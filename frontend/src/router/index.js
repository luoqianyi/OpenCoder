import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const routes = [
  { path: '/login', name: 'login', component: () => import('../views/Login.vue'), meta: { public: true } },
  {
    path: '/',
    component: () => import('../layouts/AdminLayout.vue'),
    redirect: '/overview',
    children: [
      { path: 'overview', name: 'overview', component: () => import('../views/Overview.vue'), meta: { title: '总览' } },
      { path: 'devices', name: 'devices', component: () => import('../views/Devices.vue'), meta: { title: '接入情况' } },
      { path: 'calls', name: 'calls', component: () => import('../views/Calls.vue'), meta: { title: '调用明细' } },
      { path: 'desktop', name: 'desktop', component: () => import('../views/Desktop.vue'), meta: { title: 'OpenCode 桌面版' } },
      { path: 'distribution', name: 'distribution', component: () => import('../views/Distribution.vue'), meta: { title: '配置下发', adminOnly: true } },
      { path: 'audit', name: 'audit', component: () => import('../views/AuditLogs.vue'), meta: { title: '审计日志', adminOnly: true } },
      { path: 'users', name: 'users', component: () => import('../views/Users.vue'), meta: { title: '用户管理', adminOnly: true } },
      { path: 'settings', name: 'settings', component: () => import('../views/Settings.vue'), meta: { title: '系统设置', adminOnly: true } },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/overview' },
]

const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  const auth = useAuthStore()
  if (to.meta.public) {
    if (auth.isLoggedIn && to.path === '/login') return '/overview'
    return true
  }
  if (!auth.isLoggedIn) return '/login'
  if (to.meta.adminOnly && !auth.isAdmin) return '/overview'
  return true
})

export default router
