#!/usr/bin/env python3
"""Turn a saved get_board_items_page read of the Accounts board into the registry file support_intake.py reads.

  support_registry.py from-board --file BOARD.json --out registry.json

BOARD.json is the tool's own result (an object with "items", or the bare list). Column ids are the ones recorded in
SUPPORT-INTAKE-SPEC.md. Reads only; writes the --out file. Exit 0 with a one-line JSON summary, 2 on bad input.
An item with no Client ID is skipped (it is not a registered client), and a name or alias is never guessed at.
"""
import argparse, json, sys

COLS = {"tier": "color_mm2q7c7e", "cs": "multiple_person_mm2vz904", "am": "multiple_person_mm2sd5ve",
        "ic": "multiple_person_mm2v8377", "corpus_owners": "multiple_person_mm9m79qf", "client_id": "text_mm8pgmx8",
        "short_name": "text_mm8pevdf", "aliases": "long_text_mm8p327p", "email_domains": "text_mm8p8wzp"}


def text(v):
    if v is None:
        return ""
    if isinstance(v, dict):
        v = v.get("text") or v.get("label") or v.get("value") or ""
    return str(v).strip()


def split(v):
    return [p.strip() for p in text(v).replace(";", ",").replace("\n", ",").split(",") if p.strip()]


def registry(items):
    out, skipped = [], 0
    for it in items:
        cv = it.get("column_values") or {}
        cid = text(cv.get(COLS["client_id"]))
        if not cid:
            skipped += 1
            continue
        out.append({"client_id": cid, "short_name": text(cv.get(COLS["short_name"])), "name": it.get("name", ""),
                    "aliases": split(cv.get(COLS["aliases"])),
                    "email_domains": [d.lower().lstrip("@") for d in split(cv.get(COLS["email_domains"]))],
                    "tier": text(cv.get(COLS["tier"])).upper(),
                    "people": {k: split(cv.get(COLS[k])) for k in ("am", "cs", "ic", "corpus_owners")},
                    "monday_item_id": str(it.get("id", ""))})
    return out, skipped


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("from-board")
    f.add_argument("--file", required=True, action="append", help="repeat for each page of the board read")
    f.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        items = []
        for p in a.file:
            raw = json.load(open(p))
            items += raw.get("items", []) if isinstance(raw, dict) else raw
        reg, skipped = registry(items)
        if not reg:
            print("support_registry: no item carries a Client ID; the board read looks wrong", file=sys.stderr)
            return 2
        json.dump(reg, open(a.out, "w"), indent=1)
    except (OSError, ValueError, AttributeError) as e:
        print("support_registry: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps({"clients": len(reg), "skipped_no_client_id": skipped,
                      "empty_tier": sum(1 for c in reg if not c["tier"]),
                      "no_domains": sum(1 for c in reg if not c["email_domains"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
