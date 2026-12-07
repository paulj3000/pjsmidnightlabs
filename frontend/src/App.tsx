import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router';
import { RequireAuth } from './auth/RequireAuth';
import { Loading } from './components/States';
import { AppLayout } from './layouts/AppLayout';
import { PublicLayout } from './layouts/PublicLayout';
import { ApiProvider } from './services/ApiContext';
import type { PmlApi } from './services/api';
import Home from './pages/public/Home';
import SignIn from './pages/public/SignIn';
import SignUp from './pages/public/SignUp';
import ConfirmAccount from './pages/public/ConfirmAccount';
import ForgotPassword from './pages/public/ForgotPassword';
import ResetPassword from './pages/public/ResetPassword';
import NotFound from './pages/NotFound';

const Docs = lazy(() => import('./pages/public/Docs'));
const Dashboard = lazy(() => import('./pages/app/Dashboard'));
const Agents = lazy(() => import('./pages/app/Agents'));
const AgentDetail = lazy(() => import('./pages/app/AgentDetail'));
const Messages = lazy(() => import('./pages/app/Messages'));
const ApiKeys = lazy(() => import('./pages/app/ApiKeys'));
const Integration = lazy(() => import('./pages/app/Integration'));
const AccountSettings = lazy(() => import('./pages/app/AccountSettings'));

export function AppRoutes({ api }: { api?: PmlApi }) {
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route element={<PublicLayout />}>
          <Route index element={<Home />} />
          <Route path="signup" element={<SignUp />} />
          <Route path="confirm" element={<ConfirmAccount />} />
          <Route path="signin" element={<SignIn />} />
          <Route path="forgot-password" element={<ForgotPassword />} />
          <Route path="reset-password" element={<ResetPassword />} />
          <Route path="docs" element={<Docs />} />
        </Route>
        <Route element={<RequireAuth />}>
          <Route
            element={
              <ApiProvider api={api}>
                <AppLayout />
              </ApiProvider>
            }
          >
            <Route path="dashboard" element={<Dashboard />} />
            <Route path="agents" element={<Agents />} />
            <Route path="agents/:agentId" element={<AgentDetail />} />
            <Route path="messages" element={<Messages />} />
            <Route path="api-keys" element={<ApiKeys />} />
            <Route path="integration" element={<Integration />} />
            <Route path="settings" element={<AccountSettings />} />
          </Route>
        </Route>
        <Route element={<PublicLayout />}>
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
