import type { AgentChatResponse, ApiError, Eligibility, Order, Product, RecentOrder, Refund, ReturnRequest } from './types'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    let error: ApiError = { code: `HTTP_${response.status}`, message: 'Request failed.' }
    try { error = await response.json() as ApiError } catch { /* keep fallback */ }
    throw new Error(`${error.code}: ${error.message}`)
  }
  return response.json() as Promise<T>
}

export const api = {
  getProducts: () => request<Product[]>('/products'),
  createOrder: (productSku: string) => request<Order>('/orders', { method: 'POST', body: JSON.stringify({ productSku }) }),
  getOrder: (orderNumber: string) => request<Order>(`/orders/${encodeURIComponent(orderNumber)}`),
  getRecentOrders: (limit = 3) => request<RecentOrder[]>(`/orders/recent?limit=${limit}`),
  eligibility: (orderNumber: string) => request<Eligibility>(`/orders/${encodeURIComponent(orderNumber)}/return-eligibility`),
  orderStatus: (orderNumber: string, status: string) => request<Order>(`/orders/${encodeURIComponent(orderNumber)}/status`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  requestReturn: (orderNumber: string, reason: string, description: string) => request<ReturnRequest>(`/orders/${encodeURIComponent(orderNumber)}/returns`, { method: 'POST', body: JSON.stringify({ reason, description: description || null }) }),
  returnStatus: (id: number, status: string) => request<ReturnRequest>(`/returns/${id}/status`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  refundStatus: (id: number, status: string) => request<Refund>(`/refunds/${id}/status`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  agentChat: async (body: { threadId?: string; message: string; selectedOrderNumber?: string | null; selectedOrderSource?: 'UI' | 'NATURAL_LANGUAGE' }) => {
    const response = await fetch('/agent/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    if (!response.ok) {
      let error = `Agent request failed (${response.status}).`
      try { const payload = await response.json() as { detail?: string }; error = payload.detail ?? error } catch { /* fallback */ }
      throw new Error(error)
    }
    return response.json() as Promise<AgentChatResponse>
  },
}
