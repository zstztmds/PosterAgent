-- MySQL 8.0. Apply after poster_strategy.sql. No changes to historical SQLite projects.
CREATE TABLE IF NOT EXISTS poster_task (
  id CHAR(32) CHARACTER SET ascii PRIMARY KEY,
  owner VARCHAR(32) CHARACTER SET ascii NOT NULL,
  scene VARCHAR(40) NOT NULL,
  strategy_version INT NOT NULL,
  trace_id CHAR(32) CHARACTER SET ascii NOT NULL,
  skill_applied BOOLEAN NOT NULL,
  strategy_digest CHAR(64) CHARACTER SET ascii NOT NULL,
  effective_digest CHAR(64) CHARACTER SET ascii NOT NULL,
  input_digest CHAR(64) CHARACTER SET ascii NOT NULL,
  fingerprint CHAR(64) CHARACTER SET ascii NOT NULL,
  request_keys JSON NOT NULL COMMENT 'SHA256(key) -> SHA256(request,force), including replay aliases',
  payload LONGTEXT NOT NULL COMMENT 'frozen request, facts, originals, strategy and runtime',
  status VARCHAR(16) NOT NULL,
  stage VARCHAR(128) NOT NULL DEFAULT '等待投递',
  error VARCHAR(500),
  execution_version INT NOT NULL DEFAULT 1,
  worker_id VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin,
  lease_until DATETIME(3),
  inflight BOOLEAN NOT NULL DEFAULT FALSE,
  retries INT NOT NULL DEFAULT 0,
  completed INT NOT NULL DEFAULT 0,
  result_json LONGTEXT,
  cover_mime VARCHAR(24),
  cover LONGBLOB,
  created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(3) DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  KEY task_recent(owner,created_at),
  KEY task_match(owner,fingerprint,created_at),
  KEY task_input(owner,input_digest,status),
  KEY task_lease(status,lease_until)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS poster_task_outbox (
  task_id CHAR(32) CHARACTER SET ascii NOT NULL,
  execution_version INT NOT NULL,
  status VARCHAR(12) NOT NULL DEFAULT 'READY',
  attempts INT NOT NULL DEFAULT 0,
  max_retries INT NOT NULL DEFAULT 5,
  next_retry_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  last_error VARCHAR(200),
  updated_at DATETIME(3) DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY(task_id,execution_version),
  KEY due(status,next_retry_time),
  FOREIGN KEY(task_id) REFERENCES poster_task(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS poster_checkpoint (
  task_id CHAR(32) CHARACTER SET ascii NOT NULL,
  node VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
  execution_version INT NOT NULL,
  output LONGTEXT NOT NULL,
  created_at DATETIME(3) DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY(task_id,node),
  FOREIGN KEY(task_id) REFERENCES poster_task(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
