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
  async (err) => {
    const status = err.response?.status
    let detail = err.response?.data?.detail
    // 文件下载（responseType: blob）失败时响应体是 Blob，需要解析出后端返回的 detail
    if (typeof Blob !== 'undefined' && err.response?.data instanceof Blob) {
      try {
        detail = JSON.parse(await err.response.data.text())?.detail
      } catch {
        // 非 JSON 响应体（如网关返回的 HTML），沿用默认提示
      }
    }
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
