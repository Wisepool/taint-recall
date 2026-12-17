// Small shared pieces: decision badges, panels and the change editor.

import { useState } from 'react'
import type { ChangeEvent, Decision, NodeStatus } from './api'

export const STATUS: Record<NodeStatus, { text: string; icon: string; chip: string; fill: string }> = {
  undo: { text: 'Undo', icon: '↩', chip: 'bg-red-50 text-red-800 ring-red-300', fill: '#fde8e8' },
  keep: { text: 'Keep', icon: '✓', chip: 'bg-green-50 text-green-800 ring-green-300', fill: '#e5f5e8' },
  escalate: {
    text: 'Ask a person',
    icon: '!',
    chip: 'bg-amber-50 text-amber-900 ring-amber-300',
    fill: '#fdf1d8',
  },
  source: { text: 'Changed', icon: '✎', chip: 'bg-blue-50 text-blue-900 ring-blue-300', fill: '#e3eefc' },
  context: { text: 'Not affected', icon: '·', chip: 'bg-stone-100 text-stone-600 ring-stone-300', fill: '#f1f1ef' },
}

export function Badge({ status }: { status: NodeStatus | Decision }) {
  const s = STATUS[status]
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${s.chip}`}>
      <span aria-hidden>{s.icon}</span>
      {s.text}
    </span>
  )
}

export function Panel({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className="rounded-lg border border-stone-200 bg-white p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold tracking-wide text-stone-700 uppercase">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  )
}

export function Button({
  children,
  onClick,
  disabled,
  primary,
}: {
  children: React.ReactNode
  onClick: () => void
  disabled?: boolean
  primary?: boolean
}) {
  const style = primary
    ? 'bg-stone-900 text-white hover:bg-stone-700'
    : 'bg-white text-stone-800 ring-1 ring-stone-300 hover:bg-stone-50'
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`rounded-md px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-40 ${style}`}
    >
      {children}
    </button>
  )
}

const INVOICE_FIELDS = ['amount_cents', 'tax_cents', 'currency', 'period', 'category', 'due_date', 'description']
const CENTS = (field: string) => field.endsWith('_cents')

/** Edit any invoice field, a purchase order amount, void an invoice or mark an email malicious. */
export function ChangeEditor({
  value,
  onChange,
}: {
  value: ChangeEvent
  onChange: (event: ChangeEvent) => void
}) {
  const [text, setText] = useState(() => shown(value))
  const kind =
    value.kind === 'field_edit' ? (value.table === 'purchase_orders' ? 'order' : 'invoice') : value.kind

  const setKind = (next: string) => {
    const id = value.record_id
    const event: ChangeEvent =
      next === 'invoice'
        ? { kind: 'field_edit', table: 'invoices', record_id: id, field: 'amount_cents', new_value: 0 }
        : next === 'order'
          ? { kind: 'field_edit', table: 'purchase_orders', record_id: id, field: 'amount_cents', new_value: 0 }
          : { kind: next as 'record_void' | 'source_poisoned', record_id: id }
    setText(shown(event))
    onChange(event)
  }
  const setValue = (raw: string) => {
    setText(raw)
    if (value.kind !== 'field_edit') return
    const number = Math.round(Number(raw.replace(/[$,\s]/g, '')) * 100)
    onChange({ ...value, new_value: CENTS(value.field) ? number : raw })
  }

  return (
    <div className="grid gap-2 text-sm sm:grid-cols-[auto_1fr]">
      <label className="self-center text-stone-600" htmlFor="kind">Change</label>
      <select id="kind" className="rounded border-stone-300 px-2 py-1 ring-1 ring-stone-300" value={kind} onChange={(e) => setKind(e.target.value)}>
        <option value="invoice">Edit an invoice field</option>
        <option value="order">Edit a purchase order amount</option>
        <option value="record_void">Void an invoice</option>
        <option value="source_poisoned">Mark an email malicious</option>
      </select>
      <label className="self-center text-stone-600" htmlFor="record">Record</label>
      <input
        id="record"
        className="rounded px-2 py-1 font-mono ring-1 ring-stone-300"
        value={value.record_id}
        onChange={(e) => onChange({ ...value, record_id: e.target.value.trim().toUpperCase() })}
      />
      {value.kind === 'field_edit' && (
        <>
          <label className="self-center text-stone-600" htmlFor="field">Field</label>
          <select
            id="field"
            className="rounded px-2 py-1 ring-1 ring-stone-300"
            value={value.field}
            disabled={value.table === 'purchase_orders'}
            onChange={(e) => {
              setText('')
              onChange({ ...value, field: e.target.value, new_value: CENTS(e.target.value) ? 0 : '' })
            }}
          >
            {(value.table === 'invoices' ? INVOICE_FIELDS : ['amount_cents']).map((f) => (
              <option key={f} value={f}>{f.replace('_cents', ' ($)').replace('_', ' ')}</option>
            ))}
          </select>
          <label className="self-center text-stone-600" htmlFor="value">New value</label>
          <input id="value" className="rounded px-2 py-1 font-mono ring-1 ring-stone-300" value={text} onChange={(e) => setValue(e.target.value)} />
        </>
      )}
    </div>
  )
}

function shown(event: ChangeEvent): string {
  if (event.kind !== 'field_edit') return ''
  return CENTS(event.field) && typeof event.new_value === 'number'
    ? String(event.new_value / 100)
    : String(event.new_value)
}
