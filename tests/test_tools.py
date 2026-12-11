"""MCP 도구 목록: 빌더가 보는 도구 이름·인자가 바뀌지 않았는지 확인합니다."""

import asyncio

import server


def test_exactly_four_tools_with_expected_args():
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert set(tools) == {"search_place", "search_web", "calendar_apply", "kakao_memo"}
    props = {name: set(t.inputSchema["properties"]) for name, t in tools.items()}
    assert props["search_place"] == {"query", "size"}
    assert props["search_web"] == {"query", "size"}
    assert props["calendar_apply"] == {"action", "title", "start_time", "end_time", "location", "memo", "old_start_time", "booking_key", "owner_code"}
    assert props["kakao_memo"] == {"text", "link", "owner_code", "button"}
    assert tools["calendar_apply"].inputSchema["required"] == ["action"]
    assert tools["kakao_memo"].inputSchema["required"] == ["text"]


def test_requests_go_only_to_fixed_hosts():
    assert server.KAKAO_BASE == "https://dapi.kakao.com"
    assert server.GCAL_BASE == "https://www.googleapis.com/calendar/v3"
    assert server.KAUTH_TOKEN_URL == "https://kauth.kakao.com/oauth/token"
    assert server.KAPI_MEMO_URL == "https://kapi.kakao.com/v2/api/talk/memo/default/send"
