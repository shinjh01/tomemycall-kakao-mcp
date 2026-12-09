"""search_place, search_web: 고정 주소로만 요청, 실패해도 예외 대신 안내 문구, 키를 결과에 내보내지 않음."""

import server
from conftest import KAKAO_KEY

PLACE = {
    "documents": [
        {
            "place_name": "홍대 고깃집",
            "category_name": "음식점 > 한식 > 육류,고기",
            "road_address_name": "서울 마포구 양화로 1",
            "phone": "02-000-0000",
            "place_url": "http://place.map.kakao.com/123",
            "x": "126.92",
            "y": "37.55",
        },
        {"place_name": "전화 없는 집", "category_name": "", "address_name": "서울 마포구 2", "x": "", "y": ""},
    ]
}


def test_search_place_formats_results_with_map_links(kakao):
    kakao.payload = PLACE
    out = server.search_place("홍대입구역 고깃집", 3)
    assert out.startswith("장소 검색 '홍대입구역 고깃집' 결과 2건")
    assert "1. 홍대 고깃집 | 육류,고기 | 서울 마포구 양화로 1 | 02-000-0000" in out
    assert "카카오맵 http://place.map.kakao.com/123" in out
    assert "길찾기 https://map.kakao.com/link/to/" in out and ",37.55,126.92" in out
    assert "2. 전화 없는 집 |  | 서울 마포구 2 | - |" in out and "길찾기 -" in out


def test_search_uses_fixed_kakao_host_and_key_header(kakao):
    server.search_place("성수역", 1)
    server.search_web("카카오엔터프라이즈", 1)
    urls = [r["url"] for r in kakao.requests]
    assert urls == [
        "https://dapi.kakao.com/v2/local/search/keyword.json",
        "https://dapi.kakao.com/v2/search/web",
    ]
    assert all(r["headers"] == {"Authorization": f"KakaoAK {KAKAO_KEY}"} for r in kakao.requests)


def test_search_query_has_personal_info_removed(kakao):
    server.search_place("역삼역 카페 010-1234-5678", 5)
    assert kakao.requests[-1]["params"]["query"] == "역삼역 카페"


def test_search_size_is_clamped(kakao):
    server.search_place("강남역", 50)
    server.search_place("강남역", 0)
    server.search_web("GA4", -3)
    sizes = [r["params"]["size"] for r in kakao.requests]
    assert sizes == [10, 5, 1]


def test_search_web_cleans_html_and_sorts_recent(kakao):
    kakao.payload = {
        "documents": [
            {
                "datetime": "2026-12-01T10:00:00.000+09:00",
                "title": "<b>카카오</b> &amp; 소식",
                "contents": "본문 " * 200,
                "url": "https://news.example.com/1",
            }
        ]
    }
    out = server.search_web("카카오엔터프라이즈", 3)
    assert kakao.requests[-1]["params"]["sort"] == "accuracy"
    line = out.splitlines()[1]
    assert line.startswith("1. 2026-12-01 | 카카오 & 소식 | ")
    assert line.endswith("| https://news.example.com/1")
    assert "<b>" not in out
    body = line.split(" | ")[2]
    assert len(body) <= 200


def test_no_results_message(kakao):
    assert server.search_place("없는곳", 3) == "검색 결과 없음: '없는곳'"
    assert server.search_web("없는말", 3) == "검색 결과 없음: '없는말'"


def test_empty_query_does_not_call_kakao(kakao):
    assert server.search_place("   ") == "검색 실패: 검색어가 비어 있습니다."
    assert server.search_web("010-1234-5678") == "검색 실패: 검색어가 비어 있습니다."
    assert kakao.requests == []


def test_missing_key_returns_message(kakao, monkeypatch):
    monkeypatch.delenv("KAKAO_REST_API_KEY")
    assert server.search_place("강남역") == "검색 실패: 서버에 카카오 키가 설정되지 않았습니다."
    assert kakao.requests == []


def test_kakao_error_status_returns_message_without_key(kakao):
    kakao.status = 401
    out = server.search_place("강남역")
    assert out == "검색 실패: 카카오 응답 코드 401."
    assert KAKAO_KEY not in out


def test_kakao_connection_error_returns_message(kakao):
    kakao.raise_error = True
    out = server.search_web("카카오")
    assert out == "검색 실패: 카카오 서버에 연결하지 못했습니다 (ConnectTimeout)."
    assert KAKAO_KEY not in out
