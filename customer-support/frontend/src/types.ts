export type HistoryEntry = { previousStatus: string | null; newStatus: string; changedAt: string }
export type Product = { sku: string; name: string; type: string; finalSale: boolean }
export type Shipment = { id: number; status: string; deliveredAt: string | null; history: HistoryEntry[] }
export type Refund = { id: number; status: string; initiatedAt: string; processedAt: string | null; history: HistoryEntry[] }
export type ReturnRequest = {
  id: number; reason: string; description: string | null; status: string; requestedAt: string
  history: HistoryEntry[]; refund: Refund | null
}
export type Order = {
  orderNumber: string; status: string; quantity: number; createdAt: string; product: Product
  shipment: Shipment | null; returnRequest: ReturnRequest | null; history: HistoryEntry[]
}
export type RecentOrder = {
  orderNumber: string; createdAt: string; status: string; product: Product
  shipment: { status: string; deliveredAt: string | null } | null
  returnStatus: string | null; refundStatus: string | null
}
export type SelectedOrderContext = { orderNumber: string; source: 'ui' | 'natural_language' }
export type Eligibility = { eligible: boolean; deadline: string | null; reasonCode: string | null; message: string }
export type ApiError = { code: string; message: string }
export type AgentCitation = { chunkId: string; sectionTitle: string; sourcePath: string; documentHash: string }
export type AgentChatResponse = {
  threadId: string; answer: string; selectedOrderNumber: string | null
  selectedOrderSource: 'UI' | 'NATURAL_LANGUAGE' | null
  pendingOrderSelection: RecentOrder[] | null; citations: AgentCitation[]; needsHumanSupport: boolean
}
