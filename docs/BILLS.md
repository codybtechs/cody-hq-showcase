# Bills from email (Finance barn)

Bills and payment confirmations that billers email to Cody's Gmail, recorded in the ledger database and shown on the
Finance barn as **Bills from email**. It answers "what's due, and did I pay it?" without opening each email.

```
cron (root, daily 07:23)  ->  tools/bills_mail.py  ->  Gmail API, read-only scope   (oauth2 + gmail.googleapis.com only)
        |  parse with config/billers.json (sender + subject + field patterns), check Gmail's sender verdict
        v  one transaction, as codyhq_app
bills  (db/migrations/005_bills.sql)   INSERT ... ON CONFLICT (gmail_message_id) DO NOTHING; UPDATE bills.paid_by
        |  read by codyhq_ro in tools/export_snapshot.py (additive "bills" key, schema stays 3)
        v
web/ledger.js  ->  "Bills from email" section, right after Cash flow
```

## Write exception (stated first, as CLAUDE.md requires)

`tools/bills_mail.py` writes, so this spec states its limits. Each one is enforced in code and in the database:

| Limit | In code | In the database |
|---|---|---|
| Writes only the `bills` table | `build_sql` names no other table (tested) | `codyhq_app` has `SELECT, INSERT` on `bills` and `UPDATE` on 3 columns |
| Never changes what a biller said | the only `UPDATE` sets `paid_by` | `UPDATE (paid_by, needs_review, review_reason)` only; amounts, dates, biller and message id are not updatable |
| Never deletes | no `DELETE` in the SQL (tested) | no `DELETE` grant anywhere (`tests/m1/test_schema_static.py`) |
| One email is one row, ever | `ON CONFLICT DO NOTHING` | `gmail_message_id text NOT NULL UNIQUE` with a hex `CHECK` |
| Reads Gmail, never changes it | only `GET` calls to `/messages`; no modify, trash, send, label or draft path (tested) | the OAuth scope is `gmail.readonly`; the tool refuses a token without it |
| Moves no money | it reads emails | `bills` is never joined into `transactions` |

Nothing here pays, schedules, approves or logs into any biller. No bank, card or biller credentials are involved.

## Why a separate table, not `transactions`

`transactions` holds only bank CSV rows. A payment confirmation email describes money that will also appear on a statement, so
putting it in `transactions` would count it twice. `bills` is a record of what billers *said*, kept beside the ledger.

## What is stored, and what is not

Stored per email: biller slug (e.g. `example_electric`), `bill` or `payment`, amount and minimum in cents, due date, the date
from the email, the Gmail message id, and a review flag with a short fixed reason. **No email text, subject, sender address,
account number or link is stored**, logged or printed by the cron run. `--dry-run` prints the parsed rows (amounts and dates
only) to the terminal that ran it.

## Which emails

`config/billers.json` (committed, non-secret). A rule matches only when the sender address is *exactly* the configured one,
the subject matches, and the body contains the `require` text if one is set. Current rules:

| Biller | Bills | Payments |
|---|---|---|
| `example_electric` | "Bill Ready": amount due, due date | "Payment Posted": amount, applied date |
| `rewards_card` | "Your <Month> <Year> statement is ready" with a statement balance: balance, minimum, due date (year inferred) | "Thank you for your payment": amount, email date |
| `card_co` | "You have a new statement online": balance, minimum, due date | "We've received your payment": amount, posted date ("Your Scheduled Payment" is ignored: not yet paid) |
| `home_loan` | "Your new monthly statement is ready": no amount in the email, always flagged for review | none seen (autopay) |
| `auto_insurer` | none seen | "Thank you for your payment.": amount, date |
| `township_tax` | none | the card processor receipt naming Example Township: total incl. fees, transaction date |
| `trash_service` | none | Authorize.net receipt whose merchant is Example Disposal And Recycling and whose type is Purchase (other merchants and refunds are ignored): total, transaction date |
| `web_host` | none | "Your ExampleHost Invoice ... Is Available" or "... Has Arrived" that says the amount will be debited (autopay; ExampleHost sends no separate payment email, so the invoice is recorded as the payment): invoice amount, invoice date. An invoice without the autopay line is ignored |
| `phone_co` | none (the monthly invoice email has no amount) | "Example Telephone eBill Payment": amount, payment date |
| `gas_co` | none | "Your energy bill is ready." for an AutoPay customer: recorded as the payment on its due date, since the bank withdrawal sends no email. A bill without the autopay line is ignored |

A matched email with a missing amount or due date is **kept and flagged** ("check this one"), never silently dropped. An amount
over $100,000, a minimum above the balance, or a date more than 45 days from when the email was sent is flagged too.

Adding a biller is a config change plus a synthetic test in `tests/bills/test_bills_mail.py`.

## Phishing guard

An email counts only if **Gmail's own** `Authentication-Results` header (the one from `mx.google.com`) shows DMARC pass for the
sender's domain, or DKIM pass signed by that domain. A look-alike domain never matches a rule (exact address match), and a
spoofed "From" fails the check. Failed emails are counted (`unverified=N` in the log), **never stored**, and raise one warn row
in the mailbox: "Bills mail: skipped email that failed sender checks". Treat those emails as possible phishing.

## Paid or not

After each import, a bill without a payment is linked (`paid_by`) to the first payment from the same biller dated on or after
the bill email and no later than 10 days past the due date, that is at least the minimum due (or the balance when there is no
minimum). The page shows **paid** when that payment covers the balance and **minimum paid** when it covers only the minimum. A
$0.00 statement shows **nothing due** and is never linked. A bill with no matching payment shows **due**, or **overdue** once its due date has passed. Billers that only email statements
(Example Home Loans today) will show **due** until a payment email exists; that is a gap in the email, not a missed bill.
One payment never marks two bills paid: a payment already linked to a bill is skipped, and when two bills in the same
import could take the same payment, the older bill (by email date, then id) gets it and the newer one picks up its own payment on a
later run.
A wrong link is corrected with one `UPDATE bills SET paid_by = ...`; nothing is lost.

## What leaves the box

Only calls to Google: `oauth2.googleapis.com` (refresh the access token) and `gmail.googleapis.com` (list and read the
configured senders' messages). The search query contains the sender addresses from `config/billers.json` and `newer_than:Nd`.
The User-Agent is the fixed `codyhq-bills/1`. Message reads are paced (one every 0.2 s, so a 60-day run can take a couple of minutes), and a Gmail rate-limit answer (HTTP 429, or 403 `rateLimitExceeded`) is retried after 2, 4, 8, 16 and 32 seconds before the run fails. Nothing is sent to a model, n8n or any other service. A failed request is reported as
`Google request failed at <step> (HTTP 403, <status>, <reason>)`, where step is `token`, `gmail list` or `gmail read`. Only
Google's `error.status` and `error.errors[0].reason` are taken from the response body, and each only if it is a plain word
(`^[A-Za-z][A-Za-z0-9_]{0,39}$`); anything else is dropped. Message text, URLs, tokens and email content are never printed.

## Setup (once, on the VPS)

1. **Google Cloud OAuth client.** In a Google Cloud project Cody owns: enable the Gmail API; create an OAuth client of type
   *Desktop app*; on the consent screen add the scope `.../auth/gmail.readonly`. Set the app's publishing status to
   **In production** (an app left in *Testing* gets refresh tokens that expire after 7 days). Google will show an
   "unverified app" screen at consent; for a personal app used only by its owner that is expected.
2. **Secrets file** (never in the repo; `secrets/` is gitignored):
   ```
   sudo install -d -m 700 /opt/codyhq/secrets
   sudo install -m 600 /dev/null /opt/codyhq/secrets/gmail.env
   sudoedit /opt/codyhq/secrets/gmail.env      # add GMAIL_CLIENT_ID=... and GMAIL_CLIENT_SECRET=... from step 1
   ```
   The tool refuses to run if the file is readable by anyone but its owner.
3. **Consent.** The VPS has no browser, so forward the port from Cody's own computer, then run the auth step:
   ```
   ssh -L 8765:127.0.0.1:8765 <vps>                                    # on Cody's computer
   cd /opt/codyhq && sudo python3 -I -B tools/bills_mail.py --auth     # on the VPS
   ```
   Open the printed URL on Cody's computer, sign in to Gmail, allow read-only access. The tool writes
   `GMAIL_REFRESH_TOKEN` into the secrets file (mode 600) and never prints it. To revoke later: Google Account, Security,
   Third-party access.
4. **Migrate**, then try it without writing:
   ```
   cd /opt/codyhq && db/migrate.sh apply
   sudo python3 -I -B tools/bills_mail.py --dry-run --days 60
   ```
5. **Backfill once** (a separate decision from turning on the daily run): `sudo python3 -I -B tools/bills_mail.py --days 60`
6. **Daily cron**, `/etc/cron.d/codyhq-bills`:
   ```
   23 7 * * * root cd /opt/codyhq && /usr/bin/python3 -I -B tools/bills_mail.py >> /var/log/codyhq-bills.log 2>&1
   ```
   It reads the last 3 days, so a missed day or two is caught on the next run.

Deploy order matters: apply `005_bills.sql` **before** the next ledger export runs with the new `export_snapshot.py`, or that
export fails (it reads `bills`) and posts its usual "Ledger snapshot export failed" warning until the migration is in.

## Mailbox rows (source `bills`, link `#ledgerSection`)

- info "New bills and payments from email": when a run stored at least one new row. Counts only, no amounts.
- warn "Bills mail: skipped email that failed sender checks": see Phishing guard.
- warn "Bills mail import failed" / "Bills mail import refused to run": Gmail, database, config or secrets-file problem. Run
  `tools/bills_mail.py --dry-run` to see the reason.

## Tests

```
python3 -I -B tests/bills/test_bills_mail.py     # synthetic Gmail messages, fake psql runner, no network
python3 -I -B tests/m1/test_schema_static.py     # grants, immutable columns, unique message id
python3 -I -B tests/m1/test_snapshot.py          # the additive "bills" key and the page section
```
