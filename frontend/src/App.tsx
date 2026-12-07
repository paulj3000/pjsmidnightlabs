import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router';
import { DocsLayout } from './pages/public/docs/DocsLayout';
import { QA_DOCS } from './pages/public/docs/qaDocs';
import {
  AI_DOCS,
  AI_DOC_LINKS,
  INTEGRATION_DOCS,
  INTEGRATION_DOC_LINKS,
  ORCHESTRATOR_DOCS,
  ORCHESTRATOR_DOC_LINKS,
  PLATFORM_DOCS,
  PLATFORM_DOC_LINKS,
  TASK_DOCS,
  TASK_DOC_LINKS,
} from './pages/public/docs/workDocs';
import { RequireAuth } from './auth/RequireAuth';
import { Loading } from './components/States';
import { AppLayout } from './layouts/AppLayout';
import { PublicLayout } from './layouts/PublicLayout';
import { ApiProvider } from './services/ApiContext';
import { RealtimeProvider } from './services/RealtimeProvider';
import type { PmlApi } from './services/api';
import Home from './pages/public/Home';
import SignIn from './pages/public/SignIn';
import SignUp from './pages/public/SignUp';
import ConfirmAccount from './pages/public/ConfirmAccount';
import ForgotPassword from './pages/public/ForgotPassword';
import ResetPassword from './pages/public/ResetPassword';
import NotFound from './pages/NotFound';
import { MODULES } from './modules/registry';

const DocsHome = lazy(() => import('./pages/public/docs/DocsHome'));
const DocsIntegration = lazy(() => import('./pages/public/docs/Integration'));
const GitHubIntegration = lazy(() => import('./pages/public/docs/GitHubIntegration'));
const Notifications = lazy(() => import('./pages/app/Notifications'));
// v0.6 AI Project Manager (PML02). Registered here rather than in MODULES so it adds no navigation entry (PML03 owns the AI nav).
const AiPm = lazy(() => import('./pages/app/ai/pm/AiPm'));
// Quality Assurance help pages: one lazy chunk per document, all rendered by the generic MarkdownDoc.
const QA_DOC_PAGES = QA_DOCS.map((doc) => ({
  path: doc.path,
  Page: lazy(() => import('./pages/public/docs/QaDocPage').then((m) => m.loadQaDocPage(doc))),
}));
// Task Manager, Integrations (v0.4), Remote orchestration (v0.5), Operations (v0.5.1) and AI (v0.6) help pages, rendered the same way.
const WORK_DOC_PAGES = [
  ...TASK_DOCS.map((doc) => ({ doc, links: TASK_DOC_LINKS })),
  ...INTEGRATION_DOCS.map((doc) => ({ doc, links: INTEGRATION_DOC_LINKS })),
  ...ORCHESTRATOR_DOCS.map((doc) => ({ doc, links: ORCHESTRATOR_DOC_LINKS })),
  ...PLATFORM_DOCS.map((doc) => ({ doc, links: PLATFORM_DOC_LINKS })),
  ...AI_DOCS.map((doc) => ({ doc, links: AI_DOC_LINKS })),
].map(({ doc, links }) => ({
  path: doc.path,
  Page: lazy(() => import('./pages/public/docs/WorkDocPage').then((m) => m.loadWorkDocPage(doc, links))),
}));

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
          <Route path="docs" element={<DocsLayout />}>
            <Route index element={<DocsHome />} />
            <Route path="integration" element={<DocsIntegration />} />
            <Route path="github-integration" element={<GitHubIntegration />} />
            {QA_DOC_PAGES.map(({ path, Page }) => (
              <Route key={path} path={path} element={<Page />} />
            ))}
            <Route path="qa-automated" element={<Navigate to="/docs/qa/automated" replace />} />
            {WORK_DOC_PAGES.map(({ path, Page }) => (
              <Route key={path} path={path} element={<Page />} />
            ))}
          </Route>
        </Route>
        <Route element={<RequireAuth />}>
          <Route
            element={
              <ApiProvider api={api}>
                <RealtimeProvider>
                  <AppLayout />
                </RealtimeProvider>
              </ApiProvider>
            }
          >
            {MODULES.flatMap((m) =>
              m.routes.map(({ path, element: Page }) => <Route key={path} path={path} element={<Page />} />),
            )}
            <Route path="notifications" element={<Notifications />} />
            <Route path="ai/pm/*" element={<AiPm />} />
          </Route>
        </Route>
        <Route element={<PublicLayout />}>
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
