import { useEffect } from 'react';

export function useDocumentTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} · Pjs Midnight Labs` : 'Pjs Midnight Labs';
  }, [title]);
}
