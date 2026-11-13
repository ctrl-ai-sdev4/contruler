# 프론트엔드

화면 기준은 `docs/figma/*.png`. 템플릿은 `console/templates/`, 스타일은 `console/static/app.css` 한 파일.

## 화면

| 화면 | 템플릿 | 구성 |
|---|---|---|
| 공통 | `base.html` | 왼쪽 사이드바(메뉴, Admin·이메일·Log out), 위 헤더(제목, 기간 버튼) |
| Login | `login.html` | 카드 하나 |
| Overview | `overview.html` | 멈춘 호출 큰 숫자 + 차단·승인 요청 카드, 지금 확인할 것 2개, 목적지·도구 막대, 많이 멈춘 이유 Top 3 |
| Decisions | `decisions.html`, `_decision_detail.html` | 칩·체크박스·필터, 추이 차트, 표. 줄을 누르면 오른쪽 상세 패널 |
| Sessions | `sessions.html` | 왼쪽 세션 목록, 오른쪽 상세(카드 4개, 데이터 흐름, 호출 순서) |
| Policy | `policy.html` | 적용 중 카드, 초안 배너, 버전 기록, 설정 항목, 적용 기록 |
| 오류 | `error.html` | 400·403·404 |

## 규칙

- **상태는 주소에**: 링크·폼 GET으로만 바꾼다. 필터를 바꾸면 `onchange="this.form.requestSubmit()"`.
- **숫자 표시**: 호출 번호는 1부터(`call_no` 필터, 데이터는 0부터). 시각은 KST(`kst` 필터).
- **차트**: CSS 막대(div 높이·폭 %). 라이브러리 없음. 빈 시간대도 0으로 그린다.
- **긴 값**: 칸 안에서 말줄임, 전체는 `title`로. 대상 ID가 많으면 "N건"(표) · "외 N개"(상세, 펼쳐 보기)로 줄인다.

## 디자인 값 (`app.css` 맨 위 변수)

| 변수 | 값 | 쓰는 곳 |
|---|---|---|
| `--c-allow` / `--c-esc` / `--c-deny` | `#34C38F` / `#FFB020` / `#F04452` | 허용·승인 요청·차단 (차트·범례) |
| `--blue` | `#3182F6` | 링크, 선택 상태 |
| `--font-sans` | Pretendard (`static/fonts/`, SIL OFL) | 모든 글자. 숫자는 폭 맞춤(`tnum`) |
| `--font-mono` | 시스템 고정폭 | 원본 JSON만 |

## 문구

- 도구 이름·도메인·대상 ID는 원문 그대로. 한국어는 우리가 정한 목록만 쓴다:
  - 판정 설명 문장, 사유 짧은 이름: `console/explain.py`
  - 등급·목적지 분류·행동·정책 설정 이름: `console/labels.py`
- 목록에 없는 코드는 코드 그대로 보여준다.
- 모르는 결과가 있으면 "공개"만으로 보여주지 않는다 ("공개 + 모름").
