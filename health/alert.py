#!/usr/bin/env python3
"""Send one alert email via the mail settings in /opt/codyhq/.env.

Usage: alert.py "<subject>" < body.txt
Parses .env itself (no shell sourcing). STARTTLS with certificate verification.
Prints exactly one line: "ACCEPTED" or "FAILED <reason>". Never prints credentials,
addresses or server error text.

Every message gets its own Date, a unique Message-ID generated here (never left to the
mail server), Auto-Submitted, and a per-alert id in the body, so two alerts sent in the
same second can never be treated as duplicates.
"""
import smtplib
import ssl
import sys
import uuid
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

ENV_PATH = "/opt/codyhq/.env"
REQUIRED = ("MAIL_HOST", "MAIL_PORT", "MAIL_USER", "MAIL_PASSWORD", "ALERT_TO")
SUBJECT_PREFIX = "[Cody HQ] "  # stable prefix: filter on this in the mail client


def load_env(path):
    env = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            env[key.strip()] = value
    return env


def build_message(sender, recipient, subject, body):
    """Build one alert message. Pure function (no I/O) so it can be unit-tested."""
    alert_id = uuid.uuid4().hex[:12]
    msg = EmailMessage()
    msg["Subject"] = SUBJECT_PREFIX + subject
    msg["From"] = sender
    msg["To"] = recipient
    msg["Date"] = formatdate(localtime=False, usegmt=True)
    msg["Message-ID"] = make_msgid(idstring=uuid.uuid4().hex, domain=sender.rsplit("@", 1)[1])
    msg["Auto-Submitted"] = "auto-generated"
    msg["X-Auto-Response-Suppress"] = "All"
    msg.set_content("%s\n\n-- \nCody HQ alert id: %s\n" % (body.rstrip("\n"), alert_id))
    return msg


def main():
    subject = sys.argv[1] if len(sys.argv) > 1 else "alert"
    body = sys.stdin.read()
    try:
        env = load_env(ENV_PATH)
    except OSError:
        print("FAILED cannot-read-env")
        return 2
    if any(not env.get(k) or env[k] == "CHANGE_ME" for k in REQUIRED):
        print("FAILED mail-config-incomplete")
        return 2

    sender = env["MAIL_USER"] if "@" in env["MAIL_USER"] else env.get("ALERT_FROM", "")
    if "@" not in sender:
        print("FAILED no-valid-from-address")
        return 2

    msg = build_message(sender, env["ALERT_TO"], subject, body)

    try:
        with smtplib.SMTP(env["MAIL_HOST"], int(env["MAIL_PORT"]), timeout=30) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(env["MAIL_USER"], env["MAIL_PASSWORD"])
            refused = smtp.send_message(msg)
    except smtplib.SMTPResponseException as exc:
        print("FAILED smtp-%s" % exc.smtp_code)
        return 1
    except Exception as exc:  # network, TLS verification, auth, etc. Class name only.
        print("FAILED %s" % type(exc).__name__)
        return 1
    if refused:
        print("FAILED recipient-refused")
        return 1
    print("ACCEPTED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
