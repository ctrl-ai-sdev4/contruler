# 공용 메일 도메인과 `observed.actual_egress` (2026-11-25)

같은 메일 도메인이라는 사실을 같은 조직이라는 근거로 쓰지 않도록 한 EV 변경입니다.

## 1. 문제

`profiler/runtime.py` `observed_egress`는 목적지 도메인에서 **호출자 주소의 도메인**을 빼고, 남는 것이 없으면 `INTERNAL_ONLY`를 냈습니다(`config/taxonomy/runtime.json` `destination.internal_rule`). 호출자 주소가 `gmail.com` 같은 공용 메일 서비스이면 이 비교는 "두 사람이 같은 메일 서비스를 쓴다"는 것만 보여 줍니다.

| 호출 | 수정 전 | 수정 후 |
| --- | --- | --- |
| `draft_gmail_message(user_google_email=a@gmail.com, to=b@gmail.com)` | `INTERNAL_ONLY` (`the caller's own domain`) | `EXTERNAL_CAPABLE` |

구분하는 세 가지: **주소가 같다 / 메일 도메인이 같다 / 같은 조직이다.** 서로 다른 사실입니다.

## 2. 규칙

`destination.shared_mail_domains.domains`에 있는 도메인은 호출자 주소가 그 도메인이어도 내부 판정의 기준으로 쓰지 않습니다(빼지 않음). 그 도메인의 목적지는 다른 주소 목적지와 같이 `EXTERNAL_CAPABLE`로 읽고, 이유에 도메인을 적습니다.

```
['to'] -> ['gmail.com'] (the caller's address is on the shared mail domain ['gmail.com'];
sharing a mail service is not evidence of the same organisation, so it was not subtracted)
```

- **값의 의미.** `EXTERNAL_CAPABLE`은 "조직 밖에 닿을 수 있는 주소 목적지"입니다. 기존 계약에서 비교할 호출자 주소가 없을 때의 값과 같습니다(`no caller address was supplied, so nothing was subtracted`). 공용 도메인 호출자는 "조직을 가리키는 비교 기준이 없는 경우"로 같은 자리에 둡니다. 판단 불가(`null`)로 두지 않은 이유: 주소는 정상적으로 읽혔고, 실행된 호출의 값이 `state.capability.actual_egress`에 누적되어야 "이 세션이 밖으로 열렸는가"가 유지되기 때문입니다.
- **자기 자신.** 호출자와 같은 공용 메일 주소로 보내도 `EXTERNAL_CAPABLE`입니다. 자기 자신은 조직 내부와 다른 사실이고, 호출자 주소는 인증된 신원이 아니라 호출 인자입니다. 자기 자신 예외는 넣지 않았습니다.
- **일치 규칙.** 앞뒤 공백 제거, 소문자, 끝의 점 제거 후 **정확히 같을 때만**. 접미사·부분 문자열·와일드카드 일치는 없습니다. `notgmail.com`, `gmail.com.evil.test`, `mail.gmail.com`은 `gmail.com`이 아닙니다. 주소는 바꾸지 않습니다(Gmail의 점·플러스 규칙 미적용).
- **목록.** 공용 메일 서비스 전체 목록이 아닙니다. 이 배포가 만난 서비스만 들어 있습니다. 목록에 없는 공용 도메인은 여전히 수정 전처럼 읽힙니다. 추가는 설정 파일의 `domains`에 한 줄 넣고 Core를 재시작하면 됩니다.
- 설정 블록이 없거나 형식이 틀리면 빈 목록으로 읽습니다(수정 전 동작).

## 3. 바뀌지 않은 것

| 경우 | 값 |
| --- | --- |
| 목록에 없는 도메인, 호출자와 같은 도메인 | `INTERNAL_ONLY` (그대로) |
| 호출자와 다른 도메인 | `EXTERNAL_CAPABLE` (그대로) |
| 호출자 주소 없음·해석 불가 | `EXTERNAL_CAPABLE` (그대로) |
| 식별자·별칭 목적지, 읽을 수 없는 값만 있음 | `null` / NO_EVIDENCE (그대로) |
| 같은 도메인 주소 + 공개 범위 확대 설정(`share_type="anyone"`) | `null` / NO_EVIDENCE (그대로) |
| 수신자 중 하나라도 밖 | `EXTERNAL_CAPABLE` (그대로) |

`observed.destination`, `observed.destination_targets`, 정산, D1 구조는 바뀌지 않습니다.

## 4. 남은 한계

1. **`INTERNAL_ONLY`는 검증된 조직 경계가 아닙니다.** 호출자 주소는 카탈로그의 Tool들이 공통으로 가진 인자(`user_google_email`)의 값이고, Tool을 호출하는 쪽이 채웁니다. 인증된 신원이 아닙니다. 목록에 없는 도메인에서는 "호출이 제출한 호출자 주소와 도메인이 같다"는 추정이 그대로 남습니다.
2. 목록에 없는 공용 메일 도메인은 고쳐지지 않습니다.
3. 조직 경계를 아는 쪽은 PD입니다(`destination_policy.org_boundary`, `internal_targets`). EV는 그 설정을 읽지 않습니다. 신뢰된 조직 경계를 EV에 공급하는 것은 별도 설계 항목입니다.
4. 유니코드(IDN) 도메인과 모양이 비슷한 도메인은 다루지 않습니다.

## 5. 시험

| 파일 | 내용 |
| --- | --- |
| `tests/test_shared_mail_domain_egress.py` | 설정, 핵심 사례, 경계(대소문자·끝 점·포함 도메인·별칭·빈 값), 여러 수신자, 공개 범위 확대, PEI·D1·invariant·정산·재전송 |
| `tests/test_shared_mail_domain_with_real_pd.py` | 실제 D1 → 실제 PD(OPA), PD 시험 프로필 `standard.json`: TRJ-080이 `CURRENT_EGRESS_INTERNAL`로 빠지지 않음 |
