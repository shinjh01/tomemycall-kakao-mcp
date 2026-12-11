"""calendar_apply: 등록·변경·취소, 반복 실행 시 일정 1개, 겹침 경고, 개인정보 가림, 실패 안내."""

import re

import pytest

import server

S = "2026-12-24T14:00:00+09:00"
E = "2026-12-24T15:30:00+09:00"


def test_talkcalendar_requires_owner_and_uses_only_its_configured_destination(monkeypatch):
    monkeypatch.setenv("CALENDAR_BACKEND", "talk")
    monkeypatch.setenv("KAKAO_TALKCALENDAR_ID", "user_test123")
    monkeypatch.setenv("KAKAO_MEMO_OWNER_CODE", "test-owner-code")

    def unexpected_google_call():
        pytest.fail("톡캘린더 모드에서 구글 인증을 호출했습니다.")

    calls = []

    def apply(**kwargs):
        calls.append(kwargs)
        return "톡캘린더에 등록했습니다."

    monkeypatch.setattr(server, "_gcal_token", unexpected_google_call)
    monkeypatch.setattr(server, "_kakao_user_token", lambda purpose: "test-token" if purpose == "calendar" else None)
    monkeypatch.setattr(server.talk_calendar, "apply", apply)

    assert "본인 기록 코드" in server.calendar_apply("add", "시연 약속", S)
    assert calls == []
    assert "톡캘린더에 등록" in server.calendar_apply("add", "시연 약속", S, owner_code="test-owner-code")
    assert calls[0]["calendar_id"] == "user_test123"
    assert calls[0]["start"].isoformat() == S


def eid(iso):
    return server._event_id(server._parse_time(iso))


# ------------------------------------------------------------ 시각·ID 도우미

def test_parse_time_normalizes_to_kst_minutes():
    assert server._parse_time("2026-12-24T05:00:30Z").isoformat() == "2026-12-24T14:00:00+09:00"
    assert server._parse_time("2026-12-24T14:00").isoformat() == "2026-12-24T14:00:00+09:00"  # 시간대 없으면 한국
    assert server._parse_time("다음 주 목요일") is None
    assert server._parse_time("") is None


def test_event_id_is_stable_and_valid_for_google():
    a = eid(S)
    assert a == eid("2026-12-24T05:00:00Z")  # 같은 순간이면 같은 ID
    assert a != eid("2026-12-24T14:30:00+09:00")
    assert re.fullmatch(r"[a-v0-9]{5,1024}", a)  # 구글 일정 ID 허용 문자


@pytest.mark.parametrize(
    "iso, text",
    [("2026-12-24T14:00:00+09:00", "12/24(목) 14:00"), ("2026-12-28T19:00:00+09:00", "12/28(월) 19:00"),
     ("2026-12-19T18:00:00+09:00", "12/19(토) 18:00")],
)
def test_fmt_shows_korean_weekday(iso, text):
    assert server._fmt(server._parse_time(iso)) == text


# ------------------------------------------------------------ 등록

def test_add_creates_one_event(cal):
    out = server.calendar_apply("add", "[면접] 카카오엔터프라이즈 1차 면접", S, E, "판교 아지트 3층", "준비물: 신분증")
    assert out.splitlines()[0] == "캘린더: 등록: [면접] 카카오엔터프라이즈 1차 면접 · 12/24(목) 14:00~15:30"
    assert out.splitlines()[1].startswith("공개 캘린더: https://calendar.google.com/calendar/embed?src=")
    ev = cal.events[eid(S)]
    assert ev["location"] == "판교 아지트 3층"
    assert ev["start"] == {"dateTime": S, "timeZone": "Asia/Seoul"}
    assert "투미 마이콜" in ev["description"]


def test_add_same_call_three_times_keeps_one_event_and_same_text(cal):
    outs = [server.calendar_apply("add", "[미팅·약속] 민수 저녁", S, E, "홍대입구역", "") for _ in range(3)]
    assert outs[0] == outs[1] == outs[2]
    assert len(cal.events) == 1
    assert ("PUT", f"/calendars/{server.quote(server._cal_id(), safe='')}/events/{eid(S)}") in cal.calls


def test_add_without_end_or_with_bad_end_uses_one_hour(cal):
    server.calendar_apply("add", "약속", S, "")
    assert cal.events[eid(S)]["end"]["dateTime"] == "2026-12-24T15:00:00+09:00"
    server.calendar_apply("add", "약속", S, "2026-12-24T13:00:00+09:00")  # 끝이 시작보다 빠름
    assert cal.events[eid(S)]["end"]["dateTime"] == "2026-12-24T15:00:00+09:00"


def test_add_masks_personal_info_in_public_calendar(cal):
    server.calendar_apply(
        "add", "[배송·AS] 에어컨 철거 010-9999-8888", S, E,
        "한빛아파트 101동 1203호", "기사님 010-1234-5678, 접수번호 A2026-1208-77, a@b.com",
    )
    ev = cal.events[eid(S)]
    stored = " ".join([ev["summary"], ev["location"], ev["description"]])
    for secret in ["010-9999-8888", "101동 1203호", "010-1234-5678", "A2026-1208-77", "a@b.com"]:
        assert secret not in stored


# ------------------------------------------------------------ 겹침 경고

def test_overlap_warning_lists_other_event(cal):
    cal.add_existing("other1", "[배송·AS] 냉장고 배송", "2026-12-24T14:00:00+09:00", "2026-12-24T16:00:00+09:00")
    out = server.calendar_apply("add", "커피", "2026-12-24T14:30:00+09:00", "2026-12-24T15:30:00+09:00")
    assert "⚠️ 겹치는 일정: 14:00~16:00 [배송·AS] 냉장고 배송" in out
    assert "other1" in cal.events  # 다른 일정은 건드리지 않음


def test_no_overlap_for_back_to_back_or_all_day_or_itself(cal):
    cal.add_existing("before", "앞 일정", "2026-12-24T13:00:00+09:00", S)  # 14:00에 끝남
    cal.add_existing("allday", "종일 휴가", "2026-12-24", "2026-12-25", all_day=True)
    first = server.calendar_apply("add", "면접", S, E)
    again = server.calendar_apply("add", "면접", S, E)  # 자기 자신은 겹침이 아님
    assert "겹치는 일정" not in first and "겹치는 일정" not in again


# ------------------------------------------------------------ 변경·취소

OLD = "2026-12-28T19:00:00+09:00"
NEW = "2026-12-30T19:30:00+09:00"


def test_change_moves_event(cal):
    server.calendar_apply("add", "[미팅·약속] 친구 저녁", OLD, "")
    out = server.calendar_apply("change", "[미팅·약속] 친구 저녁", NEW, "", "용산역", "", OLD)
    assert out.splitlines()[0] == ("캘린더: 원래 일정 삭제: 12/28(월) 19:00 / "
                                   "등록: [미팅·약속] 친구 저녁 · 12/30(수) 19:30~20:30")
    assert list(cal.events) == [eid(NEW)]


def test_change_when_original_missing_says_so_instead_of_deleted(cal):
    out = server.calendar_apply("change", "치과", "2026-12-18T11:00:00+09:00", "", "", "", "2026-12-17T15:00:00+09:00")
    assert "원래 일정(12/17(목) 15:00)은 캘린더에 없어 지울 것 없음" in out
    assert "원래 일정 삭제" not in out
    assert len(cal.events) == 1


def test_cancel_deletes_then_rerun_reports_nothing_to_delete(cal):
    cal.add_existing(eid(OLD), "[업무 협의] 설비 점검 회의", OLD, "2026-12-28T20:00:00+09:00")
    first = server.calendar_apply("cancel", old_start_time=OLD)
    second = server.calendar_apply("cancel", old_start_time=OLD)
    assert first.splitlines()[0] == "캘린더: 원래 일정 삭제: 12/28(월) 19:00"
    assert second.splitlines()[0] == "캘린더: 원래 일정(12/28(월) 19:00)은 캘린더에 없어 지울 것 없음"
    assert cal.events == {}


def test_cancel_also_removes_same_time_event_added_another_way(cal):
    cal.add_existing("manual1", "직접 넣은 회의", OLD, "2026-12-28T20:00:00+09:00")
    out = server.calendar_apply("cancel", old_start_time=OLD)
    assert "원래 일정 삭제" in out and cal.events == {}


# ------------------------------------------------------------ 해당 없음·실패 안내

@pytest.mark.parametrize("action", ["none", "", "delete", None])
def test_no_action_does_not_touch_calendar(cal, action):
    assert server.calendar_apply(action, "x", S) == "캘린더: 반영할 일정 없음"
    assert cal.calls == []


def test_missing_times_return_messages(cal):
    assert server.calendar_apply("add", "x", "") == "캘린더 반영 실패: 시작 시각(start_time)이 없습니다."
    assert server.calendar_apply("cancel", "x") == "캘린더 반영 실패: 원래 일정 시각(old_start_time)이 없습니다."
    assert server.calendar_apply("change", "x", S) == "캘린더 반영 실패: 원래 일정 시각(old_start_time)이 없습니다."
    assert cal.events == {}


def test_missing_settings_return_messages(cal, monkeypatch):
    monkeypatch.setattr(server, "_gcal_token", lambda: None)
    assert server.calendar_apply("add", "x", S) == "캘린더 반영 실패: 서버에 구글 키가 설정되지 않았습니다."
    monkeypatch.delenv("GOOGLE_CALENDAR_ID")
    assert server.calendar_apply("add", "x", S) == "캘린더 반영 실패: 서버에 캘린더 ID가 설정되지 않았습니다."


def test_auth_error_returns_message(cal, monkeypatch):
    def broken():
        raise ValueError("bad key")
    monkeypatch.setattr(server, "_gcal_token", broken)
    assert server.calendar_apply("add", "x", S) == "캘린더 반영 실패: 인증 오류 (ValueError)."


def test_google_down_returns_message(cal):
    cal.raise_error = True
    assert server.calendar_apply("add", "x", S) == "캘린더 반영 실패: 구글 서버에 연결하지 못했습니다 (ConnectError)."


def test_google_rejects_insert(cal):
    cal.fail_post_with = 500
    out = server.calendar_apply("add", "x", S)
    assert out.splitlines()[0] == "캘린더: 등록 실패(응답 코드 500)"
