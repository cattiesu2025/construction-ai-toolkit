import dagre from '@dagrejs/dagre';
import {
  Background, Controls, Handle, MarkerType, Position, ReactFlow,
  type Connection, type Edge, type Node, type NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { useMemo, useState } from 'react';
import type { Dependency, Task } from '../lib/api';

const W = 220;
const H = 78;

type TaskNode = Node<{ task: Task }, 'task'>;

function layout(tasks: Task[], deps: Dependency[]): TaskNode[] {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: 'LR', nodesep: 24, ranksep: 70 });
  g.setDefaultEdgeLabel(() => ({}));
  tasks.forEach((t) => g.setNode(t.taskId, { width: W, height: H }));
  deps.forEach((d) => g.setEdge(d.predecessorId, d.successorId));
  dagre.layout(g);
  return tasks.map((t) => {
    const { x, y } = g.node(t.taskId);
    return { id: t.taskId, type: 'task', position: { x: x - W / 2, y: y - H / 2 }, data: { task: t } };
  });
}

function TaskNodeView({ data }: NodeProps<TaskNode>) {
  const t = data.task;
  const done = t.actualProgressPct >= 100;
  return (
    <div className={`rounded-md border bg-white px-3 py-2 shadow-sm ${t.isCriticalPath ? 'border-hivis border-2' : 'border-stone-300'}`}
      style={{ width: W, height: H }}>
      <Handle type="target" position={Position.Left} className="!bg-stone-400 !w-2 !h-2" />
      <div className="flex items-center justify-between text-[11px]">
        <span className={`font-mono ${t.isCriticalPath ? 'text-hivis font-medium' : 'text-stone-500'}`}>{t.taskId}</span>
        <span className="text-stone-500 truncate ml-2">{t.assignedCrew}</span>
      </div>
      <div className="text-[13px] font-medium leading-tight truncate mt-0.5" title={t.taskName}>{t.taskName}</div>
      <div className="mt-2 flex items-center gap-2">
        <div className="relative h-1.5 flex-1 rounded-full bg-stone-100 overflow-hidden">
          <div className={`absolute inset-y-0 left-0 ${done ? 'bg-ok' : t.overdue ? 'bg-bad' : 'bg-ink'}`} style={{ width: `${t.actualProgressPct}%` }} />
          <div className="absolute inset-y-0 w-px bg-hivis" style={{ left: `${t.plannedProgressPct}%` }} />
        </div>
        <span className={`text-[11px] tabular-nums ${t.overdue ? 'text-bad font-medium' : 'text-stone-500'}`}>{Math.round(t.actualProgressPct)}%</span>
      </div>
      <Handle type="source" position={Position.Right} className="!bg-hivis !w-2 !h-2" />
    </div>
  );
}

const nodeTypes = { task: TaskNodeView };

export function WorkflowGraph({
  tasks, deps, editable, onSelect, onConnect, onRemove,
}: {
  tasks: Task[];
  deps: Dependency[];
  editable: boolean;
  onSelect: (t: Task) => void;
  onConnect: (d: Dependency) => void;
  onRemove: (d: Dependency) => void;
}) {
  const nodes = useMemo(() => layout(tasks, deps), [tasks, deps]);
  const [selectedEdge, setSelectedEdge] = useState<Dependency | null>(null);
  const critical = useMemo(() => new Set(tasks.filter((t) => t.isCriticalPath).map((t) => t.taskId)), [tasks]);

  const edges: Edge[] = deps.map((d) => {
    const id = `${d.predecessorId}->${d.successorId}`;
    const isCrit = critical.has(d.predecessorId) && critical.has(d.successorId);
    const isSel = selectedEdge && `${selectedEdge.predecessorId}->${selectedEdge.successorId}` === id;
    const color = isSel ? '#c2412d' : isCrit ? '#f2700e' : '#a8a29e';
    return {
      id,
      source: d.predecessorId,
      target: d.successorId,
      type: 'smoothstep',
      style: { stroke: color, strokeWidth: isCrit || isSel ? 2 : 1.25 },
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
    };
  });

  return (
    <div className="relative h-[560px]">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        className={editable ? '' : 'read-only'}
        fitView
        fitViewOptions={{ padding: 0.15, maxZoom: 1 }}
        nodesDraggable={false}
        nodesConnectable={editable}
        edgesFocusable={editable}
        deleteKeyCode={null}
        onNodeClick={(_, n) => onSelect((n as TaskNode).data.task)}
        onEdgeClick={(_, e) => editable && setSelectedEdge({ predecessorId: e.source, successorId: e.target })}
        onPaneClick={() => setSelectedEdge(null)}
        onConnect={(c: Connection) => c.source && c.target && onConnect({ predecessorId: c.source, successorId: c.target })}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={20} color="#e7e3db" />
        <Controls showInteractive={false} />
      </ReactFlow>

      <div className="absolute left-3 top-3 rounded border border-line bg-white/95 px-3 py-2 text-xs text-stone-600 max-w-xs">
        {editable
          ? <>Drag from a task's <b className="text-hivis">orange handle</b> to another task to add a dependency. Click an arrow to remove it.</>
          : <>Read only — your role can view the sequence but not change it.</>}
      </div>

      {selectedEdge && (
        <div className="absolute right-3 top-3 card px-3 py-2 flex items-center gap-3 text-sm shadow">
          <span className="mono">{selectedEdge.predecessorId} → {selectedEdge.successorId}</span>
          <button className="btn btn-danger" onClick={() => { onRemove(selectedEdge); setSelectedEdge(null); }}>
            Remove dependency
          </button>
        </div>
      )}
    </div>
  );
}
