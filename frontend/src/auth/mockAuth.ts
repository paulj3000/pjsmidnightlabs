import type { AuthService, AuthUser } from './types';

/**
 * Development / end-to-end test identity provider. Never enabled in production
 * builds (see vite.config.ts and config.ts). Tokens have the form
 * `dev:<userId>:<email>` and are only accepted by the local development API.
 */
const STORE = 'pml-mock-auth';
const USERS = 'pml-mock-users';

interface MockUser {
  email: string;
  password: string;
  confirmed: boolean;
  name?: string;
}

function users(): Record<string, MockUser> {
  return JSON.parse(localStorage.getItem(USERS) ?? '{}');
}
function saveUsers(value: Record<string, MockUser>) {
  localStorage.setItem(USERS, JSON.stringify(value));
}
function err(name: string, message: string) {
  return Object.assign(new Error(message), { name });
}
function userId(email: string) {
  return `mock-${email.toLowerCase().replace(/[^a-z0-9]/g, '-')}`;
}
export const MOCK_CODE = '123456';

export function createMockAuth(): AuthService {
  return {
    async getCurrentUser(): Promise<AuthUser | null> {
      const email = localStorage.getItem(STORE);
      if (!email) return null;
      return { userId: userId(email), email, name: users()[email]?.name };
    },
    async getAccessToken() {
      const email = localStorage.getItem(STORE);
      return email ? `dev:${userId(email)}:${email}` : null;
    },
    async signUp(email, password, name) {
      const all = users();
      if (all[email]) throw err('UsernameExistsException', 'exists');
      if (password.length < 12) throw err('InvalidPasswordException', 'weak');
      all[email] = { email, password, confirmed: false, name };
      saveUsers(all);
      return { needsConfirmation: true };
    },
    async confirmSignUp(email, code) {
      const all = users();
      if (!all[email]) throw err('UserNotFoundException', 'missing');
      if (code !== MOCK_CODE) throw err('CodeMismatchException', 'bad code');
      all[email].confirmed = true;
      saveUsers(all);
    },
    async resendSignUpCode(email) {
      if (!users()[email]) throw err('UserNotFoundException', 'missing');
    },
    async signIn(email, password) {
      const user = users()[email];
      if (!user || user.password !== password) throw err('NotAuthorizedException', 'bad credentials');
      if (!user.confirmed) return { status: 'confirmSignUp', email };
      localStorage.setItem(STORE, email);
      return { status: 'signedIn' };
    },
    async signOut() {
      localStorage.removeItem(STORE);
    },
    async forgotPassword() {
      /* no-op: the mock code is always 123456 */
    },
    async confirmForgotPassword(email, code, newPassword) {
      const all = users();
      if (!all[email] || code !== MOCK_CODE) throw err('CodeMismatchException', 'bad code');
      all[email].password = newPassword;
      saveUsers(all);
    },
    async changePassword(oldPassword, newPassword) {
      const email = localStorage.getItem(STORE);
      const all = users();
      if (!email || all[email]?.password !== oldPassword) throw err('NotAuthorizedException', 'bad password');
      all[email].password = newPassword;
      saveUsers(all);
    },
  };
}
