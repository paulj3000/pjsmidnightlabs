/**
 * Dependency view: the project's dependency graph as an accessible nested list (each task with the
 * tasks it waits for) plus a flat list of every edge with its satisfied state. No graph library: the
 * structure is readable by screen readers and on small screens. Rendering is cycle-safe (a task already
 * on the current path is not expanded again) and depth-bounded.
 */
import { Link } from 'react-router';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { SatisfiedBadge, TaskStatusBadge } from '../../../components/tasks/TaskBadges';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { DependencyGraph } from '../../../types/work';
import { DEPENDENCY_EDGE_VERBS, taskLink } from '../../../utils/taskLabels';
import { useQaProject } from '../qa/useQaProject';

const MAX_DEPTH = 8;
type Node = DependencyGraph['nodes'][number];
type Edge = DependencyGraph['edges'][number];

export default function Dependencies() {
  useDocumentTitle('Task dependencies');
  return (
    <TaskPage
      title="Dependencies"
      description="Which tasks wait for which. A task cannot start development while a prerequisite is unfinished, unless project policy allows an audited override."
    >
      <GraphView />
    </TaskPage>
  );
}

function GraphView() {
  const api = useApi();
  const { projectId } = useQaProject();
  const state = useAutoRefresh((signal) => api.work.getDependencyGraph(projectId, signal), projectId);
  const { data, error, loading } = state;
  if (loading) return <Loading label="Loading dependencies…" />;
  if (error && !data) return <ErrorState title="Could not load dependencies" message={errorMessage(error)} />;
  if (!data) return null;

  const nodes = new Map(data.nodes.map((n) => [n.task_id, n]));
  // The API's edges run prerequisite (`from`) → dependent (`to`); this page reads them as
  // "`from` waits for `to`", so flip them once here.
  const edges: Edge[] = data.edges.map((e) => ({ ...e, from: e.to, to: e.from }));
  const outgoing = new Map<string, Edge[]>();
  const incoming = new Set<string>();
  const linked = new Set<string>();
  // The tree follows gating edges only ("waits for"); related links appear in the flat list below.
  for (const e of edges) {
    linked.add(e.from).add(e.to);
    if (e.type === 'related') continue;
    outgoing.set(e.from, [...(outgoing.get(e.from) ?? []), e]);
    incoming.add(e.to);
  }
  let roots = data.nodes.filter((n) => outgoing.has(n.task_id) && !incoming.has(n.task_id));
  if (roots.length === 0) roots = data.nodes.filter((n) => outgoing.has(n.task_id));
  const independent = data.nodes.filter((n) => !linked.has(n.task_id));
  const unsatisfied = edges.filter((e) => e.type !== 'related' && !e.satisfied).length;

  return (
    <>
      <div className="mb-3">
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      {data.edges.length === 0 ? (
        <EmptyState title="No dependencies yet">
          Add prerequisites from a task’s page to see how work depends on other work.
        </EmptyState>
      ) : (
        <>
          <p data-testid="graph-summary">
            {data.nodes.length} tasks · {data.edges.length} dependencies ·{' '}
            <span className={unsatisfied ? 'text-warn' : 'text-good'}>{unsatisfied} not yet satisfied</span>
          </p>
          <section className="card" aria-labelledby="dep-tree-h">
            <h2 id="dep-tree-h">Dependency tree</h2>
            <p className="text-[0.88rem] text-muted">
              Each task lists the tasks it waits for, nested. Tasks shown first are not depended on by others.
            </p>
            {roots.length === 0 && <p className="text-muted">No task waits for another task.</p>}
            <ul className="m-0 list-none p-0" aria-label="Dependency tree">
              {roots.map((n) => (
                <TreeNode
                  key={n.task_id}
                  node={n}
                  nodes={nodes}
                  outgoing={outgoing}
                  path={new Set()}
                  depth={0}
                  projectId={projectId}
                />
              ))}
            </ul>
          </section>
          <section className="card" aria-labelledby="dep-edges-h">
            <h2 id="dep-edges-h">All dependencies</h2>
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {edges.map((e) => (
                <li
                  key={`${e.from}-${e.to}-${e.type}`}
                  className="flex flex-wrap items-center gap-2"
                  data-testid="graph-edge"
                >
                  <TaskRef node={nodes.get(e.from)} id={e.from} projectId={projectId} />
                  <span className="text-muted">{DEPENDENCY_EDGE_VERBS[e.type] ?? e.type}</span>
                  <TaskRef node={nodes.get(e.to)} id={e.to} projectId={projectId} />
                  {e.type !== 'related' && <SatisfiedBadge satisfied={e.satisfied} />}
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
      {independent.length > 0 && (
        <details className="card">
          <summary className="cursor-pointer">Tasks without dependencies ({independent.length})</summary>
          <ul className="mt-2">
            {independent.map((n) => (
              <li key={n.task_id}>
                <TaskRef node={n} id={n.task_id} projectId={projectId} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

function TaskRef({ node, id, projectId }: { node: Node | undefined; id: string; projectId: string }) {
  if (!node) return <span className="text-muted">{id}</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span className="text-[0.8rem] text-muted">{node.key}</span>
      <Link
        to={taskLink(`/tasks/${encodeURIComponent(node.task_id)}`, node.project_id || projectId)}
        className="wrap-anywhere"
      >
        {node.title}
      </Link>
      <TaskStatusBadge status={node.status} />
      {node.cross_project && <span className="badge badge-outline-muted">Other project</span>}
    </span>
  );
}

function TreeNode({
  node,
  nodes,
  outgoing,
  path,
  depth,
  projectId,
  edge,
}: {
  node: Node;
  nodes: Map<string, Node>;
  outgoing: Map<string, Edge[]>;
  path: Set<string>;
  depth: number;
  projectId: string;
  edge?: Edge;
}) {
  const children = outgoing.get(node.task_id) ?? [];
  const repeated = path.has(node.task_id);
  const nextPath = new Set(path).add(node.task_id);
  return (
    <li className={depth ? 'mt-1 border-l-2 border-line pl-3' : 'mt-2'} data-testid="tree-node">
      <div className="flex flex-wrap items-center gap-2">
        {edge && <span className="text-[0.82rem] text-muted">{DEPENDENCY_EDGE_VERBS[edge.type]}</span>}
        <TaskRef node={node} id={node.task_id} projectId={projectId} />
        {edge && edge.type !== 'related' && <SatisfiedBadge satisfied={edge.satisfied} />}
        {repeated && <span className="badge badge-bad">Already shown above (cycle)</span>}
      </div>
      {!repeated && children.length > 0 && depth < MAX_DEPTH && (
        <ul className="m-0 list-none p-0 pl-2">
          {children.map((e) => {
            const child = nodes.get(e.to);
            if (!child) return null;
            return (
              <TreeNode
                key={`${e.to}-${e.type}`}
                node={child}
                nodes={nodes}
                outgoing={outgoing}
                path={nextPath}
                depth={depth + 1}
                projectId={projectId}
                edge={e}
              />
            );
          })}
        </ul>
      )}
      {!repeated && children.length > 0 && depth >= MAX_DEPTH && (
        <p className="text-[0.82rem] text-muted">Deeper dependencies are not shown.</p>
      )}
    </li>
  );
}
