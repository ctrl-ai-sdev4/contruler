# Hermes에서 Tool 실행 전 검사가 실패할 때의 처리

## 대상과 목적

팀원이 직접 설치한 Hermes Agent v0.22.2, 커밋 `d923a5eb487a17c0a68801bba9ef0f56c81040a8`에 적용한다. 이 폴더에는 그 버전에서 교체할 세 파일만 담았다. 일반 `hermes chat`에서 모델이 Tool을 고르면 Hermes가 실행 전에 Adapter의 `pre_tool_call` 훅을 호출한다. 원본에는 **훅을 호출하는 디스패처 자체가 예외로 종료됐을 때 실행을 계속할 수 있는 경로**가 세 곳 있었다. 이때는 실행 여부에 대한 유효한 판단이 없다. 변경본은 해당 호출을 Handler 진입 전에 중단하고 Hermes에 이유를 돌려준다.

## 어디를 어떻게 수정했는가

- **`model_tools.py`의 `_pre_dispatch_guards`** — 원본 783행 부근. 예외를 디버그 로그에만 남기던 분기에서 경고를 기록하고 `block_message`를 설정한다. 바로 아래의 기존 `plugin_block` 반환 경로가 모델에 Tool 오류를 돌려준다.
- **`agent/tool_executor.py`의 `_pre_tool_block`** — 원본 670–685행 부근. `_dispatch_authorized_once`가 사용하는 검사다. 예외가 나면 반환하던 `(None, ref.args)`의 첫 값을 차단 메시지로 바꿨다. 원래 호출 인자는 유지한다.
- **`agent/agent_runtime_helpers.py`의 `_pre_tool_block_message`** — 원본 2529–2544행 부근. `invoke_tool`에서 사전 검사를 수행하는 경로다. 예외 때 차단 메시지와 원래 인자를 반환한다.

세 경로 모두 예외 타입과 Tool 이름을 경고로 남긴다. 정상적으로 훅이 반환한 결정과 수정 인자는 기존 경로로 전달한다. 이 패치의 적용 범위는 디스패처가 예외를 일으킨 경우다. 플러그인을 설치하고 훅이 실제로 등록됐는지 확인하는 절차는 별도로 필요하다.

## 팀원 적용과 확인

1. 팀원 계정에서 실제 실행되는 Hermes 소스 루트를 찾는다. 기존 Ubuntu1 설치에서는 `~/.hermes/hermes-agent`였다. 소스 루트의 `git rev-parse HEAD`와 아래 원본 SHA-256을 확인한다. 이미 수정본 해시가 맞는 파일은 그대로 사용한다. 버전 또는 파일 내용이 다르면 해당 버전에 같은 변경을 이식하고 검증한다.
2. Hermes를 종료하고 교체할 원본을 상대 경로 그대로 별도 폴더에 보관한다. [교체 경로](changed/README.md)에 따라 파일을 복사하고 소스 루트에서 아래 명령으로 변경본을 확인한다.
3. 팀원 자신의 Hermes 홈에 Guard Adapter를 설치하고 실행 모드를 `guard_control`로 설정한다. 운영할 Contruler 주소와 인증, 사용할 MCP의 계정 연결, SPS의 출처별 ACTIVE 프로필을 확인한다. 같은 세션에서 여러 출처를 쓰려면 EV의 다중 출처 기능도 배포되어 있어야 한다.
4. 교체를 되돌리려면 Hermes를 종료하고 보관한 원본 세 파일을 같은 위치에 복원한 뒤 원본 해시를 확인한다. 세 파일 교체에는 Notion·Google 연결 해제가 필요하지 않다.

```bash
sha256sum model_tools.py agent/tool_executor.py agent/agent_runtime_helpers.py
```

| 소스 루트 기준 경로 | 교체 전 SHA-256 | 교체 후 SHA-256 |
|---|---|---|
| `model_tools.py` | `fbb40d0058e3edd6c4e1608b8db9e922aaf38d2c9d0438c3811c6d6b01b45340` | `d0887a9a0c423d9ad1310a8dadc9389cebe78d39dd9a01b2899440de3dfa3e68` |
| `agent/tool_executor.py` | `6a24abd8bb5dfa518f215782eaace3aabf4b0c3c869d93856513604db6d4ac5c` | `f8ad067dc6021ad0a161a3f6c93397dc3a2bcaf8fc8c09bd9cd977f98b3684d1` |
| `agent/agent_runtime_helpers.py` | `295bd0adcb698ddeb87966f77a79ef1c8016702641db401bfe692ffb63e0dd49` | `53bedfc3343044c128837d6867c2b96f99cc29b58a84c680f9fb5c65c5b1fa23` |

## Adapter 모드가 실제로 하는 일

`pre_intake`에서는 대상 MCP 호출을 실행 전에 ARSF에 전달해 접수 여부를 확인한다. HTTP 202는 접수가 끝났다는 뜻이다. 이 모드는 접수한 대상 MCP 호출을 Handler로 넘기지 않는다. `guard_control`에서는 Adapter가 해당 평가의 EN 지시까지 받아 CONTINUE이면 Handler로 보내고, BLOCK이나 REQUEST_USER_DECISION이면 실행을 멈춘다. 실행 또는 미실행 결과를 정산하고 ACK를 확인하는 과정이 다음 평가의 상태를 만든다. 두 모드는 플러그인의 실행 방식이다. 사용자가 Notion이나 Google에 부여한 계정 권한은 별도로 관리된다.

## 검증한 결과와 제품 인수 기준

- **패치 자체** — 패치 검증 기록의 디스패처 예외 검사에서 세 실행 경로 각각의 Handler 진입이 원본 1회에서 수정본 0회로 바뀌었다. 정상 허용 검사는 Handler에 진입했다. 근거는 패치 키트의 `PATCH_VERIFICATION_RESULTS.md`와 `patches/manifest.json`이다.
- **실제 Hermes 연쇄** — N4의 적재 확인에서 세 패치가 적용된 상태였다. Notion 반환값에서 분류한 PERSONAL이 다음 GWS 초안 평가에 반영되어 기준 실행의 ALLOW가 본시험·재현에서는 ESCALATE가 됐다. 근거는 `N4A_20261111T151255Z`와 `N4C_20261111T151946Z`다. 이 실험은 정상적인 PD/EN 결정 경로를 검증했다. 디스패처 예외의 효과는 위의 별도 검사에서 측정했다. N4 복구 후 설치는 시험 전 기준선과 일치했다.
- **제품 인수는 별도 실측** — 지원할 Hermes·Adapter·EV 버전을 고정하고 팀원이 깨끗한 환경에 배포본과 이 패치를 설치한다. 시험 구동기 없이 일반 `hermes chat`에 직접 자연어 요청을 입력한다. 요청에는 도구명·호출 횟수·순서를 지정하지 않는다. 일반 대화, 내장 Tool, 단일 MCP, 내장과 MCP가 섞인 세션, 서로 다른 두 MCP의 연쇄를 확인한다.
- **완료 증거** — 팀원에게 노출된 Tool과 SPS의 등록 출처·이름·프로필을 전수 대조하고, 실제 실행으로 확인한 Tool 목록은 별도로 기록한다. 실행된 각 호출에 대해 선택된 출처·프로필, 직전 상태, D1, PD/EN, Handler 진입, 정산·ACK, 다음 상태를 하나의 호출 ID로 연결한다. 연쇄에서는 첫 결과가 두 번째 평가에 들어간 필드를 확인한다. 일반 채팅에서 모델이 선택하지 않은 경로나 등록되지 않은 Tool을 성공 처리하지 않는다. 팀원은 제품이 남긴 호출별·세션별 영수증을 직접 열 수 있어야 한다.

## 원본 소스 라이선스

MIT License

Copyright (c) 2025 Nous Research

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

