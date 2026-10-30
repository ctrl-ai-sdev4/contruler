# Third-Party Notices

이 저장소는 ARSF가 직접 작성하지 않은 자료를 두 개 포함한다(두 번째는 TEST-ONLY fixture). 그 출처와
라이선스를 여기에 남긴다.

ARSF 자체의 오픈소스 라이선스는 아직 지정하지 않았다(README 참조). 그것과
아래 고지는 별개다 — **ARSF에 LICENSE가 없다는 사실이 제3자 저작물의
attribution을 면제해 주지는 않는다.**

---

## `examples/metadata/google_workspace_tools.json`

| | |
|---|---|
| **용도** | ARSF Evaluation 재현용 `tools/list` metadata fixture. 이 파일이 없으면 분류·관측·reach 어느 것도 재현되지 않는다. |
| **출처** | https://github.com/taylorwilsdon/google_workspace_mcp |
| **버전** | `v1.26.2` (commit `fb89c81`) |
| **라이선스** | MIT License — Copyright (c) 2025 Taylor Wilsdon |
| **확인 방법** | 이 파일의 tool 이름 **123개 전부**가 위 버전의 소스에 존재함을 대조 확인했다 (2026-10-10). |

### 포함하는 것

- tool 이름 (123개)
- tool description
- `inputSchema`
- `outputSchema`
- `annotations`
- 선언된 OAuth scope (`_required_google_scopes`)
- `title`, `meta`

### 포함하지 않는 것

- credential
- access token / refresh token / OAuth token
- 실제 사용자 데이터
- 실제 Gmail 메시지 본문
- 실제 계정, 실제 메일 주소

> description 안에 `user@example.com`, `message123@gmail.com` 같은 문자열이
> 보이는데, 이는 **원본 서버가 자기 문서에 쓴 placeholder**다. 실제 계정이
> 아니며, ARSF가 넣은 것도 아니다. 분류기가 description을 읽어 Bel/Pl을
> 계산하므로 한 글자도 고치지 않고 원본 그대로 싣는다 — 고치면 분류 결과가
> 달라진다.

### 왜 그대로 싣는가

이 fixture를 합성으로 바꾸면 "ARSF가 실제 MCP 서버의 메타데이터를 분류한다"는
주장을 재현할 수 없게 된다. 재배포 조건은 위 MIT 라이선스를 따른다.

---

## MIT License (google_workspace_mcp)

```
MIT License

Copyright (c) 2025 Taylor Wilsdon

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## `examples/scenarios/*.json`

ARSF가 직접 작성한 합성 fixture다. 제3자 자료가 아니다. 모든 식별자는
날조한 것이고(`message-A`, `thread-A`), 모든 도메인은 RFC 2606 예약
TLD(`.test`)라 어디에도 연결되지 않는다.

## `config/`, `core/`

전부 ARSF 프로젝트가 직접 작성했다. 외부 런타임 의존성은 `jsonschema`
하나이며, 이 저장소에 벤더링되어 있지 않고 `requirements.txt`로 설치된다.

---

## `tests/fixtures/hermes_builtin_tools_TEST_ONLY.json`

| | |
|---|---|
| **용도** | **TEST-ONLY.** built-in Tool Profile을 ARSF가 소비하는 경로를 독립 시험하기 위한 fixture. Hermes Metadata Push나 Static Profile Server 응답이 아니다. |
| **출처** | https://github.com/NousResearch/hermes-agent |
| **버전** | `v0.22.2` (commit `d923a5eb487a17c0a68801bba9ef0f56c81040a8`) — `tools.registry.discover_builtin_tools()` export |
| **라이선스** | MIT License — Copyright (c) 2025 Nous Research |

### 포함하는 것

- built-in Tool 6개(`terminal`, `read_file`, `write_file`, `web_extract`, `web_search`, `memory`)의 `schema`(`name`, `description`, `parameters`) 원문
- toolset 이름, 동적 schema override·`check_fn` 존재 여부, `requires_env`의 **변수 이름**(값 없음)

### 포함하지 않는 것

- 환경 변수 값, credential, 사용자 데이터, 실행 결과
