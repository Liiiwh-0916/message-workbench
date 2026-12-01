-- P07-01 rollback. BACKUP FIRST.
-- Stop MI integration calls before running.
DROP TABLE IF EXISTS integration_request;
DROP TABLE IF EXISTS integration_thread_binding;
DROP TABLE IF EXISTS integration_identity_binding;

-- MySQL 8 supports DROP COLUMN; adjust if your version differs.
ALTER TABLE message
  DROP COLUMN delivered_at,
  DROP COLUMN delivery_reason,
  DROP COLUMN delivery_mode,
  DROP COLUMN delivery_state;
