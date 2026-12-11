"""Apply phone follow-ups to the Kakao app's private demonstration calendar."""

import hashlib
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from threading import Lock
from urllib.parse import parse_qs, urlsplit

import httpx

DEMO_CALENDAR_NAME = "투미 마이콜 시연"
BASE_URL = "https://kapi.kakao.com/v2/api/calendar"
KST = timezone(timedelta(hours=9))
CALENDAR_ID = re.compile(r"user_[a-zA-Z0-9]+")
LOCK = Lock()
BOOKING_MARKER = "투미 마이콜 예약 식별자: "


class CalendarError(Exception):
    """Safe failure message that does not contain Kakao response data."""


def _api(token: str, method: str, endpoint: str, **kwargs) -> dict:
    try:
        response = httpx.request(
            method, BASE_URL + endpoint, headers={"Authorization": f"Bearer {token}"},
            timeout=12, **kwargs,
        )
        if not response.is_success:
            if response.status_code in (401, 403):
                raise CalendarError("카카오 계정의 톡캘린더 권한을 확인해 주세요.")
            raise CalendarError(f"카카오 API 오류 (HTTP {response.status_code}).")
        payload = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise CalendarError("카카오 API에서 정상 응답을 받지 못했습니다.") from exc
    if not isinstance(payload, dict):
        raise CalendarError("카카오 API 응답 형식이 올바르지 않습니다.")
    return payload


def _calendars(token: str) -> list[dict]:
    result = _api(token, "GET", "/calendars", params={"filter": "USER"})
    calendars = result.get("calendars")
    if not isinstance(calendars, list) or not all(isinstance(item, dict) for item in calendars):
        raise CalendarError("톡캘린더 목록을 확인하지 못했습니다.")
    return calendars


def create_calendar(token: str, name: str = DEMO_CALENDAR_NAME) -> str:
    """Create the dedicated app-owned subcalendar, or return its existing ID."""
    if name != DEMO_CALENDAR_NAME:
        raise CalendarError("이 도구는 투미 마이콜 시연 달력만 만들 수 있습니다.")
    with LOCK:
        matches = [
            item["id"] for item in _calendars(token)
            if item.get("name") == name and CALENDAR_ID.fullmatch(str(item.get("id", "")))
        ]
        if len(matches) > 1:
            raise CalendarError("같은 이름의 시연 달력이 여러 개 있습니다. 설정에서 확인해 주세요.")
        if matches:
            return matches[0]
        created = _api(token, "POST", "/create/calendar", data={"name": name})
        calendar_id = created.get("calendar_id", "")
        if not isinstance(calendar_id, str) or not CALENDAR_ID.fullmatch(calendar_id):
            raise CalendarError("생성된 시연 달력의 ID를 확인하지 못했습니다.")
        return calendar_id


def _kst(value: datetime) -> datetime:
    return value.replace(tzinfo=KST) if value.tzinfo is None else value.astimezone(KST)


def _utc(value: datetime) -> str:
    return _kst(value).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _time(event: dict, key: str) -> datetime | None:
    period = event.get("time") or {}
    value = period.get(key)
    if period.get("all_day") or not isinstance(value, str):
        return None
    try:
        return _kst(datetime.fromisoformat(value))
    except ValueError:
        return None


def _label(value: datetime) -> str:
    weekday = "월화수목금토일"[value.weekday()]
    return f"{value.month}/{value.day}({weekday}) {value:%H:%M}"


def _events(token: str, calendar_id: str, start: datetime, end: datetime) -> list[dict]:
    result = []
    seen_ids = set()
    while start < end:
        stop = min(start + timedelta(days=31), end)
        params = {"calendar_id": calendar_id, "from": _utc(start), "to": _utc(stop)}
        seen_tokens = set()
        for _ in range(10):
            page = _api(token, "GET", "/events", params=params)
            events = page.get("events")
            if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
                raise CalendarError("시연 달력의 일정 목록을 확인하지 못했습니다.")
            for event in events:
                eid = event.get("id")
                if not eid or eid not in seen_ids:
                    result.append(event)
                if eid:
                    seen_ids.add(eid)
            if not page.get("has_next"):
                break
            url = urlsplit(str(page.get("after_url", "")))
            next_params = parse_qs(url.query)
            next_token = next_params.get("next_page_token", [""])[0]
            if (
                url.scheme != "https" or url.netloc != "kapi.kakao.com"
                or url.path != "/v2/api/calendar/events"
                or next_params.get("calendar_id") != [calendar_id]
                or not next_token or next_token in seen_tokens
            ):
                raise CalendarError("시연 달력의 다음 일정 페이지를 확인하지 못했습니다.")
            seen_tokens.add(next_token)
            params = {"calendar_id": calendar_id, "next_page_token": next_token}
        else:
            raise CalendarError("조회 결과가 너무 많습니다. 원래 일정 날짜를 알려 주세요.")
        start = stop
    return result


def _app_event(event: dict, calendar_id: str) -> bool:
    return (
        event.get("calendar_id") == calendar_id and event.get("type") == "USER"
        and event.get("is_host") is True and event.get("is_recur_event") is False
        and bool(event.get("id"))
    )


def _booking_marker(key: str) -> str:
    key = " ".join(key.split()).casefold()
    return BOOKING_MARKER + hashlib.sha256(key.encode()).hexdigest() if key else ""


def _matches(token: str, event: dict, calendar_id: str, title: str, marker: str) -> bool:
    if not _app_event(event, calendar_id):
        return False
    if not marker:
        return bool(title and event.get("title") == title)
    detail = _api(token, "GET", "/event", params={"event_id": event["id"]}).get("event")
    if not isinstance(detail, dict) or detail.get("calendar_id") != calendar_id:
        raise CalendarError("원래 예약의 달력을 확인하지 못했습니다.")
    lines = (detail.get("description") or "").splitlines()
    return bool(lines and lines[-1] == marker)


def _write(time_from: datetime, time_to: datetime, title: str, location: str,
           memo: str, marker: str, *, updating: bool) -> str:
    lines = [line for line in memo.splitlines() if not line.startswith(BOOKING_MARKER)]
    if marker:
        lines.append(marker)
    description = "\n".join(lines)
    body = {
        "title": title or "통화 일정",
        "time": {"start_at": _utc(time_from), "end_at": _utc(time_to), "time_zone": "Asia/Seoul"},
    }
    if description or updating:
        body["description"] = description or None
    if location or updating:
        body["location"] = {"name": location[:100]} if location else None
    return json.dumps(body, ensure_ascii=False)


def apply(token: str, calendar_id: str, action: str, title: str,
          start: datetime | None, end: datetime | None, location: str, memo: str,
          old_start: datetime | None, booking_key: str = "", old_day: date | None = None) -> str:
    """When safe, mutate exactly one event in the dedicated named calendar."""
    if action not in ("add", "change", "cancel"):
        return "캘린더: 반영할 일정 없음"
    if not CALENDAR_ID.fullmatch(calendar_id or ""):
        return "톡캘린더 반영 실패: 전용 시연 달력 ID가 필요합니다."
    if action != "cancel" and start is None:
        return "톡캘린더 반영 실패: 새 일정의 시작 시각을 확인해 주세요."
    title = title.strip()
    if len(title) > 50:
        title = title[:41] + "…" + hashlib.sha256(title.encode()).hexdigest()[:8]
    marker = _booking_marker(booking_key)
    if action != "add" and (not (title or marker) or not (old_start or marker)):
        return "톡캘린더: 원래 일정 시각과 제목 또는 예약자 이름을 확인해 주세요."
    if start is not None:
        start = _kst(start)
        end = _kst(end) if end is not None else start + timedelta(hours=1)
        if end <= start:
            end = start + timedelta(hours=1)
    if old_start is not None:
        old_start = _kst(old_start)

    try:
        with LOCK:
            if not any(
                cal.get("id") == calendar_id and cal.get("name") == DEMO_CALENDAR_NAME
                for cal in _calendars(token)
            ):
                raise CalendarError("연결하려는 달력이 투미 마이콜 시연 전용 달력이 아닙니다.")
            return _apply(token, calendar_id, action, title, start, end, location, memo,
                          old_start, marker, old_day)
    except CalendarError as exc:
        return f"톡캘린더 반영 실패: {exc}"


def _apply(token: str, calendar_id: str, action: str, title: str,
           start: datetime | None, end: datetime | None, location: str, memo: str,
           old_start: datetime | None, marker: str, old_day: date | None) -> str:
    old = []
    if action != "add":
        if old_start is not None:
            first, last = old_start, old_start + timedelta(minutes=1)
        elif old_day is not None:
            first = datetime.combine(old_day, time.min, KST)
            last = first + timedelta(days=1)
        else:
            first = datetime.now(KST) - timedelta(days=1)
            last = first + timedelta(days=401)
        old = [
            event for event in _events(token, calendar_id, first, last)
            if (old_start is None or _time(event, "start_at") == old_start)
            and _matches(token, event, calendar_id, title, marker)
        ]
        if len(old) > 1:
            return "톡캘린더: 원래 일정 후보가 여러 개입니다. 날짜와 예약자를 확인해 주세요."
    if action == "cancel":
        if not old:
            return "톡캘린더: 시연 달력에서 원래 일정을 찾지 못했습니다."
        _api(token, "DELETE", "/delete/event", params={"event_id": old[0]["id"]})
        return f"톡캘린더: 일정 취소 완료 · {old[0]['title']}"

    assert start is not None and end is not None
    nearby = _events(token, calendar_id, start - timedelta(days=1), end)
    current = [
        event for event in nearby
        if _time(event, "start_at") == start
        and _matches(token, event, calendar_id, title or "통화 일정", marker)
    ]
    if len(current) > 1 or (old and current and old[0]["id"] != current[0]["id"]):
        return "톡캘린더: 새 시각에 같은 일정이 여러 곳에 있습니다. 시연 달력을 확인해 주세요."
    if action == "change" and not old:
        if current:
            return "톡캘린더: 새 시각에 이미 같은 일정이 있습니다."
        return "톡캘린더: 시연 달력에서 원래 일정을 찾지 못했습니다."
    selected = old[0]["id"] if old else current[0]["id"] if current else None
    body = _write(start, end, title, location, memo[:4600], marker, updating=bool(selected))
    if selected:
        _api(token, "POST", "/update/event/host",
             data={"calendar_id": calendar_id, "event_id": selected, "event": body})
    else:
        _api(token, "POST", "/create/event", data={"calendar_id": calendar_id, "event": body})
    effect = "일정 변경 완료" if action == "change" else "일정 등록 완료"
    result = f"톡캘린더: {effect} · {title or '통화 일정'} · {_label(start)}~{end:%H:%M}"
    if not marker:
        clashes = []
        for event in nearby:
            event_start, event_end = _time(event, "start_at"), _time(event, "end_at")
            if (selected is None or event.get("id") != selected) and event_start and event_end:
                if event_start < end and start < event_end:
                    clashes.append(f"{event_start:%H:%M}~{event_end:%H:%M} {event.get('title', '다른 일정')}")
        if clashes:
            result += " / ⚠️ 겹치는 일정: " + ", ".join(clashes[:5])
    return result
