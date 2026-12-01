import React, { useState } from 'react';
import { Terminal, Layers, RefreshCw, GitBranch, GitCompare, ChevronDown } from 'lucide-react';
import { useComparison } from '../context/comparisonContext';
import { HealthStatus } from '../services/api';
import { APP_VIEWS, buildViewHref, isPlainLeftClick } from '../services/viewRouting';
import type { AppView } from '../types/comparison';
import { SnapshotSummary } from './common/SnapshotSummary';

export interface NavbarProps {
  health: HealthStatus;
  onRefreshHealth: () => void;
}

const VIEW_ICONS: Record<AppView, React.ComponentType<{ className?: string }>> = {
  chat: Terminal,
  diff: GitCompare,
  arc42: Layers,
};

export const Navbar: React.FC<NavbarProps> = ({
  health,
  onRefreshHealth,
}) => {
  const { activeView, comparison, comparisons, selectView, selectComparison } = useComparison();
  const [showSnapshots, setShowSnapshots] = useState(false);

  return (
    <header className="sticky top-0 z-50 border-b border-[#ebebeb] bg-[#fafafa]/90 backdrop-blur-md px-6 py-2.5">
      <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-4">
        {/* Brand */}
        <div className="flex items-center gap-3">
          <div className="w-7 h-7 rounded-[6px] bg-[#171717] flex items-center justify-center text-[#ffffff] shadow-[0_1px_2px_rgba(0,0,0,0.1)]">
            <span className="font-bold text-xs select-none">▲</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="font-semibold text-sm text-[#171717] tracking-tight">SunsetTracker</span>
            <span className="text-[10px] font-mono uppercase tracking-wider px-1.5 py-0.5 rounded-[3px] bg-[#f5f5f5] text-[#525252] border border-[#ebebeb]">
              v0.1.0-alpha
            </span>
          </div>
        </div>

        {/* View Switcher Tabs */}
        <nav aria-label="Views" className="flex flex-wrap items-center gap-1 bg-[#ebebeb] p-0.5 rounded-[6px]">
          {APP_VIEWS.map((view) => {
            const Icon = VIEW_ICONS[view.id];
            const isActive = activeView === view.id;

            return (
              <a
                key={view.id}
                href={buildViewHref(view.id, comparison.id)}
                aria-current={isActive ? 'page' : undefined}
                onClick={(e) => {
                  if (!isPlainLeftClick(e)) {
                    return;
                  }
                  e.preventDefault();
                  selectView(view.id);
                }}
                className={`flex items-center gap-1.5 px-3 py-1 rounded-[5px] text-xs font-mono transition-all ${
                  isActive
                    ? 'bg-[#ffffff] text-[#171717] font-semibold shadow-[0_1px_2px_rgba(0,0,0,0.06)]'
                    : 'text-[#737373] hover:text-[#171717]'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{view.label}</span>
              </a>
            );
          })}
        </nav>

        {/* Right Controls */}
        <div className="flex flex-wrap items-center gap-2.5">
          {/* Migration Comparison Selector */}
          <div className="flex items-center gap-1.5 text-xs font-mono">
            <span className="text-[#a3a3a3] text-[11px] hidden sm:inline">Comparison:</span>
            <select
              aria-label="Migration comparison"
              value={comparison.id}
              onChange={(e) => selectComparison(e.target.value)}
              className="bg-[#ffffff] text-[#171717] border border-[#ebebeb] rounded-[5px] px-2 py-1 text-xs focus:ring-1 focus:ring-[#171717] outline-none font-mono max-w-[260px]"
            >
              {comparisons.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                </option>
              ))}
            </select>
          </div>

          {/* Snapshot Inspector Toggle */}
          <button
            type="button"
            aria-expanded={showSnapshots}
            onClick={() => setShowSnapshots((prev) => !prev)}
            className={`flex items-center gap-1.5 px-2.5 py-1 rounded-[5px] border text-[11px] font-mono transition-colors ${
              showSnapshots
                ? 'bg-[#171717] text-[#ffffff] border-[#171717]'
                : 'bg-[#ffffff] text-[#525252] border-[#ebebeb] hover:border-[#171717]'
            }`}
          >
            <span>Snapshots</span>
            <ChevronDown className={`w-3 h-3 transition-transform ${showSnapshots ? 'rotate-180' : ''}`} />
          </button>

          {/* Connection Status Indicator */}
          <button
            type="button"
            onClick={onRefreshHealth}
            title={`${health.message} - Click to re-verify`}
            className="flex items-center gap-1.5 px-2.5 py-1 rounded-[5px] bg-[#ffffff] border border-[#ebebeb] text-[11px] font-mono text-[#525252] hover:border-[#171717] transition-colors"
          >
            <span className={`w-1.5 h-1.5 rounded-full ${health.backendAvailable ? 'bg-[#059669]' : 'bg-[#d97706]'}`}></span>
            <span>{health.backendAvailable ? 'API Online' : 'Mock Mode'}</span>
            {health.backendAvailable && health.model !== 'none' && (
              <span className="text-[#a3a3a3] hidden md:inline">· {health.model}</span>
            )}
            <RefreshCw className="w-3 h-3 text-[#a3a3a3] hover:text-[#171717]" />
          </button>

          {/* GitHub Repo */}
          <a
            href="https://github.com/amosproj/amos2026ws01-legacy-migrator"
            target="_blank"
            rel="noopener noreferrer"
            title="Open Repository on GitHub"
            className="flex items-center gap-1 px-2 py-1 text-[#737373] hover:text-[#171717] bg-[#ffffff] border border-[#ebebeb] hover:border-[#171717] rounded-[5px] text-xs font-mono transition-colors"
          >
            <GitBranch className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">amosproj</span>
          </a>
        </div>
      </div>

      {showSnapshots && (
        <div className="max-w-7xl mx-auto mt-2.5 pt-2.5 border-t border-[#ebebeb]">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <span className="text-xs font-mono font-semibold text-[#171717]">
              {comparison.title}
            </span>
            <span className="text-[11px] text-[#525252]">{comparison.summary}</span>
          </div>
          <SnapshotSummary comparison={comparison} compact />
        </div>
      )}
    </header>
  );
};
