# tomemycall-kakao-mcp

"To Me, My Call (투미 마이콜) — 통화 후속 처리 비서"가 쓰는 MCP 서버입니다.
카카오 검색과 시연용 구글 캘린더 반영 도구를 제공합니다.
Be My Agent 빌더의 MCP Server(Git 소스 빌드)로 배포합니다.

## 도구
| 이름 | 하는 일 |
|---|---|
| `search_place(query, size=5)` | 카카오 로컬 키워드 장소 검색 → 장소명·업종·주소·전화·카카오맵 링크·길찾기 링크 |
| `search_web(query, size=5)` | 다음 웹 문서 검색(정확도순) → 작성일·제목·요약·주소 |
| `calendar_apply(action, title, start_time, end_time, location, memo, old_start_time, booking_key)` | 시연용 공개 구글 캘린더에 일정 등록(add)·변경(change)·취소(cancel) |
| `kakao_memo(text, link, owner_code)` | 카카오톡 '나에게 보내기'로 통화 요약(200자 안)을 토큰 주인 카톡에 기록. link는 버튼 하나: 카카오 디벨로퍼스에 등록한 도메인만 버튼이 되고 이름은 주소로 자동(길찾기·가게 보기·지도 보기·캘린더 보기·기사 보기·신고 안내·배송 조회·스마트플레이스·회의 입장), 그 밖의 주소나 빈 값이면 버튼 없음. button으로 이름만 바꿀 수 있음(14자 안). owner_code가 시크릿과 같을 때만 보냄 |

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
  - `KAKAO_REFRESH_TOKEN`: (선택) 카카오 로그인 리프레시 토큰. 같은 카카오 앱에서 카카오 로그인과 '카카오톡 메시지 전송'(talk_message) 동의를 켜고 본인 계정으로 받음. 없으면 kakao_memo만 "실패" 안내를 돌려줌
  - `KAKAO_MEMO_OWNER_CODE`: (선택) 토큰 주인만 아는 기록 코드. 입력에 같은 코드가 있을 때만 카톡을 보내므로, 심사위원 등 다른 사람이 실행해도 주인 카톡으로 가지 않음. 없으면 kakao_memo는 항상 보내지 않음
  - `KAKAO_CLIENT_SECRET`: (선택) 카카오 로그인 Client Secret을 켰을 때만
  - `GOOGLE_SA_KEY`: 구글 서비스 계정 키 JSON 전체 (캘린더를 이 서비스 계정에 "일정 변경" 권한으로 공유)
- 환경 변수
  - `GOOGLE_CALENDAR_ID`: 시연 캘린더 ID (`…@group.calendar.google.com`)

```bash
docker build -t kakao-mcp .
docker run -p 8000:8000 -e KAKAO_REST_API_KEY=... -e GOOGLE_SA_KEY="$(cat key.json)" -e GOOGLE_CALENDAR_ID=... kakao-mcp
```

키는 저장소에 넣지 않습니다.

## 테스트
실제 카카오·구글 서버로는 요청하지 않고, 가짜 카카오 API와 메모리 속 가짜 캘린더로 서버 코드만 확인합니다. 키가 필요 없습니다.

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest tests -q
```

결과(2026-12-09, v1.3 코드 기준): **55개 통과, 알려진 한계 1개(xfail)**.

| 파일 | 확인하는 것 |
|---|---|
| `tests/test_privacy.py` (20개, xfail 1개 포함) | 전화번호(여러 형식)·메일·주민번호·접수번호·계좌·동호수 가림, 평범한 글·일정 시각·지도 링크는 그대로, 검색어에서 가림 표시까지 지움 |
| `tests/test_search.py` (10개) | 고정 주소(`dapi.kakao.com`)와 키 헤더, 검색어 개인정보 제거, 개수 1~10 제한, 결과 형식·카카오맵·길찾기 링크, HTML 정리, 결과 없음·키 없음·응답 오류·연결 오류 때 예외 대신 안내(키는 결과에 안 나옴) |
| `tests/test_calendar.py` (24개) | 같은 일정 3번 등록해도 1개·같은 문구, 끝 시각 보정, 공개 캘린더 개인정보 가림, 겹침 경고(바로 이어지는 일정·종일 일정·자기 자신은 제외), 변경, 없는 일정은 "지울 것 없음", 취소 후 다시 취소, 실패 안내 문구, 한국 요일 표시, 구글 일정 ID 형식 |
| `tests/test_tools.py` (2개) | 도구 3개의 이름·인자(빌더 흐름이 기대하는 형태), 요청 주소 고정 |

테스트가 실제로 잘못을 잡는지 보려고 서버 사본에 일부러 결함 5가지(중복 방지 제거, 메모 가림 제거, 겹침 경고 제거, 없는 일정을 "삭제"로 표시, 검색어 가림 제거)를 넣어 돌렸고, 5가지 모두 테스트가 실패로 잡았습니다.

알려진 한계(xfail): 공백으로 끝나는 `2026-12-17` 같은 날짜도 번호로 보고 가립니다. 지금 흐름은 제목·메모에 ISO 시각만 넘겨 실제 영향은 확인되지 않았습니다.
