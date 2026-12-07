/**
 * §24 AI reports: on-demand project reports, and the account's opt-in schedule. Scheduled reports need the platform
 * flag (PML_AI_SCHEDULED_REPORTS_ENABLED), AI and scheduled AI enabled for the account, and this opt-in; every run
 * still counts against the AI budgets. Opening `?run=<id>` (the link of an `ai.report_ready` notification) shows it.
 */
import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { Notice } from '../../../../components/States';
import { ActionError, useLoader } from '../../qa/pageKit';
import type { AiPmApi } from '../../../../services/aiPmApi';
import { errorMessage } from '../../../../services/apiClient';
import {
  PM_FEATURES,
  type PortfolioOutput,
  type ReportOutput,
  type ReportSchedule,
  type ReportScheduleEntry,
  type ReportType,
  type Statement,
} from '../../../../types/aiPm';
import { formatDateTime, labelize } from '../../../../utils/format';
import { FeaturePage, SubmitButton } from './FeaturePage';
import { PortfolioView } from './Portfolio';
import { Evidence, PlainText, Section, TextList, useProjects, usePmApi, type ProjectOption } from './pmKit';

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const PROJECT_TYPES: { id: ReportType; label: string }[] = [
  { id: 'daily_summary', label: 'Daily development summary' },
  { id: 'morning_plan', label: 'Morning development plan' },
  { id: 'end_of_day', label: 'End-of-day report' },
  { id: 'weekly_project', label: 'Weekly project report' },
  { id: 'weekly_quality', label: 'Weekly engineering quality report' },
  { id: 'weekly_qa', label: 'Weekly QA report' },
  { id: 'agent_productivity', label: 'Agent productivity summary' },
  { id: 'release_readiness', label: 'Release readiness report' },
];

function Statements({ title, items }: { title: string; items: Statement[] }) {
  if (!items.length) return null;
  return (
    <Section title={title}>
      <ul className="m-0 flex list-disc flex-col gap-1 pl-5">
        {items.map((s, i) => (
          <li key={i}>
            <span className="wrap-anywhere whitespace-pre-wrap">{s.statement}</span>
            <Evidence refs={s.evidence_refs} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function ReportView({ o }: { o: ReportOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="report">
      <h3 className="m-0 wrap-anywhere">{o.title}</h3>
      <PlainText>{o.summary}</PlainText>
      {o.metrics.length > 0 && (
        <Section title="Metrics">
          <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[0.85rem]">
            {o.metrics.map((m, i) => (
              <div key={i} className="contents">
                <dt className="text-muted">{m.label}</dt>
                <dd className="m-0">{m.value}</dd>
              </div>
            ))}
          </dl>
        </Section>
      )}
      <Statements title="Facts" items={o.facts} />
      <Statements title="History" items={o.history} />
      <Statements title="Recommendations" items={o.recommendations} />
      <Section title="Missing information">
        <TextList items={o.missing_information} empty="None reported." />
      </Section>
      {o.limitations && <PlainText className="text-[0.8rem] text-muted">{o.limitations}</PlainText>}
    </div>
  );
}

function entryKey(e: Pick<ReportScheduleEntry, 'report_type' | 'project_id'>) {
  return `${e.report_type}:${e.project_id ?? ''}`;
}

function ScheduleForm({
  pm,
  schedule,
  projects,
  onSaved,
  onReload,
}: {
  pm: AiPmApi;
  schedule: ReportSchedule;
  projects: ProjectOption[];
  onSaved: (s: ReportSchedule) => void;
  onReload: () => void;
}) {
  const [draft, setDraft] = useState(schedule);
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [newType, setNewType] = useState<ReportType>('daily_summary');
  const [newProject, setNewProject] = useState('');
  const [newCadence, setNewCadence] = useState<'daily' | 'weekly'>('daily');

  const available = schedule.platform_enabled;
  const types = schedule.report_types.length ? schedule.report_types : [];
  const projectName = (id: string | null) =>
    id ? (projects.find((p) => p.project_id === id)?.name ?? id) : 'All projects';
  const typeLabel = (t: ReportType) => types.find((x) => x.report_type === t)?.label ?? labelize(t);
  const scope = types.find((x) => x.report_type === newType)?.scope ?? 'project';
  const canAdd = scope === 'account' || Boolean(newProject);

  const save = async (patch: Partial<ReportSchedule>) => {
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const next = await pm.putReportSchedule({
        enabled: patch.enabled ?? draft.enabled,
        timezone: draft.timezone,
        hour: draft.hour,
        weekday: draft.weekday,
        notify: draft.notify,
        entries: draft.entries,
        version: schedule.version,
      });
      onSaved(next);
      setSaved(true);
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="card flex flex-col gap-3" aria-label="Scheduled reports">
      <div>
        <h2 className="mt-0 mb-1 text-lg">Scheduled reports</h2>
        <p className="m-0 text-muted">
          Off unless you opt in. Each scheduled report is an AI run that counts against your AI budgets; when
          a budget is exhausted the report is skipped and recorded below.
        </p>
      </div>
      {!available && (
        <Notice kind="info">
          Scheduled AI reports are not available on this platform. You can still generate reports on demand.
        </Notice>
      )}
      {available && !schedule.ai_enabled && <Notice kind="warning">AI is disabled for your account.</Notice>}
      {available && schedule.ai_enabled && !schedule.scheduled_ai_enabled && (
        <Notice kind="warning">
          Scheduled AI is disabled in your AI settings: opted-in reports are skipped until an owner enables
          it.
        </Notice>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <strong data-testid="schedule-state">
          {schedule.enabled ? 'Scheduled reports are on' : 'Scheduled reports are off'}
        </strong>
        {schedule.enabled ? (
          <button
            type="button"
            className="btn btn-secondary"
            disabled={saving}
            onClick={() => void save({ enabled: false })}
          >
            Turn off
          </button>
        ) : (
          <button
            type="button"
            className="btn btn-primary"
            disabled={saving || !available || draft.entries.length === 0}
            onClick={() => void save({ enabled: true })}
          >
            Opt in to scheduled reports
          </button>
        )}
      </div>
      <div className="flex flex-wrap gap-3">
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Time zone
          <input
            value={draft.timezone}
            maxLength={64}
            onChange={(e) => setDraft({ ...draft, timezone: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Hour
          <select value={draft.hour} onChange={(e) => setDraft({ ...draft, hour: Number(e.target.value) })}>
            {Array.from({ length: 24 }, (_, h) => (
              <option key={h} value={h}>
                {String(h).padStart(2, '0')}:00
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Weekly reports on
          <select
            value={draft.weekday}
            onChange={(e) => setDraft({ ...draft, weekday: Number(e.target.value) })}
          >
            {WEEKDAYS.map((d, i) => (
              <option key={d} value={i}>
                {d}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 self-end text-[0.85rem]">
          <input
            type="checkbox"
            checked={draft.notify}
            onChange={(e) => setDraft({ ...draft, notify: e.target.checked })}
          />
          Notify me when a report is ready
        </label>
      </div>
      <Section title="Reports">
        {draft.entries.length === 0 ? (
          <p className="m-0 text-muted">No reports selected.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {draft.entries.map((e) => (
              <li
                key={entryKey(e)}
                className="flex flex-wrap items-center gap-2"
                data-testid="schedule-entry"
              >
                <span>
                  {typeLabel(e.report_type)} · {projectName(e.project_id)} · {labelize(e.cadence)}
                </span>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  aria-label={`Remove ${typeLabel(e.report_type)}`}
                  onClick={() =>
                    setDraft({ ...draft, entries: draft.entries.filter((x) => entryKey(x) !== entryKey(e)) })
                  }
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Report
            <select value={newType} onChange={(e) => setNewType(e.target.value as ReportType)}>
              {types.map((t) => (
                <option key={t.report_type} value={t.report_type}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          {scope === 'project' && (
            <label className="flex flex-col gap-1 text-[0.85rem]">
              For project
              <select value={newProject} onChange={(e) => setNewProject(e.target.value)}>
                <option value="">Choose a project</option>
                {projects.map((p) => (
                  <option key={p.project_id} value={p.project_id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Cadence
            <select value={newCadence} onChange={(e) => setNewCadence(e.target.value as 'daily' | 'weekly')}>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
            </select>
          </label>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={!canAdd}
            onClick={() => {
              const entry: ReportScheduleEntry = {
                report_type: newType,
                project_id: scope === 'account' ? null : newProject,
                cadence: newCadence,
              };
              if (draft.entries.some((x) => entryKey(x) === entryKey(entry))) return;
              setDraft({ ...draft, entries: [...draft.entries, entry] });
            }}
          >
            Add report
          </button>
        </div>
      </Section>
      <div>
        <button type="button" className="btn btn-primary" disabled={saving} onClick={() => void save({})}>
          {saving ? 'Saving…' : 'Save schedule'}
        </button>
      </div>
      {saved && <Notice kind="success">Schedule saved.</Notice>}
      <ActionError error={error} onReload={onReload} />
      {schedule.notes.length > 0 && <TextList items={schedule.notes} />}
      <Section title="Recent scheduled runs">
        {schedule.history.length === 0 ? (
          <p className="m-0 text-muted">No scheduled runs yet.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {schedule.history.map((h, i) => (
              <li key={i} className="text-[0.85rem]" data-testid="schedule-history">
                {formatDateTime(h.at)} · {typeLabel(h.report_type)} · {projectName(h.project_id)} ·{' '}
                <strong>{labelize(h.status)}</strong>
                {h.reason ? ` (${labelize(h.reason)})` : ''}
                {h.timezone_fallback
                  ? ` · time zone ${h.timezone_fallback.configured} unavailable, scheduled in ${h.timezone_fallback.used}`
                  : ''}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </section>
  );
}

function SchedulePanel({ pm }: { pm: AiPmApi }) {
  const { projects } = useProjects();
  const state = useLoader((signal) => pm.getReportSchedule(signal), 'pm-report-schedule');
  const schedule = state.data;
  if (state.error && !schedule) return <Notice kind="error">{errorMessage(state.error)}</Notice>;
  if (!schedule) return null;
  return (
    <ScheduleForm
      key={schedule.version}
      pm={pm}
      schedule={schedule}
      projects={projects}
      onSaved={state.setData}
      onReload={state.reload}
    />
  );
}

export default function Reports() {
  useDocumentTitle('AI reports');
  const pm = usePmApi();
  const [reportType, setReportType] = useState<ReportType>('daily_summary');
  return (
    <div className="flex flex-col gap-4">
      <FeaturePage<ReportOutput | PortfolioOutput>
        feature={PM_FEATURES.report}
        title="Reports"
        description="Daily and weekly development, quality, QA, agent productivity and release readiness reports, separating facts from recommendations."
        form={({ disabled, busy, onSubmit }) => (
          <form
            className="flex flex-col gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              onSubmit({ report_type: reportType });
            }}
          >
            <label className="flex flex-col gap-1 text-[0.85rem]">
              Report
              <select value={reportType} onChange={(e) => setReportType(e.target.value as ReportType)}>
                {PROJECT_TYPES.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label}
                  </option>
                ))}
              </select>
            </label>
            <SubmitButton disabled={disabled} busy={busy} label="Generate report" />
          </form>
        )}
        render={(o, run) =>
          run.feature === PM_FEATURES.portfolio ? (
            <PortfolioView o={o as PortfolioOutput} />
          ) : (
            <ReportView o={o as ReportOutput} />
          )
        }
      />
      {pm && <SchedulePanel pm={pm} />}
    </div>
  );
}
