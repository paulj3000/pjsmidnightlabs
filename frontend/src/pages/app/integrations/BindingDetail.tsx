import { useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import {
  OWNER_EXPLANATIONS,
  OWNER_LABELS,
  STATUS_POLICY_EXPLANATIONS,
  STATUS_POLICY_LABELS,
  SYNC_FIELD_LABELS,
} from '../../../components/integrations/integrationLabels';
import { IntegrationsPage, SyncRunStatusBadge } from '../../../components/integrations/IntegrationsKit';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type {
  Binding,
  ContainerDetail,
  FieldOwner,
  StatusSyncPolicy,
  SyncField,
} from '../../../types/integrations';
import {
  TASK_PRIORITIES,
  TASK_STATUSES,
  TASK_TYPES,
  type TaskPriority,
  type TaskStatus,
  type TaskType,
} from '../../../types/work';
import { labelize, relativeTime } from '../../../utils/format';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';

/** Synchronization may never put a task into a status that requires user verification. */
const IMPORTABLE_STATUSES = TASK_STATUSES.filter(
  (s) => s !== 'verified' && s !== 'completed' && s !== 'archived',
);
const OWNERS: FieldOwner[] = ['external', 'midnight_labs', 'shared', 'none'];
const FIELDS: SyncField[] = ['title', 'description', 'status', 'due_date', 'labels', 'assignees'];
const POLICIES: StatusSyncPolicy[] = ['none', 'import_only', 'export_verified_only'];

export default function BindingDetail() {
  const { connectionId = '', bindingId = '' } = useParams();
  useDocumentTitle('Board mapping');
  return (
    <IntegrationsPage
      title="Board mapping"
      description="Decide how this Trello board maps onto the project's tasks and which side owns each field."
      breadcrumb={<Link to={`/integrations/${connectionId}`}>← Connection</Link>}
    >
      <Body connectionId={connectionId} bindingId={bindingId} />
    </IntegrationsPage>
  );
}

function Body({ connectionId, bindingId }: { connectionId: string; bindingId: string }) {
  const api = useApi();
  const [savedVersion, setSavedVersion] = useState<number | null>(null);
  const loader = useLoader(async (signal) => {
    const binding = await api.integrations.getBinding(connectionId, bindingId, signal);
    const container = await api.integrations.getContainer(connectionId, binding.container_id, signal);
    return { binding, container };
  }, `${connectionId}|${bindingId}`);
  if (loader.loading) return <Loading label="Loading board mapping…" />;
  if (loader.error && !loader.data) {
    const notFound = loader.error instanceof ApiError && loader.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Binding not found' : 'Could not load the board mapping'}
        message={errorMessage(loader.error)}
      />
    );
  }
  if (!loader.data) return null;
  const { binding, container } = loader.data;
  return (
    <MappingForm
      key={binding.version}
      binding={binding}
      container={container}
      saved={savedVersion === binding.version}
      onSaved={(b) => {
        setSavedVersion(b.version);
        loader.setData({ binding: b, container });
      }}
      onReload={loader.reload}
    />
  );
}

type Draft = Pick<
  Binding,
  | 'list_status_map'
  | 'label_priority_map'
  | 'label_type_map'
  | 'field_ownership'
  | 'status_sync_policy'
  | 'allowed_move_lists'
  | 'completion_lists'
  | 'import_comments'
  | 'import_members'
>;

function draftFrom(b: Binding): Draft {
  return {
    list_status_map: { ...b.list_status_map },
    label_priority_map: { ...b.label_priority_map },
    label_type_map: { ...b.label_type_map },
    field_ownership: { ...b.field_ownership },
    status_sync_policy: b.status_sync_policy,
    allowed_move_lists: [...b.allowed_move_lists],
    completion_lists: [...b.completion_lists],
    import_comments: b.import_comments,
    import_members: b.import_members,
  };
}

function setKey<V>(map: Record<string, V>, key: string, value: V | ''): Record<string, V> {
  const next = { ...map };
  if (value === '') delete next[key];
  else next[key] = value;
  return next;
}

function toggleIn(list: string[], id: string, on: boolean): string[] {
  return on ? [...new Set([...list, id])] : list.filter((x) => x !== id);
}

function MappingForm({
  binding,
  container,
  saved: savedInitially,
  onSaved,
  onReload,
}: {
  binding: Binding;
  container: ContainerDetail;
  saved: boolean;
  onSaved: (b: Binding) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [d, setD] = useState<Draft>(() => draftFrom(binding));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(savedInitially);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const set = (patch: Partial<Draft>) => {
    setSaved(false);
    setD((prev) => ({ ...prev, ...patch }));
  };
  const lists = container.lists.filter((l) => !l.closed || binding.list_status_map[l.id]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const next = await api.integrations.updateBinding(binding.connection_id, binding.binding_id, {
        ...d,
        expected_version: binding.version,
      });
      onSaved(next);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  async function syncNow() {
    setSyncMessage(null);
    setError(null);
    try {
      await api.integrations.syncBinding(binding.connection_id, binding.binding_id);
      setSyncMessage('Synchronization queued.');
    } catch (err) {
      setError(err);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Board mapping">
      <section className="card" aria-labelledby="board-heading">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="board-heading" className="m-0 wrap-anywhere">
            {binding.container_name}
          </h2>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void syncNow()}>
            Sync now
          </button>
        </div>
        <p className="mt-1 text-[0.85rem] text-muted">
          Version {binding.version}
          {binding.last_sync && (
            <>
              {' '}
              · last sync <SyncRunStatusBadge status={binding.last_sync.status} />{' '}
              {relativeTime(binding.last_sync.started_at)}
            </>
          )}
        </p>
        {syncMessage && <Notice kind="success">{syncMessage}</Notice>}
        {saved && <Notice kind="success">Mapping saved.</Notice>}
      </section>

      <section className="card" aria-labelledby="lists-heading">
        <h3 id="lists-heading">Lists → task status</h3>
        <p className="text-[0.85rem] text-muted">
          Applied when status sync imports from Trello. Verified and completed are not offered: only a user
          can verify or complete a task.
        </p>
        <div className="overflow-x-auto">
          <table className={STACKED_TABLE}>
            <thead>
              <tr>
                <th>Trello list</th>
                <th>Task status</th>
                <th>Allowed move target</th>
                <th>Completion list</th>
              </tr>
            </thead>
            <tbody>
              {lists.map((l) => (
                <tr key={l.id} data-testid="list-row">
                  <td className="wrap-anywhere">
                    {l.name}
                    {l.closed && <span className="text-muted"> (archived in Trello)</span>}
                  </td>
                  <td>
                    <select
                      aria-label={`Status for list ${l.name}`}
                      value={d.list_status_map[l.id] ?? ''}
                      onChange={(e) =>
                        set({
                          list_status_map: setKey(d.list_status_map, l.id, e.target.value as TaskStatus | ''),
                        })
                      }
                    >
                      <option value="">Not mapped</option>
                      {IMPORTABLE_STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {labelize(s)}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <label className="flex items-center gap-1.5 text-[0.88rem]">
                      <input
                        type="checkbox"
                        checked={d.allowed_move_lists.includes(l.id)}
                        onChange={(e) =>
                          set({ allowed_move_lists: toggleIn(d.allowed_move_lists, l.id, e.target.checked) })
                        }
                      />
                      <span className="sr-only">Allow moving cards to {l.name}</span>
                      <span aria-hidden="true">Allowed</span>
                    </label>
                  </td>
                  <td>
                    <label className="flex items-center gap-1.5 text-[0.88rem]">
                      <input
                        type="checkbox"
                        checked={d.completion_lists.includes(l.id)}
                        onChange={(e) =>
                          set({ completion_lists: toggleIn(d.completion_lists, l.id, e.target.checked) })
                        }
                      />
                      <span className="sr-only">{l.name} is a completion list</span>
                      <span aria-hidden="true">Completion</span>
                    </label>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-2 text-[0.82rem] text-muted">
          Allowed move targets limit where Midnight Labs may move cards (requires write access with “Move
          cards”). A completion list is only used for tasks a user verified or completed, and only with the
          “move cards to completion lists after verification” status policy.
        </p>
      </section>

      <section className="card" aria-labelledby="labels-heading">
        <h3 id="labels-heading">Labels → priority and type</h3>
        {container.labels.length === 0 ? (
          <p className="text-muted">This board has no labels.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>Trello label</th>
                  <th>Priority</th>
                  <th>Task type</th>
                </tr>
              </thead>
              <tbody>
                {container.labels.map((l) => {
                  const name = l.name || `${l.color ?? 'unnamed'} label`;
                  return (
                    <tr key={l.id} data-testid="label-row">
                      <td className="wrap-anywhere">{name}</td>
                      <td>
                        <select
                          aria-label={`Priority for label ${name}`}
                          value={d.label_priority_map[l.id] ?? ''}
                          onChange={(e) =>
                            set({
                              label_priority_map: setKey(
                                d.label_priority_map,
                                l.id,
                                e.target.value as TaskPriority | '',
                              ),
                            })
                          }
                        >
                          <option value="">Not mapped</option>
                          {TASK_PRIORITIES.map((p) => (
                            <option key={p} value={p}>
                              {labelize(p)}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <select
                          aria-label={`Type for label ${name}`}
                          value={d.label_type_map[l.id] ?? ''}
                          onChange={(e) =>
                            set({
                              label_type_map: setKey(d.label_type_map, l.id, e.target.value as TaskType | ''),
                            })
                          }
                        >
                          <option value="">Not mapped</option>
                          {TASK_TYPES.map((t) => (
                            <option key={t} value={t}>
                              {labelize(t)}
                            </option>
                          ))}
                        </select>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card" aria-labelledby="ownership-heading">
        <h3 id="ownership-heading">Field ownership</h3>
        <p className="text-[0.85rem] text-muted">
          Each field has one owner. There is no last-write-wins: an owned field is only ever written by its
          owner, and a shared field changed on both sides becomes a conflict. Midnight Labs always owns
          execution history, QA evidence, verification and dependencies.
        </p>
        <div className="overflow-x-auto">
          <table className={STACKED_TABLE}>
            <thead>
              <tr>
                <th>Field</th>
                <th>Owner</th>
                <th>What it means</th>
              </tr>
            </thead>
            <tbody>
              {FIELDS.map((f) => {
                const owner = d.field_ownership[f] ?? 'none';
                return (
                  <tr key={f} data-testid="ownership-row">
                    <td>{SYNC_FIELD_LABELS[f]}</td>
                    <td>
                      <select
                        aria-label={`Owner of ${SYNC_FIELD_LABELS[f]}`}
                        value={owner}
                        onChange={(e) =>
                          set({
                            field_ownership: { ...d.field_ownership, [f]: e.target.value as FieldOwner },
                          })
                        }
                      >
                        {OWNERS.map((o) => (
                          <option key={o} value={o}>
                            {OWNER_LABELS[o]}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="text-[0.85rem]">{OWNER_EXPLANATIONS[owner]}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card" aria-labelledby="policy-heading">
        <h3 id="policy-heading">Status synchronization policy</h3>
        <fieldset>
          <legend className="sr-only">Status synchronization policy</legend>
          {POLICIES.map((p) => (
            <label key={p} className="mb-2 flex items-start gap-2">
              <input
                type="radio"
                name="status_sync_policy"
                value={p}
                checked={d.status_sync_policy === p}
                onChange={() => set({ status_sync_policy: p })}
                className="mt-1"
              />
              <span>
                <strong>{STATUS_POLICY_LABELS[p]}</strong>
                <span className="block text-[0.85rem] text-muted">{STATUS_POLICY_EXPLANATIONS[p]}</span>
              </span>
            </label>
          ))}
        </fieldset>
      </section>

      <section className="card" aria-labelledby="import-heading">
        <h3 id="import-heading">Import options</h3>
        <label className="mb-1 flex items-center gap-2">
          <input
            type="checkbox"
            checked={d.import_comments}
            onChange={(e) => set({ import_comments: e.target.checked })}
          />
          Import card comments as task comments
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={d.import_members}
            onChange={(e) => set({ import_members: e.target.checked })}
          />
          Import card members (shown as text; they do not get access to Midnight Labs)
        </label>
      </section>

      <div className="card">
        <ActionError error={error} onReload={onReload} />
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save mapping'}
        </button>
      </div>
    </form>
  );
}
