"""Resolve common local calendar references against the source timestamp."""

import calendar
import re
from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DIGITS = "零一二三四五六七八九"
_NUMBER = r"[零〇一二两三四五六七八九十\d]{1,3}"
_DATE = re.compile(
    # A dot is a date delimiter only with a year, e.g. 2026.08.13 vs Python 3.12.
    rf"(?<!\d)(?:(?P<year>19\d{{2}}|20\d{{2}})\s*[-年/.]\s*)?"
    rf"(?P<month>{_NUMBER})\s*(?:月|[-/]|(?(year)\.|(?!)))\s*(?P<day>{_NUMBER})\s*[日号]?(?!\d)"
)
_WEEK = re.compile(
    r"(上上|上|这|本|下下|下)(?:个)?(?:星期|周|礼拜)([一二三四五六日天末1-7]?)"
)
_WEEKDAY = re.compile(r"(?:星期|周|礼拜)([一二三四五六日天末1-7])")
_MONTH_END = r"(?:(?:的)?最后一天|底|末)"
_MONTH = re.compile(
    rf"(上上|上|这|本|下下|下)个?月(?:\s*({_NUMBER})[日号]|({_MONTH_END}))?"
)
_YEAR_MONTH = re.compile(
    rf"(?:(19\d{{2}}|20\d{{2}})年|(前年|去年|今年|明年|后年))?({_NUMBER})月({_MONTH_END})?"
)
_YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})年|前年|去年|今年|明年|后年")
_OFFSET = re.compile(rf"(?<!\d)(\d{{1,5}}|{_NUMBER})(?:个)?(天|日|周|月|年)(前|后)")
_DAY_OFFSETS = {
    "大前天": -3,
    "前天": -2,
    "昨天": -1,
    "昨日": -1,
    "昨晚": -1,
    "昨夜": -1,
    "今天": 0,
    "今早": 0,
    "今日": 0,
    "今晚": 0,
    "明天": 1,
    "明早": 1,
    "昨早": -1,
    "明晨": 1,
    "今晨": 0,
    "昨晨": -1,
    "明日": 1,
    "明晚": 1,
    "后天": 2,
    "yesterday": -1,
    "last night": -1,
    "this morning": 0,
    "today": 0,
    "tomorrow": 1,
}
_DAY = re.compile("|".join(_DAY_OFFSETS), re.I)
_SHIFT = {"上上": -2, "上": -1, "这": 0, "本": 0, "下": 1, "下下": 2}
_YEAR_SHIFT = {"前年": -2, "去年": -1, "今年": 0, "明年": 1, "后年": 2}
_TIME = re.compile(
    rf"(?P<part>凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|今晚|明晚|昨晚|昨夜|今早|明早|昨早)?\s{{0,5}}"
    rf"(?<!\d)(?P<hour>{_NUMBER})\s{{0,3}}"
    rf"(?:[点时](?:\s{{0,3}}(?:(?P<quarter>半|一刻|三刻)|(?P<minute>{_NUMBER})分?))?"
    r"|[:：](?P<digital>[0-5]\d)(?!\d))"
)


_PERIOD = re.compile(
    rf"(?:每(?:隔|个)?(?:周|天|月|年|晚|日|星期|礼拜)|{_NUMBER}(?:个)?(?:小时|分钟|个月|星期|天|周|年)(?:后|前|内)?)"
    r"|前几天|这几天|过几天|上个月|下个月|去年底|明年初"
    r"|凌晨|早上|早晨|上午|中午|下午|傍晚|(?<![今昨明])晚上|周末"
)


def time_phrases(text: str) -> tuple[str, ...]:
    """Keep calendar terms verbatim, joining overlapping day, clock and recurrence spans."""
    matches = sorted(
        m.span()
        for pattern in (
            _DATE,
            _WEEK,
            _WEEKDAY,
            _DAY,
            _MONTH,
            _YEAR_MONTH,
            _YEAR,
            _OFFSET,
            _PERIOD,
            _TIME,
        )
        for m in pattern.finditer(text)
        if pattern != _TIME or m["part"] or m[0].strip() != "一点"
    )
    spans: list[tuple[int, int]] = []
    for start, stop in matches:
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(stop, spans[-1][1]))
        else:
            spans.append((start, stop))
    return tuple(dict.fromkeys(text[a:b].strip() for a, b in spans))


def _int(text: str) -> int:
    text = text.replace("两", "二").replace("〇", "零")
    if "十" in text:
        tens, units = text.split("十", 1)
        return (_DIGITS.index(tens) if tens else 1) * 10 + (
            _DIGITS.index(units) if units else 0
        )
    if text.startswith("零") and len(text) == 2:
        return _DIGITS.index(text[1])
    if text.isdigit():
        return int(text)
    if len(text) == 1:
        return _DIGITS.index(text)
    raise ValueError("Unsupported calendar number")


@lru_cache(maxsize=32)
def calendar_zone(zone: str) -> ZoneInfo | None:
    """Keep the host's IANA timezone, falling back to the machine's local calendar."""
    if zone and len(zone) <= 80:
        try:
            return ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError, UnicodeError, OSError):
            pass
    return None


def local_time(at: float, zone: str = "") -> datetime:
    """Render a Unix instant with an explicit UTC offset, including historical DST."""
    tz = calendar_zone(zone)
    if tz is not None:
        return datetime.fromtimestamp(at, tz)
    return datetime.fromtimestamp(at).astimezone()


def canonical_date(text: str, event_at: float) -> str:
    """Unify alternative spellings of the same verified calendar date.

    Only a single explicit day is normalized. Unclear ranges, relative terms
    and unrecognized dates retain their original meaning.
    """
    match = _DATE.search(text)
    if not match or _DATE.search(text, match.end()):
        return text
    try:
        instant = datetime.fromtimestamp(event_at)
        if (_int(match["month"]), _int(match["day"])) != (instant.month, instant.day):
            return text
        if match["year"] and int(match["year"]) != instant.year:
            return text
    except (ValueError, OSError, OverflowError):
        return text
    return text[: match.start()] + instant.date().isoformat() + text[match.end() :]


def event_time(text: str, at: float, future: bool = False, *, zone: str = "") -> float:
    """Resolve dated evidence in local time, keeping the source instant if unclear.

    Calendar periods without an exact date are indexed by a representative
    day. The original wording is preserved for display and verification.

    Args:
        text: A clause from the source message.
        at: The source timestamp, unaffected by indexing delays.
        future: Interpret an unqualified month and day as a coming plan.
        zone: IANA zone captured with the source, or the local calendar.

    Returns:
        The local calendar reference as a Unix timestamp.
    """
    try:
        origin = datetime.fromtimestamp(at, calendar_zone(zone))
        day = origin.replace(hour=0, minute=0, second=0, microsecond=0)
        clock = next(
            (t for t in _TIME.finditer(text) if t["part"] or t[0].strip() != "一点"),
            None,
        )
        if m := _DATE.search(text):
            year = int(m["year"] or day.year)
            month, date = _int(m["month"]), _int(m["day"])
            if not m["year"]:
                prefix = text[: m.start()].rstrip()[-2:]
                if prefix in _YEAR_SHIFT:
                    year += _YEAR_SHIFT[prefix]
                elif future and (month, date) < (day.month, day.day):
                    year += 1
                elif not future and (month, date) > (day.month, day.day):
                    year -= 1
            day = day.replace(year=year, month=month, day=date)
        elif m := _WEEK.search(text) or _WEEKDAY.search(text):
            ordinal = m.groups()[-1].replace("天", "日").replace("末", "六")
            weekday = (
                int(ordinal) - 1
                if ordinal.isdigit()
                else "一二三四五六日".index(ordinal or "一")
            )
            offset = weekday - day.weekday()
            if m.re == _WEEK:
                offset += 7 * _SHIFT[m[1]]
            elif future and offset < 0:
                offset += 7
            elif not future and offset > 0:
                offset -= 7
            day += timedelta(days=offset)
        elif m := _MONTH.search(text):
            year, month = divmod(day.year * 12 + day.month - 1 + _SHIFT[m[1]], 12)
            date = _int(m[2]) if m[2] else 1
            if m[3]:
                date = calendar.monthrange(year, month + 1)[1]
            day = day.replace(year=year, month=month + 1, day=date)
        elif m := _OFFSET.search(text):
            amount = _int(m[1]) * (-1 if m[3] == "前" else 1)
            if m[2] in ("天", "日", "周"):
                day += timedelta(days=amount * (7 if m[2] == "周" else 1))
            else:
                delta = amount * (12 if m[2] == "年" else 1)
                year, month = divmod(day.year * 12 + day.month - 1 + delta, 12)
                last = calendar.monthrange(year, month + 1)[1]
                day = day.replace(year=year, month=month + 1, day=min(day.day, last))
        elif m := _DAY.search(text):
            day += timedelta(days=_DAY_OFFSETS[m[0].lower()])
        elif m := _YEAR_MONTH.search(text):
            month = _int(m[3])
            year = int(m[1] or day.year + _YEAR_SHIFT.get(m[2], 0))
            if not m[1] and not m[2]:
                if future and month < day.month:
                    year += 1
                elif not future and month > day.month:
                    year -= 1
            date = calendar.monthrange(year, month)[1] if m[4] else 1
            day = day.replace(year=year, month=month, day=date)
        elif m := _YEAR.search(text):
            year = int(m[1]) if m[1] else day.year + _YEAR_SHIFT[m[0]]
            day = day.replace(year=year, month=1, day=1)
        elif not clock:
            return at
        if clock:
            hour = _int(clock["hour"])
            if (
                clock["part"]
                in ("下午", "傍晚", "晚上", "今晚", "明晚", "昨晚", "昨夜")
                and hour < 12
            ):
                hour += 12
            elif clock["part"] == "中午" and 1 <= hour <= 3:
                hour += 12
            elif clock["part"] == "凌晨" and hour == 12:
                hour = 0
            if clock["quarter"]:
                minutes = {"半": 30, "一刻": 15, "三刻": 45}[clock["quarter"]]
            else:
                minutes = _int(clock["minute"] or clock["digital"] or "0")
            day = day.replace(hour=hour, minute=minutes)
        return day.timestamp()
    except (ValueError, OSError, OverflowError):
        return at
