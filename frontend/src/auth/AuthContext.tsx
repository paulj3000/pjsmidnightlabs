import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AuthContext, type AuthContextValue } from './context';
import type { AuthService, AuthUser } from './types';

export function AuthProvider({ service, children }: { service: AuthService; children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    service.getCurrentUser().then((current) => {
      if (!cancelled) {
        setUser(current);
        setLoading(false);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [service]);

  const reload = useCallback(async () => {
    setUser(await service.getCurrentUser());
    setLoading(false);
  }, [service]);

  const value = useMemo<AuthContextValue>(
    () => ({
      service,
      user,
      loading,
      reload,
      async signIn(email, password) {
        const result = await service.signIn(email, password);
        if (result.status === 'signedIn') await reload();
        return result;
      },
      async signOut() {
        await service.signOut();
        setUser(null);
      },
    }),
    [service, user, loading, reload],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
