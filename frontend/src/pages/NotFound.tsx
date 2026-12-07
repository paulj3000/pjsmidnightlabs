import { Link } from 'react-router';
import { useDocumentTitle } from '../hooks/useDocumentTitle';

export default function NotFound() {
  useDocumentTitle('Not found');
  return (
    <div className="mx-auto flex max-w-[1280px] flex-col items-center gap-2 px-4 py-8 text-center">
      <h1>Page not found</h1>
      <p className="text-muted">The page you were looking for does not exist.</p>
      <Link to="/" className="btn btn-secondary">
        Go home
      </Link>
    </div>
  );
}
