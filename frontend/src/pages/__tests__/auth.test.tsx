import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { safeNext } from '../../auth/redirect';
import { createMockAuth } from '../../auth/mockAuth';
import { fakeApi, renderApp, signedInMockAuth } from '../../test/utils';

const PASSWORD = 'CorrectHorse1!x';

describe('registration and confirmation', () => {
  it('signs up, confirms with a code and signs in', async () => {
    const auth = createMockAuth();
    const user = userEvent.setup();
    renderApp('/signup', { auth, api: fakeApi() });
    await user.type(screen.getByLabelText('Email address'), 'New@Example.com');
    await user.type(screen.getByLabelText('Password'), PASSWORD);
    await user.type(screen.getByLabelText('Confirm password'), PASSWORD);
    await user.click(screen.getByRole('button', { name: 'Sign up' }));
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/confirm?email=new%40example.com'),
    );
    expect(screen.getByLabelText('Email address')).toHaveValue('new@example.com');

    await user.type(screen.getByLabelText('Confirmation code'), '000000');
    await user.click(screen.getByRole('button', { name: 'Confirm account' }));
    expect(await screen.findByText('The verification code is incorrect.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Resend code' }));
    expect(await screen.findByText(/new confirmation code has been sent/)).toBeInTheDocument();

    await user.clear(screen.getByLabelText('Confirmation code'));
    await user.type(screen.getByLabelText('Confirmation code'), '123456');
    await user.click(screen.getByRole('button', { name: 'Confirm account' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/signin?confirmed=1'));
    expect(screen.getByText(/Your account is confirmed/)).toBeInTheDocument();

    await user.type(screen.getByLabelText('Password'), PASSWORD);
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/dashboard'));
  });

  it('rejects weak or mismatched passwords before calling Cognito', async () => {
    const auth = createMockAuth();
    const spy = vi.spyOn(auth, 'signUp');
    const user = userEvent.setup();
    renderApp('/signup', { auth });
    await user.type(screen.getByLabelText('Email address'), 'a@example.com');
    await user.type(screen.getByLabelText('Password'), 'short');
    await user.type(screen.getByLabelText('Confirm password'), 'short');
    await user.click(screen.getByRole('button', { name: 'Sign up' }));
    expect(screen.getByText(/at least 12 characters/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText('Password'));
    await user.type(screen.getByLabelText('Password'), PASSWORD);
    await user.click(screen.getByRole('button', { name: 'Sign up' }));
    expect(screen.getByText('Passwords do not match.')).toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();
  });

  it('redirects unconfirmed users to the confirmation page on sign-in', async () => {
    const auth = createMockAuth();
    await auth.signUp('pending@example.com', PASSWORD);
    const user = userEvent.setup();
    renderApp('/signin', { auth });
    await user.type(screen.getByLabelText('Email address'), 'pending@example.com');
    await user.type(screen.getByLabelText('Password'), PASSWORD);
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent(
        '/confirm?unconfirmed=1&email=pending%40example.com',
      ),
    );
    expect(screen.getByText(/not confirmed yet/)).toBeInTheDocument();
  });

  it('shows a generic error for bad credentials', async () => {
    const auth = createMockAuth();
    const user = userEvent.setup();
    renderApp('/signin', { auth });
    await user.type(screen.getByLabelText('Email address'), 'nobody@example.com');
    await user.type(screen.getByLabelText('Password'), PASSWORD);
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('Incorrect email address or password.')).toBeInTheDocument();
  });
});

describe('password recovery', () => {
  it('requests a code and resets the password', async () => {
    const auth = createMockAuth();
    await auth.signUp('r@example.com', PASSWORD);
    await auth.confirmSignUp('r@example.com', '123456');
    const user = userEvent.setup();
    renderApp('/forgot-password', { auth });
    await user.type(screen.getByLabelText('Email address'), 'r@example.com');
    await user.click(screen.getByRole('button', { name: 'Send reset code' }));
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/reset-password?email=r%40example.com'),
    );
    await user.type(screen.getByLabelText('Reset code'), '123456');
    await user.type(screen.getByLabelText('New password'), 'BrandNewPass99');
    await user.click(screen.getByRole('button', { name: 'Reset password' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/signin?reset=1'));
    expect((await auth.signIn('r@example.com', 'BrandNewPass99')).status).toBe('signedIn');
  });
});

describe('route protection', () => {
  it('redirects anonymous users to sign in and preserves the destination', async () => {
    renderApp('/agents?project=LAI', { auth: createMockAuth() });
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/signin?next=%2Fagents%3Fproject%3DLAI'),
    );
  });

  it('signs out and returns to sign in', async () => {
    const auth = await signedInMockAuth();
    const user = userEvent.setup();
    renderApp('/dashboard', { auth, api: fakeApi() });
    await user.click(await screen.findByRole('button', { name: 'Open user menu' }));
    await user.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/signin'));
    expect(await auth.getAccessToken()).toBeNull();
  });

  it('only allows relative post-login redirects', () => {
    expect(safeNext('/agents?x=1')).toBe('/agents?x=1');
    expect(safeNext('https://evil.example.com')).toBe('/dashboard');
    expect(safeNext('//evil.example.com')).toBe('/dashboard');
    expect(safeNext('/\\evil.example.com')).toBe('/dashboard');
    expect(safeNext(null)).toBe('/dashboard');
  });
});
