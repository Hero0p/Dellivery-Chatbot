# AI Usage Log

**Development period:** 22–27 December 2026  
**Primary development assistant:** Claude Code  
**Product LLM:** Google Gemini

## 1. AI tools and responsibilities

- **Claude Code:** Used for repository analysis, implementation, debugging, test development, evaluation and technical documentation. Development was directed through approximately 60 prompts.
- **Gemini:** Used within the application for structured customer-message extraction and browser-based voice interaction. It was not used to generate the application's source code.

Claude Code generated most of the implementation, while I retained responsibility for architecture, technical direction, review, deployment and final acceptance.

## 2. Engineering ownership

Before implementation, I established explicit instructions in `@CLAUDE.md`, covering:

- Project architecture and coding conventions.
- LLM boundaries: extraction only, with application-controlled decisions.
- Explicit customer confirmation before TMS writes.
- Idempotent operations and prevention of duplicate bookings.
- PII masking across LLM prompts and application logs.
- STOP handling, refusal and escalation rules.
- Repository ownership and restrictions on Git operations.

I also created `@docs/plan.md`, defining implementation phases, dependencies and a clear "Done when" checklist for each phase.

My responsibilities included:

- Directing development phase by phase and requiring adherence to the agreed plan.
- Personally reviewing every AI-generated code change before committing or pushing.
- Understanding the codebase, architecture, database models, agent workflows, integrations and critical execution paths.
- Managing all Git commits and pushes myself.
- Configuring Railway, PostgreSQL and external API credentials.
- Testing the live application and providing screenshots and reproducible cases when corrections were needed.
- Making final decisions on scope, architecture, safety and product behaviour.
- Drawing the system by hand: the [workflow](images/Screenshot_2026-12-27-15-01-20-409_com.miui.creation-edit.jpg) and the [path of one customer message](images/Screenshot_2026-12-27-15-19-20-656_com.miui.creation.jpg). Both sketches are in the README and `ARCHITECTURE.md`.

## 3. Representative development prompts

The following are consolidated examples of the engineering instructions used during development, not verbatim transcripts.

| Area | Representative instructions |
|---|---|
| **Repository discovery** | "Read `@CLAUDE.md`, `@docs/plan.md` and the complete client brief. Inspect the existing repository before making changes. Establish the current architecture, identify gaps against the requirements and report a proposed implementation sequence. Do not modify files until the current phase and its acceptance criteria are clear." |
| **Architecture and planning** | "Implement the current phase strictly according to `@docs/plan.md`. Reuse existing components and established patterns. Keep changes within the phase scope, avoid speculative abstractions and update the relevant documentation. Verify the phase's 'Done when' conditions before proceeding." |
| **TMS integration** | "Inspect `@backend/tms/` and `@backend/` before modifying the integration. Implement bounded retries, exponential backoff, jitter, rate limiting, pagination and persistent idempotency keys. Pay particular attention to writes that succeed remotely but lose their response. Add failure-injection tests and preserve existing interfaces." |
| **Agent and safety architecture** | "Review `@CLAUDE.md`, `@backend/agent/` and the conversation state implementation. Keep Gemini limited to structured extraction from masked customer messages. All validation, state transitions, confirmation requirements and TMS actions must remain application-controlled. Do not introduce an alternative decision path." |
| **Conversation quality** | "Analyse the failed conversation traces and the corresponding implementation in `@backend/`. Identify the actual state-transition error before changing behaviour. Preserve actionable customer intent, avoid repetitive clarification and introduce human handover only under the agreed conditions. Add regression tests for each reproduced failure." |
| **Evaluation** | "Review `@backend/evaluation/`, `@tests/` and the client conversation dataset. Extend the existing evaluation harness rather than creating a parallel implementation. Measure outcome correctness and actual TMS state, including duplicate writes, unsupported promises and missing confirmations. Document limitations separately from successful results." |
| **Operations console** | "Inspect `@frontend/` and the existing API contracts before implementing the operations interface. Follow the current backend architecture and reuse existing components. Implement shipment filtering, conversation inspection, human takeover and operational metrics without introducing unnecessary infrastructure." |
| **Deployment and debugging** | "Inspect the relevant configuration, startup files and Railway environment requirements. Reproduce the reported failure, identify its root cause and implement the smallest compatible correction. Verify application startup, database connectivity and evaluation endpoints. Never expose credentials in logs or source files." |
| **Voice integration** | "Evaluate the voice implementation against the existing agent architecture and the bonus requirements. Integrate Gemini Live without creating a separate booking or write-back path. All voice function calls must pass through the existing state machine, validation and explicit confirmation safeguards." |
| **Final hardening** | "Review the entire implementation against `@CLAUDE.md`, `@docs/plan.md` and the client evaluation checklist. Remove unused functionality without changing required behaviour. Run the complete test suite, evaluation harness and frontend build. Report failures and unverified integrations honestly; do not mark the phase complete based on assumptions." |

## 4. Key engineering decisions and corrections

| Date | Decision or correction | Reason |
|---|---|---|
| 23 Dec | Rebuilt Git history after Claude Code committed without permission. | Restore clean history and maintain repository ownership. |
| 25 Dec | Removed unnecessary webhook and loader functionality. | Keep the implementation aligned with the assignment scope. |
| 25 Dec | Investigated missing Gemini calls and corrected Railway configuration. | Distinguish application routing problems from deployment configuration issues. |
| 26 Dec | Introduced pending-write handling for sandbox failures. | Prevent lost operations and false booking confirmations. |
| 26 Dec | Corrected premature conversation termination for rude but actionable customers. | Preserve valid delivery intent regardless of customer tone. |
| 27 Dec | Added explicit human-handover conditions. | Avoid repeated, ineffective automated clarification. |
| 27 Dec | Implemented browser voice interaction through Gemini Live. | Deliver the voice bonus without another telephony provider. |
| 27 Dec | Removed unnecessary ops console authentication. | Match the sandbox-only submission requirements. |

Other corrections included simplifying an oversized diagnostic script, improving address parsing and introducing application-level chat rate limiting. Changes were reviewed and accompanied by regression tests where applicable.

## 5. Validation and verification

AI-generated code was not accepted solely on the basis of successful generation or compilation.

**Automated testing**
- 557 pytest tests.
- Fake TMS covering HTTP 500, HTTP 429, timeouts and successful writes with lost responses.
- Tests for idempotency, conversation state, safety and recovery.
- GitHub Actions runs the Python tests and React production build on pushes.

**Conversation evaluation**
- 300 client-provided sample conversations.
- 78 additional hard cases.
- Evaluations with Gemini enabled and disabled.
- Verification of actual outcomes and TMS state rather than response text alone.

**Manual and deployment verification**
- Tested the deployed application and evaluation endpoints against the real sandbox.
- Performed hard-restart recovery tests during active conversations.
- Reviewed logs for phone numbers, addresses and credentials: zero matches.
- Reviewed all 15 commits for accidental credentials and client data.
- Verified fresh setup using the repository documentation.

Evaluation results and their respective limitations are documented in the README.

## 6. Development timeline

| Date | Engineering activity |
|---|---|
| 22 Dec | Repository discovery, development constraints, architecture and phased implementation plan. |
| 23 Dec | Discovery documentation, repository cleanup and scope refinement. |
| 23–24 Dec | Database, TMS integration, safety mechanisms, conversation workflows and evaluation endpoints. |
| 24 Dec | Railway deployment and initial integration verification. |
| 25 Dec | Codebase simplification, customer chat and operations console. |
| 26 Dec | Sandbox resilience, conversation corrections and evaluation hardening. |
| 27 Dec | Human handover, Gemini Live voice integration, hand-drawn system sketches, final review and submission documentation. |

## 7. Accountability and final ownership

Claude Code substantially accelerated implementation, but the engineering direction and acceptance of the deliverable remained mine.

I established the development constraints, defined the implementation plan, directed the agent to work within the existing architecture and reviewed its output throughout development.

**Every AI-generated code change was personally reviewed by me before any commit or push.** I understand the resulting codebase, including its architecture, data flow, conversation state machine, TMS integration, persistence and safety mechanisms.

The final implementation was therefore an AI-assisted engineering effort, with human ownership of technical decisions, code review, validation and delivery.