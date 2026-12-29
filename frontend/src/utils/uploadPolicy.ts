/**
 * 上传策略的**取用 + 缓存 + 回退**（Phase 116-(b)）。
 *
 * 单一真源：扩展名白名单 / 大小上限不再由前端编译期常量决定，改从后端
 * `GET /uploads/policy` 下发。这里负责：
 *
 * - **缓存**：同 `entry` 取到后记进模块级 `Map`，一次会话内不重复请求；
 * - **并发去重**：同 `entry` 同时并发取时共享同一个 in-flight Promise，不重复发请求；
 * - **回退口径**：**取失败（网络 / 权限 / 4xx/5xx）不缓存、返回 null = 从宽** ——
 *   不设扩展名过滤、不判扩展名，由服务端做最终准（服务端才是「真源」）。
 *
 * ## 为什么「失败一律宽」是对的
 *
 * 上传策略是**软约束**（`accept` 提示 + 前端预检），服务端永远会再校验一遍。
 * 若取不到时从**严**（拒绝一切 / 只放行保守子集），就会在「网络抖动」这类与用户
 * 无关的故障下**把后端本来接受的文件挡在浏览器里**—— 和 A1 的「假拒绝」同源。
 * 从宽的唯一代价是「多一次服务端 400」，可接受且可自愈。
 */
import { fetchUploadPolicy, type UploadEntry, type UploadPolicy } from '@/api/uploads'

/** 缓存键：`entry` 或 `entry:purpose`（purpose 传给后端，见 `fetchUploadPolicy`）。 */
type UploadPolicyKey = UploadEntry | `${UploadEntry}#${string}`

/** 已成功取到的策略缓存（key = entry）。 */
const cache = new Map<UploadPolicyKey, UploadPolicy>()

/** 进行中的请求（key = entry）—— 并发去重，避免同一入口同一时刻发多个请求。 */
const inflight = new Map<UploadPolicyKey, Promise<UploadPolicy | null>>()

/**
 * 取某入口的策略；成功则缓存并返回，失败返回 `null`（= 从宽）。
 *
 * 同 `entry` 并发调用共享同一个 in-flight Promise；成功后后续直接命中缓存。
 * `purpose` 可选（2026-12-23）：`evidence` = 表29 佐证材料行，只收压缩包，
 * 策略由后端按 purpose 返回，与 `entry` 分开缓存。
 */
export function getUploadPolicy(
  entry: UploadEntry,
  purpose?: string,
): Promise<UploadPolicy | null> {
  const key: UploadPolicyKey = purpose ? `${entry}#${purpose}` : entry
  const hit = cache.get(key)
  if (hit) return Promise.resolve(hit)

  const pending = inflight.get(key)
  if (pending) return pending

  const task = fetchUploadPolicy(entry, purpose as never)
    .then((policy) => {
      cache.set(key, policy)
      return policy as UploadPolicy | null
    })
    .catch(() => null) // 取失败 = 从宽：不缓存、返回 null

  inflight.set(key, task)
  // 无论成败都清掉 in-flight 占位（失败不缓存 → 下次会重新尝试）
  task.finally(() => {
    inflight.delete(key)
  })
  return task
}

/**
 * `el-upload` 的 `accept` 取值：有下发策略 → 扩展名清单拼接；无（未取到/失败）→
 * `undefined`（浏览器 `accept` 不设 = 不过滤，即从宽）。
 *
 * ⚠️ 这是**软提示**（选择器前置过滤，可被「所有文件」绕过），**不是判据**。
 */
export function acceptForPolicy(policy: UploadPolicy | null): string | undefined {
  if (!policy || policy.allowed_extensions.length === 0) return undefined
  return policy.allowed_extensions.join(',')
}

/** 测试/调试用：清空缓存（避免用例之间互相污染）。 */
export function clearUploadPolicyCache(): void {
  cache.clear()
  inflight.clear()
}
