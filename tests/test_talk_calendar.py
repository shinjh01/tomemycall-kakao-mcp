from datetime import datetime, timedelta
import json

import httpx
import pytest

import talk_calendar as calendar

CID = "user_demo"
START = datetime.fromisoformat("2026-12-24T14:00:00+09:00")
END = START + timedelta(hours=1)
OWNED = {"calendars": [{"id": CID, "name": calendar.DEMO_CALENDAR_NAME}]}


def event(eid, title, start=START):
    return {
        "id": eid, "title": title, "calendar_id": CID, "is_host": True,
        "is_recur_event": False, "type": "USER",
        "time": {"start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()},
    }


@pytest.fixture
def kakao(monkeypatch):
    queue = []
    calls = []

    def request(method, url, **kwargs):
        assert queue, f"Unexpected request: {method} {url}"
        calls.append((method, url.removeprefix(calendar.BASE_URL), kwargs))
        return httpx.Response(200, json=queue.pop(0))

    monkeypatch.setattr(calendar.httpx, "request", request)
    return queue, calls


def add(calendar_id=CID, title="친구 약속"):
    return calendar.apply("dummy", calendar_id, "add", title, START, END, "", "", None)


def test_never_writes_to_primary_or_another_named_calendar(kakao):
    queue, calls = kakao
    assert "전용" in add("primary")
    assert not calls
    queue.append({"calendars": [{"id": CID, "name": "내 개인 일정"}]})
    assert "전용" in add()
    assert [(method, path) for method, path, _ in calls] == [("GET", "/calendars")]


def test_repeated_add_updates_same_event_and_keeps_other_overlap(kakao):
    queue, calls = kakao
    other = event("other", "다른 약속")
    same = event("same", "친구 약속")
    queue.extend([OWNED, {"events": [other]}, {"event_id": "same"},
                  OWNED, {"events": [other, same]}, {"event_id": "same"}])
    one = add()
    two = add()
    assert one == two and "겹치는 일정" in one
    writes = [item for item in calls if item[0] == "POST"]
    assert [item[1] for item in writes] == ["/create/event", "/update/event/host"]
    assert writes[0][2]["data"]["calendar_id"] == CID
    assert writes[1][2]["data"]["event_id"] == "same"
    body = json.loads(writes[0][2]["data"]["event"])
    assert body["time"] == {
        "start_at": "2026-12-24T05:00:00Z", "end_at": "2026-12-24T06:00:00Z",
        "time_zone": "Asia/Seoul",
    }


def test_cancel_uses_all_pages_before_deciding_whether_candidate_is_unique(kakao):
    queue, calls = kakao
    queue.extend([
        OWNED,
        {"events": [event("first", "친구 약속")], "has_next": True,
         "after_url": calendar.BASE_URL + f"/events?calendar_id={CID}&next_page_token=next"},
        {"events": [event("second", "친구 약속")]},
    ])
    result = calendar.apply("dummy", CID, "cancel", "친구 약속", None, None, "", "", START)
    assert "여러 개" in result
    assert all(method == "GET" for method, _, _ in calls)
    assert calls[-1][2]["params"] == {"calendar_id": CID, "next_page_token": "next"}


def test_refuses_pagination_outside_the_dedicated_calendar(kakao):
    queue, calls = kakao
    queue.extend([
        OWNED,
        {"events": [event("first", "친구 약속")], "has_next": True,
         "after_url": calendar.BASE_URL + "/events?calendar_id=primary&next_page_token=next"},
    ])
    assert "다음 일정 페이지" in add()
    assert len(calls) == 2 and all(method == "GET" for method, _, _ in calls)


def test_change_updates_old_id_and_repeat_leaves_new_event_alone(kakao):
    queue, calls = kakao
    new_start, new_end = START + timedelta(hours=2), END + timedelta(hours=2)
    queue.extend([
        OWNED, {"events": [event("same", "친구 약속")]}, {"events": []}, {"event_id": "same"},
        OWNED, {"events": []}, {"events": [event("same", "친구 약속", new_start)]},
    ])
    args = ("dummy", CID, "change", "친구 약속", new_start, new_end, "", "", START)
    assert "일정 변경 완료" in calendar.apply(*args)
    assert "이미 같은 일정" in calendar.apply(*args)
    writes = [item for item in calls if item[0] == "POST"]
    assert len(writes) == 1
    assert writes[0][2]["data"]["event_id"] == "same"


def test_cancel_with_booking_key_only_deletes_exact_booking_on_the_same_slot(kakao):
    queue, calls = kakao
    queue.extend([
        OWNED, {"events": [event("a", "박 님"), event("b", "박민수 님")]},
        {"event": {"calendar_id": CID, "description": calendar._booking_marker("박")}},
        {"event": {"calendar_id": CID, "description": calendar._booking_marker("박민수")}},
        {"event_id": "a"},
    ])
    assert "일정 취소 완료" in calendar.apply(
        "dummy", CID, "cancel", "", None, None, "", "", START, "박",
    )
    assert calls[-1][:2] == ("DELETE", "/delete/event")
    assert calls[-1][2]["params"] == {"event_id": "a"}


def test_provisioning_uses_app_owned_name_and_reuses_the_id(kakao):
    queue, calls = kakao
    queue.extend([{"calendars": [{"id": "primary"}, {"id": "user_other"}]},
                  {"calendar_id": CID}, OWNED])
    assert calendar.create_calendar("dummy") == CID
    assert calendar.create_calendar("dummy") == CID
    writes = [item for item in calls if item[0] == "POST"]
    assert len(writes) == 1 and writes[0][1] == "/create/calendar"
