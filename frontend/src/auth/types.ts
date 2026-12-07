export interface AuthUser {
  userId: string;
  email: string;
  name?: string;
}

export type SignInResult = { status: 'signedIn' } | { status: 'confirmSignUp'; email: string };

/** Abstraction over the identity provider so pages can be tested without Cognito. */
export interface AuthService {
  getCurrentUser(): Promise<AuthUser | null>;
  /** Returns a valid access token, refreshing the session if needed; null when signed out. */
  getAccessToken(forceRefresh?: boolean): Promise<string | null>;
  signUp(email: string, password: string, name?: string): Promise<{ needsConfirmation: boolean }>;
  confirmSignUp(email: string, code: string): Promise<void>;
  resendSignUpCode(email: string): Promise<void>;
  signIn(email: string, password: string): Promise<SignInResult>;
  signOut(): Promise<void>;
  forgotPassword(email: string): Promise<void>;
  confirmForgotPassword(email: string, code: string, newPassword: string): Promise<void>;
  changePassword(oldPassword: string, newPassword: string): Promise<void>;
}

export function authErrorMessage(error: unknown): string {
  const name = (error as { name?: string })?.name ?? '';
  const message = (error as { message?: string })?.message ?? '';
  switch (name) {
    case 'UserNotConfirmedException':
      return 'Your account has not been confirmed yet.';
    case 'NotAuthorizedException':
      return 'Incorrect email address or password.';
    case 'UserNotFoundException':
      return 'Incorrect email address or password.';
    case 'UsernameExistsException':
      return 'An account with this email address already exists.';
    case 'CodeMismatchException':
      return 'The verification code is incorrect.';
    case 'ExpiredCodeException':
      return 'The verification code has expired. Request a new one.';
    case 'InvalidPasswordException':
      return 'Password does not meet the requirements: at least 12 characters with upper-case, lower-case and a number.';
    case 'LimitExceededException':
    case 'TooManyRequestsException':
      return 'Too many attempts. Please wait a few minutes and try again.';
    case 'InvalidParameterException':
      return message || 'Some of the information provided is invalid.';
    default:
      return message || 'Something went wrong. Please try again.';
  }
}
