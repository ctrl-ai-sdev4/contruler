# 관리자 민감도 매핑 (2026-11-30)

주소 같은 형태가 없는 내부 문서에 등급 근거를 주는 한 가지 경로입니다. 기본은 꺼져 있고(`ARSF_TRUSTED_SENSITIVITY_FILE` 미설정), 저장소에는 실제 조직의 매핑이 들어 있지 않습니다.

## 1. 무엇을 신뢰하나

Notion 호스팅 MCP에서 확인한 것(2026-11-30, 합성 DB): 페이지의 등급 속성은 `fetch` 결과에 나오지만, 읽는 것과 같은 연결로 `update_properties` 한 번에 `기밀`→`공개`로 바뀝니다. Agent가 바꿀 수 있는 값은 근거로 쓰지 않습니다. 본문의 등급 문구도 읽지 않습니다.

신뢰하는 것은 **운영자가 Runtime 설정으로 준 매핑 파일**이고, 문서에서 읽는 것은 **그 문서가 어디에 있는가**뿐입니다: 결과가 스스로 밝힌 페이지 URL과, 서버가 페이지 앞에 쓰는 `<ancestor-path>`.

## 2. 매핑 파일

```json
{"format": "ctrlai/trusted-sensitivity/1", "version": "2026-12-a", "company_id": "company-01",
 "min_level": "CONFIDENTIAL",
 "entries": [{"id": "plans-db", "scope": "data_source", "notion_id": "<id>", "level": "RESTRICTED", "category": "BUSINESS"}]}
```

| 항목 | 내용 |
| --- | --- |
| `scope` | `page`(그 페이지), `data_source`·`database`·`ancestor_page`(그 아래의 페이지) |
| `level` | `taxonomy/data.json`의 등급. `min_level`(기본 CONFIDENTIAL)보다 낮으면 파일을 거부 |
| `category` | `taxonomy/data.json`의 범주(기본 BUSINESS) |
| `company_id` | 있으면 그 회사의 세션에만 적용 |

낮은 등급을 받지 않는 이유: PD는 등급이 하나라도 있으면 "민감도를 안다"로 읽습니다. 컨테이너에 PUBLIC을 매핑하면, 그 안으로 옮겨진 문서가 "모름"에서 "허용"으로 바뀝니다. 페이지 이동은 Agent가 할 수 있는 동작입니다.

## 3. 결합 조건

다음이 모두 맞을 때만 등급을 붙입니다(`core/profiler/trusted_sensitivity.py`).

1. 출처·Tool이 `notion` / `notion-fetch`.
2. 결과가 측정한 페이지 형식 그대로: JSON 문서 하나, `metadata.type = page`, `text`가 결과 줄 → `<page url>` → `<ancestor-path>` 블록으로 시작하고, 바깥 `url`·결과 줄·`<page url>`이 같은 페이지.
3. 요청의 `id`가 페이지 id를 담고 있으면 그 페이지와 같음.
4. 매핑 항목이 그 페이지 또는 조상(데이터 소스·데이터베이스·페이지)을 가리킴.

어느 하나라도 어긋나면 등급을 붙이지 않고 사유를 남깁니다(`read.trusted_sensitivity`). 본문 안에 `<ancestor-path>`를 흉내 낸 글은 읽지 않습니다(블록은 페이지 줄 바로 다음 것만).

## 4. 내보내는 값

`state.trajectory[].returned_sensitivity`에 항목을 **더합니다**: `{category, level, state: "ASSUMED", source: "ADMIN_MAPPING/<version>/<entry id>"}`. 형태로 읽은 항목(예: PERSONAL/CONFIDENTIAL/OBSERVED)은 그대로 남습니다. `ASSUMED`인 이유: 매핑은 컨테이너에 대한 하한 선언이지 이 문서를 읽은 결과가 아닙니다. PD는 ASSUMED를 ESCALATE 근거로만 쓰고 DENY 근거로 쓰지 않습니다. PEI 스키마 변경은 없습니다(`category`·`source`는 문자열).

세션은 시작할 때의 매핑을 가지고 끝까지 갑니다(스냅샷에 저장). 파일을 바꾸면 새 세션부터 적용됩니다.

## 5. 한계

- 등급은 "이 컨테이너의 문서는 적어도 이 등급"이라는 운영자의 선언입니다. 문서 내용을 본 것이 아닙니다.
- 매핑된 컨테이너 밖으로 옮겨진 문서는 등급 근거가 없어집니다(`[]`, 모름).
- `notion-fetch`의 페이지 결과만 읽습니다. 검색·데이터베이스 조회 결과, 다른 출처는 읽지 않습니다.
- 결과 형식이 바뀌면 읽지 않습니다(사유가 남음).
- 문서 버전은 결과에 없습니다. 등급은 읽은 시점의 위치에 붙습니다.
