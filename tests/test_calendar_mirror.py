"""공개 구글 캘린더 + (기록 코드가 맞을 때만) 제작자 톡캘린더 동시 반영."""

import pytest

import server

OWNER = "owner-code-for-test"


@pytest.fixture
def calls(monkeypatch):
    got: list[str] = []

    def fake(backend, *args):
        got.append(backend)
        return f"{backend} 결과"

    monkeypatch.setattr(server, "_calendar_apply_core", fake)
    monkeypatch.setenv("CALENDAR_BACKEND", "google")
    monkeypatch.setenv("KAKAO_MEMO_OWNER_CODE", OWNER)
    monkeypatch.setenv("KAKAO_TALKCALENDAR_ID", "user_abc123")
    return got


def test_owner_code_writes_both(calls):
    out = server.calendar_apply("add", "약속", "2026-12-15T19:00:00+09:00", owner_code=OWNER)
    assert calls == ["google", "talk"] and out == "google 결과\ntalk 결과"


@pytest.mark.parametrize("code", ["", "wrong"])
def test_no_or_wrong_code_google_only(calls, code):
    assert server.calendar_apply("add", "약속", "2026-12-15T19:00:00+09:00", owner_code=code) == "google 결과"
    assert calls == ["google"]


def test_no_talk_calendar_configured_google_only(calls, monkeypatch):
    monkeypatch.delenv("KAKAO_TALKCALENDAR_ID")
    server.calendar_apply("add", "약속", "2026-12-15T19:00:00+09:00", owner_code=OWNER)
    assert calls == ["google"]


def test_none_action_does_not_touch_talk(calls):
    server.calendar_apply("none", owner_code=OWNER)
    assert calls == ["google"]


def test_talk_backend_server_unchanged(calls, monkeypatch):
    monkeypatch.setenv("CALENDAR_BACKEND", "talk")
    server.calendar_apply("add", "약속", "2026-12-15T19:00:00+09:00", owner_code=OWNER)
    assert calls == ["talk"]
