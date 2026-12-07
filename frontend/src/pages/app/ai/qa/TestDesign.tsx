/**
 * AI test plan and test case generation (§28). The AI drafts a plan and cases from requirements and existing QA
 * records; approving the recommendation creates DRAFT cases (tagged ai-generated / needs-review) and a draft plan.
 * Nothing is executed and no result is recorded.
 */
import { useState } from 'react';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { QA_FEATURES, type TestCasesOutput, type TestPlanOutput } from '../../../../types/aiQa';
import { FeaturePage, SubmitButton } from '../pm/FeaturePage';
import { PlainText, Section, TextList } from '../pm/pmKit';
import { CaseRefList, DraftCaseList, Field, Missing, NeverPassedNote, splitList } from './qaKit';

export function TestPlanView({ o }: { o: TestPlanOutput }) {
  return (
    <div className="flex flex-col gap-3" data-testid="test-plan">
      <PlainText>{o.summary}</PlainText>
      <Section title={`Draft plan: ${o.plan.name}`}>
        <PlainText>{o.plan.scope}</PlainText>
        <TextList items={o.plan.objectives} />
        {o.plan.out_of_scope.length > 0 && (
          <div className="text-[0.85rem]">
            <strong>Out of scope:</strong> {o.plan.out_of_scope.join('; ')}
          </div>
        )}
        {o.plan.environments.length > 0 && (
          <div className="text-[0.85rem]">
            <strong>Environments:</strong> {o.plan.environments.join(', ')}
          </div>
        )}
        <TextList items={o.plan.acceptance_criteria} />
      </Section>
      <DraftCaseList title="Proposed test cases" cases={o.test_cases} />
      {o.automated_test_recommendations.length > 0 && (
        <Section title="Automated test recommendations">
          <ul className="m-0 flex flex-col gap-1 pl-5 text-[0.85rem]">
            {o.automated_test_recommendations.map((a, i) => (
              <li key={i}>
                {a.title} ({a.level}) — {a.reason}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <CaseRefList title="Existing cases to rerun" items={o.regression_cases} />
      <Missing items={o.missing_information} />
      {o.limitations && <PlainText className="text-[0.85rem] text-muted">{o.limitations}</PlainText>}
      <NeverPassedNote />
    </div>
  );
}

export function TestPlanPage() {
  useDocumentTitle('AI test plan');
  const [objective, setObjective] = useState('');
  const [scope, setScope] = useState('');
  const [release, setRelease] = useState('');
  const [requirements, setRequirements] = useState('');
  const valid = objective.trim().length >= 5;
  return (
    <FeaturePage<TestPlanOutput>
      feature={QA_FEATURES.plan}
      title="Test plan generation"
      description="Drafts a test plan and test cases from your objective, requirements and existing QA records. Approving the recommendation creates a draft plan and draft cases for review."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid) return;
            const ids = splitList(requirements);
            onSubmit({
              objective: objective.trim(),
              ...(scope.trim() ? { scope: scope.trim() } : {}),
              ...(release.trim() ? { release: release.trim() } : {}),
              ...(ids.length ? { requirement_ids: ids } : {}),
            });
          }}
        >
          <Field label="Objective">
            <textarea
              rows={3}
              maxLength={2000}
              value={objective}
              onChange={(e) => setObjective(e.target.value)}
            />
          </Field>
          <Field label="Scope (optional)">
            <textarea rows={2} maxLength={2000} value={scope} onChange={(e) => setScope(e.target.value)} />
          </Field>
          <Field label="Release (optional)">
            <input maxLength={100} value={release} onChange={(e) => setRelease(e.target.value)} />
          </Field>
          <Field label="Requirement ids (optional, comma separated)">
            <input value={requirements} onChange={(e) => setRequirements(e.target.value)} />
          </Field>
          <SubmitButton disabled={disabled || !valid} busy={busy} label="Draft test plan" />
        </form>
      )}
      render={(o) => <TestPlanView o={o} />}
    />
  );
}

export function TestCasesPage() {
  useDocumentTitle('AI test cases');
  const [requirementId, setRequirementId] = useState('');
  const [description, setDescription] = useState('');
  const valid = requirementId.trim().length > 0 || description.trim().length >= 10;
  return (
    <FeaturePage<TestCasesOutput>
      feature={QA_FEATURES.cases}
      title="Test case generation"
      description="Drafts test cases for one requirement or a feature description. Cases that duplicate existing ones are flagged and never created twice."
      form={({ disabled, busy, onSubmit }) => (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!valid) return;
            onSubmit({
              ...(requirementId.trim() ? { requirement_id: requirementId.trim() } : {}),
              ...(description.trim() ? { feature_description: description.trim() } : {}),
            });
          }}
        >
          <Field label="Requirement id">
            <input maxLength={40} value={requirementId} onChange={(e) => setRequirementId(e.target.value)} />
          </Field>
          <Field label="Or feature description">
            <textarea
              rows={4}
              maxLength={4000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </Field>
          <SubmitButton disabled={disabled || !valid} busy={busy} label="Draft test cases" />
        </form>
      )}
      render={(o) => (
        <div className="flex flex-col gap-3" data-testid="test-cases">
          <PlainText>{o.summary}</PlainText>
          <DraftCaseList title="Proposed test cases" cases={o.test_cases} />
          <Missing items={o.missing_information} />
          {o.limitations && <PlainText className="text-[0.85rem] text-muted">{o.limitations}</PlainText>}
          <NeverPassedNote />
        </div>
      )}
    />
  );
}
