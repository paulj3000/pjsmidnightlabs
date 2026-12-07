/**
 * AI Project Manager (v0.6, §50): dashboard and analysis pages under /ai/pm. Every analysis is advisory: it reads
 * your project data, cites evidence and only proposes changes (Recommendation Center); it never changes anything.
 */
import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router';
import { PageHeader, Tabs } from '../../../../components/Platform';
import { Loading } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import Overview from './Overview';

const ProjectStatus = lazy(() => import('./ProjectStatus'));
const Portfolio = lazy(() => import('./Portfolio'));
const Prioritization = lazy(() => import('./Prioritization'));
const RequirementsGenerator = lazy(() => import('./RequirementsGenerator'));
const DevelopmentPlanner = lazy(() => import('./DevelopmentPlanner'));
const Risks = lazy(() => import('./Risks'));
const Reports = lazy(() => import('./Reports'));

// eslint-disable-next-line react-refresh/only-export-components
export const PM_TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'status', label: 'Project status' },
  { id: 'portfolio', label: 'Portfolio' },
  { id: 'prioritization', label: 'Prioritization' },
  { id: 'requirements', label: 'Requirements' },
  { id: 'planning', label: 'Planning' },
  { id: 'risks', label: 'Risks' },
  { id: 'reports', label: 'Reports' },
];

function Dashboard() {
  useDocumentTitle('AI Project Manager');
  return <Overview />;
}

export default function AiPm() {
  return (
    <>
      <PageHeader
        title="AI Project Manager"
        description="Status, portfolio, prioritization, requirements, planning, risks and reports — advisory analyses with cited evidence. Changes are only proposed, never applied."
      />
      <Tabs base="/ai/pm" tabs={PM_TABS} label="AI Project Manager" />
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route index element={<Dashboard />} />
          <Route path="status" element={<ProjectStatus />} />
          <Route path="portfolio" element={<Portfolio />} />
          <Route path="prioritization" element={<Prioritization />} />
          <Route path="requirements" element={<RequirementsGenerator />} />
          <Route path="planning" element={<DevelopmentPlanner />} />
          <Route path="risks" element={<Risks />} />
          <Route path="reports" element={<Reports />} />
        </Routes>
      </Suspense>
    </>
  );
}
