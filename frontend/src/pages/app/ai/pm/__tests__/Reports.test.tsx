import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  fakeAiApi,
  portfolioOutput,
  reportOutput,
  sampleRun,
  sampleSchedule,
} from '../../../../../test/aiPmFixtures';
import { PROJECT_ID } from '../../../../../test/platformFixtures';
import { expectNoInjectedMarkup, renderPm } from './helpers';

describe('AI PM: reports', () => {
  it('generates an on-demand report and renders it as text', async () => {
    const run = sampleRun('pm.report', reportOutput());
    const ai = fakeAiApi({ startRun: vi.fn().mockResolvedValue(run) });
    const user = userEvent.setup();
    await renderPm(`/ai/pm/reports?project=${PROJECT_ID}`, ai);
    await user.selectOptions(await screen.findByLabelText('Report'), 'weekly_qa');
    await user.click(screen.getByRole('button', { name: 'Generate report' }));
    expect(ai.pm.startRun).toHaveBeenCalledWith('pm.report', { report_type: 'weekly_qa' }, PROJECT_ID);
    const view = await screen.findByTestId('report');
    expect(within(view).getByText('3 tasks open')).toBeInTheDocument();
    expectNoInjectedMarkup();
  });

  it('opens a scheduled executive report from a notification link', async () => {
    const run = sampleRun('pm.portfolio', portfolioOutput(), { trigger: 'scheduled', project_id: null });
    await renderPm('/ai/pm/reports?run=airun_01', fakeAiApi({ getRun: vi.fn().mockResolvedValue(run) }));
    expect(await screen.findByTestId('portfolio')).toBeInTheDocument();
    expect(screen.getByTestId('run-view')).toHaveTextContent('Scheduled');
  });

  it('opts in to a schedule with one report and the current version', async () => {
    const ai = fakeAiApi({
      putReportSchedule: vi.fn().mockResolvedValue(
        sampleSchedule({
          enabled: true,
          version: 1,
          entries: [{ report_type: 'daily_summary', project_id: PROJECT_ID, cadence: 'daily' }],
        }),
      ),
    });
    const user = userEvent.setup();
    await renderPm('/ai/pm/reports', ai);
    const panel = await screen.findByRole('region', { name: 'Scheduled reports' });
    expect(within(panel).getByTestId('schedule-state')).toHaveTextContent('Scheduled reports are off');
    const optIn = within(panel).getByRole('button', { name: 'Opt in to scheduled reports' });
    expect(optIn).toBeDisabled();
    await user.selectOptions(within(panel).getByLabelText('For project'), PROJECT_ID);
    await user.click(within(panel).getByRole('button', { name: 'Add report' }));
    expect(within(panel).getAllByTestId('schedule-entry')).toHaveLength(1);
    await user.click(optIn);
    expect(ai.pm.putReportSchedule).toHaveBeenCalledWith({
      enabled: true,
      timezone: 'UTC',
      hour: 7,
      weekday: 0,
      notify: true,
      entries: [{ report_type: 'daily_summary', project_id: PROJECT_ID, cadence: 'daily' }],
      version: 0,
    });
    expect(
      await within(await screen.findByRole('region', { name: 'Scheduled reports' })).findByText(
        'Scheduled reports are on',
      ),
    ).toBeInTheDocument();
  });

  it('explains when the platform has scheduled reports off and lists skipped runs', async () => {
    const ai = fakeAiApi({
      getReportSchedule: vi.fn().mockResolvedValue(
        sampleSchedule({
          platform_enabled: false,
          history: [
            {
              period: '2026-12-07',
              report_type: 'daily_summary',
              project_id: PROJECT_ID,
              status: 'skipped',
              reason: 'budget_exhausted',
              run_id: null,
              at: '2026-12-07T07:00:00Z',
            },
          ],
        }),
      ),
    });
    await renderPm('/ai/pm/reports', ai);
    const panel = await screen.findByRole('region', { name: 'Scheduled reports' });
    expect(within(panel).getByText(/not available on this platform/)).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Opt in to scheduled reports' })).toBeDisabled();
    expect(within(panel).getByTestId('schedule-history')).toHaveTextContent('Skipped (Budget exhausted)');
    expect(within(panel).getByTestId('schedule-history')).not.toHaveTextContent('time zone');
  });

  it('shows when a scheduled run fell back to UTC because its time zone was unavailable', async () => {
    const ai = fakeAiApi({
      getReportSchedule: vi.fn().mockResolvedValue(
        sampleSchedule({
          history: [
            {
              period: '2026-12-07',
              report_type: 'daily_summary',
              project_id: PROJECT_ID,
              status: 'enqueued',
              reason: null,
              run_id: 'airun_01',
              at: '2026-12-07T08:00:00Z',
              timezone_fallback: { configured: 'Europe/Berlin', used: 'UTC' },
            },
          ],
        }),
      ),
    });
    await renderPm('/ai/pm/reports', ai);
    const panel = await screen.findByRole('region', { name: 'Scheduled reports' });
    expect(await within(panel).findByTestId('schedule-history')).toHaveTextContent(
      'time zone Europe/Berlin unavailable, scheduled in UTC',
    );
  });
});
