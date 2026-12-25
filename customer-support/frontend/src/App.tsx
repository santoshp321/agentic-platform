import { useEffect, useState } from 'react'
import { api } from './api'
import type { AgentChatResponse, Eligibility, Order, Product, RecentOrder, SelectedOrderContext } from './types'

const reasons = ['DAMAGED', 'DEFECTIVE', 'WRONG_ITEM', 'CHANGED_MIND', 'OTHER']
const orderTransitions: Record<string, string[]> = {
  ORDERED: ['IN_PROGRESS', 'CANCELLED'],
  IN_PROGRESS: ['SHIPPED', 'CANCELLED'],
  SHIPPED: ['DELIVERED'],
}

function timestamp(value: string | null | undefined) {
  return value ? new Date(value).toLocaleString() : '—'
}

function History({ title, entries }: { title: string; entries: Order['history'] }) {
  return <section className="history-block">
    <h3>{title} history</h3>
    {entries.length === 0 ? <p className="muted">No transitions recorded.</p> : <ol className="history-list">
      {entries.map((entry, index) => <li key={`${entry.changedAt}-${index}`}>
        <span className="history-state">{entry.previousStatus ?? 'Created'} <span aria-hidden="true">→</span> {entry.newStatus}</span>
        <time>{timestamp(entry.changedAt)}</time>
      </li>)}
    </ol>}
  </section>
}

export default function App() {
  const [orderNumber, setOrderNumber] = useState('ORD-DEMO-0001')
  const [order, setOrder] = useState<Order | null>(null)
  const [eligibility, setEligibility] = useState<Eligibility | null>(null)
  const [reason, setReason] = useState('CHANGED_MIND')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [products, setProducts] = useState<Product[]>([])
  const [selectedSku, setSelectedSku] = useState('')
  const [recentOrders, setRecentOrders] = useState<RecentOrder[]>([])
  const [recentError, setRecentError] = useState('')
  const [recentLoading, setRecentLoading] = useState(true)
  const [selectedOrderContext, setSelectedOrderContext] = useState<SelectedOrderContext | null>(null)
  const [clearSelectedOrderPending, setClearSelectedOrderPending] = useState(false)
  const [chatThreadId, setChatThreadId] = useState(() => sessionStorage.getItem('agent-thread-id') ?? '')
  const [chatInput, setChatInput] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [chatError, setChatError] = useState('')
  const [chatTurns, setChatTurns] = useState<Array<{ question: string; response: AgentChatResponse }>>([])
  const [pendingSelection, setPendingSelection] = useState<RecentOrder[] | null>(null)

  useEffect(() => {
    api.getProducts().then(items => { setProducts(items); if (items.length) setSelectedSku(items[0].sku) })
      .catch(e => setError(e instanceof Error ? e.message : 'Could not load products.'))
    void loadRecentOrders()
  }, [])

  async function loadRecentOrders() {
    setRecentLoading(true)
    try { setRecentOrders(await api.getRecentOrders(3)); setRecentError('') }
    catch (e) { setRecentError(e instanceof Error ? e.message : 'Could not load recent orders.') }
    finally { setRecentLoading(false) }
  }

  async function createOrder() {
    if (!selectedSku) return
    setBusy(true); setError(''); setNotice('')
    try {
      const created = await api.createOrder(selectedSku)
      setOrderNumber(created.orderNumber)
      await loadOrder(created.orderNumber)
      await loadRecentOrders()
      setNotice(`Order ${created.orderNumber} created.`)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not create order.') }
    finally { setBusy(false) }
  }

  async function loadOrder(number = orderNumber) {
    const normalized = number.trim()
    if (!normalized) { setError('Enter an order number.'); return }
    setBusy(true); setError(''); setNotice(''); setEligibility(null)
    try {
      const found = await api.getOrder(normalized)
      setOrder(found); setOrderNumber(found.orderNumber)
      setSelectedOrderContext({ orderNumber: found.orderNumber, source: 'ui' })
      try { setEligibility(await api.eligibility(found.orderNumber)) } catch { setEligibility(null) }
    } catch (e) { setOrder(null); setError(e instanceof Error ? e.message : 'Could not load order.') }
    finally { setBusy(false) }
  }

  async function act(action: () => Promise<unknown>, message: string) {
    if (!order) return
    setBusy(true); setError(''); setNotice('')
    try { await action(); setNotice(message); await loadOrder(order.orderNumber) }
    catch (e) { setError(e instanceof Error ? e.message : 'The action failed.') }
    finally { setBusy(false) }
  }

  async function sendAgentMessage(message = chatInput, explicitSelection?: string) {
    const trimmed = message.trim()
    if (!trimmed || chatBusy) return
    setChatBusy(true); setChatError('')
    try {
      const selected = explicitSelection ?? selectedOrderContext?.orderNumber
      const selectedSource = explicitSelection !== undefined ? 'UI' : selectedOrderContext?.source === 'ui' ? 'UI' : 'NATURAL_LANGUAGE'
      const response = await api.agentChat({
        ...(chatThreadId ? { threadId: chatThreadId } : {}),
        message: trimmed,
        ...(explicitSelection !== undefined ? { selectedOrderNumber: explicitSelection, selectedOrderSource: 'UI' } : selected ? { selectedOrderNumber: selected, selectedOrderSource: selectedSource } : clearSelectedOrderPending ? { selectedOrderNumber: null } : {}),
      })
      setChatThreadId(response.threadId); sessionStorage.setItem('agent-thread-id', response.threadId)
      setChatTurns(previous => [...previous, { question: trimmed, response }])
      setPendingSelection(response.pendingOrderSelection)
      setClearSelectedOrderPending(false)
      if (response.selectedOrderNumber) setSelectedOrderContext({ orderNumber: response.selectedOrderNumber, source: response.selectedOrderSource === 'UI' ? 'ui' : 'natural_language' })
      setChatInput('')
    } catch (e) { setChatError(e instanceof Error ? e.message : 'Could not contact the agent.') }
    finally { setChatBusy(false) }
  }

  function clearAgentContext() {
    setChatThreadId(''); sessionStorage.removeItem('agent-thread-id')
    setChatTurns([]); setPendingSelection(null); setSelectedOrderContext(null); setClearSelectedOrderPending(true)
  }

  const validTransitions = order ? orderTransitions[order.status] ?? [] : []
  return <main className="shell">
    <header className="page-header">
      <div><p className="eyebrow">AGENT PLATFORM · CUSTOMER SUPPORT</p><h1>Order support</h1><p className="subtitle">Look up an order and manage its simulated support workflow.</p></div>
      <span className="local-badge"><span /> Local learning app</span>
    </header>

    <section className="panel create-panel">
      <div><p className="eyebrow">NEW ORDER</p><h2>Create a sample order</h2><p className="muted">Each order contains one product.</p></div>
      <div className="create-controls"><label htmlFor="product-sku">Product</label><select id="product-sku" value={selectedSku} onChange={e => setSelectedSku(e.target.value)} disabled={!products.length || busy}>
        {products.map(product => <option key={product.sku} value={product.sku}>{product.name} · {product.type}{product.finalSale ? ' · Final sale' : ''}</option>)}
      </select><button disabled={!products.length || busy} onClick={() => void createOrder()}>{busy ? 'Working…' : 'Create order'}</button></div>
    </section>

    <section className="lookup panel">
      <form onSubmit={e => { e.preventDefault(); void loadOrder() }}>
        <label htmlFor="order-number">Order number</label>
        <div className="lookup-row"><input id="order-number" value={orderNumber} onChange={e => setOrderNumber(e.target.value)} placeholder="ORD-DEMO-0001" />
          <button disabled={busy}>{busy ? 'Working…' : 'Find order'}</button></div>
        <p className="hint">Try the sample order number <button type="button" className="text-button" onClick={() => { setOrderNumber('ORD-DEMO-0001'); void loadOrder('ORD-DEMO-0001') }}>ORD-DEMO-0001</button></p>
      </form>
    </section>

    <section className="panel recent-panel" aria-labelledby="recent-title">
      <div className="section-heading"><div><p className="eyebrow">RECENT ORDERS</p><h2 id="recent-title">Your latest orders</h2></div>
        <button className="secondary" type="button" disabled={busy} onClick={() => void loadRecentOrders()}>Refresh</button></div>
      {recentError ? <p className="recent-message" role="alert">{recentError}</p> : recentLoading ?
        <p className="muted recent-message" role="status">Loading recent orders…</p> : recentOrders.length === 0 ?
        <p className="muted recent-message">No orders found yet.</p> : <ul className="recent-list">
          {recentOrders.map(item => <li key={item.orderNumber} className={selectedOrderContext?.orderNumber === item.orderNumber ? 'recent-order selected' : 'recent-order'}>
            <div><strong>{item.orderNumber}</strong><span>{item.product.name} · {item.product.type}</span><span>{timestamp(item.createdAt)} · {item.status.replaceAll('_',' ')}</span></div>
            <button type="button" className="secondary" disabled={busy} aria-pressed={selectedOrderContext?.orderNumber === item.orderNumber}
              onClick={() => void loadOrder(item.orderNumber)}>
              {order?.orderNumber === item.orderNumber ? 'Selected' : 'Select order'}
            </button>
          </li>)}
        </ul>}
    </section>

    {error && <div className="message error" role="alert">{error}</div>}
    {notice && !error && <div className="message success" role="status">{notice}</div>}

    {order && <>
      <section className="summary-grid">
        <article className="panel summary-card"><div className="card-heading"><div><p className="eyebrow">ORDER</p><h2>{order.orderNumber}</h2></div><Status value={order.status} /></div>
          <dl><div><dt>Product</dt><dd>{order.product.name}</dd></div><div><dt>Type</dt><dd>{order.product.type}{order.product.finalSale ? ' · Final sale' : ''}</dd></div><div><dt>Quantity</dt><dd>{order.quantity}</dd></div><div><dt>Created</dt><dd>{timestamp(order.createdAt)}</dd></div></dl>
          {validTransitions.length > 0 && <div className="action-row"><span>Move order to</span>{validTransitions.map(status => <button key={status} className={status === 'CANCELLED' ? 'secondary danger-text' : 'secondary'} disabled={busy} onClick={() => void act(() => api.orderStatus(order.orderNumber,status),`Order moved to ${status}.`)}>{status.replace('_',' ')}</button>)}</div>}
        </article>
        <article className="panel summary-card"><div className="card-heading"><div><p className="eyebrow">SHIPMENT</p><h2>{order.shipment ? `Shipment #${order.shipment.id}` : 'Not started'}</h2></div>{order.shipment && <Status value={order.shipment.status} />}</div>
          <dl><div><dt>Delivered at</dt><dd>{timestamp(order.shipment?.deliveredAt)}</dd></div></dl>
        </article>
      </section>

      <section className="panel return-panel"><div className="section-heading"><div><p className="eyebrow">RETURNS</p><h2>Eligibility and request</h2></div>
        {eligibility && <Status value={eligibility.eligible ? 'ELIGIBLE' : 'NOT ELIGIBLE'} />}</div>
        {eligibility && <p className={eligibility.eligible ? 'eligibility good' : 'eligibility'}>{eligibility.message}{eligibility.deadline && <> Return deadline: <strong>{eligibility.deadline}</strong>.</>}</p>}
        {eligibility?.reasonCode && <p className="reason-code">Reason: {eligibility.reasonCode}</p>}
        {order.returnRequest ? <div className="existing-return"><div><strong>Request #{order.returnRequest.id}</strong><p>{order.returnRequest.reason}{order.returnRequest.description ? ` · ${order.returnRequest.description}` : ''}</p></div><Status value={order.returnRequest.status} />
          {order.returnRequest.status === 'REQUESTED' && <div className="action-row"><button disabled={busy} onClick={() => void act(() => api.returnStatus(order.returnRequest!.id,'APPROVED'),'Return approved; refund initiated.')}>Approve return</button><button className="secondary" disabled={busy} onClick={() => void act(() => api.returnStatus(order.returnRequest!.id,'REJECTED'),'Return rejected.')}>Reject return</button></div>}
        </div> : eligibility?.eligible && <form className="return-form" onSubmit={e => { e.preventDefault(); void act(() => api.requestReturn(order.orderNumber,reason,description),'Return request submitted.') }}>
          <label htmlFor="return-reason">Reason</label><select id="return-reason" value={reason} onChange={e => setReason(e.target.value)}>{reasons.map(value => <option key={value}>{value}</option>)}</select>
          <label htmlFor="return-description">Issue description <span className="muted">(optional)</span></label><textarea id="return-description" rows={3} maxLength={2000} value={description} onChange={e => setDescription(e.target.value)} placeholder="Add details if helpful" />
          <button disabled={busy}>Submit return request</button>
        </form>}
      </section>

      {order.returnRequest?.refund && <section className="panel refund-panel"><div className="section-heading"><div><p className="eyebrow">REFUND</p><h2>Refund #{order.returnRequest.refund.id}</h2></div><Status value={order.returnRequest.refund.status} /></div>
        <p className="muted">Initiated {timestamp(order.returnRequest.refund.initiatedAt)}{order.returnRequest.refund.processedAt ? ` · Processed ${timestamp(order.returnRequest.refund.processedAt)}` : ''}</p>
        {order.returnRequest.refund.status === 'REFUND_INITIATED' && <div className="action-row"><span>Simulate outcome</span><button disabled={busy} onClick={() => void act(() => api.refundStatus(order.returnRequest!.refund!.id,'REFUND_SUCCESS'),'Refund marked successful.')}>Success</button><button className="secondary" disabled={busy} onClick={() => void act(() => api.refundStatus(order.returnRequest!.refund!.id,'REFUND_FAILED'),'Refund marked failed.')}>Failure</button></div>}
      </section>}

      <section className="history-grid"><History title="Order" entries={order.history} />
        {order.shipment && <History title="Shipment" entries={order.shipment.history} />}
        {order.returnRequest && <History title="Return" entries={order.returnRequest.history} />}
        {order.returnRequest?.refund && <History title="Refund" entries={order.returnRequest.refund.history} />}</section>
    </>}
    <section className="panel agent-panel" aria-labelledby="agent-title">
      <div className="section-heading"><div><p className="eyebrow">READ-ONLY AI ASSISTANT</p><h2 id="agent-title">Ask about orders or the return policy</h2></div><button type="button" className="secondary" onClick={clearAgentContext}>New conversation</button></div>
      {selectedOrderContext && <p className="agent-context">Current order context: <strong>{selectedOrderContext.orderNumber}</strong> · {selectedOrderContext.source === 'ui' ? 'selected in the UI' : 'identified in conversation'} <button className="text-button" type="button" onClick={() => { setSelectedOrderContext(null); setClearSelectedOrderPending(true) }}>Clear</button></p>}
      <div className="agent-messages" aria-live="polite">
        {chatTurns.map((turn, index) => <article className="agent-turn" key={`${turn.response.threadId}-${index}`}><p className="agent-question">You: {turn.question}</p><p>{turn.response.answer}</p>
          {turn.response.citations.length > 0 && <ul className="agent-citations">{turn.response.citations.map((citation, citationIndex) => <li key={`${citation.sectionTitle}-${citationIndex}`}>{citation.sectionTitle}</li>)}</ul>}
          {turn.response.needsHumanSupport && <p className="agent-escalation">Please contact human customer support for help with this case.</p>}
        </article>)}
        {pendingSelection && <div className="agent-candidates"><p>Please select one of these orders to continue:</p>{pendingSelection.map(candidate => <button type="button" className="secondary" disabled={chatBusy} key={candidate.orderNumber} onClick={() => void sendAgentMessage(`Please continue with ${candidate.orderNumber}.`, candidate.orderNumber)}>{candidate.orderNumber} · {candidate.product.name} · {candidate.status.replaceAll('_', ' ')}</button>)}</div>}
      </div>
      {chatError && <p className="message error" role="alert">{chatError}</p>}
      <form className="agent-compose" onSubmit={event => { event.preventDefault(); void sendAgentMessage() }}><label className="sr-only" htmlFor="agent-message">Message the support agent</label><textarea id="agent-message" rows={2} maxLength={8000} value={chatInput} onChange={event => setChatInput(event.target.value)} placeholder="Where is my order? Can I return this item?" /><button disabled={chatBusy || !chatInput.trim()}>{chatBusy ? 'Thinking…' : 'Send'}</button></form>
      <p className="muted">The assistant can explain information and recommend next steps. It cannot change orders, returns, or refunds.</p>
    </section>
    {!order && !error && <section className="empty-state"><div className="empty-icon">⌕</div><h2>Find an order to begin</h2><p>Enter an order number to view its status, shipment, and return options.</p></section>}
    <footer>Statuses and refund outcomes are simulated for learning purposes.</footer>
  </main>
}

function Status({ value }: { value: string }) {
  const tone = value.includes('FAIL') || value === 'CANCELLED' || value === 'REJECTED' || value === 'NOT ELIGIBLE' ? 'negative' : value === 'DELIVERED' || value === 'APPROVED' || value === 'REFUND_SUCCESS' || value === 'ELIGIBLE' ? 'positive' : 'neutral'
  return <span className={`status ${tone}`}>{value.replaceAll('_',' ')}</span>
}
