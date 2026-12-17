// Colours, icons and words for each decision, shared by the badges and the graph.

import type { NodeStatus } from './api'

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
