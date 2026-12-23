import { useEffect, useState } from 'react'
import { api } from './api'
import type { Eligibility, Order, Product, RecentOrder, SelectedOrderContext } from './types'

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
    {!order && !error && <section className="empty-state"><div className="empty-icon">⌕</div><h2>Find an order to begin</h2><p>Enter an order number to view its status, shipment, and return options.</p></section>}
    <footer>Statuses and refund outcomes are simulated for learning purposes.</footer>
  </main>
}

function Status({ value }: { value: string }) {
  const tone = value.includes('FAIL') || value === 'CANCELLED' || value === 'REJECTED' || value === 'NOT ELIGIBLE' ? 'negative' : value === 'DELIVERED' || value === 'APPROVED' || value === 'REFUND_SUCCESS' || value === 'ELIGIBLE' ? 'positive' : 'neutral'
  return <span className={`status ${tone}`}>{value.replaceAll('_',' ')}</span>
}
