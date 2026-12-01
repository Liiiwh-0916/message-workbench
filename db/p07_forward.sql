-- P07-01 forward migration (MySQL 8.x)
-- Backup first. Run once; SchemaMigrator is idempotent for columns.
ALTER TABLE message
  ADD COLUMN delivery_state VARCHAR(20) NULL,
  ADD COLUMN delivery_mode VARCHAR(20) NOT NULL DEFAULT 'DIRECT',
  ADD COLUMN delivery_reason VARCHAR(100) NULL,
  ADD COLUMN delivered_at DATETIME NULL;

UPDATE message
SET delivery_state = 'CONFIRMED', delivery_mode = 'DIRECT', delivery_reason = 'LEGACY_DIRECT'
WHERE role = 'ASSISTANT' AND delivery_state IS NULL;

CREATE TABLE IF NOT EXISTS integration_identity_binding (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  operator_id BIGINT NOT NULL,
  account_key VARCHAR(120) NOT NULL,
  external_user_id VARCHAR(200) NOT NULL,
  user_id BIGINT NOT NULL,
  client_binding_id VARCHAR(64) NOT NULL,
  confidence VARCHAR(20) NOT NULL DEFAULT 'CONFIRMED',
  status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_integration_binding_client (operator_id, account_key, client_binding_id),
  UNIQUE KEY uk_integration_binding_external (operator_id, account_key, external_user_id),
  KEY idx_integration_binding_user (operator_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS integration_thread_binding (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  operator_id BIGINT NOT NULL,
  account_key VARCHAR(120) NOT NULL,
  thread_key VARCHAR(200) NOT NULL,
  external_user_id VARCHAR(200) NOT NULL,
  user_id BIGINT NOT NULL,
  conversation_id BIGINT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_integration_thread (operator_id, account_key, thread_key),
  KEY idx_integration_thread_user (operator_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS integration_request (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  operator_id BIGINT NOT NULL,
  account_key VARCHAR(120) NOT NULL,
  client_request_id VARCHAR(64) NOT NULL,
  user_id BIGINT NOT NULL,
  conversation_id BIGINT NOT NULL,
  batch_id VARCHAR(64) NULL,
  event_ids_json TEXT NULL,
  request_hash VARCHAR(64) NOT NULL,
  status VARCHAR(20) NOT NULL,
  user_message_id BIGINT NULL,
  assistant_message_id BIGINT NULL,
  action VARCHAR(20) NULL,
  content TEXT NULL,
  generation_status VARCHAR(20) NULL,
  delivery_state VARCHAR(20) NULL,
  trace_id VARCHAR(64) NULL,
  error_code VARCHAR(64) NULL,
  latency_ms INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_integration_request (operator_id, client_request_id),
  KEY idx_integration_request_assistant (operator_id, assistant_message_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
