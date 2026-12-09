"""테스트 공통 준비: 실제 카카오·구글 서버로는 요청을 보내지 않습니다."""

import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402

CAL_ID = "test-calendar@group.calendar.google.com"


class FakeCalendar:
    """구글 캘린더 API를 흉내 내는 메모리 속 캘린더."""

    def __init__(self):
        self.events: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail_post_with: int | None = None
        self.raise_error = False

    def add_existing(self, eid, title, start, end, all_day=False):
        if all_day:
            ev = {"id": eid, "summary": title, "start": {"date": start[:10]}, "end": {"date": end[:10]}}
        else:
            ev = {"id": eid, "summary": title, "start": {"dateTime": start}, "end": {"dateTime": end}}
        ev["status"] = "confirmed"
        self.events[eid] = ev

    def __call__(self, method, path, token, **kw):
        self.calls.append((method, path))
        if self.raise_error:
            raise httpx.ConnectError("연결 실패")
        assert token == "fake-token"
        parts = unquote(path).split("/")  # ['', 'calendars', cid, 'events', (eid)]
        assert parts[1] == "calendars" and parts[2] == CAL_ID and parts[3] == "events"
        eid = parts[4] if len(parts) > 4 else None

        if method == "POST":
            if self.fail_post_with:
                return httpx.Response(self.fail_post_with)
            body = kw["json"]
            if body["id"] in self.events:
                return httpx.Response(409)
            self.events[body["id"]] = dict(body)
            return httpx.Response(200, json=body)
        if method == "PUT":
            self.events[eid] = dict(kw["json"])
            return httpx.Response(200, json=kw["json"])
        if method == "DELETE":
            if eid in self.events:
                del self.events[eid]
                return httpx.Response(204)
            return httpx.Response(404)
        if method == "GET":
            p = kw["params"]
            tmin = datetime.fromisoformat(p["timeMin"])
            tmax = datetime.fromisoformat(p["timeMax"])
            items = []
            for ev in self.events.values():
                st, en = ev["start"], ev["end"]
                if "dateTime" in st:
                    s, e = datetime.fromisoformat(st["dateTime"]), datetime.fromisoformat(en["dateTime"])
                    if e > tmin and s < tmax:  # 구글 API와 같은 겹침 기준
                        items.append(ev)
                else:
                    items.append(ev)  # 종일 일정은 범위 안이라고 보고 돌려줌
            return httpx.Response(200, json={"items": items})
        raise AssertionError(f"예상하지 못한 요청 {method} {path}")


@pytest.fixture
def cal(monkeypatch):
    fake = FakeCalendar()
    monkeypatch.setenv("GOOGLE_CALENDAR_ID", CAL_ID)
    monkeypatch.setattr(server, "_gcal_token", lambda: "fake-token")
    monkeypatch.setattr(server, "_gcal", fake)
    return fake


class FakeKakao:
    """카카오 API(httpx.get)를 흉내 냅니다. 마지막 요청을 기록합니다."""

    def __init__(self):
        self.status = 200
        self.payload: dict = {"documents": []}
        self.raise_error = False
        self.requests: list[dict] = []

    def __call__(self, url, params=None, headers=None, timeout=None):
        self.requests.append({"url": url, "params": params, "headers": headers})
        if self.raise_error:
            raise httpx.ConnectTimeout("시간 초과")
        return httpx.Response(self.status, json=self.payload)


KAKAO_KEY = "test-kakao-key-0000"


@pytest.fixture
def kakao(monkeypatch):
    fake = FakeKakao()
    monkeypatch.setenv("KAKAO_REST_API_KEY", KAKAO_KEY)
    monkeypatch.setattr(server.httpx, "get", fake)
    return fake
