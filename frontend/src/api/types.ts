/** 后端统一响应包的类型定义。 */

export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T | null
}

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface HealthDependencies {
  postgres: boolean
  redis: boolean
  storage: boolean
}

export interface HealthResult {
  status: 'ready' | 'degraded'
  environment: string
  version: string
  time: string
  dependencies: HealthDependencies
  errors?: Record<string, string> | null
}
