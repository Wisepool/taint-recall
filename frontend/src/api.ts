// Typed calls to the backend. Every request is scoped to one private sandbox.

export type Decision = 'undo' | 'keep' | 'escalate'
export type RecordRow = { table: string; id: string; [field: string]: unknown }
export type Preset = { id: string; title: string; description: string }
export type ChangeEvent =
  | {
      kind: 'field_edit'
      table: 'invoices' | 'purchase_orders'
      record_id: string
      field: string
      new_value: number | string
    }
  | { kind: 'record_void'; record_id: string }
  | { kind: 'source_poisoned'; record_id: string }
export type Step = { at: string; agent: string; message: string; data: Record<string, unknown> }
export type Label = { mode: 'live' | 'cached' | 'replay' | 'rules'; text: string }
export type NodeStatus = Decision | 'source' | 'context'
export type GraphNode = { id: string; status: NodeStatus; why: string; evidence: string }
export type PlannedChange = {
  table: string
  record_id: string
  old_status: string
  new_status: string
  evidence: string
}
export type RecallResult = {
  label: Label
  decisions: Record<string, Decision>
  evidence: Record<string, string>
  doubt: string
  flagged: string[]
  candidates: { record_id: string; table: string; why: string }[]
  plan: { changes: PlannedChange[]; escalations: { record_id: string; reason: string }[] }
  graph: { nodes: GraphNode[]; edges: { from: string; to: string; label: string }[] }
  records_total: number
}
export type Proof = {
  unrelated: number
  unchanged: number
  changed: Record<string, { before: string; after: string }>
}
export type Comparison = { records: string[]; systems: Record<string, Record<string, Decision>> }
export type SystemResult = {
  scenarios_solved: number
  scenarios: number
  text_scenarios_solved: number
  text_scenarios: number
  false_interventions: number
  misses: number
  unneeded_escalations: number
  unresolved: number
  undo_precision: number | null
  undo_recall: number | null
  unrelated_records: number
  unrelated_records_changed: number
  solved_by_family: Record<string, string>
}
export type Results = {
  headline_split: string
  model?: string
  finished_at?: string
  systems: Record<string, SystemResult>
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init)
  const body = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(body.detail ?? `Request failed (${response.status})`)
  return body as T
}

const post = (body?: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
})

export const api = {
  status: () => call<{ live_model: string | null }>('/api/status'),
  presets: () => call<Preset[]>('/api/presets'),
  open: (preset: string) =>
    call<{ session: string; suggested_event: ChangeEvent }>('/api/sessions', post({ preset })),
  records: (session: string, q = '') =>
    call<{ total: number; records: RecordRow[] }>(
      `/api/sessions/${session}/records?q=${encodeURIComponent(q)}`,
    ),
  apply: (session: string) =>
    call<{ proof: Proof; audit_head: string }>(`/api/sessions/${session}/apply`, post()),
  restore: (session: string) =>
    call<{ proof: Proof; audit_head: string }>(`/api/sessions/${session}/restore`, post()),
  audit: (session: string) =>
    call<{ entries: Record<string, unknown>[]; head: string }>(`/api/sessions/${session}/audit`),
  compare: (session: string) => call<Comparison>(`/api/sessions/${session}/compare`),
  results: () => call<Results>('/api/results'),
}

/** Start a recall and report each server-sent event as it arrives. */
export async function runRecall(
  session: string,
  event: ChangeEvent,
  onStep: (step: Step) => void,
): Promise<RecallResult> {
  const response = await fetch(`/api/sessions/${session}/recall`, post(event))
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.detail ?? `Request failed (${response.status})`)
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    let end: number
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, end)
      buffer = buffer.slice(end + 2)
      const kind = /^event: (.*)$/m.exec(block)?.[1]
      const data = JSON.parse(/^data: (.*)$/m.exec(block)?.[1] ?? 'null')
      if (kind === 'step') onStep(data)
      if (kind === 'failed') throw new Error(data.error)
      if (kind === 'result') return data
    }
  }
  throw new Error('The run ended without a result')
}

export const dollars = (cents: unknown) =>
  typeof cents === 'number'
    ? `$${(cents / 100).toLocaleString('en-US', { maximumFractionDigits: 2 })}`
    : '—'

/** Show amounts written in cents, such as "140000 cents", as dollars. */
export const money = (text: string) =>
  text.replace(/(\d+) cents/g, (_, cents: string) => dollars(Number(cents)))

export const percent = (value: number | null) =>
  value === null ? 'n/a' : `${(value * 100).toFixed(1)}%`
