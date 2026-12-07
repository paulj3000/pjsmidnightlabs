import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { PromptBodyEditor } from '../../../components/orchestrator/PromptBodyEditor';
import { PROMPT_KINDS } from '../../../components/orchestrator/constants';
import { PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { PromptTemplate } from '../../../types/orchestrator';
import { formatDateTime, labelize } from '../../../utils/format';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';

const kindLabel = (kind: string) => PROMPT_KINDS[kind as keyof typeof PROMPT_KINDS] ?? labelize(kind);

export default function PromptTemplates() {
  useDocumentTitle('Prompt templates');
  const api = useApi();
  const navigate = useNavigate();
  const state = useLoader((signal) => api.orchestrator.listPromptTemplates(signal), 'prompt-templates');
  const [creating, setCreating] = useState(false);
  const [copyError, setCopyError] = useState<unknown>(null);
  const [copying, setCopying] = useState<string | null>(null);

  async function copy(t: PromptTemplate) {
    setCopying(t.template_id);
    setCopyError(null);
    try {
      const created = await api.orchestrator.createPromptTemplate({
        name: `${t.name} (copy)`.slice(0, 200),
        kind: t.kind,
        body: t.body,
      });
      navigate(`/orchestrator/prompts/${encodeURIComponent(created.template_id)}`);
    } catch (err) {
      setCopyError(err);
      setCopying(null);
    }
  }

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Prompt templates"
        description="Reusable prompts with {{variables}} filled from the task. Built-in templates are read-only; copy one to customise it."
        actions={
          <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
            {creating ? 'Close' : 'New template'}
          </button>
        }
      />
      <OrchestratorNav />
      {creating && <CreateTemplate onCancel={() => setCreating(false)} />}
      <ActionError error={copyError} />
      <section className="card" aria-label="Prompt templates">
        {state.loading && <Loading label="Loading templates…" />}
        {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
        {state.data &&
          (state.data.length === 0 ? (
            <EmptyState title="No prompt templates" />
          ) : (
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Template</th>
                    <th>Kind</th>
                    <th>Version</th>
                    <th>Updated</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {state.data.map((t) => (
                    <tr key={t.template_id} data-testid="template-row">
                      <td>
                        <Link
                          to={`/orchestrator/prompts/${encodeURIComponent(t.template_id)}`}
                          className="font-semibold wrap-anywhere"
                        >
                          {t.name}
                        </Link>{' '}
                        {t.builtin && <span className="badge badge-neutral">Built-in · read-only</span>}
                      </td>
                      <td>{kindLabel(t.kind)}</td>
                      <td>v{t.version}</td>
                      <td>{formatDateTime(t.updated_at)}</td>
                      <td>
                        {t.builtin && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => void copy(t)}
                            disabled={copying !== null}
                            aria-label={`Copy ${t.name} to a new template`}
                          >
                            {copying === t.template_id ? 'Copying…' : 'Copy to new'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </section>
    </div>
  );
}

function CreateTemplate({ onCancel }: { onCancel: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [kind, setKind] = useState<string>('feature');
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const t = await api.orchestrator.createPromptTemplate({ name: name.trim(), kind, body });
      navigate(`/orchestrator/prompts/${encodeURIComponent(t.template_id)}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <form className="card" aria-label="New prompt template" onSubmit={(e) => void save(e)}>
      <h2>New template</h2>
      <div className="grid gap-x-4 sm:grid-cols-2">
        <div className="field">
          <label htmlFor="tpl-name">Name</label>
          <input
            id="tpl-name"
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="tpl-kind">Kind</label>
          <select id="tpl-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            {Object.entries(PROMPT_KINDS).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </div>
      </div>
      <PromptBodyEditor value={body} onChange={setBody} />
      <ActionError error={error} />
      <div className="flex gap-2">
        <button type="submit" className="btn btn-primary" disabled={busy || !name.trim() || !body.trim()}>
          {busy ? 'Saving…' : 'Create template'}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  );
}
