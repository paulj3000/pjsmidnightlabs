import { useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { Field } from '../../../components/Form';
import { ShortSha } from '../../../components/Platform';
import { PriorityBadge, TestTypeLabel } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  RegressionRecommendation,
  RegressionRequest,
  RegressionRule,
  RegressionRuleInput,
} from '../../../types/qa';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { ActionError, TextAreaField, lines, useLoader } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

export default function Regression() {
  useDocumentTitle('Regression');
  const [f, setF] = useQueryParams(['tab', 'rec'] as const);
  const tab = f.tab === 'rules' ? 'rules' : 'recommendations';
  return (
    <QaPage title="Regression" description="Recommendations are rule-based and explainable; no AI is used.">
      <div role="tablist" aria-label="Regression views" className="mb-4 flex gap-1 border-b border-line">
        {(
          [
            ['recommendations', 'Recommendations'],
            ['rules', 'Rules'],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`border-b-2 px-3 py-2 ${tab === id ? 'border-accent text-ink' : 'border-transparent text-muted'}`}
            onClick={() => setF({ tab: id === 'rules' ? 'rules' : '', rec: '' })}
          >
            {label}
          </button>
        ))}
      </div>
      <div role="tabpanel">
        {tab === 'rules' ? <Rules /> : <Recommendations selected={f.rec} onSelect={(rec) => setF({ rec })} />}
      </div>
    </QaPage>
  );
}

// ------------------------------------------------------------------ rules

function Rules() {
  const api = useApi();
  const { projectId } = useQaProject();
  const rules = useLoader((signal) => api.qa.listRegressionRules(projectId, signal), `rules|${projectId}`);
  const [editing, setEditing] = useState<RegressionRule | 'new' | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function remove(rule: RegressionRule) {
    if (!window.confirm(`Delete the rule "${rule.name}"?`)) return;
    try {
      await api.qa.deleteRegressionRule(projectId, rule.rule_id);
      rules.reload();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div>
        <button type="button" className="btn btn-primary" onClick={() => setEditing('new')}>
          New rule
        </button>
      </div>
      {editing && (
        <RuleForm
          key={editing === 'new' ? 'new' : `${editing.rule_id}:${editing.version}`}
          rule={editing === 'new' ? null : editing}
          allRules={rules.data ?? []}
          projectId={projectId}
          onDone={() => {
            setEditing(null);
            rules.reload();
          }}
          onCancel={() => setEditing(null)}
        />
      )}
      <ActionError error={error} />
      <section className="card" aria-labelledby="rules-heading">
        <h2 id="rules-heading">Rules</h2>
        {rules.loading && <Loading label="Loading rules…" />}
        {rules.error && !rules.data && <ErrorState message={errorMessage(rules.error)} />}
        {rules.data &&
          (rules.data.length === 0 ? (
            <EmptyState title="No rules yet">
              Rules map changed files, repositories, subsystems, features or tags to the cases that should be
              re-run.
            </EmptyState>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {rules.data.map((r) => (
                <li
                  key={r.rule_id}
                  className="rounded-control border border-line p-3"
                  data-testid="rule-item"
                >
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                    <div className="min-w-0">
                      <strong className="wrap-anywhere">{r.name}</strong>{' '}
                      {!r.enabled && <span className="badge badge-neutral">Disabled</span>}
                      {r.description && (
                        <div className="text-[0.85rem] text-muted wrap-anywhere">{r.description}</div>
                      )}
                      <div className="mt-1 text-[0.82rem] wrap-anywhere">
                        {r.file_patterns.length > 0 && <div>Files: {r.file_patterns.join(', ')}</div>}
                        {r.repositories.length > 0 && <div>Repositories: {r.repositories.join(', ')}</div>}
                        {r.subsystems.length > 0 && <div>Subsystems: {r.subsystems.join(', ')}</div>}
                        {r.features.length > 0 && <div>Features: {r.features.join(', ')}</div>}
                        {r.tags.length > 0 && <div>Tags: {r.tags.join(', ')}</div>}
                        <div className="text-muted">
                          {r.case_ids.length} explicit case{r.case_ids.length === 1 ? '' : 's'}
                          {r.depends_on_rule_ids.length > 0 &&
                            ` · triggers ${r.depends_on_rule_ids.length} other rule(s)`}
                        </div>
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setEditing(r)}
                      >
                        Edit<span className="sr-only"> {r.name}</span>
                      </button>
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => void remove(r)}>
                        Delete<span className="sr-only"> {r.name}</span>
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ))}
      </section>
    </div>
  );
}

function RuleForm({
  rule,
  allRules,
  projectId,
  onDone,
  onCancel,
}: {
  rule: RegressionRule | null;
  allRules: RegressionRule[];
  projectId: string;
  onDone: () => void;
  onCancel: () => void;
}) {
  const api = useApi();
  const cases = useLoader(
    async (signal) =>
      (await api.qa.listCases(projectId, { limit: 100, status: 'active', sort: 'title' }, signal)).data.items,
    `cases|${projectId}`,
  );
  const [name, setName] = useState(rule?.name ?? '');
  const [description, setDescription] = useState(rule?.description ?? '');
  const [patterns, setPatterns] = useState((rule?.file_patterns ?? []).join('\n'));
  const [repositories, setRepositories] = useState((rule?.repositories ?? []).join('\n'));
  const [subsystems, setSubsystems] = useState((rule?.subsystems ?? []).join('\n'));
  const [features, setFeatures] = useState((rule?.features ?? []).join('\n'));
  const [tags, setTags] = useState((rule?.tags ?? []).join('\n'));
  const [caseIds, setCaseIds] = useState<string[]>(rule?.case_ids ?? []);
  const [deps, setDeps] = useState<string[]>(rule?.depends_on_rule_ids ?? []);
  const [enabled, setEnabled] = useState(rule?.enabled ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [caseFilter, setCaseFilter] = useState('');

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const input: RegressionRuleInput = {
      name: name.trim(),
      description: description.trim(),
      file_patterns: lines(patterns),
      repositories: lines(repositories),
      subsystems: lines(subsystems),
      features: lines(features),
      tags: lines(tags),
      case_ids: caseIds,
      depends_on_rule_ids: deps,
      enabled,
    };
    try {
      if (rule)
        await api.qa.updateRegressionRule(projectId, rule.rule_id, {
          ...input,
          expected_version: rule.version,
        });
      else await api.qa.createRegressionRule(projectId, input);
      onDone();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  const visibleCases = (cases.data ?? []).filter(
    (c) =>
      !caseFilter || c.title.toLowerCase().includes(caseFilter.toLowerCase()) || caseIds.includes(c.case_id),
  );

  return (
    <section className="card" aria-labelledby="rule-form-heading">
      <h2 id="rule-form-heading">{rule ? `Edit rule: ${rule.name}` : 'New rule'}</h2>
      <form onSubmit={submit} className="grid max-w-[900px] gap-x-4 sm:grid-cols-2">
        <Field
          label="Rule name"
          required
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <Field
          label="Description"
          maxLength={1000}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
        <TextAreaField
          label="File patterns"
          hint={'One glob per line, e.g. backend/qa/** or *.tsx'}
          value={patterns}
          onChange={(e) => setPatterns(e.target.value)}
        />
        <TextAreaField
          label="Repositories"
          hint="One owner/name per line (empty = any)"
          value={repositories}
          onChange={(e) => setRepositories(e.target.value)}
        />
        <TextAreaField
          label="Subsystems"
          hint="One per line"
          value={subsystems}
          onChange={(e) => setSubsystems(e.target.value)}
        />
        <TextAreaField
          label="Features"
          hint="One per line"
          value={features}
          onChange={(e) => setFeatures(e.target.value)}
        />
        <TextAreaField
          label="Tags"
          hint="One per line"
          value={tags}
          onChange={(e) => setTags(e.target.value)}
        />
        <fieldset className="mb-4">
          <legend className="font-semibold">Also trigger rules</legend>
          {allRules.filter((r) => r.rule_id !== rule?.rule_id).length === 0 ? (
            <p className="text-[0.85rem] text-muted">No other rules.</p>
          ) : (
            allRules
              .filter((r) => r.rule_id !== rule?.rule_id)
              .map((r) => (
                <label key={r.rule_id} className="flex items-center gap-2 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={deps.includes(r.rule_id)}
                    onChange={(e) =>
                      setDeps((d) =>
                        e.target.checked ? [...d, r.rule_id] : d.filter((x) => x !== r.rule_id),
                      )
                    }
                  />
                  {r.name}
                </label>
              ))
          )}
        </fieldset>
        <fieldset className="mb-4 sm:col-span-2">
          <legend className="font-semibold">Cases always recommended ({caseIds.length} selected)</legend>
          <input
            type="search"
            aria-label="Filter cases"
            placeholder="Filter cases…"
            value={caseFilter}
            onChange={(e) => setCaseFilter(e.target.value)}
            className="mb-2 w-full"
          />
          {cases.loading && <Loading label="Loading cases…" />}
          <ul className="m-0 flex max-h-56 list-none flex-col gap-1 overflow-y-auto p-0">
            {visibleCases.map((c) => (
              <li key={c.case_id}>
                <label className="flex items-center gap-2 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={caseIds.includes(c.case_id)}
                    onChange={(e) =>
                      setCaseIds((ids) =>
                        e.target.checked ? [...ids, c.case_id] : ids.filter((x) => x !== c.case_id),
                      )
                    }
                  />
                  <span className="wrap-anywhere">{c.title}</span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
        <label className="mb-4 flex items-center gap-2 sm:col-span-2">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Rule enabled
        </label>
        <div className="sm:col-span-2">
          <ActionError error={error} />
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>
              {rule ? 'Save rule' : 'Create rule'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={onCancel}>
              Cancel
            </button>
          </div>
        </div>
      </form>
    </section>
  );
}

// ------------------------------------------------------------------ recommendations

function Recommendations({ selected, onSelect }: { selected: string; onSelect: (id: string) => void }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const list = useLoader(
    async (signal) => (await api.qa.listRecommendations(projectId, { limit: 50 }, signal)).data.items,
    `recs|${projectId}`,
  );
  return (
    <div className="flex flex-col gap-4">
      <CreateRecommendation
        projectId={projectId}
        onCreated={(rec) => {
          list.reload();
          onSelect(rec.recommendation_id);
        }}
      />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <section className="card" aria-labelledby="recs-heading">
          <h2 id="recs-heading">Recommendations</h2>
          {list.loading && <Loading label="Loading recommendations…" />}
          {list.error && !list.data && <ErrorState message={errorMessage(list.error)} />}
          {list.data &&
            (list.data.length === 0 ? (
              <EmptyState title="No recommendations yet" />
            ) : (
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {list.data.map((r) => (
                  <li key={r.recommendation_id}>
                    <button
                      type="button"
                      className={`w-full rounded-control border px-3 py-2 text-left ${
                        selected === r.recommendation_id ? 'border-accent' : 'border-line'
                      }`}
                      aria-current={selected === r.recommendation_id || undefined}
                      onClick={() => onSelect(r.recommendation_id)}
                    >
                      <span className="block font-semibold wrap-anywhere">{recTitle(r)}</span>
                      <span className="text-[0.8rem] text-muted">
                        {labelize(r.status)} · {r.cases.length} cases · {relativeTime(r.created_at)}
                        {!r.coverage_complete && ' · incomplete coverage'}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ))}
        </section>
        {selected ? (
          <RecommendationDetail
            key={selected}
            recId={selected}
            projectId={projectId}
            onDecided={() => list.reload()}
          />
        ) : (
          <section className="card">
            <EmptyState title="Select a recommendation">
              Choose a recommendation to review its cases.
            </EmptyState>
          </section>
        )}
      </div>
    </div>
  );
}

function recTitle(r: RegressionRecommendation): string {
  if (r.pull_number) return `${r.repository ?? ''}#${r.pull_number}`;
  if (r.commit_sha) return `${r.repository ? `${r.repository} @ ` : ''}${r.commit_sha.slice(0, 7)}`;
  return `Manual file list (${r.changed_files.length} files)`;
}

function CreateRecommendation({
  projectId,
  onCreated,
}: {
  projectId: string;
  onCreated: (rec: RegressionRecommendation) => void;
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [repository, setRepository] = useState('');
  const [pr, setPr] = useState('');
  const [sha, setSha] = useState('');
  const [files, setFiles] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const prNumber = pr.trim() ? Number(pr) : undefined;
  const valid =
    (prNumber !== undefined && Number.isInteger(prNumber) && prNumber > 0 && !!repository.trim()) ||
    (!!sha.trim() && !!repository.trim()) ||
    lines(files).length > 0;

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const input: RegressionRequest = {};
    if (repository.trim()) input.repository = repository.trim();
    if (prNumber) input.pull_number = prNumber;
    if (sha.trim()) input.commit_sha = sha.trim().toLowerCase();
    if (lines(files).length) input.changed_files = lines(files);
    try {
      const rec = await api.qa.createRecommendation(projectId, input);
      setOpen(false);
      setBusy(false);
      onCreated(rec);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div>
        <button type="button" className="btn btn-primary" onClick={() => setOpen(true)}>
          New recommendation
        </button>
      </div>
    );
  }
  return (
    <section className="card" aria-labelledby="new-rec-heading">
      <h2 id="new-rec-heading">New recommendation</h2>
      <p className="text-[0.85rem] text-muted">
        Give a pull request or a commit (changed files are read from GitHub), or paste the changed files when
        GitHub data is not available. Recommendations are rule-based and explainable; no AI is used.
      </p>
      <form onSubmit={submit} className="grid max-w-[820px] gap-x-4 sm:grid-cols-3">
        <Field
          label="Repository"
          placeholder="owner/name"
          value={repository}
          onChange={(e) => setRepository(e.target.value)}
        />
        <Field
          label="Pull request number"
          inputMode="numeric"
          value={pr}
          onChange={(e) => setPr(e.target.value)}
        />
        <Field label="Commit SHA" maxLength={40} value={sha} onChange={(e) => setSha(e.target.value)} />
        <div className="sm:col-span-3">
          <TextAreaField
            label="Changed files"
            hint="Optional: one repository-relative path per line"
            rows={4}
            value={files}
            onChange={(e) => setFiles(e.target.value)}
          />
        </div>
        <div className="sm:col-span-3">
          <ActionError error={error} />
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary" disabled={busy || !valid}>
              Recommend cases
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </div>
      </form>
    </section>
  );
}

function RecommendationDetail({
  recId,
  projectId,
  onDecided,
}: {
  recId: string;
  projectId: string;
  onDecided: () => void;
}) {
  const api = useApi();
  const rec = useLoader(
    (signal) => api.qa.getRecommendation(projectId, recId, signal),
    `${projectId}|${recId}`,
  );
  const [deselected, setDeselected] = useState<string[]>([]);
  const [planName, setPlanName] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (rec.loading)
    return (
      <section className="card">
        <Loading label="Loading recommendation…" />
      </section>
    );
  if (rec.error && !rec.data)
    return (
      <section className="card">
        <ErrorState message={errorMessage(rec.error)} />
      </section>
    );
  const r = rec.data;
  if (!r) return null;
  const chosen = r.cases.filter((c) => !deselected.includes(c.case_id)).map((c) => c.case_id);

  async function decide(decision: 'approve' | 'reject') {
    if (!r) return;
    if (decision === 'reject' && !window.confirm('Reject this recommendation?')) return;
    setBusy(true);
    setError(null);
    try {
      const next = await api.qa.decideRecommendation(projectId, r.recommendation_id, {
        decision,
        ...(decision === 'approve'
          ? { case_ids: chosen, ...(planName.trim() ? { plan_name: planName.trim() } : {}) }
          : {}),
        ...(note.trim() ? { note: note.trim() } : {}),
      });
      rec.setData(next);
      onDecided();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="rec-detail-heading" data-testid="recommendation-detail">
      <h2 id="rec-detail-heading" className="wrap-anywhere">
        {recTitle(r)}
      </h2>
      <p className="text-[0.85rem] text-muted">
        {labelize(r.status)} · created {formatDateTime(r.created_at)}
        {r.commit_sha && (
          <>
            {' '}
            · commit <ShortSha sha={r.commit_sha} />
          </>
        )}{' '}
        · changed files from {labelize(r.changed_files_source)}
      </p>
      {!r.coverage_complete && (
        <div className="notice notice-warning" role="alert" data-testid="coverage-warning">
          <strong>Coverage could not be fully determined.</strong> Changed-file data was missing or partial,
          so cases that should be re-run may be missing from this list. Review it manually before relying on
          it.
        </div>
      )}
      {r.explanation.length > 0 && (
        <div className="mt-3">
          <h3 className="mb-1 text-[0.95rem]">Explanation</h3>
          <ul className="m-0 pl-5 text-[0.88rem]">
            {r.explanation.map((line, i) => (
              <li key={i} className="wrap-anywhere">
                {line}
              </li>
            ))}
          </ul>
        </div>
      )}
      {r.changed_files.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-[0.9rem]">{r.changed_files.length} changed files</summary>
          <ul className="m-0 mt-1 pl-5 font-mono text-[0.8rem]">
            {r.changed_files.map((f) => (
              <li key={f} className="wrap-anywhere">
                {f}
              </li>
            ))}
          </ul>
        </details>
      )}
      <h3 className="mt-4 mb-1 text-[0.95rem]">Recommended cases ({r.cases.length})</h3>
      {r.cases.length === 0 ? (
        <p className="text-muted">No cases matched the rules.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {r.cases.map((c) => (
            <li
              key={c.case_id}
              className="rounded-control border border-line p-2"
              data-testid="recommended-case"
            >
              <label className="flex items-start gap-2">
                {r.status === 'proposed' && (
                  <input
                    type="checkbox"
                    checked={!deselected.includes(c.case_id)}
                    onChange={(e) =>
                      setDeselected((d) =>
                        e.target.checked ? d.filter((x) => x !== c.case_id) : [...d, c.case_id],
                      )
                    }
                    aria-label={`Include ${c.title}`}
                  />
                )}
                <span className="min-w-0">
                  <span className="font-semibold wrap-anywhere">{c.title}</span>{' '}
                  <TestTypeLabel type={c.test_type} /> <PriorityBadge priority={c.priority} />
                  <ul className="m-0 mt-1 pl-5 text-[0.82rem] text-muted">
                    {c.reasons.map((reason, i) => (
                      <li key={i} className="wrap-anywhere">
                        {reason}
                      </li>
                    ))}
                  </ul>
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {r.status === 'approved' && r.plan_id && (
        <Notice kind="success">
          Approved{r.decided_by ? ` by ${r.decided_by}` : ''}. A test plan was created:{' '}
          <Link to={qaLink(`/qa/plans/${r.plan_id}`, projectId)}>Open the regression plan</Link>
        </Notice>
      )}
      {r.status === 'rejected' && (
        <Notice kind="info">Rejected{r.decided_by ? ` by ${r.decided_by}` : ''}.</Notice>
      )}
      {r.status === 'proposed' && (
        <div className="mt-4">
          <Field
            label="Plan name (optional)"
            maxLength={200}
            value={planName}
            onChange={(e) => setPlanName(e.target.value)}
          />
          <TextAreaField
            label="Decision note"
            rows={2}
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <ActionError error={error} />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || chosen.length === 0}
              onClick={() => void decide('approve')}
            >
              Approve and create plan ({chosen.length} cases)
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy}
              onClick={() => void decide('reject')}
            >
              Reject
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
