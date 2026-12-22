-- Short transactions coordinate streams without holding a connection during planning.
ALTER TABLE agent_core.chat_threads
    ADD COLUMN IF NOT EXISTS turn_token uuid,
    ADD COLUMN IF NOT EXISTS turn_until timestamptz;
GRANT UPDATE (turn_token, turn_until) ON agent_core.chat_threads TO vaultbi_api;
