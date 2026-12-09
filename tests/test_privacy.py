"""개인정보 가림 (_mask, _strip_pii): 공개 캘린더와 외부 검색으로 나가기 직전에 적용됩니다."""

import pytest

import server


@pytest.mark.parametrize(
    "text, hidden",
    [
        ("기사님 번호 010-1234-5678 로 연락", "010-1234-5678"),
        ("기사님 번호 01012345678", "01012345678"),
        ("사무실 02-123-4567", "02-123-4567"),
        ("국제 +82 10-1234-5678", "10-1234-5678"),
        ("휴대폰 010 1234 5678", "010 1234 5678"),
        ("메일 seoyeon.lee@example.com 로 보내기", "seoyeon.lee@example.com"),
        ("주민번호 900101-1234567", "900101-1234567"),
        ("접수번호 A2026-1208-77", "A2026-1208-77"),
        ("계좌 110-123-456789", "110-123-456789"),
        ("주소 한빛아파트 101동 1203호", "101동 1203호"),
    ],
)
def test_mask_hides_personal_info(text, hidden):
    out = server._mask(text)
    assert hidden not in out
    assert "가림]" in out


@pytest.mark.parametrize(
    "text",
    [
        "강남역 11번 출구 19:00 고깃집",
        "[면접] 카카오엔터프라이즈 1차 면접",
        "판교 아지트 3층",
        "2026-12-17T14:00:00+09:00",  # 일정 시각(ISO)은 그대로
        "길찾기 https://map.kakao.com/link/to/%EA%B0%95%EB%82%A8%EC%97%AD,37.4979,127.0276",
        "",
    ],
)
def test_mask_keeps_normal_text(text):
    assert server._mask(text) == text


def test_mask_handles_none():
    assert server._mask(None) == ""


def test_mask_masks_several_kinds_at_once():
    out = server._mask("010-1111-2222, a@b.com, 101동 202호")
    assert out == "[전화번호 가림], [메일 주소 가림], [동·호수 가림]"


def test_strip_pii_removes_placeholders_from_search_query():
    assert server._strip_pii("홍대입구역 고깃집 010-1234-5678") == "홍대입구역 고깃집"
    assert server._strip_pii("  성수역   카페  ") == "성수역 카페"
    assert server._strip_pii("a@b.com") == ""


@pytest.mark.xfail(reason="알려진 한계: 공백으로 끝나는 '2026-12-17' 같은 날짜도 번호로 보고 가림. "
                          "지금 흐름은 메모·제목에 ISO 시각만 넘겨 실제 영향은 확인되지 않음", strict=True)
def test_known_limit_plain_date_is_masked():
    assert server._mask("마감 2026-12-17 까지") == "마감 2026-12-17 까지"
