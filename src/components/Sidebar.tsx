import {
  Activity,
  BarChart3,
  BookOpen,
  CalendarClock,
  CandlestickChart,
  Layers,
  LayoutDashboard,
  Radio,
  Settings,
  ShieldCheck,
  X,
} from 'lucide-react';

export type PageId =
  | 'overview'
  | 'live-market'
  | 'signals'
  | 'trades'
  | 'lots'
  | 'journal'
  | 'weekend'
  | 'analytics'
  | 'health'
  | 'settings';

export const NAV_ITEMS: Array<{ id: PageId; label: string; icon: typeof LayoutDashboard }> = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'live-market', label: 'Live Market', icon: CandlestickChart },
  { id: 'signals', label: 'Signal Monitor', icon: Radio },
  { id: 'trades', label: 'Trade Management', icon: Activity },
  { id: 'lots', label: 'Lot Management', icon: Layers },
  { id: 'journal', label: 'Trade Journal', icon: BookOpen },
  { id: 'weekend', label: 'Weekend Monitor', icon: CalendarClock },
  { id: 'analytics', label: 'Analytics', icon: BarChart3 },
  { id: 'health', label: 'System Health', icon: ShieldCheck },
  { id: 'settings', label: 'Settings', icon: Settings },
];

interface SidebarProps {
  activePage: PageId;
  onSelect: (id: PageId) => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  engineConnected: boolean;
  paperOnly: boolean;
}

export function Sidebar({
  activePage,
  onSelect,
  mobileOpen,
  onCloseMobile,
  engineConnected,
  paperOnly,
}: SidebarProps) {
  const navContent = (
    <div className="flex h-full flex-col bg-[#0E141F] border-r border-[#1E293B]">
      <div className="flex items-center justify-between px-5 h-16 border-b border-[#1E293B]">
        <span className="font-display text-lg font-semibold tracking-tight text-[#E6ECF5] whitespace-nowrap">
          GoldBot
        </span>
        <button
          type="button"
          onClick={onCloseMobile}
          className="lg:hidden p-1.5 text-[#93A1B5] hover:text-[#E6ECF5] rounded-md"
          aria-label="Close navigation menu"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-0.5" aria-label="Primary Navigation">
        {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
          const active = activePage === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => {
                onSelect(id);
                onCloseMobile();
              }}
              className={`w-full flex items-center gap-3 px-3 py-2.5 text-sm font-medium rounded-md transition-colors whitespace-nowrap ${
                active
                  ? 'bg-[#172133] text-[#E6ECF5]'
                  : 'text-[#93A1B5] hover:text-[#E6ECF5] hover:bg-[#131B2A]'
              }`}
            >
              <Icon
                className={`h-4 w-4 shrink-0 ${active ? 'text-[#C9A24B]' : 'text-[#64748B]'}`}
                strokeWidth={1.75}
              />
              <span className="truncate">{label}</span>
            </button>
          );
        })}
      </nav>

      <div className="px-5 py-4 border-t border-[#1E293B] space-y-1 text-xs text-[#64748B]">
        <div className="flex items-center justify-between">
          <span>Execution</span>
          <span className="font-mono text-[#93A1B5]">{paperOnly ? 'Paper Only' : 'Disabled'}</span>
        </div>
        <div className="flex items-center justify-between">
          <span>Python Engine</span>
          <span className={engineConnected ? 'font-mono text-[#22A06B]' : 'font-mono text-[#D99126]'}>
            {engineConnected ? 'Connected' : 'Disconnected'}
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span>Instrument</span>
          <span className="font-mono text-[#93A1B5]">XAUTUSD · 5m</span>
        </div>
      </div>
    </div>
  );

  return (
    <>
      <aside className="hidden lg:block w-60 shrink-0 h-screen sticky top-0">{navContent}</aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div
            className="fixed inset-0 bg-black/60"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative w-64 max-w-[80vw] h-full z-10">{navContent}</aside>
        </div>
      )}
    </>
  );
}
