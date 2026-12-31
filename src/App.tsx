import { useCallback, useEffect, useState } from 'react';
import type {
  CandlePoint,
  EngineJournalResponse,
  EngineSnapshot,
  MarketSnapshot,
  SignalView,
  SupervisionMode,
} from '../shared/apiContracts.ts';
import {
  fetchEngineJournal,
  fetchEngineState,
  fetchMarketCandles,
  fetchMarketSnapshot,
  sendOperatorAction,
  type OperatorActionPayload,
} from './lib/api.ts';
import { Sidebar, type PageId } from './components/Sidebar.tsx';
import { TopBar } from './components/TopBar.tsx';
import { OperatorModal } from './components/OperatorModal.tsx';
import { OverviewPage } from './pages/OverviewPage.tsx';
import { LiveMarketPage } from './pages/LiveMarketPage.tsx';
import { SignalMonitorPage } from './pages/SignalMonitorPage.tsx';
import { TradeManagementPage } from './pages/TradeManagementPage.tsx';
import { LotManagementPage } from './pages/LotManagementPage.tsx';
import { TradeJournalPage } from './pages/TradeJournalPage.tsx';
import { WeekendMonitorPage } from './pages/WeekendMonitorPage.tsx';
import { AnalyticsPage } from './pages/AnalyticsPage.tsx';
import { SystemHealthPage } from './pages/SystemHealthPage.tsx';
import { SettingsPage } from './pages/SettingsPage.tsx';

const EMPTY_MARKET: MarketSnapshot = {
  source: 'DELTA_PUBLIC_API',
  product: null,
  mark_price: null,
  spot_price: null,
  last_close: null,
  day_open: null,
  day_high: null,
  day_low: null,
  volume: null,
  timestamp_epoch: 0,
  fetched_at_epoch: 0,
  stale_warning: true,
  api_ok: false,
  error: 'Loading live market data…',
  session: {
    status: 'OPEN',
    dst_mode: 'EST',
    ist_timestamp: '—',
    utc_timestamp: '—',
    weekly_open_ist: 'Monday 04:30 IST',
    weekly_close_ist: 'Saturday 03:30 IST',
    daily_rollover_ist: 'Tue–Fri 03:30–04:30 IST',
    allows_ema_and_signals: true,
    allows_position_management: true,
  },
};

const EMPTY_ENGINE: EngineSnapshot = {
  engine_connected: false,
  engine_running: false,
  engine_url_configured: false,
  connection_message: 'Checking Python engine connection…',
  trading_mode: 'PAPER_ONLY',
  allow_private_endpoints: false,
  allow_order_placement: false,
  allow_live_trading: false,
  supervision_mode: 'AUTOMATIC',
  engine_status: 'PYTHON_ENGINE_OFFLINE',
  entries_paused: true,
  cycle_phase: 'OBSERVATION',
  observation_losses: 0,
  lot_step: 0,
  lot_sequence: [100, 200, 400, 900, 1800],
  current_quantity: 100,
  awaiting_ema_band_touch: false,
  ema_cross_paused: false,
  recovery_review_required: false,
  stale_price_warning: true,
  last_mark_price: null,
  last_mark_price_epoch: 0,
  last_processed_candle_time: 0,
  ema_200_high: null,
  ema_200_low: null,
  ema_ready: false,
  ema_warmup_count: 0,
  observation_realized_pnl: '0.000000',
  real_eligible_realized_pnl: '0.000000',
  health: { delta_api_ok: false, db_ok: false, heartbeat_epoch: 0, last_error: '' },
  open_position: null,
  pending_order: null,
  pending_proposal: null,
  shadow_watch: null,
};

const EMPTY_JOURNAL: EngineJournalResponse = {
  connected: false,
  completed_trades: [],
  cancelled_records: [],
  events: [],
};

interface PendingModalAction {
  title: string;
  description: string;
  confirmLabel: string;
  destructive?: boolean;
  payload: OperatorActionPayload;
}

export default function App() {
  const [activePage, setActivePage] = useState<PageId>('overview');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [market, setMarket] = useState<MarketSnapshot>(EMPTY_MARKET);
  const [engine, setEngine] = useState<EngineSnapshot>(EMPTY_ENGINE);
  const [candles, setCandles] = useState<CandlePoint[]>([]);
  const [signals, setSignals] = useState<SignalView[]>([]);
  const [journal, setJournal] = useState<EngineJournalResponse>(EMPTY_JOURNAL);
  const [wsConnected, setWsConnected] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'info' | 'error'; text: string } | null>(null);
  const [modalAction, setModalAction] = useState<PendingModalAction | null>(null);

  const loadAll = useCallback(async () => {
    setRefreshing(true);
    try {
      const [m, c, e, j] = await Promise.all([
        fetchMarketSnapshot(),
        fetchMarketCandles(350),
        fetchEngineState(),
        fetchEngineJournal(),
      ]);
      setMarket(m);
      setCandles(c.candles);
      setSignals(c.signals);
      setEngine(e);
      setJournal(j);
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to refresh market and engine state.',
      });
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  // Real-time WebSocket stream with auto-reconnect
  useEffect(() => {
    let closed = false;
    let timer: number | undefined;
    let ws: WebSocket | null = null;

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${proto}//${window.location.host}/ws`);
      ws.onopen = () => setWsConnected(true);
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data) as {
            type: string;
            market?: MarketSnapshot;
            engine?: EngineSnapshot;
          };
          if (msg.market) setMarket(msg.market);
          if (msg.engine) setEngine(msg.engine);
        } catch {
          // ignore malformed payload
        }
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) {
          timer = window.setTimeout(connect, 5000);
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (timer) window.clearTimeout(timer);
      ws?.close();
    };
  }, []);

  const executeAction = async (payload: OperatorActionPayload, passcode?: string) => {
    const res = await sendOperatorAction(payload, passcode);
    if (!res.ok) {
      setNotice({ kind: 'error', text: res.error || 'Action failed.' });
    } else {
      setNotice({ kind: 'info', text: 'Operator action sent to Python engine.' });
      await loadAll();
    }
    setModalAction(null);
  };

  const requestAction = (action: PendingModalAction) => {
    if (!engine.engine_connected) {
      setActivePage('health');
      setNotice({
        kind: 'error',
        text: 'Python trading engine is disconnected. Deploy /python_engine and configure PYTHON_ENGINE_URL to run operator controls.',
      });
      return;
    }
    setModalAction(action);
  };

  const handleModeChange = (mode: SupervisionMode) => {
    requestAction({
      title: 'Change Supervision Mode',
      description: `Switch the Python trading engine supervision mode to ${mode.replace(/_/g, ' ')}. Existing open positions remain actively managed.`,
      confirmLabel: 'Confirm Mode',
      payload: { action: 'mode', mode },
    });
  };

  return (
    <div className="min-h-screen flex bg-[#0B0F17] text-[#E6ECF5]">
      <Sidebar
        activePage={activePage}
        onSelect={setActivePage}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        engineConnected={engine.engine_connected}
        paperOnly={engine.trading_mode === 'PAPER_ONLY'}
      />

      <div className="flex-1 min-w-0 flex flex-col">
        <TopBar
          activePage={activePage}
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
          onRefresh={loadAll}
          refreshing={refreshing}
          entriesPaused={engine.entries_paused}
          engineConnected={engine.engine_connected}
          onEmergencyPause={() =>
            requestAction(
              engine.entries_paused
                ? {
                    title: 'Resume New Entries',
                    description: 'Allow the Python engine to evaluate and accept new valid trading signals again.',
                    confirmLabel: 'Resume Entries',
                    payload: { action: 'resume' },
                  }
                : {
                    title: 'Pause New Entries',
                    description:
                      'Block all new signal entries immediately. Any open paper position or weekend shadow watch remains actively managed.',
                    confirmLabel: 'Pause Entries',
                    destructive: true,
                    payload: { action: 'pause', reason: 'Operator header emergency pause' },
                  },
            )
          }
        />

        <main className="flex-1 p-4 lg:p-8 max-w-[1440px] w-full mx-auto space-y-6">
          {notice && (
            <div
              className={`rounded-md border px-4 py-2.5 text-xs flex items-center justify-between gap-4 ${
                notice.kind === 'error'
                  ? 'border-[#5C2424] bg-[#1C1111] text-[#E59898]'
                  : 'border-[#1F4A37] bg-[#0F1C16] text-[#7BD4A9]'
              }`}
            >
              <span>{notice.text}</span>
              <button
                type="button"
                onClick={() => setNotice(null)}
                className="text-current opacity-75 hover:opacity-100 whitespace-nowrap"
              >
                Dismiss
              </button>
            </div>
          )}

          {activePage === 'overview' && (
            <OverviewPage
              market={market}
              engine={engine}
              candles={candles}
              signals={signals}
              journal={journal}
              onNavigate={setActivePage}
            />
          )}
          {activePage === 'live-market' && (
            <LiveMarketPage market={market} engine={engine} candles={candles} />
          )}
          {activePage === 'signals' && (
            <SignalMonitorPage
              signals={signals}
              engine={engine}
              onApprove={(proposal_id) =>
                requestAction({
                  title: 'Approve Paper Trade Proposal',
                  description:
                    'The Python engine will revalidate live Mark Price, EMA band, session status, and $20 boundaries before creating the pending stop-market order.',
                  confirmLabel: 'Approve Entry',
                  payload: { action: 'approve', proposal_id },
                })
              }
              onReject={(proposal_id) =>
                requestAction({
                  title: 'Reject Trade Proposal',
                  description:
                    'Reject this signal without changing observation counters or lot progression.',
                  confirmLabel: 'Reject Proposal',
                  destructive: true,
                  payload: { action: 'reject', proposal_id, note: 'Rejected by operator' },
                })
              }
            />
          )}
          {activePage === 'trades' && (
            <TradeManagementPage
              engine={engine}
              market={market}
              onStartEngine={() =>
                requestAction({
                  title: 'Start Python Engine Loop',
                  description: 'Begin autonomous 15-second Mark Price and closed 5m candle evaluation.',
                  confirmLabel: 'Start Engine',
                  payload: { action: 'start' },
                })
              }
              onPauseEntries={() =>
                requestAction({
                  title: 'Pause New Entries',
                  description: 'Pause new entries without abandoning any open position.',
                  confirmLabel: 'Pause Entries',
                  destructive: true,
                  payload: { action: 'pause' },
                })
              }
              onResumeEntries={() =>
                requestAction({
                  title: 'Resume New Entries',
                  description: 'Resume automatic evaluation of new signals.',
                  confirmLabel: 'Resume Entries',
                  payload: { action: 'resume' },
                })
              }
              onChangeMode={handleModeChange}
            />
          )}
          {activePage === 'lots' && <LotManagementPage engine={engine} journal={journal} />}
          {activePage === 'journal' && (
            <TradeJournalPage
              journal={journal}
              engineConnected={engine.engine_connected}
              onSyncSheets={() =>
                requestAction({
                  title: 'Sync Google Sheet (200EMA PIPELINE)',
                  description:
                    'Upload separated REAL TRADES, OBSERVATION, and CANCELLED SIGNALS tabs using server-side credentials.',
                  confirmLabel: 'Sync Sheet',
                  payload: { action: 'sync_sheets' },
                })
              }
            />
          )}
          {activePage === 'weekend' && (
            <WeekendMonitorPage market={market} engine={engine} journal={journal} />
          )}
          {activePage === 'analytics' && <AnalyticsPage journal={journal} />}
          {activePage === 'health' && (
            <SystemHealthPage
              market={market}
              engine={engine}
              journal={journal}
              wsConnected={wsConnected}
            />
          )}
          {activePage === 'settings' && (
            <SettingsPage market={market} engine={engine} onChangeMode={handleModeChange} />
          )}
        </main>
      </div>

      <OperatorModal
        open={Boolean(modalAction)}
        title={modalAction?.title || ''}
        description={modalAction?.description || ''}
        confirmLabel={modalAction?.confirmLabel || 'Confirm'}
        destructive={modalAction?.destructive}
        requirePasscode={Boolean(engine.operator_passcode_required)}
        onClose={() => setModalAction(null)}
        onConfirm={(passcode) => {
          if (modalAction) {
            void executeAction(modalAction.payload, passcode);
          }
        }}
      />
    </div>
  );
}
