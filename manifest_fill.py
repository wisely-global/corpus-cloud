#!/usr/bin/env python3
"""Fill the Drive-row fields a rule can decide (Tier 1, POLICY.md): `title`, `location`, `modifiedTime`.

The skill's `sync.py validate-rows` requires id, title, location, modifiedTime and ingested on every Drive row of a
client's source-manifest.json (references/kb-formats.md, "Required fields"). Many older corpora have rows with an id but
no location or modifiedTime. Drive knows both, so they are not a question for a person.

Two pure functions and nothing else (no Drive, no files):
  plan_edits(rows, meta)  -> (edits, skipped)  which rows to fill, from a map id -> {name, modifiedTime, path, trashed?}
  apply_edits(text, edits) -> new text          the same rows edited as TEXT, every other byte unchanged

Never overwritten: a field a row already has. Never invented: `ingested` (only the run that read the file knows),
`id`, and `location` for a file at the client folder root (the validator rejects an empty location, and which word
means "the root" is not decided anywhere), which are reported as `unresolved`, not guessed.
"""
import json
import re

FILL_FIELDS = ("title", "location", "modifiedTime")
REQUIRED = ("id", "title", "location", "modifiedTime", "ingested")


class ManifestFillError(ValueError):
    pass


def _norm_time(t):
    """rclone gives 2026-11-20T01:23:45.123456789Z; corpus_run.drive-diff compares as t[:19] + 'Z', so rows get that form."""
    return (t or "")[:19] + "Z" if t else ""


def wanted_values(meta):
    """title, location, modifiedTime from one Drive file's metadata; a field with no value is left out."""
    path = (meta.get("path") or meta.get("Path") or "").strip("/")
    name = meta.get("name") or meta.get("Name") or (path.split("/")[-1] if path else "")
    vals = {}
    if name:
        vals["title"] = name
    folder = "/".join(path.split("/")[:-1]) if path else ""
    if folder:
        vals["location"] = folder
    mt = _norm_time(meta.get("modifiedTime") or meta.get("ModTime"))
    if mt:
        vals["modifiedTime"] = mt
    return vals


def plan_edits(rows, meta):
    """(edits, skipped) for the manifest's `sources` list.

    edits   [{"index", "id", "set": {field: value}, "unresolved": [fields still missing after this edit]}]
    skipped [{"index", "id", "why"}]  rows that lack fields but cannot be filled: `no-id`, `not-found` (the id is not in
            the listing, which is also how a trashed file reads), `trashed`, `nothing-to-fill`
    A row that is not a Drive row, or already has title, location and modifiedTime, is not mentioned."""
    edits, skipped = [], []
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or r.get("type") != "drive":
            continue
        missing = [f for f in FILL_FIELDS if not r.get(f)]
        if not missing:
            continue
        rid = r.get("id")
        if not rid:
            skipped.append({"index": i, "id": None, "why": "no-id"})
            continue
        m = meta.get(rid)
        if m is None:
            skipped.append({"index": i, "id": rid, "why": "not-found"})
            continue
        if m.get("trashed"):
            skipped.append({"index": i, "id": rid, "why": "trashed"})
            continue
        vals = wanted_values(m)
        fill = {f: vals[f] for f in missing if f in vals}
        if not fill:
            skipped.append({"index": i, "id": rid, "why": "nothing-to-fill"})
            continue
        left = [f for f in REQUIRED if f not in fill and not r.get(f)]
        edits.append({"index": i, "id": rid, "set": fill, "unresolved": left})
    return edits, skipped


_OPEN = re.compile(r'^\s*"sources"\s*:\s*\[\s*$')
_CLOSE = re.compile(r'^\s*\]\s*,?\s*$')


def apply_edits(text, edits):
    """The manifest text with each edit applied to its own row line, and nothing else changed.

    Layout relied on (sync.py dump_manifest): a line `"sources": [`, then one source row per line as a JSON object with a
    trailing comma on all but the last, then `]`. Anything else raises ManifestFillError and nothing is returned.
    Verified before returning: the result parses; it differs from the input only on the edited lines; each edited row equals
    the old row plus exactly the `set` fields; no edit overwrote an existing value."""
    if not edits:
        return text
    lines = text.split("\n")
    start = [n for n, l in enumerate(lines) if _OPEN.match(l)]
    if len(start) != 1:
        raise ManifestFillError("expected exactly one `\"sources\": [` line, found %d" % len(start))
    first = start[0] + 1
    close = [n for n in range(first, len(lines)) if _CLOSE.match(lines[n])]
    if not close:
        raise ManifestFillError("no closing `]` after sources")
    last = close[0]
    row_lines = lines[first:last]
    try:
        old = json.loads(text)
    except ValueError as e:
        raise ManifestFillError("manifest does not parse before the edit: %s" % e)
    srcs = old.get("sources")
    if not isinstance(srcs, list) or len(srcs) != len(row_lines):
        raise ManifestFillError("sources has %s rows but %d lines: not one row per line" % (len(srcs) if isinstance(srcs, list) else "?", len(row_lines)))
    new_lines, expect = list(lines), json.loads(text)
    seen = set()
    for e in edits:
        i = e["index"]
        if i in seen or not (0 <= i < len(row_lines)):
            raise ManifestFillError("bad or repeated row index %r" % i)
        seen.add(i)
        raw = row_lines[i]
        body = raw.rstrip()
        comma = "," if body.endswith(",") else ""
        body = body[:-1] if comma else body
        indent = body[:len(body) - len(body.lstrip())]
        try:
            row = json.loads(body)
        except ValueError:
            raise ManifestFillError("row %d is not a single-line JSON object" % i)
        if row != srcs[i] or row.get("id") != e.get("id"):
            raise ManifestFillError("row %d is not the row that was planned" % i)
        for k, v in e["set"].items():
            if k not in FILL_FIELDS or not isinstance(v, str) or not v:
                raise ManifestFillError("row %d: %r is not a fillable value" % (i, k))
            if row.get(k):
                raise ManifestFillError("row %d already has %s" % (i, k))
            row[k] = v
        new_lines[first + i] = indent + json.dumps(row, ensure_ascii=False) + comma
        expect["sources"][i] = row
    new = "\n".join(new_lines)
    try:
        parsed = json.loads(new)
    except ValueError as e:
        raise ManifestFillError("result does not parse: %s" % e)
    if parsed != expect:
        raise ManifestFillError("result differs from the planned rows")
    changed = [n for n, (a, b) in enumerate(zip(lines, new_lines)) if a != b]
    if len(new_lines) != len(lines) or changed != sorted(first + i for i in seen if lines[first + i] != new_lines[first + i]):
        raise ManifestFillError("lines other than the edited rows changed")
    return new
