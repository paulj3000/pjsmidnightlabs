import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DataSummary, JsonNode, RawJson } from './JsonView';

describe('DataSummary', () => {
  it('formats arbitrary optional data dynamically', () => {
    render(
      <DataSummary
        data={{
          project: 'Learning Adventure Island',
          ticket: 'LAI-JMP-06',
          status: 'released',
          steps: 107,
          refused: 2,
          turns: 61,
          outcome: 'success',
          brand_new_field: 'works',
        }}
      />,
    );
    expect(screen.getByText('Project')).toBeInTheDocument();
    expect(screen.getByText('Learning Adventure Island')).toBeInTheDocument();
    expect(screen.getByText('Ticket')).toBeInTheDocument();
    expect(screen.getByText('LAI-JMP-06')).toBeInTheDocument();
    expect(screen.getByText('107')).toBeInTheDocument();
    expect(screen.getByText('Brand new field')).toBeInTheDocument();
  });

  it('renders submitted HTML and scripts as inert text', () => {
    const payload = '<img src=x onerror="alert(1)"><script>window.__pwned = true</script>';
    const { container } = render(<DataSummary data={{ note: payload, nested: { html: payload } }} />);
    expect(screen.getByText(payload)).toBeInTheDocument();
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect((window as unknown as { __pwned?: boolean }).__pwned).toBeUndefined();
  });

  it('expands nested objects and arrays on demand', async () => {
    render(<DataSummary data={{ results: { passed: 10, failed: [1, 2] } }} />);
    expect(screen.queryByText('passed:')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /\{2\}/ }));
    expect(screen.getByText('passed:')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /failed/ }));
    expect(screen.getByText('0:')).toBeInTheDocument();
  });

  it('handles empty data, nulls and booleans', () => {
    render(<DataSummary data={{ a: null, b: false }} />);
    expect(screen.getByText('null')).toBeInTheDocument();
    expect(screen.getByText('false')).toBeInTheDocument();
  });
});

describe('JsonNode and RawJson', () => {
  it('renders deep JSON without executing it', () => {
    const { container } = render(
      <JsonNode value={{ a: { b: { c: '<b>bold</b>' } } }} defaultOpenDepth={5} />,
    );
    expect(screen.getByText('"<b>bold</b>"')).toBeInTheDocument();
    expect(container.querySelector('b')).toBeNull();
  });

  it('pretty prints raw JSON', () => {
    render(<RawJson value={{ x: 1 }} />);
    expect(screen.getByText(/"x": 1/)).toBeInTheDocument();
  });
});
