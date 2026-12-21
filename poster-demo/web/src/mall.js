// The browser carries only the mall login cookie. Service tokens stay on the servers.
export const standalone = Boolean(document.querySelector('meta[name="standalone"]'))

export async function mall(path, { method = 'GET', body, key } = {}) {
  if (standalone) throw Error('当前是独立模式，请从 5186 端口打开工作台以连接商城。')
  const headers = { Accept: 'application/json' }
  if (body) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  const res = await fetch(path, {
    method, headers, credentials: 'same-origin', cache: 'no-store', body: JSON.stringify(body)
  })
  if (res.status === 204) return null
  if (res.ok && path.endsWith('/cover') && res.headers.get('content-type')?.startsWith('image/')) return res.blob()
  const payload = await res.json().catch(() => null)
  if (res.status === 401 || payload?.code === 40100) throw Error('请在相同主机名下登录商城。')
  if (!res.ok || payload?.code !== 20000) {
    throw Error(payload?.message || payload?.detail || '未能连接商城，请检查 Java 服务和登录状态。')
  }
  return payload.data
}
export const mallTask = (path = '', body, key) => mall('/portal/poster/tasks' + path, {
  method: body ? 'POST' : 'GET', body, key
})
