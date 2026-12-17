// Dependency graph: sources on the left, then approvals, payments and bank entries.

import { Background, Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from '@xyflow/react'
import { useMemo } from 'react'
import type { GraphNode, RecallResult } from './api'
import { STATUS } from './status'

const COLUMN: Record<string, number> = { EM: 0, NOTE: 0, WO: 0, PO: 0, INV: 1, MEM: 1, APR: 2, PAY: 3, BNK: 4 }
const KIND: Record<string, string> = {
  EM: 'Email', NOTE: 'Note', WO: 'Work order', PO: 'Order', INV: 'Invoice', MEM: 'Memory fact',
  APR: 'Approval', PAY: 'Payment', BNK: 'Bank entry',
}

export function Graph({ result, onSelect }: { result: RecallResult; onSelect: (node: GraphNode) => void }) {
  const { nodes, edges } = useMemo(() => layout(result), [result])
  return (
    <div className="h-[380px] rounded-md border border-stone-200" role="figure" aria-label="Dependency graph">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        fitViewOptions={{ padding: 0.08, minZoom: 0.75, maxZoom: 1.1 }}
        minZoom={0.3}
        forceColorMode="light"
        nodesConnectable={false}
        onNodeClick={(_, node) => onSelect(node.data.node as GraphNode)}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={20} color="#e7e5e4" bgColor="#ffffff" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  )
}

/** Put each record level with the records that feed it, so arrows cross as little as possible. */
function orderRows(result: RecallResult): Map<string, number> {
  const columnOf = (id: string) => COLUMN[id.split('-')[0]] ?? 0
  const parents = new Map<string, string[]>()
  for (const edge of result.graph.edges) {
    parents.set(edge.to, [...(parents.get(edge.to) ?? []), edge.from])
  }
  const rowOf = new Map<string, number>()
  for (let column = 0; column <= 4; column++) {
    const here = result.graph.nodes.map((n) => n.id).filter((id) => columnOf(id) === column)
    const weight = (id: string) => {
      const placed = (parents.get(id) ?? []).map((p) => rowOf.get(p)).filter((r) => r !== undefined)
      if (!placed.length) return Infinity
      // Average row of the records feeding this one; the changed record leads its column.
      return placed.reduce((sum, r) => sum! + r!, 0)! / placed.length
    }
    here.sort((a, b) => {
      const source = result.graph.nodes.find((n) => n.status === 'source')?.id
      if (a === source || b === source) return a === source ? -1 : 1
      return weight(a) - weight(b) || a.localeCompare(b)
    })
    here.forEach((id, row) => rowOf.set(id, row))
  }
  return rowOf
}

const PLAIN = ['pays', 'pays under', 'sent to bank']

function layout(result: RecallResult): { nodes: Node[]; edges: Edge[] } {
  const source = result.graph.nodes.find((n) => n.status === 'source')?.id
  const rowOf = orderRows(result)
  const nodes = result.graph.nodes.map((node) => {
    const prefix = node.id.split('-')[0]
    const column = COLUMN[prefix] ?? 0
    const row = rowOf.get(node.id) ?? 0
    const style = STATUS[node.status]
    return {
      id: node.id,
      position: { x: column * 260, y: row * 100 },
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
      data: {
        node,
        label: (
          <div className="text-left text-stone-900">
            <div className="text-[10px] tracking-wide text-stone-500 uppercase">{KIND[prefix] ?? 'Record'}</div>
            <div className="font-mono text-xs font-semibold">{node.id}</div>
            <div className="text-[11px]">
              <span aria-hidden>{style.icon}</span> {style.text}
            </div>
            {node.why && node.status !== 'source' && (
              <div className="mt-0.5 text-[10px] leading-tight text-stone-500">{node.why}</div>
            )}
          </div>
        ),
      },
      style: {
        background: style.fill,
        border: `1px solid ${node.status === 'context' ? '#d6d3d1' : '#a8a29e'}`,
        borderRadius: 8,
        width: 150,
        padding: 6,
        cursor: 'pointer',
      },
    } satisfies Node
  })
  const edges = result.graph.edges.map((edge) => ({
    id: `${edge.from}-${edge.to}`,
    source: edge.from,
    target: edge.to,
    // The changed record's arrows are explained inside each box, so their labels never overlap.
    label: edge.from === source || PLAIN.includes(edge.label) ? undefined : edge.label,
    labelBgStyle: { fill: '#ffffff' },
    labelStyle: { fontSize: 10, fill: '#57534e' },
    style: { stroke: '#a8a29e', strokeWidth: 1.5 },
    markerEnd: { type: MarkerType.ArrowClosed, color: '#a8a29e' },
  }))
  return { nodes, edges }
}
