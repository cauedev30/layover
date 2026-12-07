-- Safe to run many times. Loaded by `layover.storage.db.init_schema`.
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

-- One row per passage of the rules. `article` is null for passages that are not an article.
-- `embedding` always has 1536 numbers. `embedder_name` says which embedder made it, because
-- vectors from different embedders cannot be compared.
CREATE TABLE IF NOT EXISTS rule_chunks (
    id            integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source        text NOT NULL,
    article       text,
    heading       text NOT NULL,
    content       text NOT NULL,
    embedding     public.vector(1536) NOT NULL,
    embedder_name text NOT NULL
);

-- One row per refund the agent asked for (`layover.domain.refunds.RefundRequest`). `seq` only
-- orders rows created at the same instant. No foreign key to `conversations`: a request is
-- identified by `thread_id` alone.
CREATE TABLE IF NOT EXISTS refund_requests (
    id              text PRIMARY KEY,
    seq             bigint GENERATED ALWAYS AS IDENTITY,
    thread_id       text NOT NULL,
    tool_call_id    text NOT NULL,
    booking_code    text NOT NULL,
    passenger_name  text NOT NULL,
    amount_cents    integer NOT NULL,
    basis           text NOT NULL CHECK (basis IN ('DELAY', 'CANCELLATION', 'WITHDRAWAL')),
    delay_minutes   integer NOT NULL,
    article         text NOT NULL,
    recommendation  text NOT NULL,
    status          text NOT NULL
        CHECK (status IN ('PENDING', 'APPROVED', 'AUTO_APPROVED', 'REJECTED', 'EXECUTED')),
    created_at      timestamptz NOT NULL,
    decided_at      timestamptz,
    decision_note   text,
    executed_at     timestamptz,
    UNIQUE (thread_id, tool_call_id)
);

-- The guard that keeps a booking from being refunded twice in one conversation, even when two
-- requests are executed at the same moment.
CREATE UNIQUE INDEX IF NOT EXISTS refund_requests_one_executed_per_booking
    ON refund_requests (thread_id, booking_code)
    WHERE status = 'EXECUTED';

-- One row per conversation started through the API.
CREATE TABLE IF NOT EXISTS conversations (
    id          text PRIMARY KEY,
    scenario_id text NOT NULL,
    mode        text NOT NULL CHECK (mode IN ('live', 'scripted')),
    ip_hash     text,
    created_at  timestamptz NOT NULL
);

-- The run lease: while `run_lease_until` is in the future, `run_owner` is the one request allowed
-- to run the graph for this conversation. It runs out on its own if that process dies. Added with
-- ALTER because the table already exists in databases made before the lease.
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS run_owner text;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS run_lease_until timestamptz;

CREATE INDEX IF NOT EXISTS conversations_created_at ON conversations (created_at);
