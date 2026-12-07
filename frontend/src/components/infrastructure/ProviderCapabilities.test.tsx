import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ProviderCapabilities } from './ProviderCapabilities';

describe('ProviderCapabilities', () => {
  it('renders nothing for hosts that report no capabilities', () => {
    const { container } = render(<ProviderCapabilities capabilities={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('summarises installed, execution, cost and usage support', () => {
    render(
      <ProviderCapabilities
        capabilities={{
          installed: true,
          execution_available: false,
          cost_enforcement: 'provider_reported',
          usage_reporting: 'tokens_and_cost',
          live_usage: true,
          cancellation: 'process_group',
          resource_isolation: 'none',
          verified: true,
        }}
      />,
    );
    const text = screen.getByTestId('provider-capabilities').textContent ?? '';
    expect(text).toContain('Installed');
    expect(text).toContain('Execution unavailable');
    expect(text).toContain('Cost reported by the provider (estimate)');
    expect(text).toContain('Reports tokens and cost while running');
    expect(text).not.toContain('Unverified');
  });

  it('flags unverified adapters', () => {
    render(<ProviderCapabilities capabilities={{ verified: false, usage_reporting: 'none' }} />);
    expect(screen.getByText('Unverified adapter')).toBeInTheDocument();
  });
});
