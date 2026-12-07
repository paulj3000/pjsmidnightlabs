import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { AuthProvider } from '../../auth/AuthContext';
import { ExecutionLog } from '../../components/orchestrator/ExecutionLog';
import { ApiProvider } from '../../services/ApiContext';
import type { OrchestratorApi } from '../../services/orchestratorApi';
import { JOB_ID, fakeOrchestratorApi, sampleJobEvent } from '../../test/orchestratorFixtures';
import { fakeApi, signedInMockAuth } from '../../test/utils';

async function renderLog(
  orchestrator: Partial<OrchestratorApi>,
  props: { active?: boolean; attempts?: number; status?: string } = {},
) {
  const api = fakeApi({ orchestrator: fakeOrchestratorApi(orchestrator) });
  const auth = await signedInMockAuth();
  const tree = (p: typeof props) => (
    <MemoryRouter>
      <AuthProvider service={auth}>
        <ApiProvider api={api}>
          <ExecutionLog
            jobId={JOB_ID}
            active={p.active ?? true}
            status={p.status}
            attempts={p.attempts ?? 2}
            pollMs={10}
          />
        </ApiProvider>
      </AuthProvider>
    </MemoryRouter>
  );
  const view = render(tree(props));
  return { api, ...view, update: (p: typeof props) => view.rerender(tree(p)) };
}

describe('Execution log viewer', () => {
  it('polls with the after cursor, appends new events and stops when the log is complete', async () => {
    const listJobEvents = vi
      .fn()
      .mockResolvedValueOnce({
        items: [sampleJobEvent({ seq: 1, message: 'first' })],
        after: 'c1',
        complete: false,
      })
      .mockResolvedValueOnce({ items: [], after: 'c1', complete: false })
      .mockResolvedValueOnce({
        items: [sampleJobEvent({ seq: 2, message: 'second', stream: 'stderr', level: 'error' })],
        after: 'c2',
        complete: true,
      });
    await renderLog({ listJobEvents });
    await waitFor(() => expect(screen.getAllByTestId('log-line')).toHaveLength(2));
    const lines = screen.getAllByTestId('log-line');
    expect(lines[0]).toHaveTextContent('first');
    expect(lines[1]).toHaveTextContent('second');
    expect(lines[1]).toHaveAttribute('data-stream', 'stderr');
    expect(lines[1].className).toMatch(/text-bad/);
    expect(listJobEvents.mock.calls[0][1]).toMatchObject({ after: undefined });
    expect(listJobEvents.mock.calls[1][1]).toMatchObject({ after: 'c1' });
    expect(listJobEvents.mock.calls[2][1]).toMatchObject({ after: 'c1' });
    expect(await screen.findByText('Log complete')).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 60));
    expect(listJobEvents).toHaveBeenCalledTimes(3);
  });

  it('does not poll for a job that is not active', async () => {
    const listJobEvents = vi
      .fn()
      .mockResolvedValue({ items: [sampleJobEvent()], after: 'c1', complete: false });
    await renderLog({ listJobEvents }, { active: false });
    expect(await screen.findAllByTestId('log-line')).toHaveLength(1);
    await new Promise((r) => setTimeout(r, 60));
    expect(listJobEvents).toHaveBeenCalledTimes(1);
  });

  it('fetches again when a job that was never seen active changes status (queued to completed)', async () => {
    const listJobEvents = vi
      .fn()
      .mockResolvedValueOnce({ items: [], complete: false })
      .mockResolvedValueOnce({
        items: [sampleJobEvent({ seq: 1, message: 'job finished: completed' })],
        after: 'c1',
        complete: true,
      });
    const view = await renderLog({ listJobEvents }, { active: false, status: 'queued', attempts: 1 });
    expect(await screen.findByText('No events yet.')).toBeInTheDocument();
    view.update({ active: false, status: 'completed', attempts: 1 });
    expect(await screen.findByText('job finished: completed')).toBeInTheDocument();
    expect(await screen.findByText('Log complete')).toBeInTheDocument();
    expect(listJobEvents).toHaveBeenCalledTimes(2);
  });

  it('restarts from the beginning with server-side filters', async () => {
    const listJobEvents = vi
      .fn()
      .mockResolvedValue({ items: [sampleJobEvent({ message: 'line' })], after: 'c9', complete: true });
    const user = userEvent.setup();
    await renderLog({ listJobEvents });
    await screen.findAllByTestId('log-line');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter by stream' }), 'stderr');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter by severity' }), 'error');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filter by attempt' }), '2');
    await user.type(screen.getByRole('searchbox', { name: 'Search log' }), 'boom');
    await user.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() =>
      expect(listJobEvents).toHaveBeenLastCalledWith(
        JOB_ID,
        expect.objectContaining({
          after: undefined,
          stream: 'stderr',
          level: 'error',
          attempt: '2',
          q: 'boom',
        }),
        expect.anything(),
      ),
    );
    // A fresh read replaces (does not duplicate) the earlier lines.
    await waitFor(() => expect(screen.getAllByTestId('log-line')).toHaveLength(1));
  });

  it('renders markup and structured event data as plain text', async () => {
    const listJobEvents = vi.fn().mockResolvedValue({
      items: [
        sampleJobEvent({
          seq: 1,
          message: '<script>window.__pwned = true</script><img src=x onerror=alert(1)>',
        }),
        sampleJobEvent({
          seq: 2,
          stream: 'event',
          stage: 'tests',
          message: 'Stage changed',
          data: { html: '<b>bold</b>', passed: 12 },
        }),
      ],
      after: 'c2',
      complete: true,
    });
    await renderLog({ listJobEvents });
    const lines = await screen.findAllByTestId('log-line');
    expect(lines[0]).toHaveTextContent('<script>window.__pwned = true</script>');
    expect(lines[0].querySelector('script')).toBeNull();
    expect(lines[0].querySelector('img')).toBeNull();
    expect((window as unknown as { __pwned?: boolean }).__pwned).toBeUndefined();
    expect(within(lines[1]).getByText('tests')).toBeInTheDocument();
    expect(lines[1]).toHaveTextContent('"html": "<b>bold</b>"');
    expect(lines[1].querySelector('b')).toBeNull();
    expect(screen.getByTestId('log-size')).toHaveTextContent(/Showing 2 event/);
  });

  it('opens the presigned download URL in a new tab', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const getJobLogDownload = vi.fn().mockResolvedValue({
      url: 'https://bucket.s3.amazonaws.com/log.txt?sig=1',
      expires_at: '2026-12-05T10:10:00Z',
    });
    const user = userEvent.setup();
    await renderLog({
      listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      getJobLogDownload,
    });
    await user.click(screen.getByRole('button', { name: 'Download' }));
    expect(open).toHaveBeenCalledWith(
      'https://bucket.s3.amazonaws.com/log.txt?sig=1',
      '_blank',
      'noopener,noreferrer',
    );
    open.mockRestore();
  });

  it('refuses a non-https download link', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const user = userEvent.setup();
    await renderLog({
      listJobEvents: vi.fn().mockResolvedValue({ items: [], after: null, complete: true }),
      getJobLogDownload: vi.fn().mockResolvedValue({ url: 'javascript:alert(1)', expires_at: '' }),
    });
    await user.click(screen.getByRole('button', { name: 'Download' }));
    expect(await screen.findByText(/Download failed/)).toBeInTheDocument();
    expect(open).not.toHaveBeenCalled();
    open.mockRestore();
  });
});
