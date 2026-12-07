import { createContext } from 'react';
import type { AuthService, AuthUser, SignInResult } from './types';

export interface AuthContextValue {
  service: AuthService;
  user: AuthUser | null;
  loading: boolean;
  signIn(email: string, password: string): Promise<SignInResult>;
  signOut(): Promise<void>;
  reload(): Promise<void>;
}

export const AuthContext = createContext<AuthContextValue | null>(null);
