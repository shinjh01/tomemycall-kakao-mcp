"""투미 마이콜용 카카오 검색 MCP 서버.

도구 3개를 Streamable HTTP로 제공합니다.
- search_place: 카카오 로컬 키워드 장소 검색 (장소명·주소·카카오맵 링크·길찾기 링크)
- search_web: 다음 웹 문서 검색 (제목·요약·주소·작성일)
- calendar_apply: 시연용 구글 캘린더에 일정 등록·변경·취소 (서비스 계정, 시크릿 GOOGLE_SA_KEY)

요청은 고정 주소 dapi.kakao.com(검색)과 googleapis.com(캘린더)으로만 보냅니다. REST API 키는 환경 변수
KAKAO_REST_API_KEY(시크릿)로만 받고, 결과·로그에 출력하지 않습니다.
오류가 나도 예외를 던지지 않고 "검색 실패: ..." 텍스트를 돌려줘 에이전트가 멈추지 않게 합니다.
"""

import hashlib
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


def _event_id(start: datetime) -> str:
    # 같은 시작 시각이면 같은 ID → 여러 번 실행해도 일정이 하나만 남습니다.
    key = start.strftime("%Y%m%dT%H%M")
    return "tmc" + hashlib.sha1(key.encode()).hexdigest()[:26]


def _gcal(method: str, path: str, token: str, **kw) -> httpx.Response:
    return httpx.request(
        method, GCAL_BASE + path,
        headers={"Authorization": f"Bearer {token}"},
        timeout=TIMEOUT, **kw,
    )


def _fmt(dt: datetime) -> str:
    wd = "월화수목금토일"[dt.weekday()]
    return f"{dt.month}/{dt.day}({wd}) {dt:%H:%M}"


def _upsert(token: str, title: str, start: datetime, end: datetime, location: str, memo: str) -> str:
    cid = quote(_cal_id(), safe="")
    eid = _event_id(start)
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


def _delete_at(token: str, start: datetime) -> int:
    """해당 시작 시각의 일정을 지웁니다. 지운 개수를 돌려줍니다."""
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


@mcp.tool()
def calendar_apply(
    action: str,
    title: str = "",
    start_time: str = "",
    end_time: str = "",
    location: str = "",
    memo: str = "",
    old_start_time: str = "",
) -> str:
    """통화 분석 결과의 일정을 시연용 구글 캘린더에 반영합니다.

    action: "add"(새 일정 등록) | "change"(old_start_time 일정을 지우고 새 시각으로 등록) | "cancel"(old_start_time 일정 삭제) | "none"(아무것도 안 함)
    시각은 ISO 8601 (예: "2026-12-17T14:00:00+09:00"). end_time이 비면 시작 + 1시간.
    같은 시작 시각의 일정은 하나만 유지되어, 같은 대화록을 여러 번 넣어도 중복되지 않습니다.
    등록 전에 같은 시간대의 다른 일정을 찾아 "⚠️ 겹치는 일정: ..."으로 함께 알려 줍니다.
    공개 캘린더라 제목·장소·메모의 전화번호·메일 주소·계좌·주민번호·동호수는 가려서 저장합니다.
    결과: 처리 내용 한 줄 + 공개 캘린더 링크.
    """
    action = (action or "").strip().lower()
    if action not in ("add", "change", "cancel"):
        return "캘린더: 반영할 일정 없음"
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
        if action in ("change", "cancel"):
            old = _parse_time(old_start_time)
            if not old:
                return "캘린더 반영 실패: 원래 일정 시각(old_start_time)이 없습니다."
            if _delete_at(token, old):
                msgs.append(f"원래 일정 삭제: {_fmt(old)}")
            else:
                # 없는 일정을 지웠다고 말하지 않습니다.
                msgs.append(f"원래 일정({_fmt(old)})은 캘린더에 없어 지울 것 없음")
        if action in ("add", "change"):
            start = _parse_time(start_time)
            if not start:
                return "캘린더 반영 실패: 시작 시각(start_time)이 없습니다."
            end = _parse_time(end_time) or start + timedelta(hours=1)
            if end <= start:
                end = start + timedelta(hours=1)
            clash = _overlaps(token, start, end, _event_id(start))
            msgs.append(_upsert(token, _mask(title.strip()), start, end, _mask(location.strip()), _mask(memo.strip())))
            if clash:
                msgs.append("⚠️ 겹치는 일정: " + ", ".join(clash))
    except httpx.HTTPError as e:
        return f"캘린더 반영 실패: 구글 서버에 연결하지 못했습니다 ({type(e).__name__})."
    return "캘린더: " + " / ".join(msgs) + f"\n공개 캘린더: {_public_url()}"


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
