import { createContext, useContext, useMemo, type ReactNode } from 'react';
import { useNavigate } from 'react-router';
import { useAuth } from '../auth/useAuth';
import { config } from '../config';
import { createApi, type PmlApi } from './api';
import { ApiClient } from './apiClient';

const ApiContext = createContext<PmlApi | null>(null);

export function ApiProvider({ children, api }: { children: ReactNode; api?: PmlApi }) {
  const { service, signOut } = useAuth();
  const navigate = useNavigate();
  const value = useMemo(() => {
    if (api) return api;
    const client = new ApiClient(
      config.apiUrl,
      (force) => service.getAccessToken(force),
      () => {
        void signOut().then(() => navigate('/signin?expired=1', { replace: true }));
      },
    );
    return createApi(client);
  }, [api, service, signOut, navigate]);
  return <ApiContext.Provider value={value}>{children}</ApiContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useApi(): PmlApi {
  const ctx = useContext(ApiContext);
  if (!ctx) throw new Error('useApi must be used inside <ApiProvider>');
  return ctx;
}
