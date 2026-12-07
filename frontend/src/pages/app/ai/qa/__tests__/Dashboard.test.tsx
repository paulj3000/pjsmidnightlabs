import { screen, within } from '@testing-library/react';
import { fakeQaAiApi, sampleQaDashboard } from '../../../../../test/aiQaFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { expectNoInjectedMarkup, renderPm } from '../../pm/__tests__/helpers';

describe('AI QA: dashboard', () => {
  it('keeps measured facts apart from labelled AI findings', async () => {
    const ai = fakeQaAiApi();
    await renderPm(`/ai/qa?project=${PROJECT_ID}`, ai);
    expect(await screen.findByRole('heading', { level: 1, name: 'AI QA Manager' })).toBeInTheDocument();
    const measured = await screen.findByTestId('measured');
    expect(ai.qa.getDashboard).toHaveBeenCalledWith(PROJECT_ID, expect.anything());
    expect(within(measured).getByText(/Not produced by AI/)).toBeInTheDocument();
    expect(within(measured).getByText('Login works')).toBeInTheDocument();
    expect(within(measured).getByRole('link', { name: 'DEF-1' })).toHaveAttribute(
      'href',
      '/qa/defects/def_1',
    );
    expect(within(measured).getByRole('link', { name: 'backend' })).toHaveAttribute(
      'href',
      '/qa/automated/aqr_1',
    );
    expect(within(measured).queryByTestId('simulated')).toBeNull();

    const findings = screen.getByTestId('ai-findings');
    expect(within(findings).getByText(/Not verified defects or test results/)).toBeInTheDocument();
    const rec = within(findings).getByRole('link', { name: 'Add case: expired card' });
    expect(rec).toHaveAttribute('href', '/ai/recommendations/airec_t1');
    expect(within(findings).getAllByTestId('simulated')).toHaveLength(2);
    expect(within(findings).getByRole('link', { name: 'Coverage' })).toHaveAttribute(
      'href',
      `/ai/qa/coverage?project=${PROJECT_ID}&run=airun_q1`,
    );
    expect(within(findings).getByText(/Code Review dashboard/)).toBeInTheDocument();
    expect(screen.getByTestId('never-passed')).toHaveTextContent(/never records a test as passed/);
    expectNoInjectedMarkup();
  });

  it('asks for a project before loading', async () => {
    const ai = fakeQaAiApi();
    await renderPm('/ai/qa', ai);
    expect(await screen.findByText(/summarises one project at a time/)).toBeInTheDocument();
    expect(ai.qa.getDashboard).not.toHaveBeenCalled();
  });

  it('shows an error when the project is not found', async () => {
    const ai = fakeQaAiApi({ getDashboard: vi.fn().mockRejectedValue(new Error('Project not found')) });
    await renderPm(`/ai/qa?project=${PROJECT_ID}`, ai);
    expect(await screen.findByText('Project not found')).toBeInTheDocument();
  });

  it('shows no Simulated label for real-provider findings', async () => {
    const dash = sampleQaDashboard();
    dash.ai.recommended_tests[0] = { ...dash.ai.recommended_tests[0], simulated: false, label: null };
    dash.ai.recent_analyses = [];
    await renderPm(
      `/ai/qa?project=${PROJECT_ID}`,
      fakeQaAiApi({ getDashboard: vi.fn().mockResolvedValue(dash) }),
    );
    await screen.findByTestId('ai-findings');
    expect(screen.queryByTestId('simulated')).toBeNull();
  });

  it('shows a not-configured state without an AI API', async () => {
    await renderPm('/ai/qa', undefined);
    expect(await screen.findByText('AI is not configured for this site')).toBeInTheDocument();
  });

  it('is linked from the AI section navigation', async () => {
    await renderPm('/ai/qa', fakeQaAiApi());
    const links = await screen.findAllByRole('link', { name: /QA Manager/ });
    expect(links.some((l) => l.getAttribute('href') === '/ai/qa')).toBe(true);
  });
});
