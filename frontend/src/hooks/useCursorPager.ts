import { useCallback, useState } from 'react';

/** Keeps a stack of server-issued cursors so users can page forward and back. */
export function useCursorPager(resetKey: string) {
  const [state, setState] = useState<{ key: string; stack: (string | undefined)[] }>({
    key: resetKey,
    stack: [undefined],
  });
  const stack = state.key === resetKey ? state.stack : [undefined];
  if (state.key !== resetKey) setState({ key: resetKey, stack: [undefined] });
  const cursor = stack[stack.length - 1];
  const next = useCallback((nextCursor: string | null | undefined) => {
    if (nextCursor) setState((s) => ({ key: s.key, stack: [...s.stack, nextCursor] }));
  }, []);
  const prev = useCallback(
    () => setState((s) => ({ key: s.key, stack: s.stack.length > 1 ? s.stack.slice(0, -1) : s.stack })),
    [],
  );
  return { cursor, page: stack.length, next, prev };
}
