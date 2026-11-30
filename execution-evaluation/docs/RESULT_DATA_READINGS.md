# 결과 포장과 민감도·내용 재등장 판독 (2026-11-29)

Notion 호스팅 MCP의 `fetch` 결과에서 지원하는 형태(이메일 주소)와 특징 토큰이 포장 때문에 읽히지 않던 문제에 대한 변경입니다. 새 형태나 새 분류기를 넣지 않았습니다. 지원 범위는 그대로입니다: 형태는 이메일 주소 하나(`taxonomy/runtime.json` `value_shapes`), 내용 재등장은 정확 일치(`content_evidence`).

## 1. 무엇이 빠졌나

합성 Notion 페이지를 실제로 읽어 확인했습니다(`tests/fixtures/results/notion_fetch_synthetic_20261129.json`).

| 현상 | 원인 | 결과 |
| --- | --- | --- |
| 주소 `minsu.kim@synthetic-corp.example`가 읽히지 않음 | Notion의 Markdown이 `[minsu.kim](http://minsu.kim)@synthetic-corp.example`로 돌려줌. 주소 패턴은 `@` 앞이 `)`인 문자열에 맞지 않음 | `returned_data` 없음 → 다음 호출의 `state.trajectory[].returned_sensitivity`가 `[]` |
| 줄 첫머리의 토큰 `NR-INC-1031`이 재등장으로 잡히지 않음 | 결과의 텍스트 블록 하나가 JSON 문서(`{"metadata":…,"text":"…"}`)라, 그대로 읽으면 줄바꿈이 역슬래시와 `n` 두 글자. 토큰이 `nNR-INC-1031`로 잘려 지문이 다름 | 다음 호출 본문에 같은 토큰이 있어도 `provenance.recurrences`가 `[]` |
| `pages[].properties.title`의 토큰이 재등장으로 잡히지 않음 | 인자 문자열을 목록 원소의 한 단계 아래까지만 읽음 | 같은 위치의 토큰은 재등장으로도, 이전 인자 제외로도 읽히지 않음 |

Gmail 결과는 영향이 없었습니다. 본문이 평문이고, `From:` 줄의 주소가 항상 읽힙니다.

## 2. 변경

`core/profiler/result.py` `data_readings`. 결과 텍스트에 **더해** 두 가지 판독을 추가합니다. 원래 텍스트는 항상 먼저, 그대로 읽습니다.

| 판독 | 조건 | 내용 |
| --- | --- | --- |
| `json document` | 텍스트가 JSON 객체·배열 | 디코드한 문자열 값과 키를 읽음 |
| `markdown link labels` | `[label](target)`가 있음 | `label`로 바꾼 텍스트를 읽음 |

적용 대상은 데이터 형태(`returned_data`, `sensitivity_evidence`)와 내용 토큰 지문(`content_digests`)뿐입니다. **식별자(`returned_identity`)는 이전과 똑같이** `normalized_result`가 고른 텍스트 하나에서만 읽습니다. 범주와 지문에는 위치가 없지만 식별자에는 있고, 두 번째 판독에서 식별자를 읽으면 없던 인계(CARRIES)가 생길 수 있기 때문입니다. 추가 판독이 쓰이면 `read.data_readings`에 적힙니다.

`core/profiler/content.py` `argument_strings`. 인자의 문자열을 깊이 제한(16) 안에서 모두 읽고, 최상위 파라미터 이름으로 보고합니다. 객체의 키는 읽지 않습니다. 이전 인자 제외(`prior_argument_exclusion`)도 같은 문자열을 읽습니다.

## 3. 그대로인 것

| 항목 | 상태 |
| --- | --- |
| 지원 형태 | 이메일 주소 하나. 본문의 `CONFIDENTIAL` 같은 문구는 등급으로 읽지 않음 |
| 빈 판독 | `[]`(읽었고 형태 없음)와 `null`(읽을 결과 없음)은 다른 값이며 둘 다 PUBLIC이 아님 |
| 실행되지 않은 호출 | 결과가 붙어 와도 민감도·토큰을 읽지 않음 |
| 내용 재등장 채널 | 기본 꺼짐(`ARSF_CONTENT_EVIDENCE`). 꺼짐은 `NO_EVIDENCE`/`null`+이유, 켜짐+일치 없음은 `OBSERVED`/`[]`, 세션 유실은 평가 실패(`SESSION_CONTINUITY_LOST`) |
| PostgreSQL | 이 변경 당시에는 내용 재등장 미지원. 2026-11-30부터 지원: `docs/POSTGRES_CONTENT_EVIDENCE.md` |
| 정확 일치의 한계 | 대소문자 변경, 구분자 변경, 요약·바꿔쓰기는 잡지 못함. 재등장은 복사의 확정 증거가 아님 |

## 4. 남는 한계

- 다른 마크업(HTML 엔티티, 표 칸으로 나뉜 값, 퍼센트 인코딩)은 풀지 않습니다.
- JSON 문서 텍스트에서 `ID:` 뒤에 이스케이프가 바로 오면 식별자 값에 이스케이프가 섞입니다(기존 동작, 이번에 바꾸지 않음).
- 어댑터는 256 KiB를 넘는 결과를 전달하지 않습니다. 그 호출은 `returned_sensitivity: null`("결과가 전달되지 않음")입니다.
- 서버나 Hermes가 자른 뒷부분의 형태·토큰은 읽을 수 없습니다.

## 5. 시험

| 파일 | 내용 |
| --- | --- |
| `tests/test_result_data_readings.py` | 두 판독, 추가만 함(이전에 읽던 것 유지), 식별자 불변, 없는 형태를 만들지 않음, 결과 원문 미보관, 선형 시간 |
| `tests/test_notion_result_sensitivity_recurrence.py` | Notion 읽기 → Gmail 초안: 다음 D1의 민감도, 재등장 행, 꺼짐·없음·유실 구분, 중첩 인자, 실제 PD의 TRJ-010·TRJ-020 |
