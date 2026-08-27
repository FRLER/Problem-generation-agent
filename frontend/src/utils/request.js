import axios from 'axios'
import { getToken, removeToken } from './auth'

const request = axios.create({
  // Production requests are proxied by Nginx; an explicit variable still supports
  // deployments where the API is hosted on another origin.
  baseURL: import.meta.env.VITE_API_BASE_URL || '',
  timeout: 60000,
})

request.interceptors.request.use((config) => {
  const token = getToken()
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

request.interceptors.response.use(
  (response) => response.data,
  (error) => {
    if (error.response?.status === 401) removeToken()
    return Promise.reject(error)
  },
)

export default request
