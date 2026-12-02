import React from 'react';
import { GitCommitHorizontal } from 'lucide-react';
import type { MigrationComparison, SnapshotOrigin, SystemSnapshot } from '../../types/comparison';

export interface SnapshotSummaryProps {
  comparison: MigrationComparison;
  compact?: boolean;
}

interface SnapshotColumnConfig {
  origin: SnapshotOrigin;
  heading: string;
  snapshot: SystemSnapshot;
  badgeClasses: string;
  dotClasses: string;
}

/** Renders a two-column summary of the Legacy System and Target System snapshots for a comparison. */
export const SnapshotSummary: React.FC<SnapshotSummaryProps> = ({
  comparison,
  compact = false,
}) => {
  const columns: SnapshotColumnConfig[] = [
    {
      origin: 'legacy',
      heading: 'Legacy System',
      snapshot: comparison.legacy,
      badgeClasses: 'bg-[#f5f5f5] text-[#525252] border-[#e5e5e5]',
      dotClasses: 'bg-[#737373]',
    },
    {
      origin: 'target',
      heading: 'Target System',
      snapshot: comparison.target,
      badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
      dotClasses: 'bg-[#2563eb]',
    },
  ];

  const cardPadding = compact ? 'p-2.5' : 'p-3.5';
  const listSpacing = compact ? 'mt-2 space-y-1' : 'mt-2.5 space-y-1.5';

  return (
    <div
      className={`grid grid-cols-1 md:grid-cols-2 ${compact ? 'gap-2.5' : 'gap-3'}`}
      data-testid="snapshot-summary"
    >
      {columns.map((column) => (
        <section
          key={column.origin}
          aria-label={column.heading}
          className={`rounded-[6px] border border-[#ebebeb] bg-[#ffffff] ${cardPadding}`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#ebebeb]">
            <span
              className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[10px] font-mono font-medium uppercase tracking-wider ${column.badgeClasses}`}
            >
              <span className={`w-1.5 h-1.5 rounded-full ${column.dotClasses}`} />
              {column.heading}
            </span>
            <span className="text-xs font-mono text-[#171717] font-medium truncate">
              {column.snapshot.label}
            </span>
          </div>

          <ul className={listSpacing}>
            {column.snapshot.members.map((member) => (
              <li
                key={`${column.origin}:${member.component}:${member.repoId}`}
                className="flex flex-wrap items-center justify-between gap-2 text-xs font-mono bg-[#fafafa] border border-[#ebebeb] rounded-[4px] px-2 py-1"
              >
                <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                  <span className="font-semibold text-[#171717]">{member.component}</span>
                  <span className="text-[#a3a3a3]">·</span>
                  <span className="text-[#525252] truncate">{member.repoId}</span>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {member.ref && (
                    <span className="text-[11px] px-1.5 py-0.5 rounded-[3px] bg-[#ffffff] border border-[#ebebeb] text-[#525252]">
                      {member.ref}
                    </span>
                  )}
                  <span
                    title={member.commitSha}
                    className="inline-flex items-center gap-1 text-[11px] px-1.5 py-0.5 rounded-[3px] bg-[#ffffff] border border-[#ebebeb] text-[#737373]"
                  >
                    <GitCommitHorizontal className="w-3 h-3" />
                    {member.commitSha.slice(0, 8)}
                  </span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
};
