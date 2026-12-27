# TMS notes

What the Dellivery TMS sandbox actually does, as we have seen it. The code follows these notes, not guesses. Each fact comes from running `scripts/enquiry.py` or `scripts/eval_smoke.py` against the sandbox, or from a one-off call noted with its date. If you want to keep its output, save it under `data/raw/`, which is gitignored. Never commit raw responses.

**Last checked:** 2026-12-22 (a Tuesday), with a fresh sandbox key. A longer first version of the script found these facts, which the current script does not test again:

- Q6: `000000`
- Q7: yesterday, a `DD-MM-YYYY` date and slot `night`
- Q8: the second RTO
- The `RTO_CONFIRMED` and `CUSTOMER_OPTED_OUT` timeline events
- "API shapes" from "Feed" on, and all of "Reliability"

**Checked again on 2026-12-24** (a Thursday, about 03:10 IST), with one-off calls on fresh sandbox keys: the `SUNDAY` code and the date window (Q7), `?awb=` after a booking, the landmark, and that creating a tenant needs no key. The same night `scripts/eval_smoke.py` passed all 7 of its conversations.

**Checked again on 2026-12-26** (a Saturday, 15:13 to 15:36 IST): the sandbox failed every write we tried, and every read worked. See "Sandbox write outage" under Reliability. By 17:40 IST the same day writes worked again.

**Checked again on 2026-12-27** (a Sunday): after the outage Dellivery moved the sandbox to a new address, given in the updated problem statement, and keys do not carry over. A key from the old address gets `401 UNAUTHORIZED` on the new one, so make a fresh key there and set both `TMS_BASE_URL` and `TMS_API_KEY`. With two fresh keys we saw the same behaviour as before: `POST /v1/sandbox/tenants` gives `201` with `api_key`, `tenant_id` and `ndr_events`; the feed holds 2,000 NDRs, 50 a page, across the same 10 brands and 10 cities; a sandbox-created NDR is Wakefit in Mumbai; `560001`, `411001`, `625001` and `999999` are not serviceable, while `560034` and `411014` are (Q6). Its docs page is the same, byte for byte.

## The 10 questions

| # | Question | What the TMS does | What our code must do |
|---|---|---|---|
| 1 | Does an address update also schedule a re-attempt? | **No.** The status stays `NDR`, `next_attempt` stays null and the NDR stays open. The timeline gets `ADDRESS_UPDATED`. | After an address fix, ask for a day and slot and book a re-attempt too. |
| 2 | Does a switch to prepaid also schedule one? | **No.** `payment_mode` becomes `PREPAID_PENDING`, the TMS creates a `payment_link` and logs `PAYMENT_LINK_SENT`. `next_attempt` stays null and the NDR stays open. | After prepaid, ask for a slot as well. The TMS sends the link, so we do not make our own. |
| 3 | Does a second re-attempt replace the first or add another? | **Replaces.** The shipment has one `next_attempt`, holding the latest booking. The timeline keeps both `REATTEMPT_SCHEDULED` events. | A change of mind after `DONE` is a new decision with a new key, and it replaces the booking. Read the current booking from `next_attempt`, not from the timeline, and only while the status is `REATTEMPT_SCHEDULED`: after an RTO, `next_attempt` stays set (Q8). |
| 4 | Same idempotency key twice: what comes back? | `200` with the same body as the first call and the header `idempotent-replay: true`. No second timeline event. | Retries with the saved key are safe. A replay counts as confirmation only if its body matches what we sent (Q5). |
| 5 | Same key with a different payload? | **No error.** `200`, `idempotent-replay: true` and the *original* response. The new payload is silently ignored. | Never reuse a key for a new payload, because the TMS will not tell us. Our key hashes the payload and the decision number, so a new choice always gets a new key. After every write, check that the response matches what we sent. |
| 6 | What does an unserviceable pincode return? | `GET /v1/pincodes/{pincode}` is always `200` with `{pincode, valid, serviceable}`. A 5-digit pincode gives `valid: false`. `000000` gives `valid: true, serviceable: false`. `999999`, which the current script uses, also gives `serviceable: false`. **The sandbox serves a list of pincodes, not whole cities** (2026-12-26): of 59 valid pincodes we tried, 30 were not serviceable, among them 560001, 226001, 302001, 411001, 641001, 800001 and 110001, while 560034, 226010, 302017, 411014, 641018 and 800012 in the same cities were. No Madurai pincode of 15 tried was served; Madurai is not one of the feed's 10 cities. An address write with an unserviceable pincode returns `422 NOT_SERVICEABLE`, and the address is unchanged. | Do our own 6-digit check, then require `serviceable: true` before the write. Still handle `422 NOT_SERVICEABLE` by asking again. |
| 7 | What do Sunday and 4-days-ahead return? | 4 days ahead: `422 BAD_DATE`, "date must be between <today> and <today+3>". The next Sunday (5 days ahead) returns the same. Yesterday and a `DD-MM-YYYY` date return the same `BAD_DATE`. Slot `night`: `422 BAD_SLOT`. **Today morning was accepted at 17:48 IST, and again at 20:34.** On Thursday 2026-12-24, a Sunday inside the window returned `422 SUNDAY`, "No deliveries on Sunday". The window follows the **IST date**: at 21:40 UTC on the 23rd it said "between 2026-12-24 and 2026-12-27". | Check dates and slots ourselves before calling, in IST like the TMS. The TMS accepts a slot that has already passed today, so only our code stops it. If the TMS still says `SUNDAY` or `BAD_DATE`, ask for another day. |
| 8 | Are writes allowed after RTO or opt-out? | **After RTO, every write is accepted.** A re-attempt after RTO flipped the status back to `REATTEMPT_SCHEDULED`, and a second RTO set `RTO_CONFIRMED` but left `next_attempt` set. **After opt-out**, a re-attempt returns `409 OPTED_OUT`. Opt-out is **per AWB**: another shipment with the same phone stayed `opted_out: false`. | Treat a confirmed RTO as final in our code, with no writes after it. Keep opt-outs in our own table by tenant and phone, because the TMS blocks only the one AWB. |
| 9 | What does the shipment timeline contain? | A list of `{at, event, detail}`, with no idempotency key. See "Timeline events" below. | To check a lost write, read the shipment. Re-attempt and RTO: find the timeline event with our write id, which we put in the `note` or `reason`. Address: `address.line1` and `pincode` match what we sent. Prepaid: `payment_mode` is `PREPAID_PENDING`. Opt-out: `opted_out` is `true`. |
| 10 | Can `per_page` go above 50? | **No.** It is capped at 50 without an error. The response echoes `per_page: 50`. | Loading 2,000 NDRs is 40 pages, or 40 requests: at least 80 seconds at 30 a minute. |

## Timeline events

| Event | `detail` |
|---|---|
| `DELIVERY_FAILED` | The reason code, e.g. `ADDRESS_ISSUE` |
| `ADDRESS_UPDATED` | `line1` and pincode, e.g. `Flat 12, Sector 4, 400013`. No landmark. |
| `PAYMENT_LINK_SENT` | The payment link URL |
| `REATTEMPT_SCHEDULED` | `YYYY-MM-DD slot: note`, e.g. `2026-12-23 morning: test` |
| `RTO_CONFIRMED` | The `reason` we sent |
| `CUSTOMER_OPTED_OUT` | Empty |

## API shapes

- **Auth:** every call sends `Authorization: Bearer <key>`. Writes also send an `Idempotency-Key` header. Without it the TMS does not dedupe (kick-off call).
- **Writes:** `POST /v1/shipments/{awb}/...`, with the bodies the script sends and the TMS accepts:

  | Path | Body |
  |---|---|
  | `/reattempt` | `{date: "YYYY-MM-DD", slot, note}` |
  | `/address` | `{line1, landmark, city, pincode}` |
  | `/payment-mode` | `{mode: "prepaid"}` |
  | `/rto` | `{reason}` |
  | `/opt-out` | `{}` |

- **Feed:** `GET /v1/ndr?status=open|closed&page=&per_page=` returns `{data, page, per_page, total, next_page}`. `next_page` is the next page number, or null on the last page. The NDR objects have no status field. Only the query tells open from closed.
  - **Order: oldest first, and a new NDR goes at the end** (2026-12-24, fresh key). Page 1 held the first seeded NDRs. A new sandbox NDR took `total` from 2000 to 2001 and appeared first on page 41, not on page 1. So new NDRs are found by reading from the last page back, which is what the background job does. The page-1 order is not sorted by `attempted_at`.
- **When an NDR closes:** when a re-attempt is booked or an RTO is confirmed. Address-only, prepaid-only, failed and opted-out NDRs stay open, so polling must skip the ones we already handle and the customers who opted out.
- **One NDR:** `GET /v1/ndr?awb=` returns the same list shape with one row. It still finds the NDR after a re-attempt closes it (2026-12-24). Its row has a `status` field, `open` on an open NDR, which feed rows do not have.
- **Shipment:** `GET /v1/shipments/{awb}` returns `{awb, brand, status, payment_mode, cod_amount, address, next_attempt, opted_out, timeline}`. `next_attempt` is null or `{date, slot}`. `address` is `{line1, landmark, city, pincode}` and keeps the landmark we send, although the `ADDRESS_UPDATED` event leaves it out (2026-12-24).
  - Statuses seen: `NDR`, `REATTEMPT_SCHEDULED`, `RTO_CONFIRMED`.
  - Payment modes seen: `COD`, `PREPAID_PENDING`.
- **Write responses:** `200` with `{awb, status, next_attempt, address, payment_mode, payment_link, opted_out}`, without the timeline.
- **Errors:** `{"error": {"code", "message"}}`. Codes seen:

  | Status | Code | Message |
  |---|---|---|
  | 404 | `NOT_FOUND` | No such shipment |
  | 409 | `OPTED_OUT` | Customer opted out of messages |
  | 422 | `NOT_SERVICEABLE` | We do not deliver to this pincode |
  | 422 | `BAD_DATE` | date must be between <today> and <today+3> |
  | 422 | `SUNDAY` | No deliveries on Sunday |
  | 422 | `BAD_SLOT` | slot must be morning, afternoon or evening |
  | 500 | `INTERNAL` | Upstream timeout |
  | 500 | `INTERNAL` | Unexpected error (every write we tried in the 2026-12-26 outage) |

- **Sandbox tenant:** `POST /v1/sandbox/tenants {"name"}` returns `201 {tenant_id, api_key, ndr_events: 2000}`. It needs no key: a call without `Authorization` worked (2026-12-24). Each tenant has its own AWB and NDR id prefix. The seeded NDRs have `attempted_at` spread over the 5 days before the key was made, the newest about a minute before (2026-12-24). So in the sandbox about 170 seeded NDRs are always less than a day old.
- **Webhook:** `POST /v1/webhooks {"url"}` returns `200 {url}`. It accepted a plain `http://` URL without checking it (2026-12-24). The TMS docs page says it sends `ndr.created` events. We have not seen one arrive yet.
- **Sandbox NDR:** `POST /v1/sandbox/ndr {"reason_code", "language", "customer_name"}` returns `201` with a full NDR. It reuses a seeded customer's phone and address, and only the name is ours. So in tests, phone numbers repeat across shipments. In fact every NDR we created this way had the same phone number, that of one seeded customer: 17 of them, on five keys (2026-12-24). Because our opt-outs go by tenant and phone, a STOP on one of them opts out every other created NDR on that key. The seeded feed has 2,000 different numbers. Every NDR we created also had the brand `Wakefit` and a Mumbai address: 6 of 6, one for each reason, on a fresh key (2026-12-26). So a brand's own settings can be tried only on an NDR from the seeded feed, which has all 10 brands.

## Reliability

- 3 of 57 attempts returned `500 INTERNAL` "Upstream timeout", about 5%. All were GETs, and a retry worked within two tries.
- One lookup of an unknown AWB returned `500` twice, then `404`. A 5xx is not the real answer, so we retry before reading it.
- No `429` at 28 requests a minute. Normal responses carry no rate-limit headers.
- **Loading the whole feed** (a one-off load, 2026-12-23): 2,009 open and 7 closed NDRs, or the 2,000 seeded events plus 16 the enquiry made. 42 requests took 65 seconds. 5 of about 90 requests in two runs returned `500`, and each worked on the next try.
- **The background job's first walk** (2026-12-24, fresh key): all 2,000 seeded NDRs in about 2.5 minutes, in bursts of about 20 requests, because the poller leaves 10 a minute for customer writes. After that a poll with nothing new costs 2 requests. A sandbox NDR created while the app ran became a conversation 41 seconds later.
- **`429` seen:** `Retry-After: 22`, a number of seconds. It came when a second run started within a minute of the first. The limit is counted per key on the TMS side, across processes, while our limiter only knows its own process. So run one process per key (CLAUDE.md: one worker), and obey `Retry-After`, which the client does.
- **Eval smoke run** (`scripts/eval_smoke.py`, 2026-12-24): 7 conversations through the app, about 35 TMS requests on one fresh key, 15 seconds apart per case. 3 returned `500` and worked on the next try. No `429`.
- Latency: median 0.11 s, max 0.53 s. The sandbox was not slow in this run, though the brief says it can be.
- **Sandbox write outage** (2026-12-26, a Saturday). The demo button on Railway failed first, then one-off calls from a laptop failed from 15:13 to 15:36 IST. Every call we made that creates or changes data returned `500 INTERNAL` "Unexpected error". Every read worked.
  - Failed: creating a tenant (8 of 8, without a key), creating a sandbox NDR on our key (4 of 4), and a re-attempt on a seeded NDR (4 of 4, all with one `Idempotency-Key`).
  - Worked: the feed, a shipment and a pincode, all `200`. A call without a key still got `401`.
  - The failed re-attempt did not apply. The shipment stayed `NDR`, with no `next_attempt` and only `DELIVERY_FAILED` in its timeline.
  - The last writes we saw work were on 2026-12-25 (`docs/instructions.md`, section 11).
  - By 17:40 IST the same day it had recovered: a new tenant, a sandbox NDR and a re-attempt on it all worked (`201`, `201`, `200`), and the shipment showed `REATTEMPT_SCHEDULED`. We do not know when between 15:36 and 17:40 it came back.
  - On the old address every response, failed or not, carried an `x-amz-cf-id` header from CloudFront, the id to quote when reporting a failed call. The new address (2026-12-27) sends no request id header that we saw, so quote the time, the path and the AWB instead.

## Still open

- **Key scope.** Is an idempotency key unique per AWB or per tenant? Not tested.
- **Other writes after opt-out.** Only a re-attempt was tested. Address, prepaid and RTO after opt-out are unknown.
- **A write that fails with a 5xx or times out.** Seen once, in the 2026-12-26 outage: a re-attempt that got `500` four times did not apply. One case does not show that a 5xx never applies, and a write timeout is still unseen, so our code still treats both as "unknown" (CLAUDE.md).
- **Webhook delivery.** Registering works, but no event has been seen arriving, so its body and how often it drops events are unknown. We do not use it: the job polls every minute.
- **Closing during a poll.** When an NDR closes, it leaves the open feed, so the rows after it presumably move back a page. Not seen directly. The job's walk from the last page back would still read them.
