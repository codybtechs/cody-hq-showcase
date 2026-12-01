# Cody HQ: design plan

Status: design locked enough to write the Claude Code build prompt. Build prompt not yet written. Update this file as decisions change.

## 1. What it is
A personal "life HQ": a Stardew-style homestead overworld where each building is a domain of Cody's life and each room holds a read-only agent. Sibling to a separate business HQ, but separate in data, credentials and spend. Long-term, a shared core (schema, n8n patterns, board engine) is extracted and both HQs become "skins" of it. Plan for it, but do not refactor the business HQ first.

## 2. Rules (see CLAUDE.md for the short form)
Read-only agents. No credentials. Separate DB/n8n/Anthropic workspace. No secrets in chat. Minimal data to the API. Not financial advice.

## 3. World model
- **Overworld** (flat, top-down, Stardew-style): the homestead. Day/night, weather, chimney smoke, a cat, mailbox.
- **Building** = a domain. Maps to `departments` plus sprite and map position.
- **Room** = one agent's workspace. Maps to `agents` plus room position. Interiors are **isometric**, reusing the business HQ's isometric room engine where possible (read it first, propose the split before changing anything).
- Building boundaries are data boundaries: separate prompts and data scopes. Cross-building data flows only through explicit, whitelisted, aggregate-only links.
- The overworld renderer sits behind a swappable `project(x, y, z)` interface so it can become isometric later without touching map data.
- Map data (tile positions, footprints, door points) is authored in Tiled (JSON), not hard-coded.
- **Entering a building:** camera eases toward the door, black closes in until only a circle over the door remains, scene swaps while black, iris opens at the interior's entry point. Exit reverses. `prefers-reduced-motion` gets a crossfade.
- **Zoom/pan:** wheel and pinch zoom, drag pan, bounded camera. Semantic zoom (labels far, detail near). Pixel art needs nearest-neighbor and integer zoom steps.
- The overworld is driven by a `homestead_features` table (type, size, date added, status built/planned). Planned items show as staked dashed plots. Unexplored future land is fogged. No XP, streaks or goal-babysitting here.

## 4. Buildings and rooms
Phase 1 (live):
- **Farmhouse:** Cody's desk and the mailbox (aggregates every notification).
- **Finance barn:** Ledger room (CSV import, categorization, review).

Next:
- **Kitchen:** family cookbook reader plus a cookbook agent (SQL ingredient match first, model suggestions labeled; no maintained pantry inventory; canning advice only from tested USDA-type sources).
- **Greenhouse:** gardening agent (crop, variety, bed, planting, harvest, yield, notes; NWS frost alerts; rotation reminders; photo ID labeled as a guess, defer to MSU Extension).
- **Deer blind:** hunting agent (sit logs; NWS wind/temp/pressure via a host-side snapshot collector, `docs/WEATHER.md`; sunrise/sunset/moon computed locally; links to Michigan DNR for rules, never states season dates).

Later: Garage and house binder, Workshop (rod building), Tower (network/home projects), Gym (food and workouts), Market stall (read-only trading views), Silo (self-sufficiency gauge), Budget Office, Debt Desk, Vault (net worth). Everything not yet built is a dark manifest entry.

The business HQ is never a building. At most a signpost link.

## 5. Finance (Phase 1 scope)
- CSV import first. SimpleFIN Bridge optional later (verify pricing). Plaid not planned.
- Ledger: import CSV, dedupe by hash, owner field (cody/partner/joint), rules-first categorizer, then a cheap model via nightly batch for the rest, review loop that writes `merchant_rules`.
- Payload scrub before any API call: merchant + amount + date only; strip 4+ digit runs and person names.
- Business expenses paid from personal accounts get an `business-review` tag for the CPA. Never mixed into personal totals.
- Later: budget vs actual, debt payoff scenarios, net worth milestones, read-only trading views. Bot keys never enter Cody HQ.

## 6. Platform hooks (put in the first build)
- Building manifest config (buildings, rooms, agents, links, visibility).
- Mailbox inbox for all notifications.
- Payload audit log (exactly what was sent to the API).
- Per-agent budgets, per-building kill switch, global off switch.
- DB-level read-only roles for agents.
- Mobile-first PWA, reachable over Tailscale on PC and phone.
- Push alerts via a self-hosted channel (ntfy) fired from n8n.
- Per-building visibility roles (a partner later; private buildings hidden).
- Privacy blur on dollar amounts.
- Monthly restore drill, encrypted backups (age/GPG).
- Animations pause when the tab is hidden; reduced motion respected.
- XP is an optional module: on for the business HQ, off for Cody HQ.
- Deferred: weekly digest email.

## 7. Handyman (error avatar)
Central n8n Error Trigger workflow writes to an `incidents` table (agent, task, error class, timestamp, repeat count, fingerprint dedupe). Covers API failures, parse errors, batch/collector failures, spend-cap hits, failed backups. Rule-based triage first; cheap model only for novel errors. Critical-only push/email (backup failed, spend cap hit, repeated failures); everything else waits in the mailbox flagged red. Scrub payloads and secrets before storing. Reports and recommends, never auto-fixes (a retry button only). Red lantern on the affected building. An out-of-band VPS timer checks health and emails via the existing alerts path, since n8n cannot report its own outage.

## 8. Notebook room type
Generic room: collections defined in the building manifest, stored in Postgres as JSONB with tsvector full-text search. An intake agent turns messy text into a draft record (approved in the draft viewer). An ask agent answers only from retrieved records, cites them, and says "not in your notes." pgvector deferred.

## 9. Tech stack
- Vite + React + TypeScript app shell.
- PixiJS inside React for map rendering. Tiled for map authoring.
- Small API service in front of Postgres; the browser never touches the DB or n8n.
  - Status: built for the notebook (branch api-notebook): `api/`, container `codyhq-api` on `codyhq-net` only, nginx `/api/`, own database role `codyhq_api`, no external calls. A deliberate write exception limited to `notebook_records`, `notebook_audit` and `mailbox.read_at`. See `docs/API.md`. Everything else the UI reads is still an exported snapshot.
- Live status via ~30s polling or SSE.
- Postgres 16 (own container), n8n (own container), both bound to the Tailscale IP.
- Art: free/open assets only (Kenney CC0 first; check each OpenGameArt/itch.io license; avoid NonCommercial). Keep an `ASSETS.md` logging every asset and license. MVP may use code-drawn vector art for consistency and zoom quality; art is swappable per building because map data is art-agnostic.

## 10. Phases
- **Phase 0: isolation.** Tailscale on VPS/PC/phone (done), compose project `codyhq`, own Postgres with app and read-only roles, second n8n with its own encryption key, Tailscale-only binding, encrypted backups, new Anthropic workspace with a low hard monthly cap.
- **Phase 1: Ledger.** CSV import, categorizer, review loop, mailbox, Farmhouse + Finance barn on the board.
- **Phase 2:** Budget Office, Debt Desk, Vault.
- **Phase 3:** Kitchen, Greenhouse, Deer blind, notebook rooms.
- **Phase 4:** remaining buildings, trading views, SimpleFIN if wanted.
- **Phase 5:** shared-core extraction (`core/` + `skins/codyhq/`).

## 11. Open items
- Verify before build: USDA FoodData Central terms, art pack licenses.
- Owner to supply: the cat's coat colors, recipes for the cookbook, `homestead_features` (have now vs want).
- Decide: Handyman tool shed vs by the mailbox.
- Deferred: weekly digest email, isometric overworld, pgvector.
