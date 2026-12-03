-- P24 business schema. Applied on first container start by the postgres image.
-- The API runs the same statements idempotently at startup (app/db.py), so this file and the
-- application cannot drift silently. Generated from backend/app/db.py SCHEMA_STATEMENTS.

CREATE TABLE IF NOT EXISTS domain_changes_v1 (
      id uuid PRIMARY KEY,
      tenant_id varchar(80) NOT NULL,
      entity_type varchar(32) NOT NULL,
      entity_ref varchar(80) NOT NULL,
      change varchar(40) NOT NULL,
      created_at timestamptz NOT NULL
    );

CREATE TABLE IF NOT EXISTS outbox_v1 (
      event_id uuid PRIMARY KEY,
      tenant_id varchar(80) NOT NULL,
      event_type varchar(40) NOT NULL,
      schema_version varchar(8) NOT NULL,
      correlation_id varchar(64) NOT NULL,
      purpose varchar(200) NOT NULL,
      payload jsonb NOT NULL,
      fault varchar(16) NOT NULL DEFAULT 'none',
      idempotency_key varchar(128) NOT NULL,
      fingerprint char(64) NOT NULL,
      occurred_at timestamptz NOT NULL,
      published_at timestamptz,
      CONSTRAINT uq_outbox_idempotency UNIQUE (tenant_id, idempotency_key)
    );

CREATE INDEX IF NOT EXISTS outbox_unpublished_idx ON outbox_v1 (occurred_at) WHERE published_at IS NULL;

CREATE TABLE IF NOT EXISTS broker_messages_v1 (
      id bigserial PRIMARY KEY,
      event_id uuid NOT NULL UNIQUE,
      tenant_id varchar(80) NOT NULL,
      topic varchar(40) NOT NULL,
      event_type varchar(40) NOT NULL,
      payload jsonb NOT NULL,
      state varchar(16) NOT NULL CHECK (state IN ('ready', 'leased', 'acked', 'dead')),
      attempts integer NOT NULL DEFAULT 0,
      max_attempts integer NOT NULL CHECK (max_attempts > 0),
      visible_at timestamptz NOT NULL,
      lease_owner varchar(80),
      lease_expires_at timestamptz,
      last_error varchar(300),
      dead_reason varchar(64),
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL
    );

CREATE INDEX IF NOT EXISTS broker_deliverable_idx ON broker_messages_v1 (state, visible_at);

CREATE TABLE IF NOT EXISTS processed_events_v1 (
      consumer varchar(80) NOT NULL,
      event_id uuid NOT NULL,
      tenant_id varchar(80) NOT NULL,
      processed_at timestamptz NOT NULL,
      PRIMARY KEY (consumer, event_id)
    );

CREATE TABLE IF NOT EXISTS effects_v1 (
      id uuid PRIMARY KEY,
      tenant_id varchar(80) NOT NULL,
      consumer varchar(80) NOT NULL,
      event_id uuid NOT NULL,
      effect_key varchar(200) NOT NULL,
      kind varchar(40) NOT NULL,
      subject varchar(80) NOT NULL,
      agent varchar(40) NOT NULL,
      detail jsonb NOT NULL DEFAULT '{}'::jsonb,
      created_at timestamptz NOT NULL,
      CONSTRAINT uq_effect_key UNIQUE (tenant_id, effect_key)
    );

CREATE TABLE IF NOT EXISTS delivery_log_v1 (
      id bigserial PRIMARY KEY,
      tenant_id varchar(80) NOT NULL,
      event_id uuid NOT NULL,
      consumer varchar(80) NOT NULL,
      outcome varchar(32) NOT NULL,
      attempt integer NOT NULL,
      detail varchar(300) NOT NULL,
      created_at timestamptz NOT NULL
    );

CREATE INDEX IF NOT EXISTS delivery_log_tenant_idx ON delivery_log_v1 (tenant_id, id);
