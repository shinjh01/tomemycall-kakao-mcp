# tomemycall-kakao-mcp

"To Me, My Call (투미 마이콜) — 통화 후속 처리 비서"가 쓰는 카카오 검색 MCP 서버입니다.
Be My Agent 빌더의 MCP Server(Git 소스 빌드)로 배포합니다.

## 도구
| 이름 | 하는 일 |
|---|---|
| `search_place(query, size=5)` | 카카오 로컬 키워드 장소 검색 → 장소명·업종·주소·전화·카카오맵 링크·길찾기 링크 |
| `search_web(query, size=5)` | 다음 웹 문서 검색(최신순) → 작성일·제목·요약·주소 |

- 요청은 `dapi.kakao.com` 고정 주소로만 보냅니다.
- 오류가 나도 예외 대신 `검색 실패: …` 텍스트를 돌려줍니다.

## 실행
- 전송 방식: MCP Streamable HTTP, 경로 `/mcp`, 포트 8000 (`MCP_PORT`로 변경)
- 필요한 시크릿: `KAKAO_REST_API_KEY` (Kakao Developers REST API 키, 카카오맵 사용 설정 ON)

```bash
docker build -t kakao-mcp .
docker run -p 8000:8000 -e KAKAO_REST_API_KEY=... kakao-mcp
```

키는 저장소에 넣지 않습니다.
