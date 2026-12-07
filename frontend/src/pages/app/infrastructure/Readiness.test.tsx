import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import type { Readiness } from '../../../types/readiness';
import { ReadinessView } from './Readiness';

const BASE: Readiness = {
  generated_at: '2026-12-07T10:00:00.000Z',
  components: [
    { id: 'application', name: 'Application configuration', status: 'healthy', detail: 'ok', docs: null },
    { id: 'queues', name: 'Queue health', status: 'healthy', detail: 'All empty.', docs: null },
  ],
  summary: {
    healthy: 2,
    configured: 0,
    not_configured: 0,
    degraded: 0,
    unsupported: 0,
    unverified: 0,
    failed: 0,
  },
  attention_required: 0,
};

const INFRA: NonNullable<Readiness['infrastructure']> = {
  capacity: {
    source: 'synthesized',
    label: 'Synthesized estimate — not measured from AWS',
    generated_at: '2026-12-07T00:00:00.000Z',
    git_sha: 'b054ce0aa1b2',
    thresholds: { warn: 70, high: 80, block: 90 },
    stacks: [
      { name: 'pml', resources: 462, limit: 500, percent: 92.4, status: 'baseline_exception' },
      { name: 'ai', resources: 41, limit: 500, percent: 8.2, status: 'ok' },
    ],
    apis: [
      {
        stack: 'pml',
        name: 'HttpApi',
        routes: 274,
        route_limit: 300,
        integrations: 274,
        authorizers: 1,
        percent: 91.3,
        status: 'baseline_exception',
        limit_adjustable: true,
      },
    ],
    warnings: ['Stack pml: 462 of 500 resources (92.4%), baseline exception.'],
  },
  queues: { status: 'healthy', detail: '4 dead-letter queue(s) checked just now; all empty.' },
  ai: { ai_enabled: false, bedrock_enabled: false, providers_configured: 0, paid_calls: 'disabled' },
  deployment: { status: 'unverified', detail: 'Deployed resource counts are not measured from AWS.' },
  components: [],
};

function renderView(data: Readiness) {
  return render(
    <MemoryRouter>
      <ReadinessView data={data} />
    </MemoryRouter>,
  );
}

describe('Readiness infrastructure section', () => {
  it('is hidden for non-operators (no infrastructure key)', () => {
    renderView(BASE);
    expect(screen.queryByTestId('infrastructure-section')).toBeNull();
    expect(screen.queryByText(/Synthesized estimate/)).toBeNull();
    expect(screen.getAllByTestId('readiness-row')).toHaveLength(2);
  });

  it('renders capacity bars, status and the synthesized label for operators', () => {
    renderView({ ...BASE, infrastructure: INFRA });
    const section = screen.getByTestId('infrastructure-section');
    expect(within(section).getByTestId('capacity-source')).toHaveTextContent(
      'Synthesized estimate — not measured from AWS',
    );
    const stacks = within(section).getAllByTestId('stack-capacity');
    expect(stacks).toHaveLength(2);
    expect(within(stacks[0]).getByText('462 / 500')).toBeInTheDocument();
    expect(within(stacks[0]).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '92');
    expect(within(stacks[0]).getByTestId('capacity-status')).toHaveTextContent('Baseline exception');
    const api = within(section).getByTestId('api-capacity');
    expect(api).toHaveTextContent('274 / 300');
    expect(api).toHaveTextContent('adjustable quota');
    expect(within(api).getByRole('progressbar')).toHaveAttribute('aria-valuetext', '91%');
    expect(within(section).getByTestId('capacity-warnings')).toHaveTextContent('baseline exception');
    expect(within(section).getByText(/Deployment status/).nextSibling).toHaveTextContent('Unverified');
    const ai = within(section).getByTestId('ai-infrastructure');
    expect(ai).toHaveTextContent('AI enabled: No');
    expect(ai).toHaveTextContent('Paid calls: disabled');
    expect(ai).toHaveTextContent(/AI API URL on this site: (configured|not configured)/);
    // Never claims health for synthesized numbers.
    expect(within(section).queryByText('Healthy', { exact: true })).toBeNull();
  });

  it('shows an unverified note when no capacity report is available', () => {
    renderView({
      ...BASE,
      infrastructure: {
        ...INFRA,
        capacity: { source: 'unavailable', label: null, stacks: [], apis: [], warnings: [] },
        ai: { ...INFRA.ai, ai_enabled: null, bedrock_enabled: null },
      },
    });
    expect(screen.getByTestId('capacity-source')).toHaveTextContent('unverified');
    expect(screen.queryAllByTestId('stack-capacity')).toHaveLength(0);
    expect(screen.getByTestId('ai-infrastructure')).toHaveTextContent('AI enabled: Unknown');
  });

  it('shows a short note when the operator section could not be built', () => {
    renderView({ ...BASE, infrastructure: null });
    expect(screen.getByTestId('infrastructure-section')).toHaveTextContent('could not be loaded');
  });
});
