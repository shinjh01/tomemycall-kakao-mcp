"""kakao_memo: 고정 주소로만 요청, 토큰 재사용, 200자 제한, 실패해도 예외 대신 안내 문구, 토큰을 결과에 내보내지 않음."""

import json

import httpx
import pytest

import server
from conftest import KAKAO_KEY

REFRESH = "test-refresh-token-1111"
ACCESS = "test-access-token-2222"
OWNER = "owner-code-3333"


def memo(text, link=""):
    return server.kakao_memo(text, link, OWNER)


class FakePost:
    def __init__(self):
        self.calls: list[dict] = []
        self.token_status = 200
        self.send_status = 200
        self.new_refresh = ""
        self.raise_error = False
        self.send_statuses: list[int] = []

    def __call__(self, url, data=None, headers=None, timeout=None):
        self.calls.append({"url": url, "data": data, "headers": headers})
        if self.raise_error:
            raise httpx.ConnectTimeout("시간 초과")
        if url == server.KAUTH_TOKEN_URL:
            body = {"access_token": ACCESS, "expires_in": 21599}
            if self.new_refresh:
                body["refresh_token"] = self.new_refresh
            return httpx.Response(self.token_status, json=body)
        if url == server.KAPI_MEMO_URL:
            st = self.send_statuses.pop(0) if self.send_statuses else self.send_status
            return httpx.Response(st, json={"result_code": 0})
        raise AssertionError(f"예상하지 못한 주소 {url}")


@pytest.fixture
def post(monkeypatch):
    fake = FakePost()
    monkeypatch.setenv("KAKAO_REST_API_KEY", KAKAO_KEY)
    monkeypatch.setenv("KAKAO_REFRESH_TOKEN", REFRESH)
    monkeypatch.setenv("KAKAO_MEMO_OWNER_CODE", OWNER)
    monkeypatch.delenv("KAKAO_CLIENT_SECRET", raising=False)
    monkeypatch.setattr(server.httpx, "post", fake)
    monkeypatch.setattr(server, "_memo_cache", {"token": "", "exp": 0.0, "refresh": ""})
    return fake


def _sent(post):
    return json.loads(post.calls[-1]["data"]["template_object"])


def test_sends_to_fixed_hosts_with_bearer_token(post):
    out = memo("📞 민수 저녁 약속\n📅 12/19(토) 18:00", "https://map.kakao.com/link/to/홍대,37.5,126.9")
    assert out == "카톡 기록: 나와의 채팅에 저장함"
    assert [c["url"] for c in post.calls] == [server.KAUTH_TOKEN_URL, server.KAPI_MEMO_URL]
    assert post.calls[0]["data"] == {"grant_type": "refresh_token", "client_id": KAKAO_KEY, "refresh_token": REFRESH}
    assert post.calls[1]["headers"] == {"Authorization": f"Bearer {ACCESS}"}
    t = _sent(post)
    assert t["object_type"] == "text" and t["text"].startswith("📞 민수 저녁 약속")
    assert t["link"]["web_url"].startswith("https://map.kakao.com/") and t["button_title"] in ("길찾기", "지도 보기")
    assert ACCESS not in out and REFRESH not in out


def test_reuses_access_token_until_expiry(post):
    memo("첫 번째")
    memo("두 번째")
    assert [c["url"] for c in post.calls].count(server.KAUTH_TOKEN_URL) == 1


def test_long_text_is_cut_to_200_chars(post):
    memo("가" * 500)
    assert len(_sent(post)["text"]) == 200


def test_no_link_or_bad_link_gives_empty_link(post):
    memo("요약", "javascript:alert(1)")
    t = _sent(post)
    assert t["link"] == {} and "button_title" not in t and t["buttons"] == []


def test_client_secret_is_sent_when_set(post, monkeypatch):
    monkeypatch.setenv("KAKAO_CLIENT_SECRET", "sec")
    memo("요약")
    assert post.calls[0]["data"]["client_secret"] == "sec"


def test_rotated_refresh_token_is_kept_in_memory(post):
    post.new_refresh = "rotated-3333"
    memo("요약")
    assert server._memo_cache["refresh"] == "rotated-3333"


def test_missing_token_or_empty_text(post, monkeypatch):
    assert memo("   ").startswith("카톡 기록 안 함")
    monkeypatch.delenv("KAKAO_REFRESH_TOKEN")
    assert memo("요약").startswith("카톡 기록 실패")
    assert post.calls == []


def test_failures_return_text_not_exceptions(post):
    post.token_status = 400
    assert memo("요약").startswith("카톡 기록 실패")
    post.token_status = 200
    post.send_status = 401
    assert "만료" in memo("요약")
    assert server._memo_cache["token"] == ""
    post.send_status = 500
    assert "500" in memo("요약")
    post.raise_error = True
    server._memo_cache["token"] = ""
    assert memo("요약").startswith("카톡 기록 실패")


@pytest.mark.parametrize("code", ["", "wrong-code", "owner-code-333", " "])
def test_other_people_never_reach_owner_kakao(post, code):
    out = server.kakao_memo("요약", "", code)
    assert out.startswith("카톡 기록 안 함")
    assert post.calls == []  # 카카오에 요청조차 하지 않음
    assert OWNER not in out


def test_no_owner_code_secret_means_never_send(post, monkeypatch):
    monkeypatch.delenv("KAKAO_MEMO_OWNER_CODE")
    assert server.kakao_memo("요약", "", OWNER).startswith("카톡 기록 안 함")
    assert post.calls == []


def test_owner_code_with_spaces_still_matches(post):
    assert server.kakao_memo("요약", "", "  " + OWNER + "\n") == "카톡 기록: 나와의 채팅에 저장함"


@pytest.mark.parametrize("link,title", [
    ("https://map.kakao.com/link/to/%EC%9C%A1%EC%A7%80,37.5,126.9", "길찾기"),
    ("http://place.map.kakao.com/931881312", "가게 보기"),
    ("https://map.kakao.com/?q=x", "지도 보기"),
    ("https://calendar.google.com/calendar/embed?src=abc", "캘린더 보기"),
    ("https://v.daum.net/v/PoNUUmKptI", "기사 보기"),
    ("https://www.counterscam112.go.kr", "신고 안내"),
    ("https://search.naver.com/search.naver?query=%EC%9A%B4%EC%86%A1%EC%9E%A5%EC%A1%B0%ED%9A%8C", "배송 조회"),
    ("https://new.smartplace.naver.com/", "스마트플레이스"),
    ("https://meet.google.com/abc-defg-hij", "회의 입장"),
    ("https://zoom.us/j/1234567890?pwd=x", "회의 입장"),
])
def test_button_by_registered_domain(post, link, title):
    memo("요약", link)
    t = _sent(post)
    assert t["button_title"] == title and len(title) <= 14
    assert t["link"] == {"web_url": link, "mobile_web_url": link}
    assert "buttons" not in t


@pytest.mark.parametrize("link", [
    "https://us02web.zoom.us/j/123",          # 등록 안 된 하위 도메인
    "https://evil.example/zoom.us",            # 경로에만 등록 도메인
    "https://map.kakao.com.evil.example/x",    # 비슷한 가짜 호스트
    "https://naver.me/abc",
])
def test_unregistered_domain_gets_no_button(post, link):
    memo("요약", link)
    t = _sent(post)
    assert t["link"] == {} and "button_title" not in t and t["buttons"] == []


def test_button_name_override(post):
    server.kakao_memo("요약", "https://calendar.google.com/calendar/embed?src=a", OWNER, "예약 장부")
    assert _sent(post)["button_title"] == "예약 장부"
    server.kakao_memo("요약", "https://calendar.google.com/x", OWNER, "아주아주아주아주아주긴 버튼 이름입니다")
    assert len(_sent(post)["button_title"]) == 14


def test_empty_buttons_rejected_falls_back_once(post):
    post.send_statuses = [400, 200]
    assert memo("요약") == "카톡 기록: 나와의 채팅에 저장함"
    sends = [c for c in post.calls if c["url"] == server.KAPI_MEMO_URL]
    assert len(sends) == 2
    assert "buttons" in json.loads(sends[0]["data"]["template_object"])
    assert "buttons" not in json.loads(sends[1]["data"]["template_object"])
