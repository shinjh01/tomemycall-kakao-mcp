# tomemycall-kakao-mcp

"To Me, My Call (투미 마이콜) — 통화 후속 처리 비서"가 쓰는 MCP 서버입니다.
카카오 검색과 시연용 구글 캘린더 반영 도구를 제공합니다.
Be My Agent 빌더의 MCP Server(Git 소스 빌드)로 배포합니다.

## 도구
| 이름 | 하는 일 |
|---|---|
| `search_place(query, size=5)` | 카카오 로컬 키워드 장소 검색 → 장소명·업종·주소·전화·카카오맵 링크·길찾기 링크 |
| `search_web(query, size=5)` | 다음 웹 문서 검색(최신순) → 작성일·제목·요약·주소 |
| `calendar_apply(action, title, start_time, end_time, location, memo, old_start_time)` | 시연용 공개 구글 캘린더에 일정 등록(add)·변경(change)·취소(cancel) |

- 요청은 `dapi.kakao.com`(검색)과 `googleapis.com`(캘린더) 고정 주소로만 보냅니다.
- 오류가 나도 예외 대신 `검색 실패: …` / `캘린더 반영 실패: …` 텍스트를 돌려줍니다.
- 개인정보 보호: 검색어와 캘린더 제목·장소·메모에서 전화번호·메일 주소·계좌/접수번호·주민번호·동호수를 지우거나 가린 뒤 보냅니다(공개 캘린더라서).
- 일정 겹침: `calendar_apply`가 등록 전에 같은 시간대의 다른 일정을 조회해 `⚠️ 겹치는 일정: …`을 함께 돌려줍니다. 다른 일정은 바꾸지 않습니다.
- 변경·취소에서 원래 일정을 못 찾으면 "삭제"라고 하지 않고 "캘린더에 없어 지울 것 없음"이라고 알립니다.
- 캘린더 일정 ID는 시작 시각으로 정해집니다. 같은 대화록을 여러 번 넣어도 일정이 하나만 남고, 결과 문구도 같습니다.

## 실행
- 전송 방식: MCP Streamable HTTP, 경로 `/mcp`, 포트 8000 (`MCP_PORT`로 변경)
- 시크릿
  - `KAKAO_REST_API_KEY`: Kakao Developers REST API 키 (카카오맵 사용 설정 ON)
  - `GOOGLE_SA_KEY`: 구글 서비스 계정 키 JSON 전체 (캘린더를 이 서비스 계정에 "일정 변경" 권한으로 공유)
- 환경 변수
  - `GOOGLE_CALENDAR_ID`: 시연 캘린더 ID (`…@group.calendar.google.com`)

```bash
docker build -t kakao-mcp .
docker run -p 8000:8000 -e KAKAO_REST_API_KEY=... -e GOOGLE_SA_KEY="$(cat key.json)" -e GOOGLE_CALENDAR_ID=... kakao-mcp
```

키는 저장소에 넣지 않습니다.
