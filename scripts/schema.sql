-- Tables for the NDR rescue agent. Run as the owner role. Safe to re-run.
-- Times are timestamptz (stored in UTC). Date rules use Asia/Kolkata in code.

-- ==========================================
-- 1. TENANTS AND SHIPMENTS
-- ==========================================
-- One row per TMS key. The key is stored encrypted and found by its hash.
CREATE TABLE IF NOT EXISTS tenants (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key_hash      text NOT NULL UNIQUE,
    encrypted_key text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- One row per NDR. Every sandbox key gets its own copy of the same events,
-- so an NDR is unique per tenant, not globally.
CREATE TABLE IF NOT EXISTS shipments (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id  bigint NOT NULL REFERENCES tenants (id),
    awb        text NOT NULL,
    ndr_id     text NOT NULL,
    reason     text NOT NULL,
    brand      text NOT NULL,
    phone      text NOT NULL,
    language   text,                 -- the TMS preferred_language: only a hint
    raw        jsonb NOT NULL,       -- the NDR exactly as the TMS sent it
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, ndr_id)
);
CREATE INDEX IF NOT EXISTS shipments_tenant_awb ON shipments (tenant_id, awb);


-- ==========================================
-- 2. CONVERSATIONS AND MESSAGES
-- ==========================================
CREATE TABLE IF NOT EXISTS conversations (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shipment_id     bigint NOT NULL UNIQUE REFERENCES shipments (id),
    state           text NOT NULL DEFAULT 'OPENED' CHECK (state IN (
                        'OPENED', 'COLLECTING', 'CONFIRMING', 'WRITING', 'DONE',
                        'OPTED_OUT', 'CLOSED', 'HUMAN')),
    language        text,
    draft           jsonb NOT NULL DEFAULT '[]',   -- outcomes agreed so far, in write order
    asking          text,                          -- what the bot asked last, e.g. day_slot or pincode
    failed_answers  integer NOT NULL DEFAULT 0,    -- answers in a row the bot could not use; at 2 the desk takes over
    decision_number integer NOT NULL DEFAULT 1,    -- goes up with every summary shown
    -- Started by the background job, so we wrote first: reminders and quiet hours apply.
    -- An eval conversation is driven by its caller and gets neither.
    proactive       boolean NOT NULL DEFAULT false,
    remind_at       timestamptz,                   -- when to remind, or hand over if already reminded
    reminded        boolean NOT NULL DEFAULT false, -- the one reminder for this silence was sent
    taken_over_at   timestamptz,                   -- set while a person at the NDR desk has the chat
    needs_review    boolean NOT NULL DEFAULT false, -- the desk should read this chat; the bot carries on
    review_reason   text,                          -- why: RUDE, UNSURE, REOPENED or PROMISE
    token           text NOT NULL UNIQUE,          -- the /chat/:token link
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
-- For databases created before Phase 4 (asking), Phase 5 (proactive, reminded), Phase 6 (taken_over_at)
-- and Phase 8 (needs_review, review_reason), and before 27 Dec 2026 (failed_answers).
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS asking text;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS proactive boolean NOT NULL DEFAULT false;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS reminded boolean NOT NULL DEFAULT false;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS taken_over_at timestamptz;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS needs_review boolean NOT NULL DEFAULT false;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS review_reason text;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS failed_answers integer NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS conversations_remind_at ON conversations (remind_at) WHERE remind_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS messages (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id bigint NOT NULL REFERENCES conversations (id),
    sender          text NOT NULL CHECK (sender IN ('customer', 'bot', 'agent')),
    text            text NOT NULL,
    sent_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages (conversation_id, id);


-- ==========================================
-- 3. TMS WRITES AND THE TIMELINE
-- ==========================================
-- A write is saved here, with its idempotency key, before the TMS is called.
-- Every retry reuses the saved key, so the TMS books it once.
CREATE TABLE IF NOT EXISTS tms_writes (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id bigint NOT NULL REFERENCES conversations (id),
    action          text NOT NULL CHECK (action IN ('reattempt', 'address', 'prepaid', 'rto', 'opt_out')),
    payload         jsonb NOT NULL,                -- the exact body sent to the TMS
    idempotency_key text NOT NULL UNIQUE,
    status          text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
    tries           integer NOT NULL DEFAULT 0,
    last_error      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tms_writes_pending ON tms_writes (id) WHERE status = 'PENDING';

-- Our own record of what happened. The app role can only insert and read it.
CREATE TABLE IF NOT EXISTS timeline_events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shipment_id bigint NOT NULL REFERENCES shipments (id),
    type        text NOT NULL,
    details     jsonb NOT NULL DEFAULT '{}',
    at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS timeline_events_shipment ON timeline_events (shipment_id, id);


-- ==========================================
-- 4. OPT-OUTS, BRANDS AND LLM COST
-- ==========================================
-- By tenant and phone, not by AWB: the TMS blocks only the one AWB (tms_notes.md Q8),
-- and one test's STOP must not silence another tenant's customer with the same seeded phone.
CREATE TABLE IF NOT EXISTS opt_outs (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id  bigint NOT NULL REFERENCES tenants (id),
    phone      text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, phone)
);

-- One row per brand that differs from the defaults: the friendly tone, all four languages and every
-- action. The rows are in scripts/brands.sql. allowed_actions are what the bot may book by itself;
-- the NDR desk may still book anything.
CREATE TABLE IF NOT EXISTS brand_config (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    brand           text NOT NULL UNIQUE,
    tone            text NOT NULL DEFAULT 'friendly',
    languages       text[] NOT NULL DEFAULT '{en,hinglish,hi,ta}',
    allowed_actions text[] NOT NULL DEFAULT '{reattempt,address,prepaid,rto}'
);
-- Only values the code knows. Added this way because ADD CONSTRAINT has no IF NOT EXISTS.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'brand_config_known_values') THEN
        ALTER TABLE brand_config ADD CONSTRAINT brand_config_known_values CHECK (
            tone IN ('friendly', 'formal')
            AND cardinality(languages) > 0
            AND languages <@ '{en,hinglish,hi,ta}'
            AND allowed_actions <@ '{reattempt,address,prepaid,rto}'
        );
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS llm_calls (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id bigint NOT NULL REFERENCES conversations (id),
    model           text NOT NULL,
    input_tokens    integer NOT NULL,
    output_tokens   integer NOT NULL,
    cost_usd        numeric(12, 6) NOT NULL,
    called_at       timestamptz NOT NULL DEFAULT now()
);
