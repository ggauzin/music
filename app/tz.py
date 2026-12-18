"""The configured time zone, with a fallback so a missing time zone database never breaks a page."""

import logging
from datetime import datetime, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        # Windows ships no tz database; without the tzdata package even "UTC" fails. Use the
        # computer's own UTC offset rather than crash every stats page.
        local = datetime.now().astimezone().tzinfo
        log.warning("Time zone %r not found (pip install tzdata). Using this computer's offset, %s.", name, local)
        return local


def local_tz() -> tzinfo:
    return _zone(get_settings().timezone)
