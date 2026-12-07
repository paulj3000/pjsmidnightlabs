import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { QaApi } from '../../services/qaApi';
import { PROJECT_ID } from '../../test/platformFixtures';
import {
  CASE_ID,
  DEFECT_ID,
  EVIDENCE_ID,
  RUN_ID,
  fakeQaApi,
  qaPage,
  sampleDefect,
  sampleDefectDetail,
  sampleEvidence,
  sampleExecutionSummary,
  sampleRun,
  sampleRunDetail,
} from '../../test/qaFixtures';
import { checkEvidenceFile } from '../../utils/evidenceUpload';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const DETAIL_PATH = `/qa/defects/${DEFECT_ID}?project=${PROJECT_ID}`;

function detailApi(qa: Partial<QaApi> = {}) {
  return fakeApi({
    qa: fakeQaApi({
      getDefect: vi.fn().mockResolvedValue(sampleDefectDetail()),
      getDefectGitHub: vi.fn().mockResolvedValue({
        repository_tracked: true,
        links: [
          {
            kind: 'pull_request',
            label: 'acme/app#7',
            url: 'https://github.com/acme/app/pull/7',
            state: 'merged',
          },
        ],
        possible_retest_ready: true,
        signals: ['Linked pull request acme/app#7 was merged'],
        notes: ['Check runs on the fix commit are not available'],
      }),
      listEvidence: vi.fn().mockResolvedValue(qaPage([])),
      ...qa,
    }),
  });
}

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('Defect list', () => {
  it('lists defects and passes multi-status and open filters', async () => {
    const user = userEvent.setup();
    const listDefects = vi.fn().mockResolvedValue(qaPage([sampleDefect()]));
    renderApp(`/qa/defects?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({ qa: fakeQaApi({ listDefects }) }),
    });
    expect(await screen.findAllByTestId('defect-row')).toHaveLength(1);
    await user.click(screen.getByText('Status and severity filters'));
    await user.click(screen.getByRole('checkbox', { name: 'Open' }));
    await user.click(screen.getByRole('checkbox', { name: 'Reopened' }));
    await user.click(screen.getByRole('checkbox', { name: 'Open only' }));
    await waitFor(() =>
      expect(listDefects).toHaveBeenLastCalledWith(
        PROJECT_ID,
        expect.objectContaining({ status: 'open,reopened', open: 'true' }),
        expect.anything(),
      ),
    );
  });

  it('creates a defect with the form fields', async () => {
    const user = userEvent.setup();
    const createDefect = vi.fn().mockResolvedValue(sampleDefect());
    renderApp(`/qa/defects?project=${PROJECT_ID}`, {
      auth: await signedInMockAuth(),
      api: fakeApi({
        qa: fakeQaApi({
          listDefects: vi.fn().mockResolvedValue(qaPage([])),
          createDefect,
          getDefect: vi.fn().mockReturnValue(new Promise(() => undefined)),
        }),
      }),
    });
    await user.click(await screen.findByRole('button', { name: 'New defect' }));
    await user.type(screen.getByLabelText('Title'), 'Crash on save');
    await user.selectOptions(screen.getByLabelText('Severity'), 'critical');
    await user.type(screen.getByLabelText('Tags'), 'ui, save');
    await user.click(screen.getByRole('button', { name: 'Create defect' }));
    expect(createDefect).toHaveBeenCalledWith(
      PROJECT_ID,
      expect.objectContaining({ title: 'Crash on save', severity: 'critical', tags: ['ui', 'save'] }),
    );
  });
});

describe('Defect detail', () => {
  it('offers only the allowed transitions and requires a note to reopen', async () => {
    const user = userEvent.setup();
    const updateDefect = vi
      .fn()
      .mockResolvedValue(
        sampleDefectDetail({ status: 'reopened', version: 2, allowed_transitions: ['triaged'] }),
      );
    const api = detailApi({
      getDefect: vi
        .fn()
        .mockResolvedValue(
          sampleDefectDetail({ status: 'verified', allowed_transitions: ['closed', 'reopened'] }),
        ),
      updateDefect,
    });
    renderApp(DETAIL_PATH, { auth: await signedInMockAuth(), api });
    const select = await screen.findByLabelText('New status');
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Closed', 'Reopened']);
    expect(screen.getByText(/never closed automatically/)).toBeInTheDocument();
    await user.selectOptions(select, 'reopened');
    await user.click(screen.getByRole('button', { name: 'Change status' }));
    expect(await screen.findByText('A note is required to reopen a defect.')).toBeInTheDocument();
    expect(updateDefect).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText('Note (required to reopen)'), 'Still fails on Safari');
    await user.click(screen.getByRole('button', { name: 'Change status' }));
    expect(updateDefect).toHaveBeenCalledWith(PROJECT_ID, DEFECT_ID, {
      status: 'reopened',
      note: 'Still fails on Safari',
      expected_version: 1,
    });
  });

  it('records a retest from a finalized execution', async () => {
    const user = userEvent.setup();
    const recordRetest = vi
      .fn()
      .mockResolvedValue(sampleDefectDetail({ retest_result: 'passed', retest_run_id: RUN_ID, version: 2 }));
    const api = detailApi({
      listRuns: vi.fn().mockResolvedValue(qaPage([sampleRun()])),
      getRun: vi
        .fn()
        .mockResolvedValue(
          sampleRunDetail({ executions: [sampleExecutionSummary({ finalized: true, result: 'passed' })] }),
        ),
      recordRetest,
    });
    renderApp(DETAIL_PATH, { auth: await signedInMockAuth(), api });
    await user.click(await screen.findByRole('button', { name: 'Record retest' }));
    await waitFor(() =>
      expect(within(screen.getByLabelText('Retest run')).getAllByRole('option')).toHaveLength(2),
    );
    await user.selectOptions(screen.getByLabelText('Retest run'), RUN_ID);
    await waitFor(() =>
      expect(within(screen.getByLabelText('Retest case')).getAllByRole('option')).toHaveLength(2),
    );
    expect(screen.getByLabelText('Retest case')).toHaveValue(CASE_ID);
    await user.click(screen.getByRole('button', { name: 'Save retest' }));
    expect(recordRetest).toHaveBeenCalledWith(PROJECT_ID, DEFECT_ID, { run_id: RUN_ID, case_id: CASE_ID });
    expect(await screen.findByText(/Retest recorded/)).toBeInTheDocument();
  });

  it('shows the GitHub correlation as hints and copies the issue draft', async () => {
    const user = userEvent.setup();
    const api = detailApi({
      getIssueDraft: vi.fn().mockResolvedValue({
        title: '[DEF-1] Login button does nothing',
        body: '## Steps\n1. Open login',
        new_issue_url: 'https://github.com/acme/app/issues/new?title=%5BDEF-1%5D',
      }),
    });
    renderApp(DETAIL_PATH, { auth: await signedInMockAuth(), api });
    expect(await screen.findByText(/possibly ready for retest/)).toBeInTheDocument();
    expect(screen.getByText('Linked pull request acme/app#7 was merged')).toBeInTheDocument();
    const prLink = screen.getByRole('link', { name: /acme\/app#7/ });
    expect(prLink).toHaveAttribute('target', '_blank');
    expect(prLink).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getAllByText(/Midnight Labs never writes to GitHub/).length).toBeGreaterThan(0);

    await user.click(screen.getByRole('button', { name: 'Prepare issue draft' }));
    const body = await screen.findByLabelText('Issue body');
    expect(body).toHaveAttribute('readonly');
    expect(body).toHaveValue('## Steps\n1. Open login');
    await user.click(screen.getByRole('button', { name: 'Copy body' }));
    expect(await navigator.clipboard.readText()).toBe('## Steps\n1. Open login');
    await user.click(screen.getByRole('button', { name: 'Copy title' }));
    expect(await navigator.clipboard.readText()).toBe('[DEF-1] Login button does nothing');
    const open = screen.getByRole('link', { name: /Open new issue on GitHub/ });
    expect(open).toHaveAttribute('href', 'https://github.com/acme/app/issues/new?title=%5BDEF-1%5D');
    expect(open).toHaveAttribute('rel', 'noopener noreferrer');
  });
});

describe('Evidence', () => {
  it('rejects SVG and HTML files before uploading', async () => {
    expect(checkEvidenceFile({ name: 'logo.svg', type: 'image/svg+xml', size: 10 })).toMatch(/SVG, HTML/);
    expect(checkEvidenceFile({ name: 'page.html', type: 'text/html', size: 10 })).toMatch(/SVG, HTML/);
    expect(checkEvidenceFile({ name: 'big.png', type: 'image/png', size: 26 * 1024 * 1024 })).toMatch(
      /25 MiB/,
    );
    expect(checkEvidenceFile({ name: 'run.log', type: '', size: 10 })).toBeNull();

    const user = userEvent.setup();
    const requestEvidenceUpload = vi.fn();
    renderApp(DETAIL_PATH, { auth: await signedInMockAuth(), api: detailApi({ requestEvidenceUpload }) });
    const input = await screen.findByLabelText('Attach file');
    await user.upload(input, new File(['<svg onload="x()"/>'], 'logo.svg', { type: 'image/svg+xml' }));
    expect(await screen.findByText(/logo.svg was rejected/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
    expect(requestEvidenceUpload).not.toHaveBeenCalled();
  });

  it('uploads through the pre-signed POST, completes, downloads and deletes', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 204 });
    vi.stubGlobal('fetch', fetchMock);
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const uploaded = sampleEvidence({ defect_id: DEFECT_ID, run_id: undefined, case_id: undefined });
    const listEvidence = vi
      .fn()
      .mockResolvedValueOnce(qaPage([]))
      .mockResolvedValue(qaPage([uploaded]));
    const requestEvidenceUpload = vi.fn().mockResolvedValue({
      evidence: { ...uploaded, status: 'pending' },
      upload: {
        url: 'https://pml-evidence.s3.amazonaws.com/',
        fields: { key: 'evidence/abc', policy: 'p0', 'x-amz-signature': 'sig' },
        expires_at: new Date(Date.now() + 60_000).toISOString(),
      },
    });
    const completeEvidenceUpload = vi.fn().mockResolvedValue(uploaded);
    const getEvidenceDownload = vi.fn().mockResolvedValue({
      url: 'https://pml-evidence.s3.amazonaws.com/dl',
      expires_at: '2030-01-01T00:00:00Z',
    });
    const deleteEvidence = vi.fn().mockResolvedValue({ deleted: true });
    const api = detailApi({
      listEvidence,
      requestEvidenceUpload,
      completeEvidenceUpload,
      getEvidenceDownload,
      deleteEvidence,
    });
    renderApp(DETAIL_PATH, { auth: await signedInMockAuth(), api });
    const file = new File(['png-bytes'], 'screenshot.png', { type: 'image/png' });
    await user.upload(await screen.findByLabelText('Attach file'), file);
    await user.click(screen.getByRole('button', { name: 'Upload' }));

    expect(await screen.findByText('screenshot.png uploaded.')).toBeInTheDocument();
    expect(requestEvidenceUpload).toHaveBeenCalledWith(PROJECT_ID, {
      filename: 'screenshot.png',
      content_type: 'image/png',
      size: file.size,
      kind: 'screenshot',
      defect_id: DEFECT_ID,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://pml-evidence.s3.amazonaws.com/');
    expect(init.method).toBe('POST');
    expect(init.headers).toBeUndefined();
    const form = init.body as FormData;
    expect([...form.keys()]).toEqual(['key', 'policy', 'x-amz-signature', 'file']);
    expect(completeEvidenceUpload).toHaveBeenCalledWith(PROJECT_ID, EVIDENCE_ID);

    const item = await screen.findByTestId('evidence-item');
    expect(within(item).getByText('screenshot.png')).toBeInTheDocument();
    expect(item.querySelector('img')).toBeNull();
    await user.click(within(item).getByRole('button', { name: 'Download screenshot.png' }));
    await waitFor(() =>
      expect(openSpy).toHaveBeenCalledWith('https://pml-evidence.s3.amazonaws.com/dl', '_blank', 'noopener'),
    );
    await user.click(within(item).getByRole('button', { name: 'Delete screenshot.png' }));
    expect(deleteEvidence).toHaveBeenCalledWith(PROJECT_ID, EVIDENCE_ID);
  });

  it('shows the reason when the API rejects an uploaded file', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 204 }));
    const rejected = sampleEvidence({
      status: 'rejected',
      rejection_reason: 'File content does not match its type',
    });
    const api = detailApi({
      requestEvidenceUpload: vi.fn().mockResolvedValue({
        evidence: { ...rejected, status: 'pending' },
        upload: {
          url: 'https://pml-evidence.s3.amazonaws.com/',
          fields: {},
          expires_at: '2030-01-01T00:00:00Z',
        },
      }),
      completeEvidenceUpload: vi.fn().mockResolvedValue(rejected),
    });
    renderApp(DETAIL_PATH, { auth: await signedInMockAuth(), api });
    await user.upload(
      await screen.findByLabelText('Attach file'),
      new File(['x'], 'screenshot.png', { type: 'image/png' }),
    );
    await user.click(screen.getByRole('button', { name: 'Upload' }));
    expect(await screen.findByText(/File content does not match its type/)).toBeInTheDocument();
  });
});
