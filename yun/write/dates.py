"""Resolve common local calendar references against the source timestamp."""

import calendar
import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .types import Message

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
_WEEKEND = re.compile(r"(?:星期|周|礼拜)末")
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
_RELATIVE_DAY = re.compile(
    r"(?<![每逢个])(?:(?:上上|上|本|这|下下|下)(?:个)?)?(?:星期|周|礼拜)[一二三四五六日天1-7](?![0-9])"
    r"|大前天|前天|昨天|昨日|昨晚|昨夜|昨早|今天|今日|今早|今晚|今晨|明天|明日|明早|明晚|明晨|后天"
)
_DAY_PART = {"早": "早上", "晨": "早晨", "晚": "晚上", "夜": "夜里"}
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


def canonical_date(text: str, day: date) -> str:
    """Unify alternative spellings of the same verified calendar date.

    Only a single explicit day is normalized. Unclear ranges, relative terms
    and unrecognized dates retain their original meaning.
    """
    match = _DATE.search(text)
    if not match or _DATE.search(text, match.end()):
        return text
    try:
        if (_int(match["month"]), _int(match["day"])) != (day.month, day.day):
            return text
        if match["year"] and int(match["year"]) != day.year:
            return text
    except (ValueError, OSError, OverflowError):
        return text
    return text[: match.start()] + day.isoformat() + text[match.end() :]


def weekend_only(text: str) -> bool:
    """Return whether the calendar names a weekend with no specific day."""
    if not _WEEKEND.search(text):
        return False
    rest = _WEEKEND.sub("", text)
    return not any(pattern.search(rest) for pattern in (_DATE, _WEEKDAY, _DAY, _OFFSET))


def source_time(
    phrase: str, messages: Sequence[Message], *, pending: bool = False
) -> str:
    """Recover the original calendar wording for an equivalent model rendering.

    Args:
        phrase: Proposed day or clock expression.
        messages: Selected messages with their own timestamp and zone.
        pending: Interpret an unqualified date as an upcoming plan.

    Returns:
        The unique matching expression, or the unchanged input if uncertain.
    """
    if not phrase or len(phrase) > 48 or any(phrase in m.text for m in messages):
        return phrase

    def precision(value: str) -> tuple[bool, bool] | None:
        # Require complete expressions. Periods such as weekends and recurring
        # schedules must never be equated to a representative calendar day.
        day = _DATE.match(value) or _RELATIVE_DAY.match(value)
        clock = _TIME.search(value)
        if not day and not clock:
            return None
        end = day.end() if day else 0
        if clock:
            if value[end : clock.start()].strip():
                return None
            end = max(end, clock.end())
        elif day and day[0] in _DAY_OFFSETS and day[0][-1] in _DAY_PART:
            return None
        if value[end:].strip():
            return None
        return bool(day), bool(clock)

    units = precision(phrase)
    if not units:
        return phrase
    matched = set()
    for m in messages:
        if not m.clock_known or (m.zone and not calendar_zone(m.zone)):
            return phrase
        instant = event_time(phrase, m.at, pending, zone=m.zone)
        if instant == m.at:
            continue
        for term in time_phrases(m.text):
            if (
                precision(term) == units
                and event_time(term, m.at, pending, zone=m.zone) == instant
            ):
                matched.add(term)
    return matched.pop() if len(matched) == 1 else phrase


def resolve_timing(
    text: str, sources: Sequence[Message], *, when: str = "", pending: bool = False
) -> tuple[str, float, tuple[str, str] | None]:
    """Anchor each relative day to the turn containing it, after checking the prose.

    Args:
        text: Accepted narrative with the original calendar expressions.
        sources: Relevant source spans in chronological order.
        when: A verified expression selecting the event or planned action.
        pending: The speaker intends to act in the future.

    Returns:
        Dated prose, search timestamp and optional verified target precision
        and zone. An ambiguous day stays relative.
    """
    fallback = sources[-1].at
    dates = time_phrases(text)
    if not dates or (not when and all(t.startswith("每") for t in dates)):
        return text, fallback, None
    target = None
    focus = when or ("" if pending and len(dates) > 1 else next(iter(dates)))
    matches = [s for s in sources if focus and focus in s.text]
    moment = fallback
    if matches and all(
        s.clock_known and (not s.zone or calendar_zone(s.zone)) for s in matches
    ):
        instants = {event_time(focus, s.at, pending, zone=s.zone) for s in matches}
        if len(instants) == 1:
            moment = instants.pop()
            # Representative days for months/weeks, ambiguous repetitions
            # and the time of the message are not deadlines.
            if (
                pending
                and focus in text
                and "每" not in focus
                and not _WEEKEND.search(focus)
                and len({s.zone for s in matches}) == 1
                and calendar_zone(matches[0].zone)
                and all(moment != s.at for s in matches)
                and (
                    _DATE.search(focus)
                    or _WEEKDAY.search(focus)
                    or _DAY.search(focus)
                    or _OFFSET.search(focus)
                )
            ):
                target = ("minute" if _TIME.search(focus) else "day", matches[0].zone)
    # A day and clock may have been provided in two adjacent turns.
    elif focus and not matches:
        for s in sources:
            if s.clock_known and any(t in focus for t in time_phrases(s.text)):
                moment = event_time(focus, s.at, pending, zone=s.zone)
                break

    def render(match: re.Match[str]) -> str:
        phrase = match[0]
        days: set[date] = set()
        for s in sources:
            if phrase not in s.text or not any(
                m[0] == phrase for m in _RELATIVE_DAY.finditer(s.text)
            ):
                continue
            if not s.clock_known or not calendar_zone(s.zone):
                return phrase
            day = local_time(s.at, s.zone).date()
            if phrase in _DAY_OFFSETS:
                day += timedelta(days=_DAY_OFFSETS[phrase])
            elif weekday := _WEEKDAY.fullmatch(phrase):
                # A bare weekday next to "next week" is relative to this week.
                # Without such context, only the selected action has a direction.
                if not _WEEK.search(s.text) and phrase not in focus:
                    return phrase
                if _WEEK.search(s.text):
                    day = local_time(
                        event_time("本" + phrase, s.at, zone=s.zone), s.zone
                    ).date()
                else:
                    day = local_time(
                        event_time(weekday[0], s.at, pending, zone=s.zone), s.zone
                    ).date()
            else:
                day = local_time(event_time(phrase, s.at, zone=s.zone), s.zone).date()
            days.add(day)
        if len(days) != 1:
            return phrase
        return days.pop().isoformat() + _DAY_PART.get(phrase[-1], "")

    dated = _RELATIVE_DAY.sub(render, text)
    return dated if len(dated) <= 280 else text, moment, target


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
