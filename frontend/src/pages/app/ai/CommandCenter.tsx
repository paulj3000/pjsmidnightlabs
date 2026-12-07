/**
 * AI Command Center (v0.6, spec sections 13 and 49): ask a question in plain language; the request is classified and
 * routed to a registered AI analysis. It is not a command console: nothing is executed from here. Proposed actions
 * become recommendations that wait for review in the Recommendation Center. Every message, AI output and evidence
 * reference is rendered as plain text.
 */
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import {
  AiNav,
  AiOffNotice,
  EstimatedBadge,
  ImpactBadge,
  ModeBadge,
  OperationBadge,
  PlainText,
  RecStatusBadge,
  RequireAi,
  SimulatedBadge,
  labelOf,
} from '../../../components/ai/AiKit';
import { JsonNode } from '../../../components/JsonView';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { FILTER_ROW, PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading, Notice, Spinner } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import type { AiApi } from '../../../services/aiApi';
import { errorMessage } from '../../../services/apiClient';
import type { JsonValue } from '../../../types/api';
import type { AiRun, Conversation, ConversationMessage, Recommendation } from '../../../types/aiCenter';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { ActionError, useLoader } from '../qa/pageKit';

const SUGGESTED_QUESTIONS = [
  'What is the current status of my project?',
  'What should my agents work on next?',
  'Which agents are idle?',
  'What is preventing release?',
  'Generate prompts for my available agents.',
  'Plan the next work for my agents in parallel workstreams.',
  'Which jobs are stuck or failing?',
  'Analyze all my projects and identify where I should focus.',
];

const ACTIVE = ['queued', 'running'];
const POLL_MS = 2000;
const MAX_POLLS = 90;

export default function CommandCenter() {
  useDocumentTitle('AI Command Center');
  return (
    <div className="mx-auto max-w-[1200px]">
      <PageHeader
        title="AI Command Center"
        description="Ask about your projects, agents and work. AI analyses and proposes; it never executes anything. Proposed actions wait for your review in the Recommendation Center."
      />
      <AiNav />
      <RequireAi>{(ai) => <Center ai={ai} />}</RequireAi>
    </div>
  );
}

function Center({ ai }: { ai: AiApi }) {
  const { projects } = useOrchestratorOptions();
  const [f, setF] = useQueryParams(['c', 'project', 'q'] as const);
  const status = useLoader((signal) => ai.getAiStatus(signal), 'aistatus');
  const [listNonce, setListNonce] = useState(0);
  const conversations = useLoader(
    (signal) => ai.listConversations({ q: f.q || undefined, limit: 25 }, signal),
    `aiconvs:${f.q}:${listNonce}`,
  );
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [deleting, setDeleting] = useState(false);
  const conversation = useLoader(
    (signal) => (f.c ? ai.getConversation(f.c, signal) : Promise.resolve(null)),
    `aiconv:${f.c}`,
  );

  async function send(text: string) {
    const message = text.trim();
    if (!message || sending) return;
    setSending(true);
    setError(null);
    try {
      const res = await ai.sendCommand({
        message,
        ...(f.project ? { project_id: f.project } : {}),
        ...(f.c ? { conversation_id: f.c } : {}),
      });
      setInput('');
      if (res.conversation_id !== f.c) setF({ c: res.conversation_id });
      else conversation.reload();
      setListNonce((n) => n + 1);
    } catch (err) {
      setError(err);
    } finally {
      setSending(false);
    }
  }

  async function remove(id: string) {
    setDeleting(true);
    setError(null);
    try {
      await ai.deleteConversation(id);
      if (f.c === id) setF({ c: '' });
      setListNonce((n) => n + 1);
    } catch (err) {
      setError(err);
    } finally {
      setDeleting(false);
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void send(input);
  };
  const st = status.data;
  const projectName = (id: string | null | undefined) =>
    id ? (projects.find((p) => p.project_id === id)?.name ?? id) : 'Account-wide';

  return (
    <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
      <aside className="card" aria-label="Conversation history">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h2 className="m-0 text-[1rem]">Conversations</h2>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => setF({ c: '' })}>
            New
          </button>
        </div>
        <input
          type="search"
          aria-label="Search conversations"
          placeholder="Search…"
          defaultValue={f.q}
          onChange={(e) => setF({ q: e.target.value })}
          className="mb-2 w-full"
        />
        {conversations.loading && <Loading label="Loading…" />}
        {conversations.error && !conversations.data && (
          <ErrorState message={errorMessage(conversations.error)} />
        )}
        {conversations.data && conversations.data.data.items.length === 0 && (
          <p className="text-[0.85rem] text-muted">No conversations yet.</p>
        )}
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {conversations.data?.data.items.map((c) => (
            <li key={c.conversation_id} className="flex items-start gap-1">
              <button
                type="button"
                className={`btn btn-ghost btn-sm min-w-0 flex-1 justify-start text-left ${c.conversation_id === f.c ? 'bg-accent/14' : ''}`}
                onClick={() => setF({ c: c.conversation_id })}
                aria-current={c.conversation_id === f.c ? 'true' : undefined}
              >
                <span className="min-w-0 truncate">{c.title}</span>
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label={`Delete conversation: ${c.title}`}
                disabled={deleting}
                onClick={() => void remove(c.conversation_id)}
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <section className="card min-w-0" aria-label="Conversation">
        <div className={FILTER_ROW}>
          <select aria-label="Project" value={f.project} onChange={(e) => setF({ project: e.target.value })}>
            <option value="">Account-wide (no project)</option>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
          {st && <ModeBadge mode={st.mode} />}
          {st?.simulated_only && <SimulatedBadge simulated />}
          {conversation.data && (
            <ExportButton
              conversation={conversation.data}
              projectName={projectName(conversation.data.project_id)}
            />
          )}
        </div>
        {st && <AiOffNotice platform={st.ai_enabled} account={st.account_enabled !== false} />}
        {conversation.loading && f.c && <Loading label="Loading conversation…" />}
        {conversation.error && <ErrorState message={errorMessage(conversation.error)} />}
        {!f.c && (
          <div className="mb-3">
            <p className="text-muted">Try a suggested question:</p>
            <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label="Suggested questions">
              {SUGGESTED_QUESTIONS.map((q) => (
                <li key={q}>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={sending}
                    onClick={() => void send(q)}
                  >
                    {q}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {conversation.data && (
          <ol className="m-0 flex list-none flex-col gap-3 p-0" aria-label="Messages">
            {(conversation.data.messages ?? []).map((m) => (
              <MessageItem key={m.message_id} ai={ai} message={m} onAsk={(q) => void send(q)} />
            ))}
          </ol>
        )}
        <ActionError error={error} />
        <form onSubmit={submit} className="mt-3 flex flex-col gap-2 sm:flex-row">
          <label className="sr-only" htmlFor="ai-command-input">
            Ask the AI
          </label>
          <textarea
            id="ai-command-input"
            value={input}
            maxLength={2000}
            rows={2}
            onChange={(e) => setInput(e.target.value)}
            placeholder={f.project ? `Ask about ${projectName(f.project)}…` : 'Ask about your projects…'}
            className="min-w-0 flex-1"
          />
          <button type="submit" className="btn btn-primary" disabled={sending || !input.trim()}>
            {sending ? 'Sending…' : 'Ask'}
          </button>
        </form>
        <p className="mt-2 text-[0.8rem] text-muted">
          Requests to deploy, run commands, or bypass approvals are refused: the Command Center only routes
          questions to AI analyses.
        </p>
      </section>
    </div>
  );
}

function MessageItem({
  ai,
  message,
  onAsk,
}: {
  ai: AiApi;
  message: ConversationMessage;
  onAsk: (q: string) => void;
}) {
  const mine = message.role === 'user';
  return (
    <li
      data-testid={mine ? 'ai-user-message' : 'ai-assistant-message'}
      className={`rounded-control border border-line p-3 ${mine ? 'bg-hover' : ''}`}
    >
      <div className="mb-1 flex flex-wrap items-center gap-2 text-[0.8rem] text-muted">
        <strong className="text-ink">{mine ? 'You' : 'AI'}</strong>
        {message.intent_label && <span>{message.intent_label}</span>}
        {message.feature && <code>{message.feature}</code>}
        <span title={formatDateTime(message.created_at)}>{relativeTime(message.created_at)}</span>
      </div>
      {message.refusal ? (
        <Notice kind="warning">{message.refusal}</Notice>
      ) : (
        <PlainText>{message.text}</PlainText>
      )}
      {message.suggestions && message.suggestions.length > 0 && (
        <ul className="mt-2 flex list-none flex-wrap gap-2 p-0" aria-label="Suggested follow-up questions">
          {message.suggestions.map((q) => (
            <li key={q}>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => onAsk(q)}>
                {q}
              </button>
            </li>
          ))}
        </ul>
      )}
      {message.run_id && <RunPanel ai={ai} runId={message.run_id} />}
    </li>
  );
}

/** Collects evidence refs ("task:…", "job:…") from an AI output, for the sources panel. */
function evidenceRefs(value: unknown, out = new Set<string>()): Set<string> {
  if (Array.isArray(value)) value.forEach((v) => evidenceRefs(v, out));
  else if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (k === 'evidence_refs' && Array.isArray(v)) v.forEach((r) => typeof r === 'string' && out.add(r));
      else evidenceRefs(v, out);
    }
  }
  return out;
}

function RunPanel({ ai, runId }: { ai: AiApi; runId: string }) {
  const [run, setRun] = useState<AiRun | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [recs, setRecs] = useState<Recommendation[] | null>(null);
  const polls = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () => {
      ai.getRun(runId, controller.signal).then(
        (r) => {
          setRun(r);
          if (ACTIVE.includes(r.status) && polls.current++ < MAX_POLLS) timer = setTimeout(load, POLL_MS);
          else if ((r.links?.recommendation_ids ?? []).length > 0) {
            ai.listRecommendations(
              {
                source_run_id: runId,
                status:
                  'draft,proposed,awaiting_approval,approved,rejected,executing,executed,failed,expired,superseded',
                limit: 50,
              },
              controller.signal,
            ).then(
              (res) => setRecs(res.data.items),
              () => setRecs([]),
            );
          }
        },
        (err: unknown) => {
          if (!controller.signal.aborted) setError(err);
        },
      );
    };
    load();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [ai, runId]);

  const refs = useMemo(() => [...evidenceRefs(run?.output)], [run]);
  if (error) return <Notice kind="error">Could not load the analysis: {errorMessage(error)}</Notice>;
  if (!run)
    return (
      <p className="mt-2 flex items-center gap-2 text-[0.85rem] text-muted">
        <Spinner small /> Loading analysis…
      </p>
    );
  const output = run.output as Record<string, unknown> | undefined;
  const summary = typeof output?.summary === 'string' ? output.summary : null;
  return (
    <div className="mt-2 rounded-control border border-line p-2" data-testid="ai-run">
      <div className="mb-1 flex flex-wrap items-center gap-2 text-[0.8rem]">
        <span
          className={`badge badge-${run.status === 'succeeded' ? 'good' : ACTIVE.includes(run.status) ? 'info' : 'bad'}`}
        >
          {ACTIVE.includes(run.status) ? <>Analysing… ({run.status})</> : labelOf(run.status)}
        </span>
        <OperationBadge operation="read_only_analysis" />
        <SimulatedBadge simulated={run.simulated} />
        {run.provider && (
          <span className="text-muted">
            {run.provider} / {run.model}
          </span>
        )}
        {run.usage && <span className="text-muted">{run.usage.total_tokens.toLocaleString()} tokens</span>}
        {run.cost && (
          <span className="flex items-center gap-1 text-muted">
            {run.cost.label ?? `$${run.cost.amount_usd ?? 0}`}
            {run.cost.kind === 'estimated' && <EstimatedBadge />}
          </span>
        )}
      </div>
      {run.error && <Notice kind="error">{run.error.message}</Notice>}
      {summary && <PlainText>{summary}</PlainText>}
      {output && (
        <details className="mt-1">
          <summary className="cursor-pointer text-[0.85rem]">Full analysis</summary>
          <JsonNode value={output as JsonValue} defaultOpenDepth={1} />
        </details>
      )}
      {refs.length > 0 && (
        <details className="mt-1" aria-label="Supporting evidence">
          <summary className="cursor-pointer text-[0.85rem]">Sources ({refs.length})</summary>
          <ul className="m-0 pl-5 text-[0.85rem]">
            {refs.map((r) => (
              <li key={r}>
                <code>{r}</code>
              </li>
            ))}
          </ul>
        </details>
      )}
      {recs && recs.length > 0 && (
        <div className="mt-2">
          <strong className="text-[0.9rem]">Proposed actions (not executed)</strong>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {recs.map((r) => (
              <li
                key={r.recommendation_id}
                data-testid="ai-proposed-action"
                className="flex flex-wrap items-center gap-2"
              >
                <Link
                  to={`/ai/recommendations/${encodeURIComponent(r.recommendation_id)}`}
                  className="wrap-anywhere"
                >
                  {r.title}
                </Link>
                <RecStatusBadge status={r.status} />
                <OperationBadge operation={r.operation} />
                <ImpactBadge impact={r.impact} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {recs && recs.length === 0 && (run.links?.recommendation_ids ?? []).length > 0 && (
        <EmptyState title="Proposed actions are no longer available" />
      )}
    </div>
  );
}

/** Downloads the conversation as a plain-text file (export control, spec section 49). */
function ExportButton({ conversation, projectName }: { conversation: Conversation; projectName: string }) {
  function download() {
    const lines = [
      `PJS Midnight Labs AI conversation: ${conversation.title}`,
      `Scope: ${projectName}`,
      `Exported: ${new Date().toISOString()}`,
      '',
      ...(conversation.messages ?? []).flatMap((m) => [
        `[${m.created_at}] ${m.role === 'user' ? 'You' : 'AI'}${m.run_id ? ` (run ${m.run_id})` : ''}:`,
        m.refusal ?? m.text,
        '',
      ]),
    ];
    const blob = new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${conversation.conversation_id}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }
  return (
    <button type="button" className="btn btn-ghost btn-sm" onClick={download}>
      Export conversation
    </button>
  );
}
