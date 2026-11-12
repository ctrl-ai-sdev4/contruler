# 구조

설계 원문: Notion "admin-console-server-api". 이 문서는 지금 코드 기준이다.

## 전체 그림

```mermaid
flowchart LR
  B[브라우저] --> A["app.py<br/>주소 · 로그인 확인"]
  A --> S["store.py<br/>조회 · 집계 · 저장"]
  S --> E["explain · labels · review<br/>문장 · 이름표 · 감사 기준"]
  S --> F[("fixtures/decisions.json<br/>판정 기록 (지금)")]
  S --> P[("CONSOLE_DATA_DIR<br/>정책 버전 · 적용 기록")]
  S --> C["policy_check.py"] --> PD["../policy-decision<br/>Core · adapter.config"]
  A --> T["templates/"] --> B
```

- **서버 렌더링**: 서버가 완성된 HTML을 보낸다. 브라우저 JS는 필터를 바꿀 때 폼을 제출하는 한 줄뿐.
- **화면은 `store.py`만 부른다.** 저장소가 바뀌어도(JSON → DB) `store.py` 안쪽만 고친다.
- **화면 상태는 주소에 담는다** (기간·필터·선택한 줄). 링크를 공유하면 같은 화면이 나온다.
- **`../policy-decision`이 같이 있어야 한다**: Core 정책 파일과 초안 검증 코드를 읽는다.

## 요청 하나의 흐름

`GET /decisions?range=today`
1. 세션 쿠키 확인 → 없으면 `/login?next=…`
2. 주소 조건 검사 → 잘못되면 400 화면
3. `store.list_decisions(...)` → 계산 결과 dict
4. Jinja2 템플릿 → HTML

## 실제 연동 (DB 붙인 뒤)

```
Agent → Adapter → EV → PD → EN
                       └─ 판정마다 audit.decisions에 1행 INSERT (PD, CTRLAI-106)
Console ── SELECT만 ── audit.decisions
        ── SELECT·INSERT ── policy.enterprise_versions / policy.policy_applies
```

- Console과 PD는 서로 부르지 않는다. DB만 사이에 둔다. Console이 꺼져도 판정과 기록은 계속된다.
- 판정 기록의 대상·목적지·가진 등급은 EV가 만든 요청에서 온다 (PD의 `request_summary`).
- 지금 fixture는 PD의 `audit/record.py`(`build_row`)로 만든 행이라, DB 행과 모양이 같다.

## 1차 범위

- 화면: Login(임시) · Overview · Decisions · Sessions · Policy(보기 + 초안 올리기 + 규칙 상태) · Reports · Users(계정 1개 보기 + 정책 작업 기록)
- 2차: 정책 적용·되돌리기, 계정 초대·역할, 로그인·계정·내보내기 기록
- 제약: 서버 1개, 계정 1개 임시 로그인, HTTPS, IP 허용 목록 (설계 13절)
