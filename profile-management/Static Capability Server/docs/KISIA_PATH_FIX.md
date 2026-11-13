> Historical JSON-mode recovery note. As of 2026-11-01, start_push_test.ps1 uses PostgreSQL. See POSTGRES_PUSH.md; the state.json path below is historical.

# C:\KISIA 이동 복구

기존 OneDrive 경로의 Push 수신 파일이 이동된 서버에 없었다. 이동된 서버는 Catalogue 1.1을 지원하므로 기존 코드를 덮어쓰지 않고 Push route를 추가했다. JSON event/원본/분류/1.1 Catalogue를 단일 파일 commit으로 저장하며 P8/P9는 read-through repository를 통해 읽는다. 미수신 Source는 기존 저장소로 조회한다. 연결 해제·빈 목록은 최신 ACTIVE 조회에서 사용하지 않는다. 정상 비어 있지 않은 목록은 기존 서버 normalizer와 prepare_catalogue로 재생성한다. 기존 Profile 1.0 Push 데이터와 별도로 Catalogue를 보존한다.

Hermes 실제 profile config의 module_dir를 C:/KISIA/Metadata Module for Hermes로 수정하고 HTTP 모드를 유지했다. Provider/API Key는 변경하지 않았다. 기존 토큰은 보존하고 없을 때만 profile .env에 새 토큰을 생성했다. 토큰은 화면/문서에 출력하지 않는다.

서버 폴더에서 실행:

```powershell
powershell -ExecutionPolicy Bypass -File .\start_push_test.ps1
```

스크립트는 Hermes profile .env의 같은 토큰을 읽는다. 서버 PowerShell 환경변수와 수동 동기화할 필요가 없다. 8000 포트에 이전 서버가 있다면 그 서버 창에서 Ctrl+C 후 실행한다. 기존 프로세스는 자동 종료하지 않았다. Hermes도 재시작해야 Module 경로/HTTP 설정이 적용된다.

저장 파일: 이 서버 폴더의 work/push-server/state.json. 서버 코드 backup은 work/path-migration-backup, Hermes 설정 backup은 profile/config.yaml.before-kisia-path-fix.bak다. 실 RDS는 변경하지 않았다. 기존 ARSF API는 유지한다.
