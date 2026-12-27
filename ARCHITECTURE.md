# Architecture

The NDR rescue agent is one FastAPI process, one Postgres database and one React app, deployed as a single container on Railway. It sits on top of Dellivery's TMS API and changes nothing in the TMS except through that API.

## 1. The parts

```mermaid
flowchart LR
    TMS[("Dellivery TMS<br/>(sandbox API)")]
    subgraph app["One container on Railway"]
        JOB["Background job<br/>src/jobs.py"]
        API["FastAPI routes<br/>src/main.py"]
        HM["handle_message()<br/>src/conversation.py"]
        LOCAL["Local rules<br/>parsing.py, safety.py"]
        EXTRACT["extract.py<br/>masked text only"]
        TPL["replies.py<br/>templates in 4 languages"]
        TC["tms_client.py<br/>limiter, retries, idempotency"]
        VOICE["voice.py<br/>call token, functions"]
    end
    DB[("Postgres")]
    GEM["Gemini Flash-Lite<br/>JSON out"]
    LIVE["Gemini Live<br/>voice call"]
    CUST["Customer<br/>/chat/:token"]
    DESK["NDR desk<br/>/ops"]
    EVAL["Evaluators<br/>/api/eval/*"]

    TMS -- "poll the feed" --> JOB
    JOB -- "open chats, remind, hand over, retry writes" --> HM
    CUST --> API
    EVAL --> API
    DESK --> API
    API --> HM
    HM --> LOCAL
    HM --> EXTRACT
    EXTRACT --> GEM
    HM --> TPL
    HM --> TC
    TC -- "write once" --> TMS
    HM <--> DB
    API --> VOICE
    CUST -. "audio, from the browser" .-> LIVE
    VOICE -. "function calls go back through the state machine" .-> HM
```

- **One entry point.** The customer's chat, the eval endpoints and the background job all go through `handle_message()`. No route has logic the others would miss.
- **Imports go one way:** `main` and `jobs` call `conversation`, which calls everything else. `tms_client`, `parsing` and `safety` never import `conversation`.

The same parts, sketched by hand: a customer's message comes in through `main.py`, which also starts the job.

![Hand-drawn sketch of the request path: the customer sends a message to main.py, the service entry point, which opens the database (db.py), hands the message to the conversation handler (conversation.py) and schedules outreach through the proactive jobs (jobs.py), which start proactive chats; the handler saves the conversation and resolves the delivery](docs/images/Screenshot_2026-12-27-15-19-20-656_com.miui.creation.jpg)

## 2. One customer message

`handle_message(conversation_id, text)` runs these steps in order:

1. Lock the chat (one lock per chat, in memory) and save the message.
2. Stop if the customer has opted out. If the desk has the chat, act only on STOP. If the chat was closed after abuse, answer only STOP or a request for a delivery.
3. STOP first, then abuse.
4. Read dates, slots, the pincode and the address locally.
5. Only if the meaning is still unclear: mask the text and ask Gemini for JSON. An answer to an address question never goes to Gemini.
6. Move the state machine and check the result against the business rules and the brand's settings.
7. On a clear yes to the summary just shown, write to the TMS.
8. Save and return the reply, picked from a template in the customer's language.

```mermaid
stateDiagram-v2
    [*] --> OPENED
    OPENED --> COLLECTING: needs a day, slot or address
    OPENED --> CONFIRMING: everything known
    COLLECTING --> CONFIRMING: summary shown
    CONFIRMING --> COLLECTING: no, or a change of mind
    CONFIRMING --> WRITING: clear yes
    WRITING --> DONE: re-attempt or return confirmed
    WRITING --> COLLECTING: address or prepaid confirmed, a slot still needed
    WRITING --> WRITING: no answer, retried with the same key
    OPENED --> OPTED_OUT: STOP, from any state
    OPENED --> CLOSED: abuse and nothing else
    OPENED --> HUMAN: handover or takeover
```

The diagram draws the three exits from `OPENED` only, to stay readable. STOP, a close and a handover can happen in any state.

## 3. Writing to the TMS exactly once

```mermaid
sequenceDiagram
    participant C as Customer
    participant H as handle_message()
    participant P as Postgres
    participant T as TMS
    C->>H: "Haan"
    H->>P: save the write, its payload and its idempotency key (status PENDING), commit
    H->>T: POST, with the saved key in Idempotency-Key
    alt TMS confirms
        T-->>H: 200
        H->>P: CONFIRMED
        H-->>C: booked
    else timeout, 5xx or 429
        H->>T: retry with the same key, with backoff and jitter (up to 4 tries)
        H->>T: still unknown: read the shipment timeline
        H-->>C: the team will confirm
        Note over H,P: the write stays PENDING, and the job retries it with the same key
    end
```

- **The key** is a hash of tenant, AWB, action, payload and decision number. A repeated "yes" makes the same key. A real change of mind is a new decision and a new key.
- **The limiter** allows 30 requests a minute per TMS key, obeys `Retry-After` on 429, and keeps 10 requests a minute free for customer writes when the poller shares the key.
- **A timeout on a write is "unknown", not "failed".** After the retries, the shipment's timeline shows whether it applied.
- **Order of writes:** address, then prepaid, then the re-attempt last, because the re-attempt closes the NDR. A confirmed RTO is final.

## 4. Data model

```mermaid
erDiagram
    tenants ||--o{ shipments : "has"
    tenants ||--o{ opt_outs : "has"
    shipments ||--o| conversations : "one chat per NDR"
    shipments ||--o{ timeline_events : "records"
    conversations ||--o{ messages : "holds"
    conversations ||--o{ tms_writes : "makes"
    conversations ||--o{ llm_calls : "costs"
    brand_config }o..o{ shipments : "by brand name"
```

| Table | What a row is | Key columns and constraints |
|---|---|---|
| `tenants` | One TMS key | `key_hash` UNIQUE, `encrypted_key` (Fernet, from `KEY_ENCRYPTION_SECRET`). The key is never returned or logged |
| `shipments` | One NDR | `awb`, `ndr_id`, `reason`, `brand`, `phone`, `language` (only a hint), `raw` (the NDR as the TMS sent it, JSONB). UNIQUE (`tenant_id`, `ndr_id`) |
| `conversations` | One chat | `shipment_id` UNIQUE, `state` CHECK in the 8 states, `draft` (outcomes agreed so far), `asking`, `decision_number`, `failed_answers`, `remind_at`, `taken_over_at`, `needs_review`, `review_reason`, `token` UNIQUE (the chat link) |
| `messages` | One message | `sender` CHECK in customer, bot, agent |
| `tms_writes` | One write to the TMS | `action`, `payload`, `idempotency_key` UNIQUE, `status` CHECK in PENDING, CONFIRMED, REJECTED, `tries`, `last_error` |
| `timeline_events` | Our own record | `type` (e.g. STATE_CHANGED, TMS_WRITE_CONFIRMED, TAKEN_OVER, DESK_BOOKING, FLAGGED_FOR_REVIEW, HANDED_OVER, VOICE_CALL_STARTED), `details`. The app role may only insert and read |
| `opt_outs` | One STOP | UNIQUE (`tenant_id`, `phone`): by tenant and phone, not by AWB |
| `brand_config` | One brand's settings | `brand` UNIQUE, `tone`, `languages`, `allowed_actions`, with a CHECK on known values. No row means the defaults |
| `llm_calls` | One Gemini call | `model`, tokens, `cost_usd`, for the cost per rescued shipment |

All setup is in `scripts/*.sql` and safe to re-run. The app logs in as `ndr_app`, which cannot change the schema or edit the timeline. Times are stored in UTC; date rules run in `Asia/Kolkata`.

## 5. The background job

A loop in the same process, every 5 seconds. A Postgres advisory lock makes sure only one process runs it.
- Polls the feed of `TMS_API_KEY` every 60 seconds, newest first, following `next_page`, and opens chats for new NDRs, at most `MAX_ACTIVE_CONVERSATIONS` at once.
- Sends one reminder after `REMINDER_AFTER_MINUTES` of silence, then hands the chat to the desk. Nothing goes out in quiet hours.
- Retries writes left `PENDING` by a lost response or a restart, always with their saved key.

Polling is the source of truth; the TMS webhook may drop events.

The whole loop, sketched by hand: poll, handle the chat, write once.

![Hand-drawn sketch of the workflow: the background job (jobs.py) polls the TMS sandbox for NDRs, opens chats, sends one reminder and retries pending writes; handle_message() in conversation.py applies the rules and constraints and saves to Postgres; tms_client.py handles the rate limit, retries and lost responses, and writes to the TMS once with a saved idempotency key](docs/images/Screenshot_2026-12-27-15-01-20-409_com.miui.creation-edit.jpg)

## 6. Where AI is used in the product

- **Gemini Flash-Lite, for text.** It turns one masked message into JSON (intent, day, slot, language, a review flag). It never writes a reply and never calls the TMS. Phone numbers, names, UPI ids and links are masked first, and address text is never sent. It was called for about 18% of sample messages; if it is down or slow (6 seconds), the keyword rules answer. Every call is logged with its cost.
- **Gemini Live, for the bonus voice call.** The one agreed exception to "the LLM never writes customer-facing text": on a call, Gemini words its own speech. It still books nothing by itself. Its six functions (`offer_delivery`, `offer_prepaid`, `offer_return`, `confirm`, `stop_messages`, `ask_for_person`) come back to `conversation.voice_action()`, which needs a summary and the customer's own yes, and uses the same safe write. The browser gets a short-lived token locked to our prompt, never the Gemini key. At most 5 calls per chat, 10 minutes each. Addresses are typed in the chat, not spoken.

## 7. Trade-offs

| Choice | Why | What it costs, and the way out |
|---|---|---|
| No LangGraph or agent framework | Five states and three exits fit in plain code in one file, easy to read, test and explain. The LLM never decides what is written. | More code by hand. A graph library could help if the flow grew many branches; the rules would stay in code. |
| Templates, not LLM-written replies | A reply can never promise a refund or invent a date. Each one can be read and signed off in four languages. | Less natural wording. The voice call is the one place Gemini words its own speech. |
| Web chat instead of WhatsApp | A WhatsApp Business number, approved templates and a provider take longer than this build. | Customers must open a link. `handle_message()` stays the same behind a WhatsApp provider. |
| One process | No queue or second service to run. | It does not scale out as it is. A second copy would still not double-book, because the idempotency keys are in Postgres. To scale: Postgres advisory locks per chat and a job queue. |
| Local address parsing | Addresses are personal data, so they never go to Gemini. | Unusual layouts make the bot ask for each part. A model running on our own servers could read them better. |
| Polling every 2.5 seconds, not WebSockets | Simple, and works through any proxy. | A little more traffic. Fine at desk scale. |
| No login on the ops console | The submission has no place for a password, and the console shows sandbox data only. | Anyone with the link can use it. A real deployment needs the client's single sign-on in front of `/ops`. |
