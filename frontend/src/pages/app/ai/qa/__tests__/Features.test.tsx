import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  coverageOutput,
  defectOutput,
  failureOutput,
  fakeQaAiApi,
  managerOutput,
  manualOutput,
  regressionOutput,
  sampleRun,
  testCasesOutput,
  testPlanOutput,
  visualOutput,
} from '../../../../../test/aiQaFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { expectNoInjectedMarkup, renderPm } from '../../pm/__tests__/helpers';

const CASES = [
  ['manager', 'qa.manager_report', managerOutput(), 'qa-manager-report'],
  ['plan', 'qa.test_plan', testPlanOutput(), 'test-plan'],
  ['cases', 'qa.test_cases', testCasesOutput(), 'test-cases'],
  ['manual', 'qa.manual_assistant', manualOutput(), 'manual-assistant'],
  ['visual', 'qa.visual_review', visualOutput(), 'visual-review'],
  ['regression', 'qa.regression', regressionOutput(), 'regression'],
  ['coverage', 'qa.coverage', coverageOutput(), 'coverage'],
  ['defects', 'qa.defect_analysis', defectOutput(), 'defect-analysis'],
  ['failures', 'qa.failure_analysis', failureOutput(), 'failure-analysis'],
] as const;

async function openRun(path: string, feature: string, output: unknown) {
  const run = sampleRun(feature, output);
  const ai = fakeQaAiApi({}, { getRun: vi.fn().mockResolvedValue(run) });
  await renderPm(`/ai/qa/${path}?project=${PROJECT_ID}&run=airun_01`, ai);
  return ai;
}

describe('AI QA: analysis pages', () => {
  it.each(CASES)(
    '%s renders AI text as plain text with the Simulated label',
    async (path, feature, output, id) => {
      await openRun(path, feature, output);
      const view = await screen.findByTestId(id);
      expect(within(view).getByTestId('never-passed')).toBeInTheDocument();
      expect(screen.getAllByTestId('simulated').length).toBeGreaterThan(0);
      expect(within(view).queryByText(/^passed$/i)).toBeNull();
      expectNoInjectedMarkup();
    },
  );

  it('labels AI test cases as unexecuted drafts and flags duplicates', async () => {
    await openRun('plan', 'qa.test_plan', testPlanOutput());
    const view = await screen.findByTestId('test-plan');
    expect(within(view).getAllByTestId('ai-case')).toHaveLength(2);
    expect(within(view).getAllByTestId('draft')[0]).toHaveTextContent('Draft · not executed');
    expect(within(view).getByTestId('duplicate')).toHaveTextContent('qa_case:tc_1');
  });

  it('separates observations from inferred causes in visual QA', async () => {
    await openRun('visual', 'qa.visual_review', visualOutput());
    const kinds = (await screen.findAllByTestId('observation-kind')).map((k) => k.textContent);
    expect(kinds).toEqual(['Observation', 'Inferred cause (unverified)']);
  });

  it('labels measured and inferred coverage gaps', async () => {
    await openRun('coverage', 'qa.coverage', coverageOutput());
    const basis = (await screen.findAllByTestId('gap-basis')).map((k) => k.textContent);
    expect(basis).toEqual(['Measured', 'Inferred by AI']);
    expect(screen.getByTestId('measured-coverage')).toHaveTextContent('62.5%');
  });

  it('shows defect causes only as hypotheses and regression as never exhaustive', async () => {
    await openRun('defects', 'qa.defect_analysis', defectOutput());
    expect(await screen.findByRole('region', { name: 'Hypotheses (unverified)' })).toBeInTheDocument();
    expect(screen.getAllByTestId('proposed-task')[0]).toHaveTextContent('Proposed — needs approval');
  });

  it('states that regression coverage is never exhaustive', async () => {
    await openRun('regression', 'qa.regression', regressionOutput());
    expect(await screen.findByTestId('coverage-statement')).toHaveTextContent('never exhaustive');
  });

  it('starts a test case run with the requirement id', async () => {
    const user = userEvent.setup();
    const run = sampleRun('qa.test_cases', testCasesOutput());
    const ai = fakeQaAiApi(
      {},
      { startRun: vi.fn().mockResolvedValue(run), getRun: vi.fn().mockResolvedValue(run) },
    );
    await renderPm(`/ai/qa/cases?project=${PROJECT_ID}`, ai);
    await user.type(await screen.findByLabelText('Requirement id'), 'req_1');
    await user.click(screen.getByRole('button', { name: 'Draft test cases' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith('qa.test_cases', { requirement_id: 'req_1' }, PROJECT_ID);
  });

  it('starts a failure analysis from a report id', async () => {
    const user = userEvent.setup();
    const run = sampleRun('qa.failure_analysis', failureOutput());
    const ai = fakeQaAiApi(
      {},
      { startRun: vi.fn().mockResolvedValue(run), getRun: vi.fn().mockResolvedValue(run) },
    );
    await renderPm(`/ai/qa/failures?project=${PROJECT_ID}`, ai);
    await user.type(await screen.findByLabelText('Automated report id'), 'aqr_1');
    await user.click(screen.getByRole('button', { name: 'Analyse failures' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith('qa.failure_analysis', { report_id: 'aqr_1' }, PROJECT_ID);
  });
});
