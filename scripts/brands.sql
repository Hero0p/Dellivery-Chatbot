-- Brand settings (docs/plan.md, Phase 8). Run as the owner role, after schema.sql. Safe to re-run:
-- a re-run sets these rows back to what is written here.
--
-- These are our demo values, not the client's. Each brand's real tone, languages and allowed actions
-- must come from Dellivery. Every brand not listed here gets the defaults in schema.sql.
-- The sandbox gives every NDR it creates the brand Wakefit (tms_notes.md), and the client's samples
-- use five other brands, so the two demo brands are ones neither of them uses.

INSERT INTO brand_config (brand, tone, languages, allowed_actions) VALUES
    -- Formal, no Tamil, and a customer who refuses the parcel goes to a person, not to a return.
    ('Lenskart Lite', 'formal', '{en,hinglish,hi}', '{reattempt,address,prepaid}'),
    -- Friendly, all four languages, cash on delivery only: no switch to online payment.
    ('Sugar Cosmetics', 'friendly', '{en,hinglish,hi,ta}', '{reattempt,address,rto}')
ON CONFLICT (brand) DO UPDATE
    SET tone = EXCLUDED.tone, languages = EXCLUDED.languages, allowed_actions = EXCLUDED.allowed_actions;
