import { useState } from 'react';
import { Link } from 'react-router';
import type { Message } from '../types/api';
import { formatDateTime, relativeTime } from '../utils/format';
import { StatusBadge } from './Badges';
import { CopyButton } from './CopyButton';
import { DataSummary, RawJson } from './JsonView';

export function MessageCard({
  message,
  showAgent = true,
  dateStyle,
}: {
  message: Message;
  showAgent?: boolean;
  dateStyle?: 'locale' | 'iso';
}) {
  const [raw, setRaw] = useState(false);
  return (
    <article className="rounded-card border border-line bg-elev px-4 py-[0.9rem]" data-testid="message-card">
      <header className="flex flex-wrap justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2.5 text-[0.85rem]">
          {showAgent && (
            <Link
              to={`/agents/${encodeURIComponent(message.agent_id)}`}
              className="font-semibold wrap-anywhere"
            >
              {message.agent_name}
            </Link>
          )}
          <time dateTime={message.received_at} title={formatDateTime(message.received_at, 'iso')}>
            {formatDateTime(message.received_at, dateStyle)}
          </time>
          <span className="text-muted">{relativeTime(message.received_at)}</span>
          {message.status && <StatusBadge status={message.status} />}
          {message.source === 'legacy-s3' && <span className="badge badge-neutral">Imported</span>}
        </div>
        <div className="flex flex-wrap gap-1">
          <CopyButton text={message.message} label="Copy message" />
          {message.data && <CopyButton text={JSON.stringify(message.data, null, 2)} label="Copy data" />}
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-pressed={raw}
            onClick={() => setRaw((r) => !r)}
          >
            {raw ? 'Formatted' : 'Raw JSON'}
          </button>
        </div>
      </header>
      <p className="my-2 whitespace-pre-wrap wrap-anywhere">{message.message}</p>
      {raw ? (
        <RawJson
          value={{
            message_id: message.message_id,
            agent: message.agent_name,
            message: message.message,
            ...(message.status ? { status: message.status } : {}),
            data: message.data,
            received_at: message.received_at,
          }}
        />
      ) : (
        message.data && (
          <details
            className="[&_summary]:mb-1.5 [&_summary]:cursor-pointer [&_summary]:text-[0.82rem] [&_summary]:text-muted"
            open
          >
            <summary>Data</summary>
            <DataSummary data={message.data} />
          </details>
        )
      )}
    </article>
  );
}
