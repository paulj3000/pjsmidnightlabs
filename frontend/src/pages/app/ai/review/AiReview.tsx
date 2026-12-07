/**
 * AI Code Review Manager (v0.7, spec sections 36-47 and 52): dashboard, reviews of exact commits, findings with
 * verified source references, verification ledger, release readiness and workflow templates under /ai/review.
 * Every result is advisory: it is never an approval, nothing is posted to GitHub and nothing runs automatically.
 */
import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router';
import { PageHeader, Tabs } from '../../../../components/Platform';
import { Loading } from '../../../../components/States';
import ReviewDashboard from './ReviewDashboard';

const Reviews = lazy(() => import('./Reviews'));
const ReviewDetail = lazy(() => import('./ReviewDetail'));
const ReleaseReadiness = lazy(() => import('./ReleaseReadiness'));
const WorkflowTemplates = lazy(() => import('./WorkflowTemplates'));

// eslint-disable-next-line react-refresh/only-export-components
export const REVIEW_TABS = [
  { id: 'dashboard', label: 'Dashboard' },
  { id: 'reviews', label: 'Reviews' },
  { id: 'readiness', label: 'Release readiness' },
  { id: 'templates', label: 'Workflow templates' },
];

export default function AiReview() {
  return (
    <>
      <PageHeader
        title="AI Code Review"
        description="Advisory code, security and architecture reviews of exact commits in your linked repositories. Findings are recommendations to verify; they never approve a release and nothing is posted to GitHub."
      />
      <Tabs base="/ai/review" tabs={REVIEW_TABS} label="AI Code Review" />
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route index element={<ReviewDashboard />} />
          <Route path="reviews" element={<Reviews />} />
          <Route path="reviews/:reviewId" element={<ReviewDetail />} />
          <Route path="readiness" element={<ReleaseReadiness />} />
          <Route path="templates" element={<WorkflowTemplates />} />
        </Routes>
      </Suspense>
    </>
  );
}
