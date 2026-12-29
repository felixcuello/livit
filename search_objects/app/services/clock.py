from datetime import datetime, timezone


def utc_now() -> datetime:
    """Current UTC time without timezone, which is how the database stores every date."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
