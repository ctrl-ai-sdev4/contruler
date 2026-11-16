ALTER TABLE audit.runtime_status ADD COLUMN user_decision text
    CHECK (user_decision IN ('ALLOW', 'DENY'));
