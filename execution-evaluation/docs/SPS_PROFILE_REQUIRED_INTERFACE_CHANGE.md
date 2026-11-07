# SPS 프로필 필수화와 로컬 정적 분류 분리 — 인터페이스 변경 (2026-10-29)

> **후속 변경 안내 (2026-10-30).** 이 문서의 `ProfileSet`·`verified_profile_set`·`ProfilesRequired`·`Evaluator(tools, profiles=...)`·
> `capability_supply.catalogue_v11.verify_*`는 같은 날의 후속 작업에서 `SuppliedCatalogue`·`supplied_catalogue`·`CatalogueRequired`·
> `Evaluator(catalogue)`·`accept_*`로 바뀌었고, ARSF의 정적 재검증(해시·버전·digest 재계산)은 제거됐다. 현재 인터페이스는
> [`DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md`](DYNAMIC_ONLY_RESPONSIBILITY_SPLIT.md)를 보라. 이 문서는 1차 변경의 기록으로 남긴다.

이 문서는 `execution-evaluation`의 **운영 평가 경로가 Static Profile Server(SPS)가 발행하고 ARSF가 검증한
프로필 없이는 돌지 않게** 만든 변경과, 그 결과로 바뀐 공개 인터페이스를 기록한다. 설계 배경과 운영 책임 분담은
[`../core/README.md`](../core/README.md) 2.1절과 [`CATALOGUE_V11_CONSUMER.md`](CATALOGUE_V11_CONSUMER.md) 0절에 있다.

## 1. 세 가지를 구분한다

| | 무엇 | 어디서 | 이번 변경 |
| --- | --- | --- | --- |
| A | 정적 프로필 **생성**(metadata → 8축 분류) | SPS | ARSF 운영 경로에서 **제거**(코드 경로 없음) |
| B | 서버 응답 **수신 검증**(identity·origin·catalogue/snapshot 바인딩·`metadata_hash`·`tool_schema_hash`·profile id/version/digest·개수/중복/누락·만료·스키마) | ARSF `capability_supply` | **유지**. 해시 재계산은 분류가 아니다 |
| C | 검증된 SPS 프로필의 메모리 캐시(TTL·catalogue_id 고정) | ARSF `runtime_api` | **유지**(계약 변경 없음). 로컬 fixture·JSON·로컬 분류 결과를 대체 공급원으로 쓰는 경로는 없음 |

## 2. 공개 인터페이스 변경 전/후

### `evaluation.Evaluator`

```
전:  Evaluator(tools, *, server=None, config=None, boundary=None, mode="SHADOW",
               classified: Sequence[dict] | None = None, content_evidence=False)
      - classified=None 이면 Gateway 가 classify_tools() 로 로컬 분류 (기본 동작)
      - config 기본값 default_config() (정적 전용 규칙 파일 포함)

후:  Evaluator(tools, *, profiles: ProfileSet | None = None, server=None, config=None,
               boundary=None, mode="SHADOW", content_evidence=False)
      - profiles 는 runtime.profiles.ProfileSet 이어야 하며 사실상 필수:
        None / bare list / 빈 집합 / metadata 와 1:1 로 맞지 않는 집합 → ProfilesRequired(TypeError)
        (None 기본값은 옛 호출 방식이 안내 메시지와 함께 실패하게 하기 위한 것)
      - classified= 키워드는 제거 (TypeError)
      - config 기본값 runtime_config() (action.rules / side_effect.rules / derivation 제외;
        동적 관측은 axis 로 규칙을 고르므로 결과 동일)
```

### `runtime.gateway.Gateway`

```
전:  Gateway(tools, config, policy, *, mode, server, content_evidence, classified=None)
      classification_source ∈ {"LOCAL", "PRECOMPUTED"}; classified None → classify_tools()
후:  Gateway(tools, config, policy, *, profiles: ProfileSet, mode, server, content_evidence)
      classification_source = profiles.source ∈ {SPS_CATALOGUE_1_1, SPS_RESOLVE_1_0, LOCAL_DEV}
      profiles.require_coverage(tools, server) 로 identity 집합 일치를 강제
      profiler.classifier 를 import 하지 않음
```

### 신설

| 이름 | 역할 |
| --- | --- |
| `runtime.profiles.ProfileSet(entries, *, source)` | 검증된 `classify_tools` 모양 entries 의 불변 집합. 필수 키·tool 이름·중복 identity 검사, `require_coverage`, deepcopy 지원 |
| `runtime.profiles.verified_profile_set(entries, *, source)` | 공급 계층 전용 생성자. `LOCAL_DEV` 거부 |
| `runtime.profiles.ProfilesRequired` | `TypeError` 하위. 프로필 없이/잘못된 프로필로 운영 평가를 만들려 할 때 |
| `runtime.profiles.SPS_CATALOGUE_1_1 / SPS_RESOLVE_1_0 / LOCAL_DEV` | 출처 상수 |
| `profiler.identity` (`identity`, `AmbiguousTool`, `resolve`, `by_identity`) | `profiler.classifier` 에서 분리한 공용 identity 처리 |
| `profiler.profile_forms` (`readable`, `with_belief`, `document`) | `profiler.classifier` 에서 분리한 공용 프로필 형식 변환 |
| `profiler.models.AXIS_LABELS` | `profiler.classifier` 에서 이동 |
| `profiler.loader.runtime_config()`, `STATIC_ONLY_RULE_FILES` | 운영 경로용 설정(정적 전용 규칙 파일 제외) |
| `profiler.local_dev.classify_locally(tools, *, server, config)` | **개발 전용** 로컬 정적 분류 → `ProfileSet(source=LOCAL_DEV)` |
| `profiler.local_dev.local_profile_set(entries)` | 이미 로컬 분류된 entries 를 `LOCAL_DEV` 집합으로(시험용) |
| `evaluation_dev.local_evaluator(tools, *, server, config, boundary, mode, content_evidence)` | **개발·중간보고 전용** Evaluator (내부에서 `classify_locally`) |

`profiler.classifier` 는 `classify_tool`/`classify_tools` 와, 하위 호환을 위한 재export(`identity`, `by_identity`,
`with_belief` 등)를 유지한다. 운영 코드는 재export 를 쓰지 않고 분리된 모듈을 직접 import 한다.
`profiler/__init__.py` 는 더 이상 분류기를 eager import 하지 않는다(`classify_tools` 는 lazy 속성).

### Runtime API 내부(HTTP 계약 변경 없음)

- `store.complete_profile_supply(evaluation_id, catalogue: ProfileSet, ...)` — ProfileSet 만 받고 `LOCAL_DEV` 거부.
  `EvaluationRecord.catalogue` 의 타입이 tuple → ProfileSet (len/iter 동일).
- `catalogue_supply` 는 `verified_profile_set(catalogue.entries, source=SPS_CATALOGUE_1_1)`,
  `supply`(1.0) 는 `verified_profile_set(entries, source=SPS_RESOLVE_1_0)` 를 저장·캐시한다. 캐시 키·TTL·catalogue_id 고정·
  ACTIVE 매 평가 조회·`expires_at` 상한은 그대로다.
- `engine._get_or_create_session` 은 ProfileSet 을 deepcopy 해 `Evaluator(profiles=...)` 를 만든다. 비-ProfileSet·`LOCAL_DEV` 는 거부(저장소에서 이미 막히므로 방어선).
- 상태 코드·실패 코드(`PROFILE_SERVER_UNAVAILABLE`, `CATALOGUE_UNAVAILABLE`, `CATALOGUE_BINDING_MISMATCH`,
  `PROFILE_BINDING_MISMATCH`, `PROFILE_INTEGRITY_MISMATCH`, `PROFILE_EXPIRED`, `PROFILE_CATALOGUE_INCOMPLETE`,
  `PROFILE_RESPONSE_INVALID`, `TOOL_NOT_IN_METADATA`, `METADATA_UNAVAILABLE`, `PROFILE_SUPPLY_UNCONFIGURED`)의 의미와
  `/pei`·`/d1` 의 409(`EVALUATION_FAILED`/`PEI_NOT_READY`)는 변경 없음. **새 오류 코드는 추가하지 않았다.**
- 기본 공급 모드는 여전히 `resolve-1.0`(변경 없음). 권장 신규 연결은 `ARSF_PROFILE_SUPPLY_MODE=catalogue-1.1` 명시.
  1.1 실패 → 1.0 자동 전환 없음(기존과 동일).

## 3. 옛 호출 방식에서의 이행

| 전 | 후 |
| --- | --- |
| `Evaluator(tools, server=s)` (암묵적 로컬 분류) — 예제·중간보고·시험 | `evaluation_dev.local_evaluator(tools, server=s)` |
| `Evaluator(tools, server=s, classified=entries)` — 검증된 서버 entries | `Evaluator(tools, server=s, profiles=verified_profile_set(entries, source=SPS_CATALOGUE_1_1 또는 SPS_RESOLVE_1_0))` |
| `Evaluator(tools, server=s, classified=copy.deepcopy(local_entries))` — 시험 | `Evaluator(tools, server=s, profiles=local_profile_set(local_entries))` |
| `from profiler.classifier import identity, by_identity, AmbiguousTool` | `from profiler.identity import ...` |
| `from profiler.classifier import with_belief, readable, document` | `from profiler.profile_forms import ...` |
| `from profiler.classifier import AXIS_LABELS` | `from profiler.models import AXIS_LABELS` |
| `gateway.classification_source == "PRECOMPUTED"` / `"LOCAL"` | `== SPS_CATALOGUE_1_1` / `SPS_RESOLVE_1_0` / `LOCAL_DEV` |
| `monkeypatch.setattr(runtime.gateway, "classify_tools", ...)` | 속성이 없음. `assert not hasattr(runtime.gateway, "classify_tools")` |

## 4. 중간보고 생성

```
python arsf_middle_report/generate_canonical_report.py [--core <execution-evaluation 루트>] [--output-dir <저장소 밖 경로>]
```

`arsf_middle_report/src/evaluation_core_collector.py` 는 `evaluation_dev.local_evaluator` 로 Evaluator 를 만든다
(서버 없음, 프로필은 이 머신에서 분류, `classification_source == LOCAL_DEV`). 시나리오·metadata·C_base 의 의미와
01~13 산출물은 변경 전과 동일하다(변경 전/후 재생성 비교: `core_root` 경로 필드만 다름).

## 5. 이 변경이 보장하는 것과 보장하지 않는 것

- 보장: 운영 Core 는 SPS 가 발행하고 ARSF 가 검증한 ProfileSet 없이는 생성되지 않고, 프로필 누락·SPS 장애 시 로컬 분류로
  대체하지 않으며(코드 경로 없음), `runtime/`·`runtime_api/`·`capability_supply/` 는 `profiler.classifier` 와 정적 전용
  규칙 파일에 의존하지 않는다(격리 사본에서 import 차단·파일 접근 차단 상태로 1.1·1.0 모두 PEI_READY 확인).
- 보장하지 않음: `ProfileSet` 은 코드 경계이지 암호학적 증명이 아니다. 서버 응답의 진위는 `capability_supply` 의 검증
  범위(서명 미도입)까지다. 서비스의 AWS 배포, DE·Enforcement 연결, 결과 callback 자동 생산자, 실제 Tool 실행 loop 는
  이 변경의 범위가 아니다.

## 6. 공개 API 변경으로 바뀐 기존 시험 (제품 코드와 별도 기록)

이유는 세 가지 중 하나다. (a) `classified=` → `profiles=` (b) `runtime.gateway.classify_tools` 속성 소멸로 monkeypatch 불가 →
속성 부재 단언 (c) 암묵적 로컬 분류 호출 → `local_evaluator`. 기대값을 낮추거나 삭제·skip 한 시험은 없다.

| 파일 | 이유 |
| --- | --- |
| `tests/conftest.py`, `tests/test_reach.py` | (c) |
| `tests/test_audience_widening.py`, `test_carries_origin.py`, `test_content_recurrences.py`, `test_destination_role.py`, `test_destination_targets.py`, `test_result_identity_contract.py`, `test_result_reader_performance.py`, `test_runtime_api_p2.py`, `test_runtime_api_p3.py`, `test_sec_inv_04_unread_result.py`, `test_trajectory_pre_evidence.py`, `test_unexecuted_result_evidence.py` | (a) (+ 일부 (b)) |
| `tests/test_runtime_api_p1.py` | (b) |
| `tests/test_builtin_profile_consumption.py`, `test_runtime_api_catalogue_v11.py` | (a)(b) |
| `tests/test_catalogue_v11_golden.py` | (a), `"PRECOMPUTED"` → `SPS_CATALOGUE_1_1` |
| `tests/test_capability_supply.py` | (a)(b)(c). 대조 사례 "프로필 없으면 로컬 classify_tools 에 도달한다" 를 "프로필 없으면 `ProfilesRequired` 로 거부한다" 로 **반전**(변경의 목적 그 자체). 로컬/서버 경로 동일성 시험은 `local_evaluator` 대 `verified_profile_set` 비교로 유지 |
| `arsf_middle_report/tests/test_boundary.py` | (c) |
