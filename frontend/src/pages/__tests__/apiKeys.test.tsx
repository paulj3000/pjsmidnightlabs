import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ApiKey } from '../../types/api';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const key = (overrides: Partial<ApiKey> = {}): ApiKey => ({
  key_id: 'abcdefghij0123456789',
  name: 'Grayskull WSL',
  prefix: 'pml_live_abcdefghij0123456789_…',
  status: 'active',
  created_at: '2026-01-01T00:00:00.000Z',
  last_used_at: null,
  expires_at: null,
  revoked_at: null,
  rotated_from: null,
  rotated_to: null,
  ...overrides,
});

describe('API Keys page', () => {
  it('creates a key and reveals it exactly once', async () => {
    const plaintext = 'pml_live_abcdefghij0123456789_' + 'S'.repeat(43);
    const listApiKeys = vi.fn().mockResolvedValueOnce([]).mockResolvedValue([key()]);
    const createApiKey = vi.fn().mockResolvedValue({ ...key(), api_key: plaintext });
    const user = userEvent.setup();
    renderApp('/api-keys', { auth: await signedInMockAuth(), api: fakeApi({ listApiKeys, createApiKey }) });
    expect(await screen.findByText('No API keys yet')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Key name'), 'Grayskull WSL');
    await user.click(screen.getByRole('button', { name: 'Generate API key' }));
    expect(createApiKey).toHaveBeenCalledWith('Grayskull WSL', undefined);
    expect(await screen.findByTestId('new-api-key')).toHaveTextContent(plaintext);
    expect(await screen.findByRole('table')).toHaveTextContent('Grayskull WSL');
    expect(screen.getByRole('table')).not.toHaveTextContent(plaintext);
    await user.click(screen.getByRole('button', { name: 'I have saved this key' }));
    expect(screen.queryByText(plaintext)).not.toBeInTheDocument();
  });

  it('passes an optional expiration date', async () => {
    const createApiKey = vi.fn().mockResolvedValue({ ...key(), api_key: 'x' });
    const user = userEvent.setup();
    renderApp('/api-keys', { auth: await signedInMockAuth(), api: fakeApi({ createApiKey }) });
    await user.type(await screen.findByLabelText('Key name'), 'CI');
    await user.type(screen.getByLabelText('Expiration date (optional)'), '2030-06-01');
    await user.click(screen.getByRole('button', { name: 'Generate API key' }));
    expect(createApiKey).toHaveBeenCalledWith('CI', expect.stringMatching(/^2030-06-0[12]T/));
  });

  it('revokes a key after confirmation', async () => {
    const listApiKeys = vi
      .fn()
      .mockResolvedValueOnce([key()])
      .mockResolvedValue([key({ status: 'revoked' })]);
    const revokeApiKey = vi.fn().mockResolvedValue(key({ status: 'revoked' }));
    const user = userEvent.setup();
    renderApp('/api-keys', { auth: await signedInMockAuth(), api: fakeApi({ listApiKeys, revokeApiKey }) });
    const table = await screen.findByRole('table');
    await user.click(within(table).getByRole('button', { name: 'Revoke' }));
    expect(screen.getByRole('alertdialog')).toHaveTextContent('rejected immediately');
    await user.click(screen.getByRole('button', { name: 'Revoke key' }));
    expect(revokeApiKey).toHaveBeenCalledWith('abcdefghij0123456789');
    await waitFor(() => expect(screen.getByText('No API keys yet')).toBeInTheDocument());
    await user.click(screen.getByLabelText(/Show revoked keys/));
    expect(screen.getByRole('table')).toHaveTextContent('revoked');
  });

  it('rotates a key with a grace period and shows the new key', async () => {
    const rotateApiKey = vi.fn().mockResolvedValue({
      ...key({ key_id: 'zzzzzzzzzzzzzzzzzzzz' }),
      api_key: 'pml_live_new',
      previous_key: key({ expires_at: '2030-01-01T00:00:00Z' }),
    });
    const user = userEvent.setup();
    renderApp('/api-keys', {
      auth: await signedInMockAuth(),
      api: fakeApi({ listApiKeys: vi.fn().mockResolvedValue([key()]), rotateApiKey }),
    });
    await user.click(within(await screen.findByRole('table')).getByRole('button', { name: 'Rotate' }));
    await user.selectOptions(screen.getByRole('combobox'), '1440');
    await user.click(screen.getByRole('button', { name: 'Rotate key' }));
    expect(rotateApiKey).toHaveBeenCalledWith('abcdefghij0123456789', 1440);
    expect(await screen.findByTestId('new-api-key')).toHaveTextContent('pml_live_new');
    expect(screen.getByText(/keeps working until/)).toBeInTheDocument();
  });

  it('shows API errors', async () => {
    const { ApiError } = await import('../../services/apiClient');
    const createApiKey = vi
      .fn()
      .mockRejectedValue(new ApiError(409, 'key_limit', 'Active API key limit reached (25).'));
    const user = userEvent.setup();
    renderApp('/api-keys', { auth: await signedInMockAuth(), api: fakeApi({ createApiKey }) });
    await user.type(await screen.findByLabelText('Key name'), 'Another');
    await user.click(screen.getByRole('button', { name: 'Generate API key' }));
    expect(await screen.findByText(/limit reached/)).toBeInTheDocument();
  });
});
