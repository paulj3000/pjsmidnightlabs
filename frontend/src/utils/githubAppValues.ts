export interface GitHubAppValue {
  field: string;
  value: string;
  note: string;
}

/** The URLs to paste into the GitHub App registration form, computed for this deployment. */
export function gitHubAppValues(apiUrl: string, origin: string): GitHubAppValue[] {
  return [
    { field: 'Homepage URL', value: origin, note: 'The address of this site.' },
    {
      field: 'Callback URL',
      value: `${origin}/github/callback`,
      note: 'Add one entry per address people sign in from (custom domain and Amplify domain).',
    },
    {
      field: 'Webhook URL',
      value: apiUrl ? `${apiUrl}/v1/github/webhook` : '',
      note: 'Created by the backend deployment. One GitHub App per environment.',
    },
    { field: 'Setup URL', value: '', note: 'Leave empty: users return to the Callback URL.' },
  ];
}
