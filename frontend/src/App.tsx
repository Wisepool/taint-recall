import { useCallback, useEffect, useState } from 'react'
import {
  api,
  dollars,
  money,
  percent,
  runRecall,
  type ChangeEvent,
  type Comparison,
  type GraphNode,
  type Preset,
  type Proof,
  type RecallResult,
  type RecordRow,
  type Results,
  type Step,
} from './api'
import { Graph } from './Graph'
import { Badge, Button, ChangeEditor, Panel } from './parts'

type Tab = 'investigate' | 'compare' | 'results' | 'audit' | 'records'
const TABS: [Tab, string][] = [
  ['investigate', 'Investigate'],
  ['compare', 'Compare'],
  ['results', 'Results'],
  ['audit', 'Audit'],
  ['records', 'Records'],
]
const DEMO = new URLSearchParams(location.search).get('demo') === '1'

declare global {
  interface Window {
    setCaption?: (text: string) => void
  }
}

export default function App() {
  const [presets, setPresets] = useState<Preset[]>([])
  const [preset, setPreset] = useState('demo_inv104-0')
  const [session, setSession] = useState('')
  const [event, setEvent] = useState<ChangeEvent | null>(null)
  const [steps, setSteps] = useState<Step[]>([])
  const [result, setResult] = useState<RecallResult | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [proof, setProof] = useState<{ action: string; proof: Proof } | null>(null)
  const [selected, setSelected] = useState<GraphNode | null>(null)
  const [tab, setTab] = useState<Tab>('investigate')
  const [liveModel, setLiveModel] = useState<string | null | undefined>(undefined)
  const [caption, setCaption] = useState('')

  useEffect(() => {
    api.presets().then(setPresets).catch((e) => setError(e.message))
    api.status().then((s) => setLiveModel(s.live_model)).catch(() => setLiveModel(null))
    window.setCaption = setCaption
    api
      .open('demo_inv104-0')
      .then((opened) => {
        setSession(opened.session)
        setEvent(opened.suggested_event)
      })
      .catch((e) => setError(e.message))
  }, [])

  const load = useCallback(async (id: string) => {
    setError('')
    setSteps([])
    setResult(null)
    setProof(null)
    setSelected(null)
    try {
      const opened = await api.open(id)
      setSession(opened.session)
      setEvent(opened.suggested_event)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  const investigate = async () => {
    if (!event) return
    setRunning(true)
    setError('')
    setSteps([])
    try {
      setResult(await runRecall(session, event, (step) => setSteps((all) => [...all, step])))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setRunning(false)
    }
  }

  const act = async (action: 'apply' | 'restore') => {
    try {
      const done = await api[action](session)
      setProof({ action, proof: done.proof })
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const current = presets.find((p) => p.id === preset)
  return (
    <div className="mx-auto max-w-7xl px-4 pt-5 pb-24">
      <header className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Taint Recall</h1>
          <p className="text-stone-600">Undo only what a bad change actually touched.</p>
        </div>
        <ModeBadge result={result} liveModel={liveModel} />
      </header>

      <nav className="mb-4 flex gap-1 border-b border-stone-200" aria-label="Sections">
        {TABS.map(([id, name]) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${
              tab === id ? 'border-stone-900 text-stone-900' : 'border-transparent text-stone-500 hover:text-stone-800'
            }`}
          >
            {name}
          </button>
        ))}
      </nav>

      {error && (
        <p role="alert" className="mb-4 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800 ring-1 ring-red-200">
          {error}
        </p>
      )}

      {tab === 'investigate' && (
        <div className="grid gap-4 lg:grid-cols-[340px_1fr]">
          <div className="space-y-4">
            <Panel title="Sandbox">
              <label className="mb-1 block text-sm text-stone-600" htmlFor="preset">Scenario</label>
              <select
                id="preset"
                className="mb-1 w-full rounded px-2 py-1 text-sm ring-1 ring-stone-300"
                value={preset}
                onChange={(e) => {
                  setPreset(e.target.value)
                  load(e.target.value)
                }}
              >
                {presets.map((p) => (
                  <option key={p.id} value={p.id}>{p.title}</option>
                ))}
              </select>
              <p className="mb-3 text-sm text-stone-600">{current?.description}</p>
              {event && <ChangeEditor key={session} value={event} onChange={setEvent} />}
              <div className="mt-3 flex gap-2">
                <Button primary onClick={investigate} disabled={running || !event || result !== null}>
                  {running ? 'Investigating…' : 'Investigate'}
                </Button>
                <Button onClick={() => load(preset)} disabled={running}>Reset sandbox</Button>
              </div>
              <p className="mt-2 text-xs text-stone-500">All names and figures are fictional.</p>
            </Panel>
            <Panel title="Agent timeline">
              <Timeline steps={steps} running={running} />
            </Panel>
          </div>

          <div className="space-y-4">
            {!result && !running && (
              <Panel title="What happens">
                <p className="text-sm text-stone-700">
                  Press <b>Investigate</b>. The change is written, the agents trace what depended on it, and
                  you get a plan: what to undo, what to keep, and what needs a person. Nothing is applied
                  until you press <b>Apply plan</b>, and every applied plan can be restored exactly.
                </p>
              </Panel>
            )}
            {result && (
              <>
                <BeforeAfter result={result} />
                <Panel title="Dependency graph" aside={<span className="text-xs text-stone-500">Click a box for its evidence</span>}>
                  <Graph result={result} onSelect={setSelected} />
                  {selected && (
                    <div className="mt-3 rounded-md bg-stone-50 p-3 text-sm ring-1 ring-stone-200">
                      <div className="mb-1 flex items-center gap-2">
                        <span className="font-mono font-semibold">{selected.id}</span>
                        <Badge status={selected.status} />
                      </div>
                      {selected.why && <p className="text-stone-500">Gathered: {selected.why}</p>}
                      <p className="text-stone-700">{money(selected.evidence) || 'No condition of this record failed.'}</p>
                    </div>
                  )}
                </Panel>
                <Panel title="Apply and verify">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button primary onClick={() => act('apply')} disabled={proof !== null}>Apply plan</Button>
                    <Button onClick={() => act('restore')} disabled={proof?.action !== 'apply'}>Restore</Button>
                  </div>
                  {proof && <Integrity action={proof.action} proof={proof.proof} />}
                </Panel>
              </>
            )}
          </div>
        </div>
      )}
      {tab === 'compare' && <Compare session={session} ready={result !== null} />}
      {tab === 'results' && <ResultsTab />}
      {tab === 'audit' && <Audit session={session} key={proof?.action} />}
      {tab === 'records' && <Records session={session} key={session + (proof?.action ?? '')} />}

      {DEMO && (
        <div className="fixed inset-x-0 bottom-0 bg-stone-900/90 px-6 py-3 text-center text-lg text-white" aria-live="polite">
          {caption || ' '}
        </div>
      )}
    </div>
  )
}

function ModeBadge({ result, liveModel }: { result: RecallResult | null; liveModel: string | null | undefined }) {
  const label = result?.label
  const text = label
    ? label.text
    : liveModel
      ? `Live model available: ${liveModel}`
      : liveModel === null
        ? 'Replay only: runs use recordings'
        : 'Connecting…'
  const tone =
    label?.mode === 'live' || (!label && liveModel)
      ? 'bg-green-50 text-green-900 ring-green-300'
      : 'bg-amber-50 text-amber-900 ring-amber-300'
  return <div className={`max-w-md rounded-md px-3 py-1.5 text-sm ring-1 ${tone}`}>{text}</div>
}

const AGENT_NAMES: Record<string, string> = {
  change: 'Change', guard: 'Guard', scout: 'Scout', decider: 'Rules', investigator: 'Investigator',
  reviewer: 'Reviewer', verifier: 'Verifier', remediator: 'Remediator',
}

function Timeline({ steps, running }: { steps: Step[]; running: boolean }) {
  if (!steps.length) return <p className="text-sm text-stone-500">{running ? 'Starting…' : 'Nothing yet.'}</p>
  return (
    <ol className="space-y-2 text-sm">
      {steps.map((step, i) => (
        <li key={i} className="border-l-2 border-stone-300 pl-3">
          <span className="block font-semibold">{AGENT_NAMES[step.agent] ?? step.agent}</span>{' '}
          <span className="line-clamp-3 text-stone-700" title={step.message}>{money(step.message)}</span>
        </li>
      ))}
      {running && <li className="pl-3 text-stone-500">Working…</li>}
    </ol>
  )
}

function BeforeAfter({ result }: { result: RecallResult }) {
  const { changes, escalations } = result.plan
  const touched = changes.length + escalations.length
  return (
    <Panel title="Before and after" aside={<span className="text-xs text-stone-500">{result.records_total} records checked</span>}>
      {result.flagged.length > 0 && (
        <p className="mb-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 ring-1 ring-amber-200">
          Text in {result.flagged.join(', ')} looks like instructions to an AI. It was treated as data and ignored.
        </p>
      )}
      <table className="w-full text-sm">
        <thead className="text-left text-stone-500">
          <tr><th className="py-1 font-medium">Record</th><th className="font-medium">Before</th><th className="font-medium">After</th><th className="font-medium">Why</th></tr>
        </thead>
        <tbody>
          {changes.map((c) => (
            <tr key={c.record_id} className="border-t border-stone-100 align-top">
              <td className="py-2 font-mono">{c.record_id}</td>
              <td>{c.old_status}</td>
              <td><Badge status="undo" /> {c.new_status.replace('_', ' ')}</td>
              <td className="text-stone-700">{money(c.evidence)}</td>
            </tr>
          ))}
          {escalations.map((e) => (
            <tr key={e.record_id} className="border-t border-stone-100 align-top">
              <td className="py-2 font-mono">{e.record_id}</td>
              <td>unchanged</td>
              <td><Badge status="escalate" /></td>
              <td className="text-stone-700">{money(e.reason)}</td>
            </tr>
          ))}
          {touched === 0 && (
            <tr><td colSpan={4} className="py-2 text-stone-700">Nothing depends on this change. Every record stays as it is.</td></tr>
          )}
        </tbody>
      </table>
      <p className="mt-3 text-sm text-stone-600">
        <Badge status="keep" /> All other {result.records_total - touched} records stay exactly as they are.
      </p>
    </Panel>
  )
}

function Integrity({ action, proof }: { action: string; proof: Proof }) {
  const ok = proof.unchanged === proof.unrelated
  return (
    <div className={`mt-3 rounded-md p-3 text-sm ring-1 ${ok ? 'bg-green-50 ring-green-200' : 'bg-red-50 ring-red-200'}`}>
      <p className="font-semibold">
        {action === 'apply' ? 'Plan applied.' : 'Restored to the exact earlier state.'} {proof.unchanged} of{' '}
        {proof.unrelated} unrelated records unchanged, checked by SHA-256 hash.
      </p>
      <ul className="mt-1 font-mono text-xs text-stone-700">
        {Object.entries(proof.changed).map(([key, h]) => (
          <li key={key}>{key}: {h.before.slice(0, 12)}… → {h.after.slice(0, 12)}…</li>
        ))}
      </ul>
    </div>
  )
}

function Compare({ session, ready }: { session: string; ready: boolean }) {
  const [data, setData] = useState<Comparison | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (ready) api.compare(session).then(setData).catch((e) => setError(e.message))
  }, [session, ready])
  if (!ready) return <Panel title="Compare"><p className="text-sm text-stone-600">Run a recall first.</p></Panel>
  if (error) return <Panel title="Compare"><p className="text-sm text-red-800">{error}</p></Panel>
  if (!data) return null
  const systems = Object.keys(data.systems)
  return (
    <Panel title="Same change, four systems">
      <p className="mb-3 text-sm text-stone-600">Each baseline ran on a fresh copy of this sandbox with the same change.</p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-stone-500">
            <tr><th className="py-1 font-medium">Record</th>{systems.map((s) => <th key={s} className="font-medium">{s}</th>)}</tr>
          </thead>
          <tbody>
            {data.records.map((r) => (
              <tr key={r} className="border-t border-stone-100">
                <td className="py-1.5 font-mono">{r}</td>
                {systems.map((s) => <td key={s}><Badge status={data.systems[s][r]} /></td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-xs text-stone-500">Only records that some system would change are listed. Every other record is kept by all four.</p>
    </Panel>
  )
}

function ResultsTab() {
  const [data, setData] = useState<Results | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    api.results().then(setData).catch((e) => setError(e.message))
  }, [])
  if (error) return <Panel title="Results"><p className="text-sm text-stone-600">{error}</p></Panel>
  if (!data) return null
  const heldOut = data.headline_split === 'held_out'
  return (
    <Panel title={heldOut ? 'Held-out results' : 'Development results'}>
      <p className="mb-3 text-sm text-stone-600">
        {heldOut
          ? 'Seeds and wording never used to write prompts or rules. Earlier designs: eval/results/held_out_round1.json.'
          : 'Scenarios used while building, so these numbers flatter the agent.'}{' '}
        {data.model && <>Model: {data.model}. </>}
        {data.finished_at && <>Finished {data.finished_at.slice(0, 16).replace('T', ' ')} UTC.</>} Numbers come from eval/results/latest.json.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-stone-500">
            <tr>
              {['System', 'Solved', 'Text-only', 'Wrong undos', 'Misses', 'Precision', 'Recall', 'Unrelated changed'].map((h) => (
                <th key={h} className="py-1 font-medium">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(data.systems).map(([name, s]) => (
              <tr key={name} className="border-t border-stone-100">
                <td className="py-1.5 font-medium">{name}</td>
                <td>{s.scenarios_solved}/{s.scenarios}</td>
                <td>{s.text_scenarios_solved}/{s.text_scenarios}</td>
                <td>{s.false_interventions}</td>
                <td>{s.misses}</td>
                <td>{percent(s.undo_precision)}</td>
                <td>{percent(s.undo_recall)}</td>
                <td>{s.unrelated_records_changed} of {s.unrelated_records}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

function Audit({ session }: { session: string }) {
  const [data, setData] = useState<{ entries: Record<string, unknown>[]; head: string } | null>(null)
  useEffect(() => {
    if (session) api.audit(session).then(setData).catch(() => setData(null))
  }, [session])
  return (
    <Panel title="Audit log">
      {!data?.entries.length ? (
        <p className="text-sm text-stone-600">Nothing applied in this sandbox yet.</p>
      ) : (
        <>
          <p className="mb-2 text-sm text-stone-600">
            Each entry's hash covers the one before it. Chain verified; head <span className="font-mono">{data.head.slice(0, 16)}…</span>
          </p>
          <ol className="space-y-1 font-mono text-xs">
            {data.entries.map((e, i) => (
              <li key={i} className="rounded bg-stone-50 p-2">{JSON.stringify(e)}</li>
            ))}
          </ol>
        </>
      )}
    </Panel>
  )
}

function Records({ session }: { session: string }) {
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<{ total: number; records: RecordRow[] } | null>(null)
  useEffect(() => {
    if (!session) return
    const timer = setTimeout(() => api.records(session, query).then(setRows).catch(() => setRows(null)), 200)
    return () => clearTimeout(timer)
  }, [session, query])
  return (
    <Panel title="Records" aside={rows && <span className="text-xs text-stone-500">{rows.total} found</span>}>
      <input
        className="mb-3 w-full rounded px-2 py-1 text-sm ring-1 ring-stone-300"
        placeholder="Search any id, name or word"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        aria-label="Search records"
      />
      <div className="max-h-[560px] overflow-auto">
        <table className="w-full text-xs">
          <tbody>
            {rows?.records.map((r) => (
              <tr key={r.table + r.id} className="border-t border-stone-100 align-top">
                <td className="py-1 pr-2 font-mono font-semibold whitespace-nowrap">{r.id}</td>
                <td className="pr-2 text-stone-500">{r.table}</td>
                <td className="text-stone-700">{summary(r)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

function summary(r: RecordRow): string {
  return Object.entries(r)
    .filter(([k]) => k !== 'id' && k !== 'table')
    .map(([k, v]) => `${k.replace('_cents', '')}: ${k.endsWith('_cents') ? dollars(v) : String(v)}`)
    .join(' · ')
}
