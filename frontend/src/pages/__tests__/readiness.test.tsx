import { screen, within } from '@testing-library/react';
import type { Readiness } from '../../types/readiness';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const XSS = '<img src=x onerror="window.__pwned=1">';

function sample(overrides: Partial<Readiness> = {}): Readiness {
  return {
    generated_at: '2026-12-07T10:00:00Z',
    attention_required: 1,
    summary: {
      healthy: 1,
      configured: 1,
      not_configured: 1,
      unverified: 1,
      degraded: 1,
      failed: 0,
      unsupported: 0,
    },
    components: [
      {
        id: 'application',
        name: 'Application configuration',
        status: 'healthy',
        detail: 'The API answered this request.',
        docs: null,
      },
      {
        id: 'github_app',
        name: 'GitHub App',
        status: 'configured',
        detail: 'Installed; not observed.',
        docs: '/docs/github-integration',
      },
      {
        id: 'email',
        name: 'Email notifications',
        status: 'not_configured',
        detail: 'Email delivery is not configured.',
        docs: '/docs/orchestrator/notifications',
      },
      {
        id: 'queues',
        name: 'Queue health',
        status: 'unverified',
        detail: XSS,
        docs: 'https://evil.example.com',
      },
      {
        id: 'hosts',
        name: 'Registered hosts',
        status: 'degraded',
        detail: '1 of 2 host(s) online.',
        docs: '/docs/orchestrator/installation',
      },
    ],
    ...overrides,
  };
}

describe('Production readiness page', () => {
  it('lists components with distinct badges, problems first, and links to in-app docs only', async () => {
    const getReadiness = vi.fn().mockResolvedValue(sample());
    const api = fakeApi({ readiness: { getReadiness } });
    renderApp('/readiness', { auth: await signedInMockAuth(), api });
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Production readiness' }),
    ).toBeInTheDocument();
    expect(await screen.findByTestId('readiness-attention')).toHaveTextContent(
      '1 component needs attention.',
    );
    const rows = screen.getAllByTestId('readiness-row');
    expect(rows.map((r) => r.getAttribute('data-component'))).toEqual([
      'hosts',
      'queues',
      'email',
      'github_app',
      'application',
    ]);
    const queues = rows[1];
    // Unverified is never presented as healthy, and server text is rendered as text.
    expect(within(queues).getByText('Unverified')).toBeInTheDocument();
    expect(within(queues).queryByText('Healthy')).not.toBeInTheDocument();
    expect(within(queues).getByText(XSS)).toBeInTheDocument();
    expect(within(queues).queryByRole('link')).not.toBeInTheDocument();
    expect(within(rows[3]).getByText('Configured')).toBeInTheDocument();
    expect(within(rows[3]).getByRole('link', { name: 'Documentation: GitHub App' })).toHaveAttribute(
      'href',
      '/docs/github-integration',
    );
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });

  it('shows an error state when readiness cannot be loaded', async () => {
    const api = fakeApi({ readiness: { getReadiness: vi.fn().mockRejectedValue(new Error('boom')) } });
    renderApp('/readiness', { auth: await signedInMockAuth(), api });
    expect(await screen.findByText('Could not load readiness')).toBeInTheDocument();
  });

  it('is reachable from the infrastructure navigation', async () => {
    const api = fakeApi({
      readiness: { getReadiness: vi.fn().mockResolvedValue(sample({ attention_required: 0 })) },
    });
    renderApp('/readiness', { auth: await signedInMockAuth(), api });
    const nav = await screen.findByRole('navigation', { name: 'Infrastructure sections' });
    expect(within(nav).getByRole('link', { name: 'Readiness' })).toHaveAttribute('href', '/readiness');
    expect(await screen.findByTestId('readiness-attention')).toHaveTextContent(
      'No component reports a problem.',
    );
  });
});
