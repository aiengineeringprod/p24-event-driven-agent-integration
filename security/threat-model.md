# Threat model (STRIDE) for the event integration pipeline

| Threat | Example | Control | Test |
|---|---|---|---|
| Spoofing | A caller presents an unknown key | Keys compared with `compare_digest`; unknown key is 401 | `test_unknown_key_is_unauthenticated`, `test_missing_or_unknown_key_returns_401_with_error_envelope` |
| Tampering | A body sets `tenant_id` or an extra field | Strict models reject unknown fields; tenant only from the key | `test_body_cannot_set_the_tenant`, `test_forged_tenant_header_is_ignored_and_key_decides_tenant` |
| Tampering | A stored payload is changed to name another tenant | Effects use the broker row's tenant, not payload content | `test_a_message_stored_with_a_foreign_payload_cannot_change_the_tenant_of_effects` |
| Repudiation | An operator replays a message and denies it | Every decision is a `delivery_log_v1` row with attempt and actor-free outcome; replay is logged via state | `test_replay_returns_404_for_unknown_and_409_for_non_dead_messages` (log rows); audit gap noted below |
| Information disclosure | Another tenant reads my dead letters | Every read filters by tenant | `test_other_tenant_cannot_see_or_replay_my_dead_letters` |
| Information disclosure | Source or secrets via Code Explained | Allowlist of modules; config excluded | `test_code_endpoint_serves_only_allowlisted_modules` |
| Denial of service | Oversized or deeply nested payload | Strict schema, `max_length` on fields, 4 KB payload check | `test_nested_or_extra_payload_fields_are_rejected` |
| Denial of service | A poison message blocks progress | Permanent errors go to DLQ after one attempt; no infinite retry | `test_poison_message_goes_to_dlq_and_replay_does_not_fix_it` |
| Denial of service | A handler hangs | Deadline wraps processing; timeout is retryable with backoff | `test_handler_deadline_is_a_retryable_timeout` |
| Elevation of privilege | Auditor tries to emit or tick | Role gate returns 403 | `test_auditor_cannot_emit_and_producer_cannot_tick` |
| Elevation of privilege | Prompt-like text in a payload changes routing | Routing is by event type in code; text is data | `test_prompt_injection_text_in_a_payload_does_not_change_the_route`, `test_hostile_text_in_purpose_is_stored_as_data` |
| Elevation of privilege | Replay a poison message to succeed | Replay resets attempts only; the payload still fails | `test_replay_of_a_poison_message_cannot_produce_an_effect` |

## Untrusted content
Payload text, purpose and correlation IDs are untrusted. They are validated, stored, and never executed or
interpolated into SQL (all queries are bound parameters). Handler output is validated by `EffectProposal`.

## Residual risks and human intervention
- The fixture uses one shared API key per role. Production needs per-caller keys or workload identity.
- No row-level security in PostgreSQL; tenant isolation is enforced in application queries. A database
  role per tenant or RLS is the production control.
- The audit log does not record the human actor for replay (only the API key's tenant and the outcome).
  Add `actor` to `delivery_log_v1` before production.
- Fault injection is a fixture feature gated by `FAULTS_ENABLED`. Disable it in any shared environment.
- Operators decide replay. Replay of an unexplained DLQ message is a human decision, not automatic.
- No rate limiting at the API edge. Deferred to the gateway.
