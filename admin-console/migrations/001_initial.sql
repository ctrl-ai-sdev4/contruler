-- 001_initial.sql: DB policy 첫 테이블 3개 + 권한
-- 전제: 계정 pd_writer, console_app이 먼저 있어야 함 (비밀번호가 필요해서 이 파일에 넣지 않음)
-- 실행: 관리자로 DB policy에 접속 → \set ON_ERROR_STOP on → \i migrations/001_initial.sql
BEGIN;

CREATE SCHEMA IF NOT EXISTS audit;
CREATE SCHEMA IF NOT EXISTS policy;

CREATE TABLE audit.decisions(
    decision_id text PRIMARY KEY,
    decided_at timestamptz NOT NULL,
    session_id text NOT NULL,
    trajectory_index int, 
    evaluation_id text,
    tool_name text NOT NULL,
    actions             text[] NOT NULL DEFAULT '{}',    -- 배열 + 기본값 빈 배열
    action_candidates   text[] NOT NULL DEFAULT '{}',
    target_ids          text[] NOT NULL DEFAULT '{}',
    target_count        int,
    destination_domains text[] NOT NULL DEFAULT '{}',
    destination_classes text[] NOT NULL DEFAULT '{}',
    carried_ids         text[] NOT NULL DEFAULT '{}',
    held_level          text,                            -- NULL 허용 = 등급 없음
    held_unknown        boolean NOT NULL,
    decision            text NOT NULL CHECK (decision IN ('ALLOW','DENY','ESCALATE','TRANSFORM')),
    reason_code         text,
    rule_id             text,
    fail_closed         boolean NOT NULL DEFAULT false,
    policy_version      text NOT NULL,
    rule_results        jsonb NOT NULL,                  -- JSON 그대로
    message             jsonb                            -- 마지막 칸: 쉼표 없음!
    );

CREATE TABLE policy.enterprise_versions (
  version_no   int PRIMARY KEY,
  config       jsonb NOT NULL,                       -- 회사 정책 설정 원본
  sha256       text NOT NULL,                        -- 설정 내용의 지문 (바뀌었는지 확인용)
  core_version text NOT NULL,
  validation   jsonb NOT NULL,                       -- 검증 경고
  note         text,
  created_by   text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()    -- 안 주면 지금 시각
);

CREATE TABLE policy.policy_applies (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,                  -- 1, 2, 3... 자동 번호
  to_version int NOT NULL REFERENCES policy.enterprise_versions (version_no),  -- FK: 있는 버전만
  applied_at timestamptz NOT NULL DEFAULT now(),
  applied_by text NOT NULL,
  note       text NOT NULL
);

CREATE INDEX policy_applies_latest ON policy.policy_applies (applied_at DESC);
CREATE INDEX decisions_time    ON audit.decisions (decided_at DESC);              -- 기간 조회용 색인
CREATE INDEX decisions_session ON audit.decisions (session_id, trajectory_index); -- 세션 조회용 색인

-- 권한: 누구도 UPDATE·DELETE 없음
REVOKE CONNECT ON DATABASE policy FROM PUBLIC;
GRANT CONNECT ON DATABASE policy TO pd_writer, console_app;
GRANT USAGE ON SCHEMA audit, policy TO pd_writer, console_app;
GRANT INSERT ON audit.decisions TO pd_writer;
GRANT SELECT ON policy.enterprise_versions, policy.policy_applies TO pd_writer;
GRANT SELECT ON audit.decisions TO console_app;
GRANT SELECT, INSERT ON policy.enterprise_versions, policy.policy_applies TO console_app;

COMMIT;                                  -- 묶음 확정
