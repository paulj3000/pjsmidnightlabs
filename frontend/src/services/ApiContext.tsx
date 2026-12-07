import { createContext, useContext, useMemo, type ReactNode } from 'react';
import { useNavigate } from 'react-router';
import { useAuth } from '../auth/useAuth';
import { getServiceConfig } from '../config/services';
import { createApi, type PmlApi } from './api';
import { createServiceClients } from './serviceClients';

const ApiContext = createContext<PmlApi | null>(null);

export function ApiProvider({ children, api }: { children: ReactNode; api?: PmlApi }) {
  const { service, signOut } = useAuth();
  const navigate = useNavigate();
  const value = useMemo(() => {
    if (api) return api;
    const clients = createServiceClients(
      getServiceConfig(),
      (force) => service.getAccessToken(force),
      () => {
        void signOut().then(() => navigate('/signin?expired=1', { replace: true }));
      },
    );
    return createApi(clients.core, clients.ai);
  }, [api, service, signOut, navigate]);
  return <ApiContext.Provider value={value}>{children}</ApiContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useApi(): PmlApi {
  const ctx = useContext(ApiContext);
  if (!ctx) throw new Error('useApi must be used inside <ApiProvider>');
  return ctx;
}
