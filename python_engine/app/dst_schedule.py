"""Automatic US DST market schedule and session classifier (pure Python, zero hardcoded dates).

Schedule specification:
- US Winter (EST, UTC-5):
  - Weekly open:  Monday 04:30 IST   (Sunday 18:00 EST / 23:00 UTC)
  - Weekly close: Saturday 03:30 IST (Friday 17:00 EST / 22:00 UTC)
  - Daily rollover break (Tue-Fri): 03:30-04:30 IST (Mon-Thu 17:00-18:00 EST / 22:00-23:00 UTC)
- US Summer (EDT, UTC-4):
  - Weekly open:  Monday 03:30 IST   (Sunday 18:00 EDT / 22:00 UTC)
  - Weekly close: Saturday 02:30 IST (Friday 17:00 EDT / 21:00 UTC)
  - Daily rollover break (Tue-Fri): 02:30-03:30 IST (Mon-Thu 17:00-18:00 EDT / 21:00-22:00 UTC)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
IST_TZ = ZoneInfo("Asia/Kolkata")
UTC_TZ = timezone.utc


class SessionStatus(str, Enum):
    OPEN = "OPEN"
    DAILY_ROLLOVER_BREAK = "DAILY_ROLLOVER_BREAK"
    WEEKEND_CLOSED = "WEEKEND_CLOSED"


@dataclass(frozen=True)
class SessionInfo:
    status: SessionStatus
    dst_mode: str  # "EDT" or "EST"
    is_summer_edt: bool
    ist_timestamp: str
    utc_timestamp: str
    weekly_open_ist: str
    weekly_close_ist: str
    daily_rollover_ist: str
    allows_ema_and_signals: bool
    allows_position_management: bool
    is_saturday_close_minute: bool
    is_monday_open_minute: bool


def utc_from_epoch(epoch_seconds: int | float) -> datetime:
    return datetime.fromtimestamp(epoch_seconds, tz=UTC_TZ)


def format_ist(dt_utc: datetime) -> str:
    dt_ist = dt_utc.astimezone(IST_TZ)
    return dt_ist.strftime("%Y-%m-%d %H:%M:%S IST")


def format_utc(dt_utc: datetime) -> str:
    return dt_utc.astimezone(UTC_TZ).strftime("%Y-%m-%d %H:%M:%S UTC")


def is_edt(dt_utc: datetime) -> bool:
    ny_dt = dt_utc.astimezone(NY_TZ)
    dst = ny_dt.dst()
    return dst is not None and dst > timedelta(0)


def classify_session(dt_utc: datetime) -> SessionInfo:
    """Classify a UTC instant into OPEN, DAILY_ROLLOVER_BREAK, or WEEKEND_CLOSED."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=UTC_TZ)
    else:
        dt_utc = dt_utc.astimezone(UTC_TZ)

    ny_dt = dt_utc.astimezone(NY_TZ)
    weekday = ny_dt.weekday()  # Mon=0, Tue=1, Wed=2, Thu=3, Fri=4, Sat=5, Sun=6
    hour = ny_dt.hour
    minute = ny_dt.minute
    summer = is_edt(dt_utc)

    # Weekend closure: Fri 17:00 NY -> Sun 18:00 NY
    if weekday == 4 and hour >= 17:
        status = SessionStatus.WEEKEND_CLOSED
    elif weekday == 5:
        status = SessionStatus.WEEKEND_CLOSED
    elif weekday == 6 and hour < 18:
        status = SessionStatus.WEEKEND_CLOSED
    # Daily rollover break: Mon-Thu 17:00-17:59 NY (Tue-Fri 03:30-04:30 IST / 02:30-03:30 IST)
    elif weekday in (0, 1, 2, 3) and hour == 17:
        status = SessionStatus.DAILY_ROLLOVER_BREAK
    else:
        status = SessionStatus.OPEN

    is_sat_close = weekday == 4 and hour == 17 and minute < 5
    is_mon_open = weekday == 6 and hour == 18 and minute < 5

    if summer:
        weekly_open_ist = "Monday 03:30 IST"
        weekly_close_ist = "Saturday 02:30 IST"
        daily_rollover_ist = "Tue–Fri 02:30–03:30 IST"
    else:
        weekly_open_ist = "Monday 04:30 IST"
        weekly_close_ist = "Saturday 03:30 IST"
        daily_rollover_ist = "Tue–Fri 03:30–04:30 IST"

    return SessionInfo(
        status=status,
        dst_mode="EDT" if summer else "EST",
        is_summer_edt=summer,
        ist_timestamp=format_ist(dt_utc),
        utc_timestamp=format_utc(dt_utc),
        weekly_open_ist=weekly_open_ist,
        weekly_close_ist=weekly_close_ist,
        daily_rollover_ist=daily_rollover_ist,
        allows_ema_and_signals=(status == SessionStatus.OPEN),
        # Daily rollover break does NOT close positions or cancel pending orders.
        allows_position_management=(status in (SessionStatus.OPEN, SessionStatus.DAILY_ROLLOVER_BREAK)),
        is_saturday_close_minute=is_sat_close,
        is_monday_open_minute=is_mon_open,
    )


def is_valid_session_candle(open_time_epoch: int) -> bool:
    """Return True only if a 5-minute candle opening timestamp falls inside active trading hours."""
    return classify_session(utc_from_epoch(open_time_epoch)).allows_ema_and_signals


def find_crossed_saturday_closes(start_epoch: int, end_epoch: int) -> list[int]:
    """Return UTC epoch timestamps of any Saturday market close events crossed in (start_epoch, end_epoch]."""
    if end_epoch <= start_epoch:
        return []
    closes: list[int] = []
    # Step by 300-second aligned candle boundaries.
    cursor = ((start_epoch // 300) + 1) * 300
    while cursor <= end_epoch:
        prev_status = classify_session(utc_from_epoch(cursor - 300)).status
        curr_status = classify_session(utc_from_epoch(cursor)).status
        if prev_status != SessionStatus.WEEKEND_CLOSED and curr_status == SessionStatus.WEEKEND_CLOSED:
            closes.append(cursor)
        cursor += 300
    return closes


def find_crossed_monday_opens(start_epoch: int, end_epoch: int) -> list[int]:
    """Return UTC epoch timestamps of any Monday market open events crossed in (start_epoch, end_epoch]."""
    if end_epoch <= start_epoch:
        return []
    opens: list[int] = []
    cursor = ((start_epoch // 300) + 1) * 300
    while cursor <= end_epoch:
        prev_status = classify_session(utc_from_epoch(cursor - 300)).status
        curr_status = classify_session(utc_from_epoch(cursor)).status
        if prev_status == SessionStatus.WEEKEND_CLOSED and curr_status == SessionStatus.OPEN:
            opens.append(cursor)
        cursor += 300
    return opens
