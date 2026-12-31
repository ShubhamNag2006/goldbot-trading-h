import { Menu, RefreshCw } from 'lucide-react';
import { NAV_ITEMS, type PageId } from './Sidebar.tsx';

interface TopBarProps {
  activePage: PageId;
  onOpenMobileMenu: () => void;
  onRefresh: () => void;
  refreshing: boolean;
  onEmergencyPause: () => void;
  entriesPaused: boolean;
  engineConnected: boolean;
}

export function TopBar({
  activePage,
  onOpenMobileMenu,
  onRefresh,
  refreshing,
  onEmergencyPause,
  entriesPaused,
  engineConnected,
}: TopBarProps) {
  const current = NAV_ITEMS.find((n) => n.id === activePage)?.label || 'Overview';

  return (
    <header className="sticky top-0 z-30 h-16 bg-[#0B0F17]/95 backdrop-blur border-b border-[#1E293B] px-4 lg:px-8 flex items-center justify-between gap-6">
      <div className="flex items-center gap-3 min-w-0">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          className="lg:hidden p-2 text-[#93A1B5] hover:text-[#E6ECF5] rounded-md"
          aria-label="Open navigation menu"
        >
          <Menu className="h-5 w-5" />
        </button>
        <div className="flex items-center gap-2 text-sm min-w-0 whitespace-nowrap">
          <span className="text-[#64748B] hidden sm:inline">GoldBot</span>
          <span className="text-[#334155] hidden sm:inline" aria-hidden="true">/</span>
          <h1 className="font-display text-base font-semibold text-[#E6ECF5] truncate">{current}</h1>
        </div>
      </div>

      <div className="flex items-center gap-3 shrink-0">
        <button
          type="button"
          onClick={onRefresh}
          disabled={refreshing}
          className="inline-flex items-center gap-2 px-3 py-2 text-xs font-medium text-[#CBD5E1] border border-[#1E293B] hover:border-[#334155] rounded-md transition-colors whitespace-nowrap shrink-0 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
          <span className="hidden sm:inline">Refresh</span>
        </button>
        <button
          type="button"
          onClick={onEmergencyPause}
          className={`px-4 py-2 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
            engineConnected && !entriesPaused
              ? 'bg-[#D14343] text-white hover:bg-[#B83232]'
              : 'bg-[#172133] text-[#E6ECF5] border border-[#2B3A50] hover:bg-[#1E2B42]'
          }`}
        >
          {engineConnected ? (entriesPaused ? 'Resume Entries' : 'Pause Entries') : 'Engine Offline'}
        </button>
      </div>
    </header>
  );
}
