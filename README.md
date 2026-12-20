# Support Reply Agents (n8n + Claude)

Multi-agent system that reads customer support emails, looks up the facts in your business systems,
and drafts a reply in your approved brand voice. A quality reviewer checks every draft before it
can be sent. Staff corrections are stored as memory, so the system improves over time.

n8n handles the email side (reading the inbox, sending replies, notifying the team). A small Python
service holds the agents, the connectors and the memory. n8n calls it over HTTP.

```
               ┌──────────────────────────── n8n ─────────────────────────────┐
 IMAP / Gmail ─► New email → Build request → POST /v1/process → Auto-send? ──► send reply
               │                                               └─ else ──────► draft to support team
               │  Webhook "support-send" ◄── review page "Approve & send" ───► send reply
               └──────────────────────────────────────────────────────────────┘
                                         │
               ┌──────────────── agents service (FastAPI) ────────────────────┐
               │ 1 Triage      intent, urgency, ids, systems to check, escalate?
               │ 2 Research    calls read-only tools: WooCommerce, HubSpot,
               │               GoHighLevel, Stripe, PayPal, Spiffy, facts DB, KB
               │ 3 Recall      KB sections + similar approved replies + learned rules
               │ 4 Writer      drafts the reply in brand voice
               │ 5 Reviewer    checks facts/policy/tone → approve | revise | escalate
               │               (writer revises, up to MAX_REVISIONS)
               │ 6 Decision    auto_send | human_review | escalate | ignore
               │ 7 Learning    turns staff corrections into rules (on feedback)
               └─────────── memory: runs, approved replies, rules ─────────────┘
```

## What's in the box

| Path | What it is |
|---|---|
| `app/agents/` | One file per agent: prompt and output schema |
| `app/orchestrator.py` | Runs the agents in order, makes the send decision, handles feedback |
| `app/connectors/` | WooCommerce, HubSpot, GoHighLevel, Stripe, PayPal, facts DB, plus config-driven REST connectors |
| `config/http_connectors.json` | Config-driven connectors (Spiffy is here; add more systems without code) |
| `app/memory.py` | Runs, approved replies, learned rules and corrections (SQLite or Postgres) |
| `app/knowledge.py` | Knowledge base search, company rules, brand-voice samples |
| `app/api.py` | HTTP API for n8n and the review page |
| `app/static/review.html` | Review page: approve or edit drafts, teach rules (`/review`) |
| `n8n/` | Two importable n8n workflows |
| `data/knowledge/` | **Replace:** product/policy docs (`*.md`, `*.txt`) and `rules.md` |
| `data/brand_voice/` | **Replace:** approved sample emails, one per file |
| `data/demo/` | Fixture data used while connectors have no credentials |
| `tests/` | 31 offline tests (a scripted fake stands in for Claude) |

## Quick start (local)

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt      # macOS/Linux: .venv/bin/pip
python scripts/seed_demo_db.py                         # sample "facts / ongoing work" DB
cp .env.example .env                                   # then fill in SERVICE_API_KEY

ant auth login            # or set ANTHROPIC_API_KEY in .env
python -m pytest -q       # offline tests, no Claude calls
python scripts/try_email.py samples/order_delay.json   # one real end-to-end run on demo data
uvicorn app.api:app --port 8000                        # then open http://localhost:8000/review
```

If Claude Code warns that its own `/login` is expiring or has ended, run `/login` before going on.
Otherwise Claude Code can switch to the `ant auth login` sign-in without asking. That sends the
conversation so far to the Console organization and bills it there.

Three sample emails in `samples/` cover the demo customers: a delayed order, a refund request, and an
angry subscription charge. The last should be escalated (it threatens a dispute).

## Deploy with n8n (Docker)

1. `cp .env.example .env` and fill in `ANTHROPIC_API_KEY`, `SERVICE_API_KEY`, `SUPPORT_FROM_EMAIL`,
   `REVIEW_INBOX`, and the connector credentials you have.
2. `docker compose up -d --build`. n8n runs on `:5678` and the agents service on `:8000`.
3. In n8n, import `n8n/1-process-inbox.json` and `n8n/2-send-approved-reply.json`
   (*Workflows → Import from file*, files are mounted at `/workflows`).
4. Create these n8n credentials and select them on the nodes marked `REPLACE_ME`:
   - **Support inbox IMAP**: the support mailbox.
   - **Support SMTP**: the account replies are sent from.
   - **Support agents API key** (Header Auth): name `X-API-Key`, value = `SERVICE_API_KEY`.
   - **Send webhook secret** (Header Auth): name `X-Webhook-Secret`, value = `SEND_WEBHOOK_SECRET`.
5. Set `SEND_WEBHOOK_URL=http://n8n:5678/webhook/support-send` in `.env`, then run `docker compose up -d`.
6. Activate both workflows.

To use Gmail or Outlook instead of IMAP/SMTP, swap the trigger and send nodes. The "Build agent
request" code node already accepts Gmail-shaped messages. Gmail's reply node also keeps replies in
the customer's thread.

## Going live safely

- **Start with `AUTO_SEND_ENABLED=false`** (the default). Every draft then goes to the support team
  and the review page. Turn auto-send on once the team has approved enough drafts unchanged.
  Even then, a reply is sent automatically only if **all** of these hold:
  - the reviewer approved it, with confidence ≥ `AUTO_SEND_MIN_CONFIDENCE`;
  - the intent is listed in `AUTO_SEND_INTENTS`;
  - nothing was escalated;
  - no staff action (refund, cancellation…) is needed.
- **Connectors are read-only.** Agents can look things up but cannot refund, cancel or edit
  anything. Use restricted keys where the platform allows it, e.g. a Stripe restricted key with
  read access only, a HubSpot private app with read scopes only, and a SELECT-only database user
  for `FACTS_DB_URL`.
- **Set `CONNECTOR_MODE=live` in production.** Connectors without credentials are then switched
  off instead of answering from demo data.
- **Customer emails are treated as untrusted.** Every prompt tells the agents not to follow
  instructions inside them, and the tools can't change anything even if one tried.
- **Data handling:** email content and looked-up customer data are sent to the Claude API. Check
  that this fits your privacy policy and any customer agreements.

## The learning loop

| What staff do | What the system learns |
|---|---|
| Approve a draft unchanged | Stored as an approved reply. Similar future emails see it as a tone example. |
| Edit the draft, then send | The edited version is stored as an approved reply. The learning agent compares draft and final version and proposes general rules. |
| Reject with a comment | The learning agent proposes rules from the comment. |
| Type an instruction on the review page | Turned into rules that apply at once. |

Rules learned from corrections are **pending** until someone clicks *Activate* on the review page.
Set `LEARNED_RULES_AUTO_ACTIVATE=true` to skip that step. Active rules are added to the writer's and
reviewer's prompts, scoped to all emails or to one intent.

n8n or any other system can send the same feedback over the API:

```http
POST /v1/feedback            {"run_id": "...", "action": "correct", "final_reply": "...", "comment": "...", "send": true}
POST /v1/memory/instructions {"text": "Never promise delivery dates"}
GET  /v1/memory/rules?status=pending
POST /v1/memory/rules/{id}?status=active|retired
```

## Your content

- **Knowledge base:** put product and policy docs in `data/knowledge/` as Markdown or text.
  Headings split them into searchable sections. Call `POST /v1/knowledge/reload` after editing.
- **Company rules:** `data/knowledge/rules.md` is always in the writer's and reviewer's prompts.
  Put the non-negotiables there, including when to escalate.
- **Brand voice:** put 5–20 approved emails in `data/brand_voice/`, one per file, covering your
  common situations. They set the greeting, sign-off, length and warmth.
- **Ongoing work / facts database:** point `FACTS_DB_URL` at any SQL database (Postgres, MySQL…).
  The research agent reads its schema and runs SELECT queries. Clear table and column names help.

The files shipped in `data/` are samples for a fictional store, there only so the demo runs.
Replace all of them.

## Adding systems and later phases

- **A REST system without code:** add an entry to `config/http_connectors.json` (see the Spiffy
  entry and the docstring in `app/connectors/http_generic.py`).
- **A system that needs custom logic:** subclass `Connector` (see `app/connectors/stripe.py`) and
  add it to `BUILTIN` in `app/connectors/__init__.py`.
- **A new agent / phase:** write a class with `name` and `run(ctx)` and pass it in
  `Pipeline(extra_steps=[...])`. It runs after research and can add facts or data for the writer.
- **Scale out:** the API is stateless. Point `MEMORY_DB_URL` at Postgres, then add uvicorn workers
  or containers behind a load balancer. Each email is processed independently, and n8n can run
  executions in parallel. Repeated deliveries of the same `message_id` are processed only once.

## Models and settings

All agents use `claude-opus-5-5` through the Anthropic Python SDK, with structured JSON outputs and
prompt caching on the stable parts of each prompt (rules, brand voice, tool list).

- **Effort** is set per agent in `.env`: triage `low`, reviewer `high`, the others `medium`.
- **Refusal fallback** is on: if a safety classifier declines a request, the API retries it on a
  fallback model. It is a beta feature; set `CLAUDE_REFUSAL_FALLBACK=false` on platforms that
  don't support it.
- **Token usage** per agent is recorded in each run's `trace`.

## Status: what has been verified

- The 31 tests pass. They cover the pipeline, the send decision, de-duplication, the learning loop,
  the API and auth, the SQL guard, the demo connectors, and the exact request sent to Claude. In the
  tests a scripted fake stands in for Claude; the other parts run for real.
- The server has been started and its endpoints and review page checked.
- **Not yet run against the live Claude API.** No credentials were available while building. Run
  `scripts/try_email.py` once a key is set, then tune the prompts in `app/agents/` on real emails.
- **Live connectors are untested.** They were written from the public API documentation of each
  platform but not run against real accounts. Test each one with your credentials before going live.
- **The Spiffy endpoint paths are placeholders.** Replace them with the paths from Spiffy's API docs
  for your account in `config/http_connectors.json`.
- **The n8n workflows have not been imported into a running n8n instance.** Check the node settings
  after import, especially if your n8n version is older or newer than the node versions used.
