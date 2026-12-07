import { Amplify } from 'aws-amplify';
import {
  confirmResetPassword,
  confirmSignUp,
  fetchAuthSession,
  fetchUserAttributes,
  getCurrentUser,
  resendSignUpCode,
  resetPassword,
  signIn,
  signOut,
  signUp,
  updatePassword,
} from 'aws-amplify/auth';
import type { AppConfig } from '../config';
import type { AuthService, AuthUser } from './types';

/** Cognito implementation (Amplify Auth v6, SRP sign-in, tokens kept by Amplify's token store). */
export function createCognitoAuth(config: AppConfig): AuthService {
  Amplify.configure({
    Auth: {
      Cognito: {
        userPoolId: config.userPoolId,
        userPoolClientId: config.userPoolClientId,
        loginWith: { email: true },
        signUpVerificationMethod: 'code',
      },
    },
  });

  return {
    async getCurrentUser(): Promise<AuthUser | null> {
      try {
        const user = await getCurrentUser();
        let email = user.signInDetails?.loginId ?? user.username;
        let name: string | undefined;
        try {
          const attrs = await fetchUserAttributes();
          email = attrs.email ?? email;
          name = attrs.name;
        } catch {
          /* attributes are optional for display */
        }
        return { userId: user.userId, email, name };
      } catch {
        return null;
      }
    },
    async getAccessToken(forceRefresh = false) {
      try {
        const session = await fetchAuthSession({ forceRefresh });
        return session.tokens?.accessToken?.toString() ?? null;
      } catch {
        return null;
      }
    },
    async signUp(email, password, name) {
      const result = await signUp({
        username: email,
        password,
        options: { userAttributes: name ? { email, name } : { email } },
      });
      return { needsConfirmation: result.nextStep.signUpStep === 'CONFIRM_SIGN_UP' };
    },
    async confirmSignUp(email, code) {
      await confirmSignUp({ username: email, confirmationCode: code });
    },
    async resendSignUpCode(email) {
      await resendSignUpCode({ username: email });
    },
    async signIn(email, password) {
      try {
        const result = await signIn({ username: email, password });
        if (result.nextStep.signInStep === 'CONFIRM_SIGN_UP') return { status: 'confirmSignUp', email };
        if (!result.isSignedIn)
          throw new Error(`Additional sign-in step required: ${result.nextStep.signInStep}`);
        return { status: 'signedIn' };
      } catch (error) {
        if ((error as { name?: string }).name === 'UserNotConfirmedException') {
          return { status: 'confirmSignUp', email };
        }
        throw error;
      }
    },
    async signOut() {
      await signOut();
    },
    async forgotPassword(email) {
      await resetPassword({ username: email });
    },
    async confirmForgotPassword(email, code, newPassword) {
      await confirmResetPassword({ username: email, confirmationCode: code, newPassword });
    },
    async changePassword(oldPassword, newPassword) {
      await updatePassword({ oldPassword, newPassword });
    },
  };
}
