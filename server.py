"""투미 마이콜용 카카오 검색 MCP 서버.

도구 2개를 Streamable HTTP로 제공합니다.
- search_place: 카카오 로컬 키워드 장소 검색 (장소명·주소·카카오맵 링크·길찾기 링크)
- search_web: 다음 웹 문서 검색 (제목·요약·주소·작성일)

요청은 고정 주소 dapi.kakao.com 으로만 보냅니다. REST API 키는 환경 변수
KAKAO_REST_API_KEY(시크릿)로만 받고, 결과·로그에 출력하지 않습니다.
오류가 나도 예외를 던지지 않고 "검색 실패: ..." 텍스트를 돌려줘 에이전트가 멈추지 않게 합니다.
"""

import html
import os
import re
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import FastMCP

KAKAO_BASE = "https://dapi.kakao.com"
TIMEOUT = 10.0
PORT = int(os.environ.get("MCP_PORT", "8000"))

mcp = FastMCP(
    "kakao-search",
    instructions="카카오 로컬 장소 검색과 다음 웹 검색 도구입니다. 결과에 없는 내용은 지어내지 마세요.",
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
    query = (query or "").strip()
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
    size: 1~10, 기본 5. 최신 문서가 먼저 오도록 정렬합니다.
    결과: 줄마다 순번, 작성일, 제목, 요약, 주소.
    """
    query = (query or "").strip()
    if not query:
        return "검색 실패: 검색어가 비어 있습니다."
    size = max(1, min(int(size or 5), 10))
    data = _get("/v2/search/web", {"query": query, "size": size, "sort": "recency"})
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


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
