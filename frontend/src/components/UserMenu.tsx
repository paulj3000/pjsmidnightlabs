import { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router';
import type { AuthUser } from '../auth/types';
import { gravatarUrl } from '../utils/gravatar';

function initials(user: AuthUser): string {
  const source = (user.name || user.email || '?').trim();
  const parts = source.split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? '?') + (parts.length > 1 && user.name ? parts[1][0] : '')).toUpperCase();
}

export function Avatar({ user, size = 32 }: { user: AuthUser; size?: number }) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    void gravatarUrl(user.email, size * 2).then((u) => live && setSrc(u));
    return () => {
      live = false;
    };
  }, [user.email, size]);
  const style = { width: size, height: size };
  if (src && !failed) {
    return (
      <img
        src={src}
        alt=""
        style={style}
        className="flex-none rounded-full border border-line-strong bg-elev"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
      />
    );
  }
  return (
    <span
      style={style}
      aria-hidden="true"
      className="inline-flex flex-none items-center justify-center rounded-full border border-line-strong bg-accent/20 text-[0.8rem] font-semibold text-ink"
    >
      {initials(user)}
    </span>
  );
}

/** Account menu in the top bar (avatar button → dropdown, like github.com). */
export function UserMenu({ user, onSignOut }: { user: AuthUser; onSignOut: () => void }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const close = () => setOpen(false);
  const item =
    'block w-full rounded-control px-3 py-1.5 text-left text-ink no-underline! hover:bg-hover cursor-pointer border-0 bg-transparent text-[0.9rem]';

  return (
    <div className="relative" ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        aria-label="Open user menu"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen((o) => !o)}
        className="flex cursor-pointer items-center gap-1 rounded-full border-0 bg-transparent p-0.5 text-muted hover:text-ink"
      >
        <Avatar user={user} />
        <span aria-hidden="true" className="text-[0.7rem]">
          ▾
        </span>
      </button>
      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label="User menu"
          className="absolute right-0 z-50 mt-2 w-[260px] rounded-card border border-line-strong bg-card p-2 shadow-xl"
        >
          <div className="flex items-center gap-3 px-3 py-2">
            <Avatar user={user} size={36} />
            <div className="min-w-0">
              {user.name && <div className="truncate font-semibold">{user.name}</div>}
              <div className="truncate text-[0.85rem] text-muted" title={user.email}>
                {user.email}
              </div>
            </div>
          </div>
          <hr className="my-2 border-line" />
          <Link role="menuitem" to="/dashboard" className={item} onClick={close}>
            Dashboard
          </Link>
          <Link role="menuitem" to="/settings" className={item} onClick={close}>
            Settings
          </Link>
          <Link role="menuitem" to="/api-keys" className={item} onClick={close}>
            API keys
          </Link>
          <Link role="menuitem" to="/docs" className={item} onClick={close}>
            Docs
          </Link>
          <hr className="my-2 border-line" />
          <button
            role="menuitem"
            type="button"
            className={item}
            onClick={() => {
              close();
              onSignOut();
            }}
          >
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}
