/**
 * AI QA Manager (v0.7, §27–34 and §51): dashboard and analysis pages under /ai/qa. Every analysis is advisory: it
 * reads the account's QA records, cites evidence and only proposes changes (Recommendation Center). It never marks a
 * test as passed and never changes a QA record by itself.
 */
import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router';
import { PageHeader, Tabs } from '../../../../components/Platform';
import { Loading } from '../../../../components/States';
import Dashboard from './Dashboard';

const named = <K extends string>(load: () => Promise<Record<K, React.ComponentType>>, name: K) =>
  lazy(() => load().then((m) => ({ default: m[name] })));
const loadDesign = () => import('./TestDesign');
const loadAnalyses = () => import('./Analyses');
const TestPlanPage = named(loadDesign, 'TestPlanPage');
const TestCasesPage = named(loadDesign, 'TestCasesPage');
const ManagerReportPage = named(loadAnalyses, 'ManagerReportPage');
const RegressionPage = named(loadAnalyses, 'RegressionPage');
const CoveragePage = named(loadAnalyses, 'CoveragePage');
const DefectAnalysisPage = named(loadAnalyses, 'DefectAnalysisPage');
const FailureAnalysisPage = named(loadAnalyses, 'FailureAnalysisPage');
const ManualAssistant = lazy(() => import('./ManualAssistant'));
const VisualReview = lazy(() => import('./VisualReview'));

// eslint-disable-next-line react-refresh/only-export-components
export const QA_TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'manager', label: 'QA report' },
  { id: 'plan', label: 'Test plan' },
  { id: 'cases', label: 'Test cases' },
  { id: 'manual', label: 'Manual assistant' },
  { id: 'visual', label: 'Visual QA' },
  { id: 'regression', label: 'Regression' },
  { id: 'coverage', label: 'Coverage' },
  { id: 'defects', label: 'Defects' },
  { id: 'failures', label: 'Test failures' },
];

export default function AiQa() {
  return (
    <>
      <PageHeader
        title="AI QA Manager"
        description="Test plans and cases, manual testing help, visual QA, regression, coverage, defect and test failure analysis — advisory, with cited evidence. AI never marks a test as passed; changes are only proposed."
      />
      <Tabs base="/ai/qa" tabs={QA_TABS} label="AI QA Manager" />
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route index element={<Dashboard />} />
          <Route path="manager" element={<ManagerReportPage />} />
          <Route path="plan" element={<TestPlanPage />} />
          <Route path="cases" element={<TestCasesPage />} />
          <Route path="manual" element={<ManualAssistant />} />
          <Route path="visual" element={<VisualReview />} />
          <Route path="regression" element={<RegressionPage />} />
          <Route path="coverage" element={<CoveragePage />} />
          <Route path="defects" element={<DefectAnalysisPage />} />
          <Route path="failures" element={<FailureAnalysisPage />} />
        </Routes>
      </Suspense>
    </>
  );
}
