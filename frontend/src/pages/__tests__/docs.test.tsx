import { gitHubAppValues } from '../../utils/githubAppValues';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { createMockAuth } from '../../auth/mockAuth';
import { Markdown } from '../../components/Markdown';
import { gravatarUrl } from '../../utils/gravatar';
import { parseBlocks, slugify } from '../../utils/markdown';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';
import { QA_DOCS } from '../public/docs/qaDocs';

describe('Documentation', () => {
  it('has a docs home linking to the guides, reachable from the footer', async () => {
    const user = userEvent.setup();
    renderApp('/', { auth: createMockAuth() });
    const footer = await screen.findByRole('contentinfo', { name: 'Site' });
    await user.click(within(footer).getByRole('link', { name: 'Docs' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Documentation' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs$/);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'GitHub integration' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'GitHub integration' })).toBeInTheDocument();
  });

  it('shows copyable GitHub App URLs computed for this deployment', async () => {
    renderApp('/docs/github-integration', { auth: createMockAuth() });
    const panel = await screen.findByRole('region', { name: 'Values for this deployment' });
    const origin = window.location.origin;
    expect(within(panel).getByText(origin, { selector: 'code' })).toBeInTheDocument();
    expect(within(panel).getByText(`${origin}/github/callback`)).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Copy Callback URL' })).toBeInTheDocument();
    // The test build has no API URL, so the webhook value explains why it is missing instead of guessing.
    expect(within(panel).getByText(/no API URL configured/)).toBeInTheDocument();
  });

  it('builds the webhook URL from the deployment API URL', () => {
    const values = gitHubAppValues('https://api.example.com', 'https://pjsmidnightlabs.com');
    expect(Object.fromEntries(values.map((v) => [v.field, v.value]))).toEqual({
      'Homepage URL': 'https://pjsmidnightlabs.com',
      'Callback URL': 'https://pjsmidnightlabs.com/github/callback',
      'Webhook URL': 'https://api.example.com/v1/github/webhook',
      'Setup URL': '',
    });
  });

  it('renders the GitHub App setup guide as a help page', async () => {
    renderApp('/docs/github-integration', { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: 'GitHub integration' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: '1. Register the App' })).toHaveAttribute(
      'id',
      '1-register-the-app',
    );
    expect(screen.getByRole('heading', { level: 3, name: /Repository permissions/ })).toBeInTheDocument();
    const toc = screen.getByRole('navigation', { name: 'On this page' });
    expect(within(toc).getByRole('link', { name: 'Rotation' })).toHaveAttribute('href', '#rotation');
    expect(screen.getAllByRole('table').length).toBeGreaterThan(3);
    expect(
      screen.getByText(/aws secretsmanager get-secret-value --secret-id "\$SECRET_ID" \\/),
    ).toBeInTheDocument();
  });

  it('is linked from the signed-in footer as well', async () => {
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi() });
    const footer = await screen.findByRole('contentinfo', { name: 'Site' });
    expect(within(footer).getByRole('link', { name: 'Docs' })).toHaveAttribute('href', '/docs');
  });
});

describe('Markdown renderer', () => {
  it('renders structure and never injects HTML', () => {
    const { container } = render(
      <MemoryRouter>
        <Markdown
          source={[
            '# Title',
            '',
            'Text with `code`, **bold**, *em*, [ext](https://example.com), [js](javascript:alert(1)) and [doc](other.md).',
            '',
            '<img src=x onerror=alert(1)>',
            '',
            '| A | B |',
            '| --- | --- |',
            '| `x\\|y` | 2 |',
            '',
            '1. First',
            '',
            '   ```json',
            '   { "a": 1 }',
            '   ```',
            '2. Second',
            '',
            '* bullet',
          ].join('\n')}
          linkMap={{ 'other.md': '/docs/other' }}
        />
      </MemoryRouter>,
    );
    expect(screen.getByRole('heading', { level: 1, name: 'Title' })).toHaveAttribute('id', 'title');
    expect(screen.getByRole('link', { name: 'ext' })).toHaveAttribute('href', 'https://example.com');
    expect(screen.queryByRole('link', { name: 'js' })).toBeNull();
    expect(screen.getByRole('link', { name: 'doc' })).toHaveAttribute('href', '/docs/other');
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(screen.getByText('x|y')).toBeInTheDocument();
    expect(container.querySelectorAll('ol > li')).toHaveLength(2);
    expect(container.querySelector('ol pre')).toHaveTextContent('{ "a": 1 }');
  });

  it('slugifies like GitHub', () => {
    expect(slugify('0. Deploy first')).toBe('0-deploy-first');
    expect(slugify('Dev vs prod apps')).toBe('dev-vs-prod-apps');
    expect(parseBlocks('a\nb')).toEqual([{ kind: 'paragraph', text: 'a b' }]);
  });
});

describe('User menu', () => {
  it('opens from the avatar and signs out from the bottom item', async () => {
    const user = userEvent.setup();
    renderApp('/dashboard', { auth: await signedInMockAuth(), api: fakeApi() });
    const button = await screen.findByRole('button', { name: 'Open user menu' });
    expect(screen.queryByRole('menu')).toBeNull();
    await user.click(button);
    const menu = screen.getByRole('menu', { name: 'User menu' });
    expect(within(menu).getByText('owner@example.com')).toBeInTheDocument();
    const items = within(menu).getAllByRole('menuitem');
    expect(items.at(-1)).toHaveTextContent('Sign out');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    await user.click(button);
    await user.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/signin'));
  });

  it('builds a Gravatar URL from the normalized e-mail', async () => {
    const url = await gravatarUrl('  Owner@Example.com ');
    expect(url).toBe(await gravatarUrl('owner@example.com'));
    expect(url).toMatch(/^https:\/\/gravatar\.com\/avatar\/[0-9a-f]{64}\?s=80&d=404$/);
  });
});

describe('Quality Assurance documentation', () => {
  it.each(QA_DOCS.map((d) => [`/docs/${d.path}`, d.title]))('renders %s', async (path, title) => {
    renderApp(path, { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument();
    // The repository document's own title is replaced by the page heading, and its sections are rendered.
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { level: 2 }).length).toBeGreaterThan(1);
  });

  it('lists the QA guides on the docs home and in the side navigation', async () => {
    const user = userEvent.setup();
    renderApp('/docs', { auth: createMockAuth() });
    const section = await screen.findByRole('region', { name: 'Quality Assurance' });
    expect(within(section).getAllByRole('link')).toHaveLength(QA_DOCS.length);
    const nav = screen.getByRole('navigation', { name: 'Documentation' });
    await user.click(within(nav).getByRole('link', { name: 'Release readiness' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Release readiness' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/qa\/readiness$/);
    expect(screen.getByRole('heading', { level: 3, name: /owner_approval/ })).toBeInTheDocument();
  });

  it('links between QA documents inside the help pages', async () => {
    renderApp('/docs/qa', { auth: createMockAuth() });
    await screen.findByRole('heading', { level: 1, name: 'QA Manager' });
    const table = screen.getAllByRole('table')[0];
    expect(within(table).getByRole('link', { name: 'Defects' })).toHaveAttribute('href', '/docs/qa/defects');
  });

  it('keeps the automated reporting guide link from the QA pages working', async () => {
    renderApp('/docs/qa-automated', { auth: createMockAuth() });
    expect(await screen.findByRole('heading', { level: 1, name: 'Automated results' })).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/docs\/qa\/automated$/);
  });
});
