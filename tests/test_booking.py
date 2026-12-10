"""가게 예약 장부: 같은 타임 여러 팀 저장, 원래 시각 모를 때 예약자 이름으로 찾아 변경·취소."""

import server

LUNCH = "2027-07-05T10:30:00+09:00"
LUNCH_END = "2027-07-05T15:30:00+09:00"


def add(cal, title, key, s=LUNCH, e=LUNCH_END):
    return server.calendar_apply("add", title, s, e, "", "", "", key)


def test_same_slot_keeps_each_customer_and_no_overlap_warning(cal):
    a = add(cal, "박OO님 캠프닉 점심 5명", "박OO님")
    b = add(cal, "이OO님 캠프닉 점심 13명", "이OO님")
    assert len(cal.events) == 2
    assert "겹치는" not in a + b


def test_same_customer_rerun_keeps_one_event(cal):
    for _ in range(3):
        add(cal, "박OO님 캠프닉 점심 5명", "박OO님")
    assert len(cal.events) == 1


def test_no_key_behaves_like_before(cal):
    add(cal, "A", "")
    add(cal, "B", "")
    assert len(cal.events) == 1  # 같은 시각이면 덮어씀(개인 비서 모드 그대로)


def test_vague_key_is_ignored(cal):
    add(cal, "손님 캠프닉 점심", "손님")
    assert server._event_id(server._parse_time(LUNCH)) in cal.events


def test_cancel_without_time_finds_booking_by_name(cal):
    add(cal, "박OO님 송년회 14명", "박OO님", "2026-12-19T19:00:00+09:00", "2026-12-19T22:00:00+09:00")
    add(cal, "최OO님 저녁 4명", "최OO님", "2026-12-19T19:00:00+09:00", "2026-12-19T22:00:00+09:00")
    out = server.calendar_apply("cancel", "", "", "", "", "", "2026-12-19", "박OO님")
    assert "장부에서 찾아 삭제: 12/19(토) 19:00 박OO님 송년회 14명" in out
    assert [e["summary"] for e in cal.events.values()] == ["최OO님 저녁 4명"]


def test_change_without_old_date_searches_ahead(cal, monkeypatch):
    add(cal, "강OO님 캠프닉 점심 6명", "강OO님", "2027-07-17T10:30:00+09:00", "2027-07-17T15:30:00+09:00")
    out = server.calendar_apply("change", "강OO님 캠프닉 점심 6명", "2027-07-18T10:30:00+09:00",
                                "2027-07-18T15:30:00+09:00", "", "", "", "강OO님")
    assert "장부에서 찾아 삭제: 7/17(토) 10:30" in out
    assert [e["start"]["dateTime"][:10] for e in cal.events.values()] == ["2027-07-18"]
    # 다시 실행해도 새 예약을 원래 예약으로 착각해 지우지 않음
    out2 = server.calendar_apply("change", "강OO님 캠프닉 점심 6명", "2027-07-18T10:30:00+09:00",
                                 "2027-07-18T15:30:00+09:00", "", "", "", "강OO님")
    assert "찾지 못함" in out2 and len(cal.events) == 1


def test_several_candidates_are_not_deleted(cal):
    add(cal, "김OO님 숙박 1번", "김OO님", "2027-01-02T15:00:00+09:00", "2027-01-02T16:00:00+09:00")
    add(cal, "김OO님 숙박 3번", "김OO님", "2027-01-09T15:00:00+09:00", "2027-01-09T16:00:00+09:00")
    out = server.calendar_apply("cancel", "", "", "", "", "", "", "김OO님")
    assert "후보가 2개라 지우지 않음" in out and len(cal.events) == 2


def test_not_found_says_check_ledger(cal):
    out = server.calendar_apply("cancel", "", "", "", "", "", "2027-06-12", "정OO님")
    assert "찾지 못함" in out


def test_cancel_with_time_and_key_deletes_only_that_customer(cal):
    add(cal, "박OO님 점심", "박OO님")
    add(cal, "이OO님 점심", "이OO님")
    out = server.calendar_apply("cancel", "", "", "", "", "", LUNCH, "이OO님")
    assert "원래 일정 삭제" in out
    assert [e["summary"] for e in cal.events.values()] == ["박OO님 점심"]
