export type SupervisionMode = 'AUTOMATIC' | 'MANUAL_APPROVAL' | 'MONITORING_ONLY';
export type CyclePhase = 'OBSERVATION' | 'REAL_ELIGIBLE';
export type Direction = 'BUY' | 'SELL';
export type SessionStatus = 'OPEN' | 'DAILY_ROLLOVER_BREAK' | 'WEEKEND_CLOSED';

export interface ProductMetadata {
  product_id: number;
  symbol: string;
  contract_value: string;
  contract_unit_currency: string;
  tick_size: string;
  exchange_taker_commission_rate: string;
  exchange_maker_commission_rate: string;
  default_leverage: string;
  state: string;
}

export interface SessionInfo {
  status: SessionStatus;
  dst_mode: 'EST' | 'EDT';
  ist_timestamp: string;
  utc_timestamp: string;
  weekly_open_ist: string;
  weekly_close_ist: string;
  daily_rollover_ist: string;
  allows_ema_and_signals: boolean;
  allows_position_management: boolean;
}

export interface MarketSnapshot {
  source: 'DELTA_PUBLIC_API';
  product: ProductMetadata | null;
  mark_price: string | null;
  spot_price: string | null;
  last_close: string | null;
  day_open: string | null;
  day_high: string | null;
  day_low: string | null;
  volume: string | null;
  timestamp_epoch: number;
  fetched_at_epoch: number;
  stale_warning: boolean;
  api_ok: boolean;
  error: string | null;
  session: SessionInfo;
}

export interface CandlePoint {
  time: number; // UTC 300s epoch
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
  traded_high: number | null;
  traded_low: number | null;
  ema_200_high: number | null;
  ema_200_low: number | null;
  valid_session: boolean;
}

export interface PendingOrderView {
  order_id: string;
  signal_id: string;
  direction: Direction;
  trigger_price: string;
  tp_price: string;
  sl_price: string;
  quantity: number;
  phase: CyclePhase;
  lot_step: number;
  status: string;
  supervision_mode: SupervisionMode;
  created_at_epoch: number;
  last_trailed_candle_time: number;
  trail_count: number;
  retry_count: number;
}

export interface TradeProposalView {
  proposal_id: string;
  signal_id: string;
  direction: Direction;
  trigger_price: string;
  tp_price: string;
  sl_price: string;
  quantity: number;
  phase: CyclePhase;
  lot_step: number;
  candle_time: number;
  ema_200_high: string;
  ema_200_low: string;
  traded_ref_price: string;
  created_at_epoch: number;
  status: string;
}

export interface OpenPositionView {
  position_id: string;
  order_id: string;
  signal_id: string;
  direction: Direction;
  trigger_price: string;
  entry_price: string;
  tp_price: string;
  sl_price: string;
  quantity: number;
  contract_value: string;
  phase: CyclePhase;
  lot_step: number;
  opened_at_epoch: number;
  supervision_mode: SupervisionMode;
}

export interface ShadowWatchView {
  shadow_id: string;
  source_position_id: string;
  direction: Direction;
  original_trigger_price: string;
  original_entry_price: string;
  tp_price: string;
  sl_price: string;
  quantity: number;
  phase: CyclePhase;
  lot_step: number;
  saturday_close_epoch: number;
  saturday_close_price: string;
  actual_close_net_pnl: string;
  status: string;
  resolved_at_epoch: number | null;
  resolved_price: string | null;
  resolution_reason: string | null;
}

export interface CompletedTradeView {
  trade_id: string;
  position_id: string;
  direction: Direction;
  trigger_price: string;
  entry_price: string;
  exit_price: string;
  tp_price: string;
  sl_price: string;
  quantity: number;
  contract_value: string;
  gross_pnl: string;
  entry_fee: string;
  exit_fee: string;
  total_fees: string;
  funding_fee: string;
  net_pnl: string;
  exit_reason: string;
  shadow_outcome: string | null;
  phase: CyclePhase;
  lot_step: number;
  supervision_mode: SupervisionMode;
  opened_at_epoch: number;
  closed_at_epoch: number;
}

export interface CancelledRecordView {
  cancel_id: string;
  order_id: string;
  direction: Direction;
  trigger_price: string;
  reason: string;
  phase: CyclePhase;
  lot_step: number;
  candle_time: number;
  timestamp_epoch: number;
  mark_price: string | null;
  ema_200_high: string | null;
  ema_200_low: string | null;
}

export interface EngineEventView {
  event_id: string;
  event_type: string;
  timestamp_epoch: number;
  message: string;
  payload: Record<string, unknown>;
}

export interface EngineSnapshot {
  engine_connected: boolean;
  engine_running: boolean;
  engine_url_configured: boolean;
  connection_message: string;
  trading_mode: 'PAPER_ONLY';
  allow_private_endpoints: false;
  allow_order_placement: false;
  allow_live_trading: false;
  supervision_mode: SupervisionMode;
  engine_status: string;
  entries_paused: boolean;
  cycle_phase: CyclePhase;
  observation_losses: number;
  lot_step: number;
  lot_sequence: number[];
  current_quantity: number;
  awaiting_ema_band_touch: boolean;
  ema_cross_paused: boolean;
  recovery_review_required: boolean;
  stale_price_warning: boolean;
  last_mark_price: string | null;
  last_mark_price_epoch: number;
  last_processed_candle_time: number;
  ema_200_high: string | null;
  ema_200_low: string | null;
  ema_ready: boolean;
  ema_warmup_count: number;
  observation_realized_pnl: string;
  real_eligible_realized_pnl: string;
  health: {
    delta_api_ok: boolean;
    db_ok: boolean;
    heartbeat_epoch: number;
    last_error: string;
  };
  open_position: OpenPositionView | null;
  pending_order: PendingOrderView | null;
  pending_proposal: TradeProposalView | null;
  shadow_watch: ShadowWatchView | null;
  operator_passcode_required?: boolean;
}

export interface EngineJournalResponse {
  connected: boolean;
  completed_trades: CompletedTradeView[];
  cancelled_records: CancelledRecordView[];
  events: EngineEventView[];
}

export interface SignalView {
  signal_id: string;
  candle_time: number;
  direction: Direction;
  mark_open: number;
  mark_high: number;
  mark_low: number;
  mark_close: number;
  traded_ref: number | null;
  ema_200_high: number;
  ema_200_low: number;
  trigger_price: number | null;
  validity: string;
  approval_status: string;
  source: 'PYTHON_ENGINE' | 'READ_ONLY_INSPECTION';
}
