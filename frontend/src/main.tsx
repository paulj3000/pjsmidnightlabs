import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import { AppRoutes } from './App';
import { AuthProvider } from './auth/AuthContext';
import type { AuthService } from './auth/types';
import { ConfigError } from './components/ConfigError';
import { config, configProblems } from './config';
import './styles/global.css';

async function createAuth(): Promise<AuthService> {
  // Statically replaced by Vite so the mock provider is never bundled into production builds.
  if (import.meta.env.VITE_AUTH_MODE === 'mock' && import.meta.env.MODE !== 'production') {
    const { createMockAuth } = await import('./auth/mockAuth');
    return createMockAuth();
  }
  const { createCognitoAuth } = await import('./auth/cognitoAuth');
  return createCognitoAuth(config);
}

const root = createRoot(document.getElementById('root')!);
const problems = configProblems();
if (problems.length) {
  root.render(<ConfigError problems={problems} />);
} else {
  void createAuth().then((auth) =>
    root.render(
      <StrictMode>
        <BrowserRouter>
          <AuthProvider service={auth}>
            <AppRoutes />
          </AuthProvider>
        </BrowserRouter>
      </StrictMode>,
    ),
  );
}
