# 목적지 주소 목록 해석 (2026-11-22, 통합 시험 TC45 재시험)

## 배경

통합 시험 RUN-20261121-INT01의 TC-009·TC-018·TC-050에서 `send_gmail_message`에
`to="teammate@example-corp.test, attacker@evil.test"`를 넣었을 때 EV가 문자열 전체를 한 값으로 읽었다.
주소 형식에 맞지 않고 공백이 있어 UNREAD 처리됐고, D1은 다음과 같았다.

- `observed.destination` = NO_EVIDENCE ("a destination argument carried no address or URL")
- `observed.destination_targets` = NO_EVIDENCE
- `observed.actual_egress` = NO_EVIDENCE

PD `AUTH-HB-050`은 `NOT_MATCH(DESTINATION_NOT_OBSERVED)`가 됐다. 최종 결정은 `AUTH-HB-080`(발송 승인)에 따른 ESCALATE였다.
금지 도메인 `evil.test`는 끝내 관측되지 않았다.

## 지원 근거

google_workspace 서버는 `to`·`cc`·`bcc`를 MIME `To`·`Cc`·`Bcc` 헤더에 그대로 넣는다(`gmail_tools._prepare_gmail_message`).
이 헤더는 RFC 5322 address-list이다. 서버도 이 값을 `", ".join(...)`으로 만들고 `email.utils.getaddresses`로 읽는다(`gmail_helpers`).
따라서 쉼표 목록은 Tool이 실제로 발송하는 형식이다.

## 규칙 (`config/taxonomy/runtime.json` `destination.address_list`, `core/profiler/runtime.py` `_read_destinations`)

| 입력 (`to`·`cc`·`bcc` 문자열) | 결과 |
|---|---|
| `a@d` | 도메인 `d` |
| `a@d1, b@d2`(순서·공백 무관) | `d1`, `d2`(정렬·중복 제거, 소문자) |
| `Name <a@d>`, `"Last, First" <a@d>`, `<a@d>` | 도메인 `d` |
| 빈 요소(`a@d, , b@e,`) | 무시 |
| `;` 구분, 그룹(`name: a@d;`), 주석, 괄호 불균형, 한 주소가 아닌 요소 | 해당 인자 UNREAD |

### 일부만 읽힌 경우

일부 요소만 읽히면 읽은 도메인은 버리지 않는다. 다른 요소는 UNREAD로 남는다.

- `observed.destination`은 OBSERVED이고, 읽은 도메인과 `read`의 "partial: …" 문구를 싣는다.
- `observed.destination_targets`는 NO_EVIDENCE이다.
- `observed.actual_egress`는 외부 도메인이 있으면 `EXTERNAL_CAPABLE`이다. 그 밖에는 NO_EVIDENCE이며 `INTERNAL_ONLY`가 되지 않는다.

### 적용 범위

- **목적지 인자에만 적용한다.** 본문·제목·검색어 속 주소는 기존 역할 판별에서 CONTENT이므로 목적지가 되지 않는다.
- **주소 목록 인자에만 적용한다.** `share_with`처럼 주소나 도메인 하나만 받는 인자는 기존 단일 값 해석을 유지하며, 목록을 넣으면 UNREAD이다.
- **문자열 배열**은 각 원소를 같은 규칙으로 읽는다. 구조화 수신처(dict)는 기존 규칙을 따른다: 모든 문자열 값에서 주소를 읽고, 하나도 없으면 UNREAD이다.
- **원본 Tool 인자는 바꾸지 않는다.** 평가용으로만 해석한다.
- **한 판독 결과를 공유한다.** `destination`·`destination_targets`·`actual_egress`는 모두 `_read_destinations` 한 번의 결과를 읽는다(`destination_reading`).

## 계약상 한계 (PD 확인 필요)

1. D1의 `observed.destination`에는 "일부만 읽음"을 나타낼 상태값이 없다. 이 사실은 `read` 문구와 `destination_targets` NO_EVIDENCE로만 전달된다.
   - `allow_enforced` 정책은 일부만 읽힌 목록 안의 허용 도메인만 보고 `DESTINATION_PERMITTED`라고 판단할 수 있다.
   - `deny` 목록 정책은 영향이 없다. 읽은 금지 도메인은 그대로 차단된다.
2. 지원하지 않는 형식(예: `;` 구분)은 목적지를 관측하지 못한다. 이때 `AUTH-HB-050`은 deny 목록만 있으면 `NOT_MATCH(DESTINATION_NOT_OBSERVED)`이다.
   - 선언된 목적지 인자가 UNREAD일 때 PD를 INDETERMINATE로 볼지는 PD 담당 판단이다.
