"""Seeded synthetic CSV generator. Called by tests at run time; writes into a temp directory the
caller owns. Nothing here is ever committed as a CSV, and no value is taken from a real file.

Merchants are made-up names. Amounts and dates are random from the seed. The generator also returns
the ground truth (how many distinct real transactions exist) so tests can check exact counts.
"""
import csv
import datetime
import os
import random

MERCHANTS = ["ACME GROCERY", "NORTHWIND FUEL", "CONTOSO COFFEE", "FABRIKAM HARDWARE", "LITWARE PHARMACY",
             "TAILSPIN AIR", "WINGTIP BOOKS", "ADVENTURE CAFE", "PROSEWARE SOFTWARE", "BLUE YONDER TOLL"]
CATEGORIES = ["Groceries", "Gas", "Dining", "Other", "Shopping", "Health", "Other"]
START = datetime.date(2030, 1, 1)   # an invented period, deliberately not "now"


def _fmt_date(d):
    return f"{d.month}/{d.day}/{d.year % 100:02d}"      # M/D/YY, no zero padding


def _fmt_amount(cents):
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def gen_checking(seed, days=100, per_day=(0, 3), header=("Date", "Description", "Category", "Amount", "Split", "Tags")):
    """Returns (truth, rows): truth is a list of (date, description, cents, category, split, tags) for every
    distinct real transaction (identical same-day rows appear as separate entries). rows are dicts keyed by header."""
    rng = random.Random(seed)
    truth = []
    for day in range(days):
        d = START + datetime.timedelta(days=day)
        for _ in range(rng.randint(*per_day)):
            desc = rng.choice(MERCHANTS) + (f" #{rng.randint(100, 999)}" if rng.random() < 0.3 else "")
            cents = -rng.randint(150, 25000) if rng.random() < 0.85 else rng.randint(5000, 300000)
            cat = rng.choice(CATEGORIES)
            split = "Split" if rng.random() < 0.02 else ""
            tags = "synthetic" if rng.random() < 0.05 else ""
            truth.append((d, desc, cents, cat, split, tags))
            if rng.random() < 0.08:                      # same-day identical row: a real repeat charge
                truth.append((d, desc, cents, cat, split, tags))
    # one transaction whose description carries a 16-digit run (a card-number lookalike)
    truth.append((START + datetime.timedelta(days=5), "ACME GROCERY " + "4" + "0" * 15, -1999, "Groceries", "", ""))
    return truth


def to_row(t):
    d, desc, cents, cat, split, tags = t
    return [_fmt_date(d), desc, cat, _fmt_amount(cents), split, tags]


def write_csv(path, header, rows, bom=False):
    with open(path, "w", newline="", encoding="utf-8-sig" if bom else "utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def make_overlapping_files(seed, out_dir, header=("Date", "Description", "Category", "Amount", "Split", "Tags")):
    """Two files over one account: A covers days 0-59, B covers days 40-99 (overlap 40-59), B shuffled.
    A also carries four deliberately bad rows. Returns paths and exact ground-truth counts."""
    truth = gen_checking(seed, days=100, header=header)
    cutoff_a, start_b = START + datetime.timedelta(days=60), START + datetime.timedelta(days=40)
    a = [t for t in truth if t[0] < cutoff_a]
    b = [t for t in truth if t[0] >= start_b]
    rng = random.Random(seed + 1)
    rng.shuffle(b)
    bad = [
        ["13/45/30", "BAD DATE ROW", "Other", "-5.00", "", ""],      # unparseable date
        ["1/2/30", "BAD AMOUNT ROW", "Other", "12.345", "", ""],    # 3 decimals: refuse to round
        ["1/3/30", "", "Other", "-5.00", "", ""],                   # empty description
        ["1/4/30", "SHORT ROW", "Other"],                           # ragged
    ]
    a_rows = [to_row(t) for t in a] + bad
    b_rows = [to_row(t) for t in b]
    pa, pb = os.path.join(out_dir, "a.csv"), os.path.join(out_dir, "b.csv")
    write_csv(pa, header, a_rows)
    write_csv(pb, header, b_rows)
    return {"a": pa, "b": pb, "truth_total": len(truth), "truth_a": len(a), "truth_b": len(b),
            "bad_rows": len(bad), "overlap": len([t for t in truth if start_b <= t[0] < cutoff_a])}
