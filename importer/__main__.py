"""CLI:  python3 -I -B importer/__main__.py --adapter config/adapters/bank_csv.json \
            --account "Example Bank/Checking" --file <path.csv> [--dry-run] [--db none --owner cody]
(-I ignores PYTHONPATH and the cwd, so the repo root is put on sys.path from this file's location.)

Prints counts and reason codes only. Never a merchant, an amount, a date or a file name.
Exit: 0 ok, 1 database failure, 2 refused (bad header/config/args).
"""
import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from importer.core import Adapter, ImporterError, MemoryStore, OWNERS, load_owner_map, run_import

DEFAULT_OWNERS = os.path.join(_ROOT, "config", "owners.local.yaml")


def _is_statement_config(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh).get("kind") == "statement_pdf"
    except (OSError, ValueError, AttributeError):
        return False          # Adapter.load reports the real problem


def _statement(a):
    """Statement PDFs: refused as a whole (exit 2, no writes) unless every line and total reconciles."""
    from importer import statement_pdf
    try:
        with open(a.adapter, encoding="utf-8") as fh:
            titles = dict(json.load(fh)["accounts"])
    except (OSError, ValueError, KeyError, TypeError):
        raise ImporterError("statement config invalid")
    if a.db == "none":
        if not a.owner:
            raise ImporterError("--db none needs --owner")
        stores = {}
        store_for = lambda name: stores.setdefault(name, MemoryStore())   # noqa: E731
        dry, owner = True, a.owner
    else:
        from importer.store_psql import PsqlStore
        store_for = lambda name: PsqlStore(*name.partition("/")[::2])      # noqa: E731
        dry, owner = a.dry_run, "cody"
    text = statement_pdf.extract_text(a.file)
    lines, ok = statement_pdf.import_statement(text, titles, store_for, os.path.basename(a.file), dry_run=dry,
                                               default_owner=owner, only=a.only)
    print("\n".join(lines))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="importer", add_help=True)
    ap.add_argument("--adapter", required=True, help="path to adapter config JSON")
    ap.add_argument("--account", help='"Institution/Account name" as stored in accounts '
                                      "(not used by statement adapters: accounts come from the config)")
    ap.add_argument("--file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", choices=("docker", "none"), default="docker",
                    help="none = parse only against an empty in-memory store (needs --owner)")
    ap.add_argument("--owner", choices=OWNERS, help="required with --db none")
    ap.add_argument("--only", metavar="INSTITUTION/NAME",
                    help="statement adapters: write only this account's block (all blocks must still pass the gate)")
    ap.add_argument("--owners", default=DEFAULT_OWNERS,
                    help="cardholder->owner map for adapters that set owners per row (gitignored local file)")
    a = ap.parse_args(argv)
    try:
        if _is_statement_config(a.adapter):
            return _statement(a)
        if a.only:
            raise ImporterError("--only applies to statement adapters only")
        if not a.account or "/" not in a.account:
            raise ImporterError('--account must look like "Institution/Account name"')
        institution, _, name = a.account.partition("/")
        adapter = Adapter.load(a.adapter)
        owner_map = load_owner_map(a.owners) if adapter.owner_from else None
        try:
            with open(a.file, "rb") as fh:
                data = fh.read()
        except OSError:
            raise ImporterError("cannot read input file")
        if a.db == "none":
            if not a.owner:
                raise ImporterError("--db none needs --owner")
            store, owner, dry = MemoryStore(), a.owner, True
        else:
            from importer.store_psql import PsqlStore
            store = PsqlStore(institution, name)
            _, owner = store.lookup_account()
            dry = a.dry_run
        rep = run_import(adapter, data, a.account, owner, store, os.path.basename(a.file), dry_run=dry,
                         owner_map=owner_map)
    except ImporterError as e:
        print("REFUSED: " + str(e), file=sys.stderr)
        return 2
    print("\n".join(rep.lines()))
    return 0 if rep.invariant_ok() else 1


if __name__ == "__main__":
    sys.exit(main())
