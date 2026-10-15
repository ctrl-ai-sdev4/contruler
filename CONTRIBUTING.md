# CTRL+AI GitHub 협업 규칙

> **적용 기준:** 현재 저장소에 적용된 GitHub 설정과 이번 협의에서 선택한 협업 규칙을 정리합니다. 팀원들이 작업하기 전에 공유해 주세요. GitHub가 자동으로 강제하지 않는 항목은 팀의 운영 규칙으로 적용합니다.

## 1. 저장소 설정 및 협업 원칙

| 항목 | 규칙 | 상태 |
| --- | --- | --- |
| 기본 브랜치 | `main` | 설정 완료 |
| 개발 방식 | `main` 중심 공동 개발, 필요할 때만 작업 브랜치 생성 | 운영 규칙 |
| PR 병합 방식 | **Merge Commit** 사용 (Squash/Rebase Merge 비활성화) | 설정 완료 |
| 병합 후 브랜치 자동 삭제 | 비활성화 | 설정 완료 |
| 코드 리뷰 | **자율** (필수 승인 조건 아님) | 운영 규칙 |
| 기능 변경 PR Description | 작성 | 운영 규칙 |
| 단순 문서·설정 변경 PR Description | 생략 가능 | 운영 규칙 |
| Jira 관련 Commit | **실제 Jira 이슈 키 포함** | 운영 규칙 |
| Jira 무관 작업 | Jira 이슈 키 생략 가능 | 운영 규칙 |
| Commit 변경 내용 설명 | **영어로 작성** | 운영 규칙 |
| Commit 설명과 Jira Task/Subtask 제목 | 일치할 필요 없음 | 운영 규칙 |

위 `운영 규칙`은 이번 협의에서 선택한 기준입니다. 저장소에 이미 반영된 `설정 완료` 항목과 구분합니다.

## 2. Commit 메시지

### 기본 형식

```text
<type>(<scope>): <JIRA-KEY> <description>
```

- **type:** 변경 유형
- **scope:** 변경 대상 모듈 또는 공통 영역
- **JIRA-KEY:** Jira 관련 작업에는 실제 존재하는 이슈 키를 기재합니다. 하나의 Commit이 여러 Jira 이슈에 직접 관련되면 관련 이슈 키를 모두 공백으로 구분해 작성합니다 (`CTRLAI-123`은 형식 설명용 예시).
- **description:** 해당 Commit에서 실제 변경한 내용을 **영어로 간결하게** 작성

Jira와 무관한 작업에는 이슈 키를 생략할 수 있습니다.

```text
<type>(<scope>): <description>
```

**중요:** `description`은 Jira Task/Subtask 이름을 복사할 필요가 없습니다. 하나의 Jira 작업을 여러 Commit으로 나눠 실제 변경 내용을 각각 기록해도 됩니다.

```text
feat(adapter): CTRLAI-123 add pre-tool execution hook
feat(adapter): CTRLAI-123 extract tool name and arguments
fix(adapter): CTRLAI-123 handle missing tool arguments
test(adapter): CTRLAI-123 verify pre-execution interception
docs(repo): add project README and contribution guide
```

예시에 사용된 작업 번호와 구현 내용은 **형식 설명용**이며 실제 구현 완료나 Jira 등록 상태를 의미하지 않습니다.

**작성 권장 사항:** 영어 동사(`add`, `fix`, `update`, `remove` 등)로 시작하고, `update code`, `fix bug`처럼 변경 대상이 불분명한 문구는 피합니다. 서로 다른 목적의 변경은 가능한 별도 Commit으로 나눕니다. GitHub가 자동 작성하는 `Merge pull request #...` 병합 Commit은 메시지 형식의 예외로 둡니다.

### Type — 사용 유형 (6종)

| Type | 용도 |
| --- | --- |
| `feat` | 새로운 기능 |
| `fix` | 버그 수정 |
| `refactor` | 외부 동작 변경 없는 구조 개선 |
| `test` | 테스트 추가·수정 |
| `docs` | 문서 변경 |
| `chore` | 저장소 구조·환경·기타 유지보수 |

### Scope — 사용 영역

| Scope | 대상 |
| --- | --- |
| `adapter` | Agent Integration Layer / Adapter |
| `evaluation` | Execution Evaluation Module |
| `profile` | Capability / Profile Management Server |
| `policy` | Policy Decision Engine |
| `enforcement` | Enforcement Module |
| `admin` | Admin Console Server |
| `integration` | 여러 모듈 간 통합 |
| `repo` | Repository 공통 문서·설정 |

**Scope 사용:** 변경 대상이 위 목록에 해당하면 해당 Scope를 작성합니다. 한 모듈에 속하지 않는 연동 변경에는 `integration`, 저장소 공통 작업에는 `repo`를 사용합니다. 적용할 Scope를 특정하기 어려운 변경에는 Scope를 생략할 수 있습니다(예: `chore: update shared tooling`).

## 3. Branch 운영

- **`main`은 팀원이 함께 개발하는 기본 브랜치**입니다. 간단하거나 독립적인 작업은 `main`에서 직접 Commit/Push할 수 있습니다.
- 브랜치는 **필요할 때 개발자가 자율적으로 생성**합니다. 모듈별 장기 개발 브랜치를 미리 생성하거나 유지하지 않습니다.
- 대규모 변경, 실험, 공통 Interface 변경처럼 분리해서 작업하는 편이 나은 경우에는 임시 작업 브랜치를 사용할 수 있습니다. 예: `feat/adapter-hook`, `fix/evaluation-state`, `chore/module-scaffold` (형식 설명용 예시).
- 작업 브랜치를 사용한 경우 `main`으로 반영할 때 PR을 생성합니다. 병합 후 임시 브랜치는 필요 없으면 수동으로 삭제할 수 있습니다.
- **`main`에 Force Push하지 않습니다.** 다른 팀원과 공유하는 작업 브랜치에서도 기존 이력을 덮어쓰는 Force Push를 피합니다.
- `main`에서 작업을 시작하기 전 최신 변경을 가져옵니다.

```bash
git switch main
git pull --ff-only origin main
```

- 직접 Push 전에 변경 파일과 관련 테스트를 확인합니다. 다른 팀원의 선행 Push로 자신의 Push가 거부되면 **Force Push로 해결하지 않고**, 원격 변경과 충돌 여부를 확인한 뒤 동기화합니다.
- 공통 Interface, 공유 설정, 다른 모듈과 연결되는 변경은 관련 담당자와 영향 범위를 공유합니다.

## 4. Pull Request (PR)

PR은 작업 브랜치의 변경을 `main`에 통합할 때 사용합니다. `main` 직접 개발에 PR 생성을 의무화하지 않습니다.

- **PR 제목 및 Description 언어:** 영어로 작성합니다.
- **기능 변경 PR:** Description을 작성합니다.
- **단순 문서·설정·정리 작업:** 제목으로 충분하면 Description을 생략할 수 있습니다.
- **리뷰:** 자율입니다. 다른 팀원의 승인이나 리뷰를 필수 조건으로 정하지 않았습니다.
- **병합 방식:** PR을 사용하는 경우 GitHub에서 **Create a merge commit**을 사용합니다.
- **PR 사용 시점:** 브랜치를 따로 생성한 작업은 통합 가능한 단위가 준비되면 PR로 반영합니다. `main`에서 직접 작업한 경우 PR은 필요하지 않습니다. Jira 이슈와 PR을 반드시 1:1로 매핑할 필요는 없습니다. 복수 이슈가 포함된 PR은 제목에 모든 관련 이슈 키를 표기합니다.
- **다른 모듈과 연결되는 공통 Interface 변경:** 해당 모듈 담당자와 영향을 확인하는 것을 권장합니다.

### 기능 변경 PR Description — 작성 형식

```markdown
## Changes
- Summarize implemented changes

## Tests
- State tests performed and results
- Note any tests not run or failed

## Notes
- Mention limitations or follow-up work if applicable
```

PR **제목과 Description은 모두 영어로 작성**합니다. 기능 변경 PR에는 `Changes`, `Tests`를 작성하고, 참고할 사항이 있을 때만 `Notes`를 작성합니다. 테스트를 실행하지 않았거나 실패했다면 해당 사실을 숨기지 않고 기록합니다.

### Jira 연동

- Jira와 관련된 Commit에는 실제 이슈 키를 포함합니다.
- 브랜치명에 Jira 이슈 키를 반드시 넣을 필요는 없습니다. Jira 관련 Commit과 PR에는 아래 이슈 키 규칙을 적용합니다.
- **Jira 관련 PR은 제목에 관련된 Jira 이슈 키를 모두 기재**합니다. 하나만 대표로 쓰지 않습니다. PR이 Jira 작업과 무관하면 이슈 키를 생략합니다.
- **PR 제목과 Description은 영어**로 작성합니다. Jira Task/Subtask 제목과 PR 설명을 동일하게 작성할 필요는 없습니다.

**PR 제목 예시:**

```text
feat(adapter): CTRLAI-123 implement tool interception
feat(integration): CTRLAI-123 CTRLAI-124 connect adapter and evaluation
chore(repo): reorganize project documentation
```

`CTRLAI-123`, `CTRLAI-124`는 형식 설명을 위한 가상 이슈 키입니다.
- GitHub ↔ Jira의 실제 자동 연결은 연동 설치·권한·설정 및 동작을 확인해야 합니다. 이 문서는 자동 연결이나 Jira 상태 전환이 이미 작동한다고 가정하지 않습니다.

## 5. 테스트 및 보안

**권장 작업 절차**

1. `main` 직접 Push 또는 작업 브랜치 PR 전에 관련 테스트를 실행할 수 있다면 실행하고 결과를 확인합니다.
2. 기능 변경 PR에는 테스트 결과와 미실행·실패한 항목을 구분하여 기록합니다. `main` 직접 Push 시에도 실패하거나 실행하지 못한 테스트는 관련 팀원에게 공유합니다.
3. 공통 Interface 또는 데이터 형식을 바꿀 때는 영향을 받는 모듈을 확인합니다.
4. Commit 전에 추가할 파일과 변경 내용을 확인합니다.

```bash
git status --short
git diff --cached --name-only
git diff --cached
```

**실제 API Key, Access Token, OAuth Credential, 개인 인증서·개인키 등 비밀정보는 Commit하지 않습니다.** 로컬 환경변수 또는 별도 비밀정보 보관 방식으로 관리하며, 예시 설정은 실제 값을 제거한 템플릿으로 작성합니다.

**인증정보 파일명 주의:** 현재 공통 `.gitignore`는 테스트 자료를 과도하게 숨기지 않기 위해 일반적인 `credentials.json`, `token.json`, `*.pem`, `*.key`를 일괄 제외하지 않습니다. 실제 인증 연동에서 이러한 이름의 파일이 생성된다면 **사용하기 전에 해당 모듈 `.gitignore`에 정확한 경로를 지정**하거나, 공통 `.gitignore`에 명시된 `credentials.local.json`, `token.local.json`, `service-account.local.json`, `*.local.pem`, `*.local.key` 패턴에 맞는 로컬 전용 파일명으로 관리하고 Commit 전에 반드시 확인합니다.

루트 `.gitignore`는 **일부 로컬 파일의 Git 추적을 제외하는 편의 설정**이지, 비밀정보 유출을 방지하는 보안 장치가 아닙니다. 이미 추적 중인 파일에는 새 ignore 규칙이 적용되지 않습니다. 필요한 파일이 제외되는지 확인하려면 `git check-ignore -v <path>`를 사용합니다.

