import datetime
import logging
from typing import Optional
from zoneinfo import ZoneInfo

_LOGGER = logging.getLogger(__name__)


class TimeHelper:
    """Encapsulates timezone resolution and UTC/local datetime conversions."""

    @staticmethod
    def get_timezone(config_manager=None) -> ZoneInfo:
        """Gets the configured timezone as a ZoneInfo object. Defaults to UTC."""
        tz_string = "UTC"
        if config_manager and getattr(config_manager, "settings", None):
            tz_string = config_manager.settings.get("timezone") or "UTC"
        try:
            return ZoneInfo(tz_string)
        except Exception as e:
            _LOGGER.warning(f"Invalid timezone '{tz_string}', falling back to UTC: {e}")
            return ZoneInfo("UTC")

    @classmethod
    def get_local_today(cls, config_manager=None) -> datetime.date:
        """Returns today's calendar date in the configured timezone (not the container's)."""
        return datetime.datetime.now(cls.get_timezone(config_manager)).date()

    @staticmethod
    def get_naive_utc_now(config_manager=None) -> datetime.datetime:
        """Returns the current UTC time as a naive datetime (for database storage)."""
        return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

    @staticmethod
    def convert_to_naive_utc(
        dt: Optional[datetime.datetime], config_manager=None
    ) -> Optional[datetime.datetime]:
        """Converts an aware datetime to a naive UTC datetime (for database storage)."""
        if dt is None:
            return None
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc)
        return dt.replace(tzinfo=None)

    @classmethod
    def convert_utc_to_local_aware(
        cls, dt: Optional[datetime.datetime], config_manager=None
    ) -> Optional[datetime.datetime]:
        """Converts a naive UTC datetime to an aware datetime in the configured local timezone."""
        if dt is None:
            return None
        dt_utc_aware = (
            dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt
        )
        tz = cls.get_timezone(config_manager) if config_manager else ZoneInfo("UTC")
        return dt_utc_aware.astimezone(tz)

    @classmethod
    def to_local_iso(cls, value, config_manager=None) -> Optional[str]:
        """Formats a datetime as a local-aware ISO string (naive values are UTC); other values pass through as str."""
        if value is None:
            return None
        if isinstance(value, datetime.datetime):
            return cls.convert_utc_to_local_aware(cls.convert_to_naive_utc(value), config_manager).isoformat()
        return str(value)

    @classmethod
    def get_sqlite_offset_string(cls, config_manager) -> str:
        """Returns the SQLite modifier string for the current timezone offset in minutes (e.g., '+120 minutes')."""
        tz = cls.get_timezone(config_manager)
        now = datetime.datetime.now(tz)
        offset_seconds = now.utcoffset().total_seconds()
        offset_minutes = int(offset_seconds // 60)
        sign = "+" if offset_minutes >= 0 else ""
        return f"{sign}{offset_minutes} minutes"

    @classmethod
    def convert_from_local_naive(
        cls, dt: Optional[datetime.datetime], config_manager=None
    ) -> Optional[datetime.datetime]:
        """Converts a naive datetime (assumed to be in local timezone) to an aware UTC datetime."""
        if dt is None:
            return None
        if dt.tzinfo is not None:
            return dt.astimezone(datetime.timezone.utc)

        tz = cls.get_timezone(config_manager) if config_manager else ZoneInfo("UTC")
        dt_aware = dt.replace(tzinfo=tz)
        return dt_aware.astimezone(datetime.timezone.utc)

    @staticmethod
    def parse_iso_to_naive_utc(ts_str: Optional[str]) -> Optional[datetime.datetime]:
        """Parses an ISO-8601 timestamp string into a naive UTC datetime."""
        if not ts_str:
            return None
        normalized = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
        try:
            dt = datetime.datetime.fromisoformat(normalized)
            if dt.tzinfo is not None:
                dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            return dt
        except ValueError as e:
            _LOGGER.warning(f"Failed to parse ISO timestamp '{ts_str}': {e}")
            return None


time_helper = TimeHelper()
get_timezone = time_helper.get_timezone
get_naive_utc_now = time_helper.get_naive_utc_now
get_local_today = time_helper.get_local_today
convert_to_naive_utc = time_helper.convert_to_naive_utc
convert_utc_to_local_aware = time_helper.convert_utc_to_local_aware
to_local_iso = time_helper.to_local_iso
get_sqlite_offset_string = time_helper.get_sqlite_offset_string
convert_from_local_naive = time_helper.convert_from_local_naive
parse_iso_to_naive_utc = time_helper.parse_iso_to_naive_utc
