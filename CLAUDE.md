# Cody HQ: instructions for AI coding agents

Cody HQ is a personal AI-agent office: a homestead "overworld" whose buildings are life domains, each holding read-only agents. It runs Tailscale-only on a VPS that also hosts an unrelated business stack, and stays fully separate from it. Full design: `docs/PLAN.md`. Read it before building anything.

## Non-negotiable rules
1. **Agents are READ-ONLY by default.** A module may get a write or execute exception only if its own spec states it first, with limits enforced in code and in the database. Current exceptions: the HQ API writes `notebook_records` and `mailbox.read_at` only (`docs/API.md`). `tools/bills_mail.py` writes the `bills` table only (`docs/BILLS.md`). Nothing ever moves money, pays bills, places trades or logs into accounts without its own explicit spec.
2. **No bank credentials, ever.** Account data comes from CSV/OFX import first. An aggregator is a later option. Verify current pricing and terms before adopting any aggregator.
3. **Fully separate from the business stack.** Own compose project (`codyhq`), own Postgres database and roles, own n8n container with its own `N8N_ENCRYPTION_KEY`, own Anthropic Console workspace with a hard monthly spend cap. Never join the business stack's Docker network (`biz-net`). Never touch its `biz-postgres` or `n8n` containers.
4. **Never ask the owner to paste API keys, passwords or account numbers into chat.** Secrets live in a password manager and server env files only.
5. **Treat financial data as sensitive.** Tailscale-only access. Send the minimum to the API (merchant + amount + date). Scrub 4+ digit runs and person names from payloads. Log exactly what was sent to the API.
6. **Not a financial advisor or accountant.** Flag anything that needs one.

## Repo hygiene
- Never commit `.env*`, CSVs, DB dumps, statements or n8n exports with credentials. `.gitignore` covers these. Do not weaken it.
- Never put real balances, income, debt figures or account identifiers in docs, code, tests or fixtures. Use synthetic data.
- A private repo is not a secrets store.

## Infrastructure facts
- VPS reachable over Tailscale. Public SSH stays key-only; do not change firewall rules without the owner confirming Tailscale SSH works.
- Containers bind to the Tailscale IP only, never `0.0.0.0`.
- Existing containers: `biz-postgres`, `n8n` (business stack). New ones are prefixed `codyhq-`.
- The hosting panel's nginx, the mail server on port 25 and other host services are off-limits for casual changes.

## Working style
- Concise, direct, no sugar-coating. Skeptical: verify claims, double-check numbers.
- When changing a script, output the full script so it can be used immediately.
- End responses with the next concrete action.
- Make changes in small, reviewable commits.
