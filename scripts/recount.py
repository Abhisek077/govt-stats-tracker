"""
recount.py — Rebuilds revision_log.csv and change_log.csv from the saved vintages
─────────────────────────────────────────────────────────────────────────────────
Replays every vintage in date order through the comparison in tracker.py, so
the whole log follows the same rules. Fetches nothing and changes no vintage.

    python scripts/recount.py
"""

import json

import tracker as t


def names():
    """series_id → (series name, agency), from the latest poll."""

    results = json.loads(t.SUMMARY_FILE.read_text())["results"]

    return {r["series_id"]: (r["series_name"], r["agency"]) for r in results}


def replay(series_id):
    """Yield (date, change) for every saved vintage that differs."""

    prev = None

    for f in t.vintage_files(series_id):

        data = json.loads(f.read_text())

        if t.problem_with(series_id, data):
            continue

        change = prev is not None and t.compare(series_id, prev, data)

        if change:
            yield f.stem, change

        prev = data


def recount():

    known = names()

    changes = sorted(
        (
            (date, sid, change)
            for sid in known
            for date, change in replay(sid)
        ),
        key=lambda x: x[:2]
    )

    for path, columns in (
        (t.DIFF_LOG, t.REVISION_COLUMNS),
        (t.CHANGE_LOG, t.CHANGE_COLUMNS)
    ):
        path.unlink(missing_ok=True)

    for date, sid, change in changes:
        t.log_change(date, sid, *known[sid], change)

    revisions = sum(c["kind"] == "revision" for _, _, c in changes)

    meta = json.loads(t.META_FILE.read_text())
    meta["total_revisions_detected"] = revisions
    t.META_FILE.write_text(json.dumps(meta, indent=2))

    print(f"{len(changes)} changes, {revisions} of them revisions")


if __name__ == "__main__":
    recount()
