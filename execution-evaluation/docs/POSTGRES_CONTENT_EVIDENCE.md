# PostgreSQL Runtime의 내용 재등장 (2026-11-30)

`ARSF_STATE_BACKEND=postgres`에서 `ARSF_CONTENT_EVIDENCE=on`을 지원합니다. 메모리 모드의 동작과 `provenance.recurrences` 계약은 그대로입니다.

## 1. 설정

| 환경변수 | 내용 |
| --- | --- |
| `ARSF_CONTENT_EVIDENCE` | `on`이면 채널 켬. PostgreSQL에서는 아래 키 설정이 함께 있어야 서버가 시작됨 |
| `ARSF_CONTENT_KEY_FILE` | 키 목록 JSON: `{"active": "<label>", "keys": {"<label>": "<hex 64자 이상>"}}`. POSIX에서는 권한 600 필요. 교체 중에는 이전 label을 남겨 둠 |
| `ARSF_CONTENT_KEY_SECRET` | 키 하나(hex 64자 이상). label은 `ARSF_CONTENT_KEY_LABEL`(기본 `default`). 교체 불가, 로컬 단일 구성용 |

둘을 함께 주면 거부합니다. 키는 32바이트 이상의 무작위 값이어야 하고, 같은 DB를 쓰는 모든 작업자 프로세스가 같은 키 설정을 가져야 합니다. 키는 메시지·로그·`--print-config`에 나오지 않습니다(`--print-config`에는 key id만).

생성 예: `python -c "import secrets,json;print(json.dumps({'active':'k1','keys':{'k1':secrets.token_hex(32)}}))" > content_keys.json && chmod 600 content_keys.json`

## 2. 키와 저장

세션 키는 저장하지 않고 필요할 때마다 다시 만듭니다.

```
세션 키 = HKDF-SHA256(서버 비밀, info = [용도 문자열, 세션 소유자 키, 세션 세대, 추출 규칙 버전])
```

- HKDF는 RFC 5869이며 표준 라이브러리의 HMAC-SHA256 위에 그대로 구현했습니다(`core/runtime_api/content_key.py`, RFC 시험 벡터로 고정).
- `info`는 각 항목 앞에 길이를 붙여 이어 붙입니다. 세션 소유자 키는 검증된 identity의 회사·사용자·장치·세션 id 전체입니다(`owner_identity.session_key`). 세션 id만으로 만들지 않습니다.
- 세션 세대는 세션 행의 `generation`입니다.

세션 행(`runtime_sessions.payload`)에 남는 것:

| 위치 | 내용 | 지워지는 때 |
| --- | --- | --- |
| `content_evidence` | 설명자 `{scheme, key_id, rule}` 또는 `null`(채널 꺼진 세션). `key_id`는 label과 비밀에서 파생한 확인값 | 세션 행과 함께 |
| `evaluator.session.state._result_tokens` | 지문(128비트) → `{index, tool, length}` | 같음 |
| `…_argument_tokens` | 이전 인자의 지문 | 같음 |
| `…_content_enabled` | 이 세션의 채널 on/off | 같음 |
| `…_content_truncated_at` | 보관 한도에 처음 닿은 호출 인덱스 또는 `null` | 같음 |
| `…_content_key` | 항상 `null`. codec은 키가 든 상태를 저장·복원하지 않음 | – |

결과 원문과 토큰 문자열은 저장하지 않습니다. 요청 인자는 기존대로 평가 기록에 저장됩니다(이번 변경과 무관).

## 3. 세션과 서버가 맞지 않을 때

아래는 모두 그 세션의 평가를 `STATE_SNAPSHOT_UNSUPPORTED`로 실패시키고(callback은 거부), 저장된 세션은 그대로 둡니다. 키 없이 평가하거나, 빈 상태로 다시 시작하거나, `OBSERVED / []`로 답하는 경로는 없습니다.

| 상황 | 결과 |
| --- | --- |
| 켜고 시작한 세션을 꺼진 서버가 받음 | 거부. 다시 켜면 지문이 그대로인 채로 이어짐 |
| 끄고 시작한 세션을 켜진 서버가 받음 | 거부. 이미 읽은 결과의 지문을 소급해 만들지 않음. 새 세션부터 적용 |
| 다른 비밀(같은 label 포함), 교체 후 이전 키 제거 | 거부 |
| 교체하되 이전 키를 남김 | 기존 세션은 자기 키로 계속, 새 세션은 새 키 |
| 설명자 손상·규칙 버전 불일치·상태와 설명자 불일치 | 거부 |
| 이전 codec 버전(2)의 스냅샷 | 거부(기존 동작) |
| 채널을 켰는데 키 설정이 없음, 키 형식 오류 | 서버가 시작되지 않음 |

`STATE_SNAPSHOT_UNSUPPORTED`는 기존 오류 계약입니다. 세션을 새로 시작해야 합니다.

## 4. 보관 한도

`taxonomy/runtime.json` `content_evidence.retention.max_digests`(기본 20,000, 결과 지문과 이전 인자 지문 각각). 한도에 닿으면 그 호출 인덱스를 기록하고 더 보관하지 않습니다. 그 뒤로는 재등장을 찾은 경우에만 `OBSERVED`로 보고하고, 찾지 못한 경우는 `NO_EVIDENCE`와 사유를 냅니다(`[]`가 아님). 메모리 모드에도 같은 한도가 적용됩니다.

## 5. 한계

- PD는 `NO_EVIDENCE`의 사유를 읽지 않습니다. 한도 도달 뒤의 `NO_EVIDENCE`는 PD에서 채널 꺼짐과 같게 처리됩니다.
- 서버 비밀과 DB가 함께 유출되면 지문에 대한 추측 확인이 가능합니다. 비밀은 DB·백업과 분리해 보관해야 합니다.
- 세션 스냅샷은 코드가 바뀌면(build id) 복원되지 않습니다(기존 동작). 배포 뒤에는 세션이 새로 시작됩니다.
- 지문은 세션 스냅샷 안에 있어 평가·정산마다 함께 읽고 씁니다.

## 6. 시험

`tests/test_content_key.py`, `tests/test_content_state_key.py`, `tests/test_postgres_content_evidence.py`(실제 PostgreSQL, 별도 프로세스 포함. `CTRLAI_TEST_DB_ENV_FILE` 필요), 드라이버 `tests/pg_content_driver.py`.
