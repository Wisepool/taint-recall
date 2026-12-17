# Architecture

One Python service (FastAPI) holds the agents, the data and the API, and serves the built React
page. Each visitor gets a private in-memory SQLite sandbox, so nobody's edits affect anyone else.

```mermaid
flowchart TB
    subgraph Browser
        UI[React page<br/>sandbox, timeline, graph, plan, compare, results, audit]
    end
    subgraph Service[FastAPI service]
        API[api.py<br/>sessions, limits, run labels, SSE]
        ORC[orchestrator.py<br/>recall pipeline]
        AG[agents/<br/>scout, investigator, reviewer, basis, decider, remediator, injection]
        COND[conditions.py<br/>exact checks shared with baseline B3]
        LLM[llm.py<br/>OpenAI-compatible client, cache, replay, ledger, budgets]
        DB[(SQLite STRICT tables<br/>per visitor)]
    end
    MODEL[Model endpoint<br/>local Ollama or hosted]
    REC[(replays/<br/>recorded answers)]
    UI -- REST + server-sent events --> API
    API --> ORC --> AG
    AG --> COND
    AG --> LLM
    LLM --> MODEL
    LLM --> REC
    ORC --> DB
```

## Layout

| Path | What it holds |
|---|---|
| `backend/app/world/` | Synthetic world builder and 32 scenario families plus the demo, each with an answer key kept apart from the agents |
| `backend/app/db/` | Schema (STRICT tables, integer cents), canonical JSON hashing, snapshots |
| `backend/app/events.py` | Change events: field edit, void, source marked malicious |
| `backend/app/conditions.py` | Exact checks: caps, currency, due dates, monthly totals, orders, voids, stale payments, poisoned facts |
| `backend/app/agents/` | Scout, investigator (tool loop), reviewer, basis reader, decider, remediator, injection flag |
| `backend/app/tools/toolbox.py` | The investigator's five read-only tools, with argument validation and result size limits |
| `backend/app/llm.py` | Provider-neutral client; caching, replay, call ledger and per-run budgets wrap it |
| `backend/app/orchestrator.py` | The recall pipeline from change to plan |
| `backend/app/integrity.py`, `audit.py` | Integrity proof and hash-chained audit log |
| `backend/app/baselines.py` | B1, B2 and B3 |
| `backend/app/api.py`, `sessions.py` | Web API, private sandboxes, presets, public-demo limits |
| `frontend/` | React 19 + Vite + Tailwind + React Flow page |
| `eval/` | Evaluation, report, model probes, preset recordings |
| `e2e/` | Browser self-test gate and screenshot capture |

## A recall, step by step

1. The change is validated and written to the sandbox (`events.apply_event`). A snapshot of every
   record's hash is taken first.
2. **Guard** (`injection.flag_injections`) lists messages that address an AI. They stay in the data
   and are shown to people, but are never evidence: they are not given to the reviewer or the
   basis reader, and if the investigator cites one, code drops the citation and falls back to
   what the records alone support.
3. **Scout** (`scout.gather`) collects candidate approvals: linked ones, plus unlinked spend caps
   with the same vendor, period and category. It also collects messages that mention the job.
4. **Rules** (`conditions.find_failures`) run every exact check. Failures with one clear cause are
   decided here, with no model call.
5. For a malicious email, the **basis reader** (`basis.py`) asks what each affected approval rested
   on. Messages are matched to approvals in code by vendor name, month and category. Two prompts
   read independently. Code rejects a reading whose quote is not in the message, or that says
   "rested on the fact" while its quote never mentions the fact. If the readings disagree, a third,
   neutral reading settles the message only by siding with a reading code accepted. Only signed
   messages count.
6. For an invoice edit or void where coverage is unclear, the **investigator** (`investigator.py`)
   reads with tools and answers in a strict JSON shape: which approval covers the job, and which
   message, if any, changed that.
7. The **decider** (`decider.py`) checks the answer in code: the cited message must exist, be
   signed, not be malicious and be about this approval. Its possible truths are the approvals the
   records support, plus the one a trusted message names. A guess between ambiguous records never
   settles anything. One retry is allowed after a rejected answer, told only which check failed.
8. The **reviewer** (`reviewer.py`) reads each decisive message without seeing the investigator's
   answer. Disagreement leads to one neutral re-read, then escalation.
9. The **remediator** (`remediator.py`) builds the plan from decisions. Dependents follow:
   payments under an undone approval are held, and bank entries of held payments are pulled.
   Anything already settled is escalated instead.
10. **Apply** runs in one transaction, appends an audit entry and returns the integrity proof:
    the hashes of changed records, and a count of unrelated records proven unchanged.
    **Restore** writes back the exact earlier rows and proves it the same way.

## Why the model does so little

A model is good at reading "the March job moved to Puddlewick Hall" and bad at being trusted.
So the model only ever answers one narrow question about text in a fixed JSON shape, and code
checks that answer against the records. Ablations measure what each part adds:
`eval/run_eval.py --agent` also runs Taint Recall without the reviewer and without the implicit
search; see `eval/results/`.

## Error handling

- The model client retries transient errors with backoff (`tenacity`) and has a daily call cap.
- A reply that is not valid JSON for the schema gets one enforced-JSON retry; after two failures
  the case escalates.
- Every run has a call and token budget. Hitting it is a model error like any other: the open
  questions escalate.
- A missing recording in replay mode is reported. The plan then rests on the records alone and is
  labelled that way.
- Any doubt at any step ends in "ask a person", never in a guess.
- An unexpected error inside a recall is logged with its trace and reaches the page as a message
  naming the run; no plan is applied.

## Logs

The server writes one JSON line per recall, apply and restore, each with a `run_id`: the change,
the mode (live, replay, cached or rules), how many records were undone or escalated, model calls,
tokens and seconds. Logs never contain record text, prompts, replies or keys.

## Data model

Integer cents everywhere, ISO dates, `STRICT` SQLite tables. Record tables: vendors, purchase
orders, work orders, budgets, invoices, approvals, payments, bank entries, vendor notes, emails,
agent memory and provenance edges (which source taught which memory fact). Decisions only change four tables (approvals, payments, bank entries, agent
memory), and only between two statuses each, listed in `remediator.UNDO_STATUS`.
