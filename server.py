"""투미 마이콜용 카카오 검색 MCP 서버.

도구 3개를 Streamable HTTP로 제공합니다.
- search_place: 카카오 로컬 키워드 장소 검색 (장소명·주소·카카오맵 링크·길찾기 링크)
- search_web: 다음 웹 문서 검색 (제목·요약·주소·작성일)
- calendar_apply: 시연용 구글 캘린더에 일정 등록·변경·취소 (서비스 계정, 시크릿 GOOGLE_SA_KEY)
- kakao_memo: 카카오톡 '나에게 보내기'로 통화 요약 기록 (시크릿 KAKAO_REFRESH_TOKEN·KAKAO_MEMO_OWNER_CODE, 선택 KAKAO_CLIENT_SECRET).
  토큰 주인의 기록 코드가 맞을 때만 보내므로, 다른 사람이 에이전트를 실행해도 주인 카톡으로 가지 않습니다.

요청은 고정 주소 dapi.kakao.com(검색), kauth/kapi.kakao.com(나에게 보내기), googleapis.com(캘린더)으로만 보냅니다. REST API 키는 환경 변수
KAKAO_REST_API_KEY(시크릿)로만 받고, 결과·로그에 출력하지 않습니다.
오류가 나도 예외를 던지지 않고 "검색 실패: ..." 텍스트를 돌려줘 에이전트가 멈추지 않게 합니다.
"""

import hashlib
import hmac
import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account
from mcp.server.fastmcp import FastMCP

import talk_calendar

KAKAO_BASE = "https://dapi.kakao.com"
TIMEOUT = 10.0
PORT = int(os.environ.get("MCP_PORT", "8000"))

mcp = FastMCP(
    "kakao-search",
    instructions="카카오 로컬 장소 검색, 다음 웹 검색, 시연 캘린더 반영 도구입니다. 결과에 없는 내용은 지어내지 마세요.",
    host="0.0.0.0",
    port=PORT,
    stateless_http=True,
)


def _key() -> str | None:
    k = os.environ.get("KAKAO_REST_API_KEY", "").strip()
    return k or None


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    return html.unescape(text).strip()


# ---------------------------------------------------------------- 민감정보 가리기
# 공개 캘린더와 외부 검색에 개인정보가 나가지 않도록, 보내기 직전에 한 번 더 가립니다.
_PII = [
    (re.compile(r"\b\d{6}\s?-\s?[1-4]\d{6}\b"), "[주민번호 가림]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[메일 주소 가림]"),
    (re.compile(r"(?<!\d)(?:\+82[- ]?)?0\d{1,2}[- .]?\d{3,4}[- .]?\d{4}(?!\d)"), "[전화번호 가림]"),
    (re.compile(r"(?<![\w-])[A-Za-z]?\d{2,6}-\d{2,6}-\d{2,8}(?:-\d{1,6})?(?![\w-])"), "[번호 가림]"),
    (re.compile(r"\d{1,4}동\s?\d{1,4}호"), "[동·호수 가림]"),
]


def _mask(text: str) -> str:
    for pat, rep in _PII:
        text = pat.sub(rep, text or "")
    return text


def _strip_pii(query: str) -> str:
    """검색어에서는 가린 자리 표시도 남기지 않고 지웁니다."""
    return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*가림\]", "", _mask(query))).strip()


def _get(path: str, params: dict) -> dict | str:
    key = _key()
    if not key:
        return "검색 실패: 서버에 카카오 키가 설정되지 않았습니다."
    try:
        r = httpx.get(
            KAKAO_BASE + path,
            params=params,
            headers={"Authorization": f"KakaoAK {key}"},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as e:
        return f"검색 실패: 카카오 서버에 연결하지 못했습니다 ({type(e).__name__})."
    if r.status_code != 200:
        return f"검색 실패: 카카오 응답 코드 {r.status_code}."
    try:
        return r.json()
    except ValueError:
        return "검색 실패: 카카오 응답을 읽지 못했습니다."


@mcp.tool()
def search_place(query: str, size: int = 5) -> str:
    """카카오 로컬에서 장소를 키워드로 검색합니다.

    약속·면접 장소, 근처 식당·카페를 찾을 때 씁니다.
    query 예: "강남역 고깃집", "판교 카카오 아지트". 출구 번호는 빼고 "지역명 + 업종" 또는 장소명으로 넣습니다.
    size: 1~10, 기본 5.
    결과: 줄마다 순번, 장소명, 업종, 도로명 주소, 전화, 카카오맵 링크, 길찾기 링크.
    """
    query = _strip_pii(query or "")
    if not query:
        return "검색 실패: 검색어가 비어 있습니다."
    size = max(1, min(int(size or 5), 10))
    data = _get("/v2/local/search/keyword.json", {"query": query, "size": size})
    if isinstance(data, str):
        return data
    docs = data.get("documents") or []
    if not docs:
        return f"검색 결과 없음: '{query}'"
    lines = [f"장소 검색 '{query}' 결과 {len(docs)}건"]
    for i, d in enumerate(docs, 1):
        name = d.get("place_name", "")
        cat = (d.get("category_name", "") or "").split(" > ")[-1]
        addr = d.get("road_address_name") or d.get("address_name", "")
        phone = d.get("phone") or "-"
        url = d.get("place_url", "")
        y, x = d.get("y", ""), d.get("x", "")
        route = f"https://map.kakao.com/link/to/{quote(name)},{y},{x}" if x and y else "-"
        lines.append(f"{i}. {name} | {cat} | {addr} | {phone} | 카카오맵 {url} | 길찾기 {route}")
    return "\n".join(lines)


@mcp.tool()
def search_web(query: str, size: int = 5) -> str:
    """다음 검색에서 웹 문서를 검색합니다.

    면접 회사 소개·최근 소식, 통화 중 나온 모르는 개념을 알아볼 때 씁니다.
    query 예: "카카오엔터프라이즈", "GA4 전환율".
    size: 1~10, 기본 5. 검색어와 가까운 문서가 먼저 오도록 정렬합니다.
    결과: 줄마다 순번, 작성일, 제목, 요약, 주소.
    """
    query = _strip_pii(query or "")
    if not query:
        return "검색 실패: 검색어가 비어 있습니다."
    size = max(1, min(int(size or 5), 10))
    data = _get("/v2/search/web", {"query": query, "size": size, "sort": "accuracy"})
    if isinstance(data, str):
        return data
    docs = data.get("documents") or []
    if not docs:
        return f"검색 결과 없음: '{query}'"
    lines = [f"웹 검색 '{query}' 결과 {len(docs)}건"]
    for i, d in enumerate(docs, 1):
        date = (d.get("datetime") or "")[:10]
        title = _clean(d.get("title", ""))
        body = _clean(d.get("contents", ""))[:200]
        lines.append(f"{i}. {date} | {title} | {body} | {d.get('url', '')}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 구글 캘린더
# 시연용 공개 캘린더 하나에만 씁니다. 서비스 계정 키(JSON)는 시크릿 GOOGLE_SA_KEY,
# 캘린더 ID는 환경 변수 GOOGLE_CALENDAR_ID 로만 받습니다.
# 요청 주소는 googleapis.com(인증·캘린더) 고정입니다.
GCAL_BASE = "https://www.googleapis.com/calendar/v3"
KST = timezone(timedelta(hours=9))
_creds = None


def _gcal_token() -> str | None:
    global _creds
    raw = os.environ.get("GOOGLE_SA_KEY", "").strip()
    if not raw:
        return None
    if _creds is None:
        info = json.loads(raw)
        _creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/calendar.events"]
        )
    if not _creds.valid:
        _creds.refresh(GoogleAuthRequest())
    return _creds.token


def _cal_id() -> str:
    return os.environ.get("GOOGLE_CALENDAR_ID", "").strip()


def _public_url() -> str:
    cid = _cal_id()
    return f"https://calendar.google.com/calendar/embed?src={quote(cid)}&ctz=Asia%2FSeoul" if cid else ""


def _parse_time(s: str) -> datetime | None:
    s = (s or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).replace(second=0, microsecond=0)


def _event_id(start: datetime, booking_key: str = "") -> str:
    # 같은 시작 시각(+ 같은 예약자)이면 같은 ID → 여러 번 실행해도 일정이 하나만 남습니다.
    # 예약자 이름이 없으면 예전과 같은 ID(개인 비서 모드와 호환).
    key = start.strftime("%Y%m%dT%H%M") + (f"|{booking_key}" if booking_key else "")
    return "tmc" + hashlib.sha1(key.encode()).hexdigest()[:26]


# 예약자를 구분할 수 없는 말은 예약자 이름으로 쓰지 않습니다.
_VAGUE_KEYS = {"손님", "고객", "손님님", "고객님", "예약자", "상대", "모름", "없음"}


def _clean_key(booking_key: str) -> str:
    k = re.sub(r"\s+", " ", (booking_key or "").strip())[:30]
    return "" if len(k) < 2 or k in _VAGUE_KEYS else k


def _parse_day(s: str) -> datetime | None:
    """"2027-06-12" 처럼 날짜만 있으면 그날 0시(한국)를 돌려줍니다."""
    s = (s or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None
    try:
        return datetime.fromisoformat(s).replace(tzinfo=KST)
    except ValueError:
        return None


def _gcal(method: str, path: str, token: str, **kw) -> httpx.Response:
    return httpx.request(
        method, GCAL_BASE + path,
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT, **kw,
    )


def _fmt(dt: datetime) -> str:
    wd = "월화수목금토일"[dt.weekday()]
    return f"{dt.month}/{dt.day}({wd}) {dt:%H:%M}"


def _upsert(token: str, title: str, start: datetime, end: datetime, location: str, memo: str,
            eid: str = "") -> str:
    cid = quote(_cal_id(), safe="")
    eid = eid or _event_id(start)
    body = {
        "id": eid,
        "summary": title or "통화 일정",
        "location": location or "",
        "description": (memo or "") + "\n\n(투미 마이콜이 통화 대화록에서 등록한 시연 일정)",
        "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Seoul"},
        "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Seoul"},
        "status": "confirmed",
    }
    r = _gcal("POST", f"/calendars/{cid}/events", token, json=body)
    if r.status_code == 409:  # 이미 있는 ID → 내용 갱신
        r = _gcal("PUT", f"/calendars/{cid}/events/{eid}", token, json=body)
    if r.status_code not in (200, 201):
        return f"등록 실패(응답 코드 {r.status_code})"
    return f"등록: {title} · {_fmt(start)}~{end:%H:%M}"


def _overlaps(token: str, start: datetime, end: datetime, skip_id: str) -> list[str]:
    """[start, end)와 겹치는 다른 일정을 "HH:MM~HH:MM 제목"으로 돌려줍니다."""
    cid = quote(_cal_id(), safe="")
    r = _gcal("GET", f"/calendars/{cid}/events", token, params={
        "timeMin": start.isoformat(), "timeMax": end.isoformat(),
        "singleEvents": "true", "orderBy": "startTime", "maxResults": 10,
    })
    if r.status_code != 200:
        return []
    out = []
    for ev in r.json().get("items", []):
        if ev.get("id") == skip_id or ev.get("status") == "cancelled":
            continue
        st = _parse_time((ev.get("start") or {}).get("dateTime", ""))
        en = _parse_time((ev.get("end") or {}).get("dateTime", ""))
        if not st or not en:  # 종일 일정은 겹침으로 보지 않음
            continue
        out.append(f"{st:%H:%M}~{en:%H:%M} {ev.get('summary', '제목 없음')}")
    return out


def _list_events(token: str, tmin: datetime, tmax: datetime) -> list[dict]:
    """기간 안의 시각 있는 일정(종일 일정 제외)을 모두 가져옵니다."""
    cid = quote(_cal_id(), safe="")
    out, page = [], None
    for _ in range(10):
        params = {"timeMin": tmin.isoformat(), "timeMax": tmax.isoformat(),
                  "singleEvents": "true", "orderBy": "startTime", "maxResults": 250}
        if page:
            params["pageToken"] = page
        r = _gcal("GET", f"/calendars/{cid}/events", token, params=params)
        if r.status_code != 200:
            break
        j = r.json()
        for ev in j.get("items", []):
            if ev.get("status") == "cancelled" or "dateTime" not in (ev.get("start") or {}):
                continue
            out.append(ev)
        page = j.get("nextPageToken")
        if not page:
            break
    return out


def _find_booking(token: str, key: str, day: datetime | None, skip_id: str) -> list[tuple[dict, datetime]]:
    """제목에 예약자 이름(key)이 든 일정을 찾습니다. day가 있으면 그날만, 없으면 앞으로 400일."""
    if day:
        tmin, tmax = day, day + timedelta(days=1)
    else:
        now = datetime.now(KST)
        tmin, tmax = now - timedelta(days=1), now + timedelta(days=400)
    found = []
    for ev in _list_events(token, tmin, tmax):
        if ev.get("id") == skip_id or key not in (ev.get("summary") or ""):
            continue
        st = _parse_time(ev["start"]["dateTime"])
        if st:
            found.append((ev, st))
    return found


def _delete_id(token: str, eid: str) -> bool:
    cid = quote(_cal_id(), safe="")
    return _gcal("DELETE", f"/calendars/{cid}/events/{eid}", token).status_code in (200, 204)


def _delete_at(token: str, start: datetime, booking_key: str = "") -> int:
    """해당 시작 시각의 일정을 지웁니다. 예약자 이름이 있으면 그 이름이 든 일정만 지웁니다."""
    if booking_key:
        n = 0
        evs = [ev for ev in _list_events(token, start - timedelta(minutes=1), start + timedelta(minutes=1))
               if _parse_time(ev["start"]["dateTime"]) == start and booking_key in (ev.get("summary") or "")]
        for ev in evs:
            n += _delete_id(token, ev["id"])
        return n
    cid = quote(_cal_id(), safe="")
    n = 0
    r = _gcal("DELETE", f"/calendars/{cid}/events/{_event_id(start)}", token)
    if r.status_code in (200, 204):
        n += 1
    # 다른 방법으로 들어간 같은 시각 일정도 정리
    r = _gcal("GET", f"/calendars/{cid}/events", token, params={
        "timeMin": (start - timedelta(minutes=1)).isoformat(),
        "timeMax": (start + timedelta(minutes=1)).isoformat(),
        "singleEvents": "true",
    })
    if r.status_code == 200:
        for ev in r.json().get("items", []):
            st = _parse_time((ev.get("start") or {}).get("dateTime", ""))
            if st == start:
                d = _gcal("DELETE", f"/calendars/{cid}/events/{ev['id']}", token)
                if d.status_code in (200, 204):
                    n += 1
    return n


def _has_owner_code(owner_code: str) -> bool:
    want = os.environ.get("KAKAO_MEMO_OWNER_CODE", "").strip()
    got = (owner_code or "").strip()
    return bool(want and got and hmac.compare_digest(want.encode(), got.encode()))


def _calendar_apply_core(
    backend: str,
    action: str,
    title: str = "",
    start_time: str = "",
    end_time: str = "",
    location: str = "",
    memo: str = "",
    old_start_time: str = "",
    booking_key: str = "",
    owner_code: str = "",
) -> str:

    action = (action or "").strip().lower()
    if action not in ("add", "change", "cancel"):
        return "캘린더: 반영할 일정 없음"
    backend = (backend or "google").strip().lower()
    if backend == "talk":
        if not _has_owner_code(owner_code):
            return "캘린더 반영 안 함: 개인용 톡캘린더는 본인 기록 코드가 필요합니다."
        calendar_id = os.environ.get("KAKAO_TALKCALENDAR_ID", "").strip()
        if not calendar_id.startswith("user_") or calendar_id == "user_":
            return "캘린더 반영 실패: 앱에서 만든 톡캘린더 시연용 달력 ID가 필요합니다."
        token = _kakao_user_token("calendar")
        if not token:
            return "캘린더 반영 실패: 톡캘린더 로그인 권한을 확인해 주세요."
        day = _parse_day(old_start_time)
        return talk_calendar.apply(
            token=token, calendar_id=calendar_id, action=action,
            title=_mask(title.strip()), start=_parse_time(start_time), end=_parse_time(end_time),
            location=_mask(location.strip()), memo=_mask(memo.strip()),
            old_start=None if day else _parse_time(old_start_time),
            booking_key=_mask(_clean_key(booking_key)), old_day=day.date() if day else None,
        )
    if backend != "google":
        return "캘린더 반영 실패: 서버의 CALENDAR_BACKEND 설정을 확인해 주세요."
    if not _cal_id():
        return "캘린더 반영 실패: 서버에 캘린더 ID가 설정되지 않았습니다."
    try:
        token = _gcal_token()
    except Exception as e:  # 키 형식 오류·인증 실패
        return f"캘린더 반영 실패: 인증 오류 ({type(e).__name__})."
    if not token:
        return "캘린더 반영 실패: 서버에 구글 키가 설정되지 않았습니다."

    try:
        msgs = []
        key = _clean_key(booking_key)
        new_start = _parse_time(start_time) if action == "change" else None
        new_id = _event_id(new_start, key) if new_start else ""
        if action in ("change", "cancel"):
            day = _parse_day(old_start_time)
            old = None if day else _parse_time(old_start_time)
            if old:
                if _delete_at(token, old, key):
                    msgs.append(f"원래 일정 삭제: {_fmt(old)}")
                else:
                    # 없는 일정을 지웠다고 말하지 않습니다.
                    msgs.append(f"원래 일정({_fmt(old)})은 캘린더에 없어 지울 것 없음")
            elif key:
                found = _find_booking(token, key, day, new_id)
                if len(found) == 1:
                    ev, st = found[0]
                    if _delete_id(token, ev["id"]):
                        msgs.append(f"원래 예약을 장부에서 찾아 삭제: {_fmt(st)} {ev.get('summary', '')}")
                    else:
                        msgs.append("원래 예약을 찾았지만 지우지 못함")
                elif not found:
                    msgs.append(f"원래 예약({key})을 캘린더에서 찾지 못함 — 예약 장부에서 확인")
                else:
                    cands = ", ".join(f"{_fmt(st)} {ev.get('summary', '')}" for ev, st in found[:5])
                    msgs.append(f"원래 예약 후보가 {len(found)}개라 지우지 않음: {cands}")
            else:
                return "캘린더 반영 실패: 원래 일정 시각(old_start_time)이 없습니다."
        if action in ("add", "change"):
            start = _parse_time(start_time)
            if not start:
                return "캘린더 반영 실패: 시작 시각(start_time)이 없습니다."
            end = _parse_time(end_time) or start + timedelta(hours=1)
            if end <= start:
                end = start + timedelta(hours=1)
            eid = _event_id(start, key)
            # 가게 예약(예약자 이름 있음)은 같은 타임에 여러 팀이 정상이라 겹침 경고를 하지 않습니다.
            clash = [] if key else _overlaps(token, start, end, eid)
            msgs.append(_upsert(token, _mask(title.strip()), start, end, _mask(location.strip()), _mask(memo.strip()),
                                eid))
            if clash:
                msgs.append("⚠️ 겹치는 일정: " + ", ".join(clash))
    except httpx.HTTPError as e:
        return f"캘린더 반영 실패: 구글 서버에 연결하지 못했습니다 ({type(e).__name__})."
    return "캘린더: " + " / ".join(msgs) + f"\n공개 캘린더: {_public_url()}"


@mcp.tool()
def calendar_apply(
    action: str,
    title: str = "",
    start_time: str = "",
    end_time: str = "",
    location: str = "",
    memo: str = "",
    old_start_time: str = "",
    booking_key: str = "",
    owner_code: str = "",
) -> str:
    """통화 분석 결과의 일정을 설정된 시연 캘린더에 반영합니다.

    action: "add"(새 일정 등록) | "change"(old_start_time 일정을 새 시각으로 변경) | "cancel"(old_start_time 일정 삭제) | "none"(아무것도 안 함)
    시각은 ISO 8601 (예: "2026-12-17T14:00:00+09:00"). end_time이 비면 시작 + 1시간.
    owner_code: 입력에 있던 "기록 코드: …" 값 그대로. 맞으면 공개 구글 캘린더와 함께 제작자 톡캘린더(투미 마이콜 시연 달력)에도 반영합니다. 없거나 다르면 공개 구글 캘린더에만 반영합니다.
    booking_key: 가게 예약이면 예약자 이름(예: "박OO님"). 주면 같은 시각에 예약자별로 따로 저장하고,
      change·cancel에서 old_start_time을 모를 때 이 이름으로 캘린더(예약 장부)에서 원래 예약을 찾습니다.
      old_start_time에 날짜만("2027-06-12") 주면 그날에서만 찾습니다. 후보가 여러 개면 지우지 않고 알려 줍니다.
    등록 전에 같은 시간대의 다른 일정을 찾아 "⚠️ 겹치는 일정: ..."으로 함께 알려 줍니다.
    공개 캘린더라 제목·장소·메모의 전화번호·메일 주소·계좌·주민번호·동호수는 가려서 저장합니다.
    결과: 처리 내용과 연결된 캘린더 안내.
    """
    backend = os.environ.get("CALENDAR_BACKEND", "google").strip().lower()
    out = _calendar_apply_core(backend, action, title, start_time, end_time, location, memo, old_start_time, booking_key, owner_code)
    # 공개 구글 캘린더를 쓰는 서버에서, 기록 코드가 맞고 톡캘린더가 설정돼 있으면 톡캘린더에도 반영
    if (backend == "google" and (action or "").strip().lower() in ("add", "change", "cancel")
            and os.environ.get("KAKAO_TALKCALENDAR_ID", "").strip() and _has_owner_code(owner_code)):
        out += "\n" + _calendar_apply_core("talk", action, title, start_time, end_time, location, memo, old_start_time, booking_key, owner_code)
    return out



# ---------------------------------------------------------------- 카카오톡 나에게 보내기
KAUTH_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
KAPI_MEMO_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
MEMO_MAX = 200  # 카카오 텍스트 메시지 한 통 제한
_memo_cache: dict = {"token": "", "exp": 0.0, "refresh": ""}
_talk_calendar_cache: dict = {"token": "", "exp": 0.0, "refresh": ""}


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


def _kakao_user_token(purpose: str = "memo") -> str | None:
    """리프레시 토큰으로 사용자 토큰을 받아 만료 전까지 재사용합니다. 토큰은 결과·로그에 내보내지 않습니다."""
    calendar = purpose == "calendar" or os.environ.get("CALENDAR_BACKEND", "google").strip().lower() == "talk"
    cache = _talk_calendar_cache if calendar else _memo_cache
    env_name = "KAKAO_TALKCALENDAR_REFRESH_TOKEN" if calendar else "KAKAO_REFRESH_TOKEN"
    if cache["token"] and _now_ts() < cache["exp"] - 60:
        return cache["token"]
    refresh = cache["refresh"] or os.environ.get(env_name, "").strip() or os.environ.get("KAKAO_REFRESH_TOKEN", "").strip()
    key = _key()
    if not refresh or not key:
        return None
    data = {"grant_type": "refresh_token", "client_id": key, "refresh_token": refresh}
    secret = os.environ.get("KAKAO_CLIENT_SECRET", "").strip()
    if secret:
        data["client_secret"] = secret
    try:
        r = httpx.post(KAUTH_TOKEN_URL, data=data, timeout=TIMEOUT)
        if r.status_code != 200:
            return None
        j = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    tok = j.get("access_token", "")
    if not tok:
        return None
    cache["token"] = tok
    cache["exp"] = _now_ts() + float(j.get("expires_in", 0) or 0)
    if j.get("refresh_token"):  # 만료가 가까우면 카카오가 새 리프레시 토큰을 줌 → 서버가 켜져 있는 동안 사용
        cache["refresh"] = j["refresh_token"]
    return tok


def _fit(text: str, limit: int = MEMO_MAX) -> str:
    text = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# 카카오 디벨로퍼스 → 제품 링크 관리 → 웹 도메인에 등록한 호스트만 버튼으로 붙인다.
# (호스트, 경로 앞부분, 버튼 이름) — 앞에서부터 처음 맞는 것
_BUTTONS = (
    ("map.kakao.com", "/link/to", "길찾기"),
    ("place.map.kakao.com", "", "가게 보기"),
    ("map.kakao.com", "", "지도 보기"),
    ("calendar.google.com", "", "캘린더 보기"),
    ("v.daum.net", "", "기사 보기"),
    ("www.counterscam112.go.kr", "", "신고 안내"),
    ("search.naver.com", "", "배송 조회"),
    ("new.smartplace.naver.com", "", "스마트플레이스"),
    ("meet.google.com", "", "회의 입장"),
    ("zoom.us", "", "회의 입장"),
)


def _button_for(link: str) -> str:
    """등록된 도메인이면 버튼 이름, 아니면 빈 값(버튼을 붙이지 않음)."""
    try:
        u = httpx.URL(link)
    except Exception:
        return ""
    if u.scheme not in ("https", "http"):
        return ""
    host = (u.host or "").lower()
    for h, path, title in _BUTTONS:
        if host == h and u.path.startswith(path):
            return title
    return ""


def _button_title(link: str) -> str:  # 예전 이름(테스트 호환)
    return _button_for(link) or "열기"


def _post_memo(tok: str, tmpl: dict):
    try:
        return httpx.post(
            KAPI_MEMO_URL,
            headers={"Authorization": f"Bearer {tok}"},
            data={"template_object": json.dumps(tmpl, ensure_ascii=False)},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as e:
        return f"카톡 기록 실패: 카카오 서버에 연결하지 못했습니다 ({type(e).__name__})."


@mcp.tool()
def kakao_memo(text: str, link: str = "", owner_code: str = "", button: str = "") -> str:
    """카카오톡 '나에게 보내기'로 통화 요약을 토큰 주인의 카톡(나와의 채팅)에 기록합니다.

    text: 보낼 요약 (200자 안. 넘으면 잘라 보냄). 예: "📞 [미팅·약속] 민수 저녁 약속\n📅 12/19(토) 18:00 홍대입구역\n✅ 고깃집 찾아 보내기"
    link: (선택) 버튼으로 붙일 주소 하나. 등록된 곳만 버튼이 됩니다: 카카오맵(길찾기·장소), 공개 캘린더,
          다음 뉴스, 피싱 신고(counterscam112.go.kr), 네이버 배송 조회(search.naver.com),
          스마트플레이스(new.smartplace.naver.com), 회의(meet.google.com·zoom.us). 그 밖의 주소나 빈 값이면 버튼 없음.
    button: (선택) 버튼 이름을 바꿀 때만(14자 안). 예: 가게 예약 장부 캘린더면 "예약 장부". 비우면 주소에 맞게 자동.
    owner_code: 입력에 있던 "기록 코드: …" 값 그대로. 코드가 없거나 다르면 보내지 않습니다(다른 사람 실행 결과가 주인 카톡으로 가지 않게).
    한 요청에 한 번만 부릅니다.
    """
    if not _has_owner_code(owner_code):
        return "카톡 기록 안 함: 기록 코드가 없어 보내지 않았습니다(토큰 주인 전용)."
    body = _fit(text)
    if not body:
        return "카톡 기록 안 함: 보낼 내용이 비어 있습니다."
    tok = _kakao_user_token()
    if not tok:
        return "카톡 기록 실패: 서버에 카카오 로그인 토큰이 설정되지 않았거나 만료되었습니다."
    link = (link or "").strip()
    title = _button_for(link)
    tmpl: dict = {"object_type": "text", "text": body}
    if title:
        custom = " ".join((button or "").split())[:14]
        tmpl["link"] = {"web_url": link, "mobile_web_url": link}
        tmpl["button_title"] = custom or title
    else:
        # 링크가 없으면 기본 도메인(카카오맵) "자세히 보기" 버튼이 생기지 않게 버튼 목록을 비운다.
        tmpl["link"] = {}
        tmpl["buttons"] = []
    r = _post_memo(tok, tmpl)
    if isinstance(r, str):
        return r
    if r.status_code == 400 and "buttons" in tmpl:
        # 카카오가 빈 버튼 목록을 받지 않으면 예전 방식(기본 버튼)으로 한 번 더
        tmpl.pop("buttons")
        r = _post_memo(tok, tmpl)
        if isinstance(r, str):
            return r
    if r.status_code == 401:
        _memo_cache["token"] = ""
        return "카톡 기록 실패: 카카오 로그인 토큰이 만료되었습니다."
    if r.status_code != 200:
        return f"카톡 기록 실패: 카카오 응답 코드 {r.status_code}."
    return "카톡 기록: 나와의 채팅에 저장함"


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
