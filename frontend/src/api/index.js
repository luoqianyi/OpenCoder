import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '../router'

const api = axios.create({ baseURL: '/api', timeout: 30000 })

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('oc_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

api.interceptors.response.use(
  (resp) => resp,
  (err) => {
    const status = err.response?.status
    const detail = err.response?.data?.detail
    if (status === 401) {
      localStorage.removeItem('oc_token')
      localStorage.removeItem('oc_user')
      if (router.currentRoute.value.path !== '/login') {
        ElMessage.warning(detail || '登录已失效，请重新登录')
        router.push('/login')
      }
    } else {
      ElMessage.error(typeof detail === 'string' ? detail : '请求失败，请稍后重试')
    }
    return Promise.reject(err)
  },
)

export default api
