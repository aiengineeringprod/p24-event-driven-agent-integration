# Observability queries

## Prometheus (scrape `/metrics`)
```promql
sum by (outcome) (rate(p24_deliveries_total[5m]))           # applied, duplicate_suppressed, retry_scheduled, dead_lettered, ack_lost
sum(rate(p24_relayed_events_total[5m]))                      # outbox rows relayed per second
sum by (trigger) (rate(p24_pipeline_ticks_total[5m]))         # background vs api passes
```

## SQL (tenant-scoped, read-only)
```sql
-- Stage counts for one tenant
SELECT state, count(*) FROM broker_messages_v1 WHERE tenant_id = :t GROUP BY state;

-- Outbox lag: oldest unpublished event
SELECT min(occurred_at) AS oldest_unpublished FROM outbox_v1 WHERE published_at IS NULL AND tenant_id = :t;

-- Dead letters with reasons
SELECT id, event_type, attempts, dead_reason, last_error FROM broker_messages_v1
 WHERE state = 'dead' AND tenant_id = :t ORDER BY updated_at DESC;

-- Duplicate suppression rate (the dedup working)
SELECT count(*) FILTER (WHERE outcome = 'duplicate_suppressed') AS dup,
       count(*) FILTER (WHERE outcome = 'applied') AS applied
  FROM delivery_log_v1 WHERE tenant_id = :t AND created_at > now() - interval '1 hour';

-- Any event applied twice would show as two effects with the same key (must be zero)
SELECT effect_key, count(*) FROM effects_v1 GROUP BY effect_key HAVING count(*) > 1;
