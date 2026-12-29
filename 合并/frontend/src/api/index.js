import axios from 'axios'
import { message } from 'ant-design-vue'

const RETRYABLE_METHODS = new Set(['get', 'head', 'options'])

const request = axios.create({
  baseURL: '/api',
  timeout: 30000,
})

const isRetryableError = (error) => {
  if (!error.config || error.config.skipRetry) return false
  const method = (error.config.method || '').toLowerCase()
  if (!RETRYABLE_METHODS.has(method)) return false
  if (error.code === 'ECONNABORTED' || error.message?.includes('timeout')) return true
  if (!error.response) return true
  return false
}

request.interceptors.response.use(
  (response) => {
    if (response.config.responseType === 'blob') {
      return response
    }
    const res = response.data
    if (res.code !== 200) {
      message.error(res.message || '请求失败')
      return Promise.reject(new Error(res.message || '请求失败'))
    }
    return res
  },
  async (error) => {
    if (error?.code === 'ERR_CANCELED' || error?.name === 'CanceledError') {
      return Promise.reject(error)
    }

    const config = error.config
    const retryCount = config?.__retryCount || 0
    if (config && retryCount < 1 && isRetryableError(error)) {
      config.__retryCount = retryCount + 1
      return request(config)
    }

    if (error.config?.skipGlobalError) {
      return Promise.reject(error)
    }
    if (error.code === 'ECONNABORTED' || error.message?.includes('timeout')) {
      message.error('请求超时，请稍后刷新列表查看任务状态')
    } else {
      message.error(error.response?.data?.message || error.message || '网络错误')
    }
    return Promise.reject(error)
  }
)

export const websiteApi = {
  list: (params) => request.get('/websites', { params }),
  create: (data) => request.post('/websites', data),
  update: (id, data) => request.put(`/websites/${id}`, data),
  delete: (id) => request.delete(`/websites/${id}`),
  openBrowser: (id) => request.post(`/websites/${id}/open-browser`, null, { timeout: 120000 }),
}

export const aiProfileApi = {
  list: () => request.get('/ai-profiles'),
  create: (data) => request.post('/ai-profiles', data),
  update: (id, data) => request.put(`/ai-profiles/${id}`, data),
  delete: (id) => request.delete(`/ai-profiles/${id}`),
  test: (id) => request.post(`/ai-profiles/${id}/test`, null, { timeout: 60000 }),
}

export const courseApi = {
  list: (params, config = {}) => request.get('/courses', { params, ...config }),
  create: (data) => request.post('/courses', data),
  update: (id, data) => request.put(`/courses/${id}`, data),
  delete: (id) => request.delete(`/courses/${id}`),
}

export const taskApi = {
  list: (params) => request.get('/tasks', { params }),
  create: (data) => request.post('/tasks', data),
  update: (id, data) => request.put(`/tasks/${id}`, data),
  delete: (id) => request.delete(`/tasks/${id}`),
  // 启动含浏览器登录，耗时较长
  start: (id) => request.post(`/tasks/${id}/start`, null, { timeout: 120000, skipGlobalError: true }),
  submitSmsCode: (id, code) => request.post(`/tasks/${id}/sms-code`, { code }, { timeout: 60000 }),
  resendSmsCode: (id) => request.post(`/tasks/${id}/resend-sms`, null, { timeout: 30000 }),
  stop: (id) => request.post(`/tasks/${id}/stop`, null, { timeout: 15000, skipGlobalError: true }),
  openBrowser: (id) => request.post(`/tasks/${id}/open-browser`, null, { timeout: 120000 }),
  export: (params) => request.get('/tasks/export', { params, responseType: 'blob' }),
  quizAnalysis: (id) => request.get(`/tasks/${id}/quiz-analysis`),
}

export const schedulerApi = {
  getConfig: () => request.get('/scheduler/config'),
  updateConfig: (data) => request.put('/scheduler/config', data),
  run: (type) => request.post('/scheduler/run', { type }, { timeout: 120000 }),
}

export const statsApi = {
  overview: (params) => request.get('/stats/overview', { params }),
}

export const userAccountApi = {
  list: (params, config = {}) => request.get('/user-accounts', { params, ...config }),
  create: (data) => request.post('/user-accounts', data),
  update: (id, data) => request.put(`/user-accounts/${id}`, data),
  delete: (id) => request.delete(`/user-accounts/${id}`),
}

export default request
