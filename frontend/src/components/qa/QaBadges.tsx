/**
 * Status badges for the QA Manager. Labels come from utils/qaLabels; values are always rendered
 * as text.
 */
import type { ReactNode } from 'react';
import type {
  DefectSeverity,
  DefectStatus,
  GateResult,
  PlanStatus,
  QaPriority,
  ReadinessStatus,
  ReportOutcome,
  RunStatus,
  TestResult,
  TestType,
} from '../../types/qa';
import {
  DEFECT_STATUS_LABELS,
  DEFECT_STATUS_TONES,
  GATE_RESULT_LABELS,
  GATE_RESULT_TONES,
  OUTCOME_LABELS,
  OUTCOME_TONES,
  PLAN_STATUS_LABELS,
  PLAN_STATUS_TONES,
  PRIORITY_LABELS,
  PRIORITY_TONES,
  READINESS_LABELS,
  READINESS_TONES,
  RESULT_LABELS,
  RESULT_TONES,
  RUN_STATUS_LABELS,
  RUN_STATUS_TONES,
  SEVERITY_LABELS,
  SEVERITY_TONES,
  TEST_TYPE_LABELS,
  type QaTone,
} from '../../utils/qaLabels';

function QaBadge({ tone, children, title }: { tone: QaTone; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

export function PlanStatusBadge({ status }: { status: PlanStatus }) {
  return (
    <QaBadge tone={PLAN_STATUS_TONES[status] ?? 'neutral'} title="Plan status">
      {PLAN_STATUS_LABELS[status] ?? status}
    </QaBadge>
  );
}

export function ResultBadge({ result }: { result: TestResult | null | undefined }) {
  const value = result ?? 'not_run';
  return (
    <QaBadge tone={RESULT_TONES[value] ?? 'neutral'} title="Test result">
      {RESULT_LABELS[value] ?? value}
    </QaBadge>
  );
}

export function RunStatusBadge({ status }: { status: RunStatus }) {
  return (
    <QaBadge tone={RUN_STATUS_TONES[status] ?? 'neutral'} title="Run status">
      {RUN_STATUS_LABELS[status] ?? status}
    </QaBadge>
  );
}

export function DefectStatusBadge({ status }: { status: DefectStatus }) {
  return (
    <QaBadge tone={DEFECT_STATUS_TONES[status] ?? 'neutral'} title="Defect status">
      {DEFECT_STATUS_LABELS[status] ?? status}
    </QaBadge>
  );
}

export function SeverityBadge({ severity }: { severity: DefectSeverity }) {
  return (
    <QaBadge tone={SEVERITY_TONES[severity] ?? 'neutral'} title="Severity">
      {SEVERITY_LABELS[severity] ?? severity}
    </QaBadge>
  );
}

export function PriorityBadge({ priority }: { priority: QaPriority }) {
  return (
    <QaBadge tone={PRIORITY_TONES[priority] ?? 'neutral'} title="Priority">
      {PRIORITY_LABELS[priority] ?? priority}
    </QaBadge>
  );
}

export function ReadinessBadge({ status }: { status: ReadinessStatus }) {
  return (
    <QaBadge tone={READINESS_TONES[status] ?? 'neutral'} title="Release readiness">
      {READINESS_LABELS[status] ?? status}
    </QaBadge>
  );
}

export function GateResultBadge({ result }: { result: GateResult }) {
  return (
    <QaBadge tone={GATE_RESULT_TONES[result] ?? 'neutral'} title="Gate result">
      {GATE_RESULT_LABELS[result] ?? result}
    </QaBadge>
  );
}

export function OutcomeBadge({ outcome }: { outcome: ReportOutcome }) {
  return (
    <QaBadge tone={OUTCOME_TONES[outcome] ?? 'neutral'} title="Test outcome">
      {OUTCOME_LABELS[outcome] ?? outcome}
    </QaBadge>
  );
}

export function TestTypeLabel({ type }: { type: TestType }) {
  return <span className="badge badge-neutral">{TEST_TYPE_LABELS[type] ?? type}</span>;
}
