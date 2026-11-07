// Axios 配置扩展：`silent: true` 表示该请求失败时不弹全局错误提示
// （用于"下拉候选/后台加载"这类失败可容忍、由视图自行兜底的请求，避免误导性的表单校验提示）。
import 'axios'

declare module 'axios' {
  export interface AxiosRequestConfig {
    silent?: boolean
  }
}
