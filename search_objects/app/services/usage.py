from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.mysql import insert

from app.extensions import db
from app.models import Store, UsageCounter
from app.services.clock import utc_now

REQUESTS = "requests"
REPLACEMENTS = "replacements"
MINUTE, DAY, MONTH = "minute", "day", "month"
MINUTE_ROWS_KEPT = timedelta(days=1)


class LimitExceededError(Exception):
    """The store used up a limit. retry_after is the number of seconds until it frees up."""

    def __init__(self, metric: str, period: str, limit: int, retry_after: int):
        super().__init__(f"{metric} per {period} limit reached")
        self.metric = metric
        self.period = period
        self.limit = limit
        self.retry_after = retry_after


def period_start(period: str, now: datetime) -> datetime:
    if period == MINUTE:
        return now.replace(second=0, microsecond=0)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight if period == DAY else midnight.replace(day=1)


def _period_end(period: str, now: datetime) -> datetime:
    start = period_start(period, now)
    if period == MINUTE:
        return start + timedelta(minutes=1)
    if period == DAY:
        return start + timedelta(days=1)
    return (start + timedelta(days=32)).replace(day=1)


def _counter_filter(store_id: int, metric: str, period: str, start: datetime):
    return (
        UsageCounter.store_id == store_id,
        UsageCounter.metric == metric,
        UsageCounter.period == period,
        UsageCounter.period_start == start,
    )


def _increase(store: Store, metric: str, period: str, now: datetime, limit: int | None) -> None:
    """Add one to a counter, or raise LimitExceededError when it reached the limit.

    The check and the increase are one UPDATE, so simultaneous requests cannot pass the limit.
    """
    start = period_start(period, now)
    db.session.execute(
        insert(UsageCounter)
        .values(store_id=store.id, metric=metric, period=period, period_start=start, total=0)
        .on_duplicate_key_update(total=UsageCounter.total)
    )
    statement = update(UsageCounter).where(*_counter_filter(store.id, metric, period, start))
    if limit is not None:
        statement = statement.where(UsageCounter.total < limit)
    updated = db.session.execute(
        statement.values(total=UsageCounter.total + 1), execution_options={"synchronize_session": False}
    )
    if updated.rowcount == 0:
        db.session.rollback()
        retry_after = int((_period_end(period, now) - now).total_seconds())
        raise LimitExceededError(metric, period, limit, max(retry_after, 1))


def count_request(store: Store) -> None:
    """Count one request of the store, or raise LimitExceededError and count nothing."""
    now = utc_now()
    per_minute, per_month = store.requests_per_minute, store.requests_per_month
    _increase(store, REQUESTS, MINUTE, now, per_minute)
    _increase(store, REQUESTS, MONTH, now, per_month)
    _increase(store, REQUESTS, DAY, now, None)
    today = db.session.scalar(
        select(UsageCounter.total).where(
            *_counter_filter(store.id, REQUESTS, DAY, period_start(DAY, now))
        )
    )
    if today == 1:
        # Minute counters are only useful while they run, so old ones are dropped once a day.
        db.session.execute(
            delete(UsageCounter).where(
                UsageCounter.store_id == store.id,
                UsageCounter.metric == REQUESTS,
                UsageCounter.period == MINUTE,
                UsageCounter.period_start < now - MINUTE_ROWS_KEPT,
            ),
            execution_options={"synchronize_session": False},
        )
    db.session.commit()


def reserve_replacement(store: Store) -> datetime:
    """Count one replacement before making it, or raise LimitExceededError.

    It is counted first because the image takes up to a minute, and many simultaneous requests
    would otherwise pass the limit. Returns the moment to give to release_replacement.
    """
    now = utc_now()
    _increase(store, REPLACEMENTS, MONTH, now, store.replacements_per_month)
    _increase(store, REPLACEMENTS, DAY, now, None)
    db.session.commit()
    return now


def release_replacement(store: Store, reserved_at: datetime) -> None:
    """Give back a reserved replacement that failed."""
    for period in (MONTH, DAY):
        start = period_start(period, reserved_at)
        db.session.execute(
            update(UsageCounter)
            .where(*_counter_filter(store.id, REPLACEMENTS, period, start), UsageCounter.total > 0)
            .values(total=UsageCounter.total - 1),
            execution_options={"synchronize_session": False},
        )
    db.session.commit()


def month_totals(store_ids: list[int]) -> dict[int, dict[str, int]]:
    """Return the requests and replacements of the current month (UTC) for each store."""
    totals = {store_id: {REQUESTS: 0, REPLACEMENTS: 0} for store_id in store_ids}
    rows = db.session.execute(
        select(UsageCounter.store_id, UsageCounter.metric, UsageCounter.total).where(
            UsageCounter.store_id.in_(store_ids),
            UsageCounter.period == MONTH,
            UsageCounter.period_start == period_start(MONTH, utc_now()),
        )
    )
    for store_id, metric, total in rows:
        totals[store_id][metric] = total
    return totals


def daily_totals(store_id: int, days: int) -> list[dict]:
    """Return one entry per day (UTC), newest first, including the days without use."""
    today = period_start(DAY, utc_now())
    entries = {
        today - timedelta(days=offset): {REQUESTS: 0, REPLACEMENTS: 0} for offset in range(days)
    }
    rows = db.session.execute(
        select(UsageCounter.period_start, UsageCounter.metric, UsageCounter.total).where(
            UsageCounter.store_id == store_id,
            UsageCounter.period == DAY,
            UsageCounter.period_start > today - timedelta(days=days),
        )
    )
    for start, metric, total in rows:
        entries[start][metric] = total
    return [{"day": day, **totals} for day, totals in entries.items()]
