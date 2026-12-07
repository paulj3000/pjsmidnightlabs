import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { QaApi } from '../../services/qaApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import {
  CASE_ID,
  COMMIT_SHA,
  PLAN_ID,
  RC_ID,
  REC_ID,
  REPORT_ID,
  fakeQaApi,
  qaPage,
  sampleAssessment,
  sampleAutomatedResult,
  sampleAutomatedSummaryEntry,
  sampleGateResult,
  sampleQaSettings,
  sampleRecommendation,
  sampleRelease,
  sampleReleaseDetail,
  sampleReport,
  sampleReportDetail,
} from '../../test/qaFixtures';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

function apiWith(qa: Partial<QaApi>) {
  return fakeApi({ qa: fakeQaApi(qa) });
}

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe('Automated tests', () => {
  it('separates the CI workflow conclusion from the computed outcome and shows "—" for no tests', async () => {
    const noTests = sampleReport({
      outcome: 'no_tests',
      pass_rate: null,
      workflow_conclusion: 'success',
      totals: { total: 0, passed: 0, failed: 0, skipped: 0, errors: 0 },
    });
    const api = apiWith({
      getAutomatedSummary: vi
        .fn()
        .mockResolvedValue([sampleAutomatedSummaryEntry({ latest: noTests, trend: [] })]),
      listAutomatedReports: vi.fn().mockResolvedValue(qaPage([noTests])),
    });
    renderApp(`/qa/automated?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(
      await screen.findByText(
        /A green CI workflow is not the same as passing tests: outcome is computed from the individual test results; the workflow conclusion is shown separately\./,
      ),
    ).toBeInTheDocument();
    const row = await screen.findByTestId('suite-row');
    expect(within(row).getByTestId('suite-pass-rate')).toHaveTextContent('—');
    expect(within(row).getByText('No tests')).toBeInTheDocument();
    expect(within(row).getByText('Success')).toBeInTheDocument();
    expect(screen.getByTestId('ingestion-endpoint')).toHaveTextContent('/v1/qa/reports');
    expect(screen.getByRole('link', { name: /automated reporting guide/ })).toHaveAttribute(
      'href',
      '/docs/qa-automated',
    );
  });

  it('shows a report with notices, labelled workflow conclusion and filtered results as text', async () => {
    const user = userEvent.setup();
    const listAutomatedResults = vi
      .fn()
      .mockResolvedValue(
        qaPage([sampleAutomatedResult({ message: '<b>AssertionError</b>: expected 200' })], 'c2'),
      );
    const api = apiWith({
      getAutomatedReport: vi.fn().mockResolvedValue(
        sampleReportDetail({
          totals_mismatch: true,
          results_truncated: true,
          workflow_conclusion: 'success',
          build_url: 'javascript:alert(1)',
        }),
      ),
      listAutomatedResults,
    });
    renderApp(`/qa/automated/${REPORT_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/totals sent with this report disagreed/)).toBeInTheDocument();
    expect(screen.getByText(/only the first results are listed/)).toBeInTheDocument();
    expect(screen.getByText('CI workflow conclusion')).toBeInTheDocument();
    expect(screen.getByText(/not used as test results/)).toBeInTheDocument();
    // Non-https build URLs are not linked.
    expect(screen.queryByRole('link', { name: /512/ })).toBeNull();
    const item = await screen.findByTestId('result-item');
    expect(within(item).getByText('<b>AssertionError</b>: expected 200').tagName).toBe('PRE');
    await user.selectOptions(screen.getByLabelText('Filter by result status'), 'failed');
    await waitFor(() =>
      expect(listAutomatedResults).toHaveBeenLastCalledWith(
        PROJECT_ID,
        REPORT_ID,
        expect.objectContaining({ status: 'failed' }),
        expect.anything(),
      ),
    );
  });
});

describe('Regression', () => {
  it('warns about incomplete coverage and approves a subset of cases into a plan', async () => {
    const user = userEvent.setup();
    const rec = sampleRecommendation({
      coverage_complete: false,
      changed_files_source: 'none',
      explanation: ['GitHub changed files were unavailable for acme/app#42', 'No manual file list was given'],
      cases: [
        ...sampleRecommendation().cases,
        {
          case_id: 'cas_ffffffffffffffffffffffffffffffff',
          title: 'Password reset works',
          test_type: 'functional',
          priority: 'medium',
          reasons: ['Tag "auth" of rule "Auth changes"'],
        },
      ],
    });
    const decideRecommendation = vi
      .fn()
      .mockResolvedValue({ ...rec, status: 'approved', plan_id: PLAN_ID, decided_by: 'owner@example.com' });
    const api = apiWith({
      listRecommendations: vi.fn().mockResolvedValue(qaPage([rec])),
      getRecommendation: vi.fn().mockResolvedValue(rec),
      decideRecommendation,
    });
    renderApp(`/qa/regression?project=${PROJECT_ID}&rec=${REC_ID}`, { auth: await signedInMockAuth(), api });
    expect((await screen.findAllByText(/rule-based and explainable; no AI is used/)).length).toBeGreaterThan(
      0,
    );
    const warning = await screen.findByTestId('coverage-warning');
    expect(warning).toHaveTextContent(/Coverage could not be fully determined/);
    expect(screen.getByText('GitHub changed files were unavailable for acme/app#42')).toBeInTheDocument();
    expect(screen.getByText('Tag "auth" of rule "Auth changes"')).toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: 'Include Password reset works' }));
    await user.type(screen.getByLabelText('Plan name (optional)'), 'PR 42 regression');
    await user.click(screen.getByRole('button', { name: /Approve and create plan \(1 cases\)/ }));
    expect(decideRecommendation).toHaveBeenCalledWith(PROJECT_ID, REC_ID, {
      decision: 'approve',
      case_ids: [CASE_ID],
      plan_name: 'PR 42 regression',
    });
    expect(await screen.findByRole('link', { name: 'Open the regression plan' })).toHaveAttribute(
      'href',
      `/qa/plans/${PLAN_ID}?project=${PROJECT_ID}`,
    );
  });

  it('creates a rule with file patterns and cases', async () => {
    const user = userEvent.setup();
    const createRegressionRule = vi.fn().mockResolvedValue({});
    const api = apiWith({
      listRegressionRules: vi.fn().mockResolvedValue([]),
      listCases: vi.fn().mockResolvedValue(qaPage([{ case_id: CASE_ID, title: 'User can sign in' }])),
      createRegressionRule,
    });
    renderApp(`/qa/regression?project=${PROJECT_ID}&tab=rules`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'New rule' }));
    await user.type(screen.getByLabelText('Rule name'), 'Auth');
    await user.type(screen.getByLabelText('File patterns'), 'frontend/src/auth/**{enter}backend/auth/*.py');
    await user.click(await screen.findByRole('checkbox', { name: 'User can sign in' }));
    await user.click(screen.getByRole('button', { name: 'Create rule' }));
    expect(createRegressionRule).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({
        name: 'Auth',
        file_patterns: ['frontend/src/auth/**', 'backend/auth/*.py'],
        case_ids: [CASE_ID],
        enabled: true,
      }),
    );
  });
});

describe('Release readiness', () => {
  it('never shows unknown gates as passed and enables approval only when ready', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const assessment = sampleAssessment({
      status: 'ready_for_approval',
      results: [
        sampleGateResult({
          gate_id: 'g1',
          result: 'passed',
          label: 'Manual plans pass',
          summary: 'All cases passed',
        }),
        sampleGateResult({
          gate_id: 'g2',
          type: 'github_checks',
          label: 'GitHub checks',
          required: false,
          result: 'unknown',
          summary: 'No check runs recorded for these commits',
          details: [],
        }),
      ],
    });
    const getRelease = vi
      .fn()
      .mockResolvedValueOnce(sampleReleaseDetail({ latest_assessment: undefined }))
      .mockResolvedValue(
        sampleReleaseDetail({ status: 'ready_for_approval', latest_assessment: assessment }),
      );
    const decideRelease = vi.fn().mockResolvedValue({});
    const api = apiWith({
      getRelease,
      listAssessments: vi.fn().mockResolvedValue([]),
      assessRelease: vi.fn().mockResolvedValue(assessment),
      decideRelease,
    });
    renderApp(`/qa/readiness/${RC_ID}?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    expect(await screen.findByRole('button', { name: 'Approve release' })).toBeDisabled();
    expect(
      screen.getAllByText(/Approval records a decision only. Nothing is deployed or merged./).length,
    ).toBeGreaterThan(0);

    await user.click(screen.getByRole('button', { name: 'Run assessment' }));
    const results = await screen.findAllByTestId('gate-result');
    const unknown = results.find((r) => r.dataset.result === 'unknown')!;
    expect(within(unknown).getByText('Unknown')).toBeInTheDocument();
    expect(within(unknown).queryByText('Passed')).toBeNull();
    expect(
      within(unknown).getByText(
        'Unknown means Midnight Labs has no evidence for this gate on these commits.',
      ),
    ).toBeInTheDocument();

    const approve = screen.getByRole('button', { name: 'Approve release' });
    await waitFor(() => expect(approve).toBeEnabled());
    await user.type(screen.getByLabelText('Decision notes'), 'Ship it');
    await user.click(approve);
    expect(decideRelease).toHaveBeenCalledWith(PROJECT_ID, RC_ID, { decision: 'approve', notes: 'Ship it' });
  });

  it('creates a release candidate with default gates and validated full SHAs', async () => {
    const user = userEvent.setup();
    const createRelease = vi.fn().mockResolvedValue(sampleRelease());
    const api = apiWith({
      listReleases: vi.fn().mockResolvedValue(qaPage([])),
      getSettings: vi.fn().mockResolvedValue(sampleQaSettings()),
      createRelease,
      getRelease: vi.fn().mockReturnValue(new Promise(() => undefined)),
      listAssessments: vi.fn().mockResolvedValue([]),
    });
    renderApp(`/qa/readiness?project=${PROJECT_ID}`, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'New release candidate' }));
    expect(await screen.findByLabelText('Gate 1 label')).toHaveValue('Manual plans pass');
    await user.type(screen.getByLabelText('Name'), 'Release 2.0');
    await user.type(screen.getByLabelText('Repository 1'), 'acme/app');
    await user.type(screen.getByLabelText('Commit SHA 1'), 'abc1234');
    expect(screen.getByText(/full 40 hexadecimal characters/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create release candidate' })).toBeDisabled();
    await user.clear(screen.getByLabelText('Commit SHA 1'));
    await user.type(screen.getByLabelText('Commit SHA 1'), COMMIT_SHA);
    await user.click(screen.getByRole('button', { name: 'Create release candidate' }));
    expect(createRelease).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({
        name: 'Release 2.0',
        commits: [{ repository: 'acme/app', commit_sha: COMMIT_SHA }],
        gates: [
          expect.objectContaining({
            gate_id: 'gat_manual',
            type: 'manual_plans',
            config: { plan_ids: [PLAN_ID] },
          }),
        ],
      }),
    );
  });
});
