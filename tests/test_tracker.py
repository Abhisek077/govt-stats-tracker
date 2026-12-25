"""Run with: python -m unittest discover tests"""

import copy
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "scripts"))

import generate_dashboard  # noqa: E402
import recount  # noqa: E402
import tracker as t  # noqa: E402

LAUS = "bls_laus_LASST060000000000003"


def saved(series_id, date):
    return json.loads((ROOT / f"data/vintages/{series_id}/{date}.json").read_text())


def month(period, value, note=None):
    return {"year": "2026", "period": period, "value": value,
            "footnotes": [{"code": note}] if note else [{}]}


class Replies:
    """Stands in for the network and records what was asked for."""

    def __init__(self, reply):
        self.reply = reply

    def __enter__(self):
        def urlopen(req, timeout):
            if isinstance(self.reply, Exception):
                raise self.reply
            return io.BytesIO(json.dumps(self.reply).encode())
        self.patch = mock.patch("urllib.request.urlopen", urlopen)
        self.patch.start()

    def __exit__(self, *_):
        self.patch.stop()


class Comparison(unittest.TestCase):

    def kind(self, old, new, sid=LAUS):
        change = t.compare(sid, old, new)
        return change and change["kind"]

    def test_new_month_is_not_a_revision(self):
        self.assertEqual("new_data", self.kind(
            [month("M03", "5.1")], [month("M04", "5.3"), month("M03", "5.1")]))

    def test_changed_number_is_a_revision_even_when_a_month_is_added(self):
        change = t.compare(LAUS, [month("M03", "5.1")],
                           [month("M04", "5.3"), month("M03", "5.2")])
        self.assertEqual(("revision", 1), (change["kind"], change["values_revised"]))
        self.assertIn("M03 value: 5.1 → 5.2", change["sample"])

    def test_rounding_noise_is_not_a_revision(self):
        for before, after in (("68.9", "68.89999999999999"), ("1200", "1,200"), ("5", "5.0")):
            self.assertIsNone(self.kind([month("M03", before)], [month("M03", after)]))
        for before, after in (("68.9", "68.8"), ("68.9", "-"), ("68.9", None), ("0", "0.01")):
            self.assertEqual("revision", self.kind([month("M03", before)], [month("M03", after)]))

    def test_footnote_change_is_a_label(self):
        self.assertEqual("label_change", self.kind(
            [month("M03", "5.1", "P")], [month("M03", "5.1")]))

    def test_order_does_not_matter(self):
        a, b = month("M03", "5.1"), month("M04", "5.3")
        self.assertIsNone(self.kind([a, b], [b, a]))

    def test_order_inside_a_field_does_not_matter(self):
        old = dict(month("M03", "5.1"), place={"lat": 1, "lon": 2})
        new = dict(month("M03", "5.1"), place={"lon": 2, "lat": 1})
        self.assertIsNone(self.kind([old], [new]))

    def test_january_window_move_is_not_a_revision(self):
        old = saved(LAUS, "2026-12-19")
        new = [r for r in old if r["year"] == "2026"]
        self.assertLess(len(new), len(old))
        self.assertEqual("new_data", self.kind(old, new))

    def test_hud_letter_case_and_new_year(self):
        old = saved("hud_fmr_ca_detail", "2026-05-08")
        flipped = copy.deepcopy(old)
        for r in flipped["data"]["counties"]:
            r["statecode"] = r["statecode"].swapcase()
        self.assertEqual("label_change", self.kind(old, flipped, "hud_fmr_ca_detail"))
        flipped["data"]["counties"][0]["Two-Bedroom"] += 1
        self.assertEqual("revision", self.kind(old, flipped, "hud_fmr_ca_detail"))
        flipped["data"]["year"] = "2099"
        self.assertEqual("new_data", self.kind(old, flipped, "hud_fmr_ca_detail"))

    def test_every_planted_change_is_found(self):
        """Change one number in each saved feed: exactly one revision."""
        for folder in sorted((ROOT / "data/vintages").iterdir()):
            sid = folder.name
            old = t.get_latest_vintage(sid)
            values = t.feed_for(sid)["values"]
            if not values:
                continue
            new = copy.deepcopy(old)
            if sid.startswith("hud"):
                new["data"]["metroareas"][-1][values[0]] = 1
            elif isinstance(new[0], list):
                new[-1][new[0].index(values[0])] = "planted"
            else:
                row = next(r for r in reversed(new) if r.get(values[0]))
                row[values[0]] = "planted"
            with self.subTest(sid):
                change = t.compare(sid, old, new)
                self.assertEqual(("revision", 1), (change["kind"], change["values_revised"]))

    def test_no_two_records_share_a_key(self):
        for folder in (ROOT / "data/vintages").iterdir():
            for key in t.to_records(folder.name, t.get_latest_vintage(folder.name)):
                self.assertFalse(str(key[-1]).startswith("#"), (folder.name, key))


class BadReplies(unittest.TestCase):

    def test_partial_and_empty_replies_are_refused(self):
        self.assertIn("48", t.problem_with(
            "census_saipe_schdist_2023", saved("census_saipe_schdist_2023", "2026-10-23")))
        self.assertIsNone(t.problem_with(
            "census_saipe_schdist_2023", saved("census_saipe_schdist_2023", "2026-10-24")))
        self.assertEqual("empty reply", t.problem_with(LAUS, saved(LAUS, "2026-10-28")))

    def test_bea_error_is_refused_and_real_rows_hide_the_key(self):
        with mock.patch.object(t, "BEA_API_KEY", "SECRET-ID"):
            with Replies({"BEAAPI": {"Request": {"UserID": "SECRET-ID"}, "Results": {
                    "Error": {"APIErrorDescription": "This UserId is not active."}}}}):
                self.assertIn("not active", t.fetch_bea("SQGDP9", "1", "06000").reason)
            row = {"Code": "SQGDP9-1", "GeoFips": "06000", "TimePeriod": "2026Q1", "DataValue": "3,1"}
            replies = [
                {"BEAAPI": {"Request": {"UserID": "SECRET-ID"},
                            "Results": {"UTCProductionTime": time, "Data": [row]}}}
                for time in ("2026-12-24T14:00", "2026-12-25T14:00")
            ]
            got = []
            for reply in replies:
                with Replies(reply):
                    got.append(t.fetch_bea("SQGDP9", "1", "06000"))
            self.assertEqual(got[0], got[1])
            self.assertNotIn("SECRET-ID", json.dumps(got))

    def test_epa_error_shows_the_reason_without_the_keys(self):
        with mock.patch.multiple(t, EPA_AQS_EMAIL="me@example.org", EPA_AQS_KEY="k3y!"):
            body = b'{"Header":[{"url":"?email=me%40example.org&key=k3y!","error":["bad key"]}]}'
            with Replies(urllib.error.HTTPError("https://x", 400, "Bad Request", {}, io.BytesIO(body))):
                reason = t.fetch_aqs("06", 2023).reason
            self.assertIn("bad key", reason)
            self.assertNotIn("example.org", reason)
            self.assertNotIn("k3y", reason)

    def test_renamed_field_is_refused(self):
        rows = [{"year": "2026", "month": "M03", "value": "5.1"}]
        self.assertIn("period", t.problem_with(LAUS, rows))

    def test_web_page_instead_of_data_is_refused(self):
        with mock.patch("urllib.request.urlopen", lambda *a, **k: io.BytesIO(b"<title>Missing Key</title>")):
            self.assertIn("Missing Key", t.fetch_json("https://x").reason)

    def test_busy_server_is_tried_again_but_a_bad_key_is_not(self):
        for code, tries, works in ((503, 3, True), (503, 9, False), (400, 9, False)):
            calls = []

            def urlopen(req, timeout):
                calls.append(1)
                if len(calls) < tries:
                    raise urllib.error.HTTPError("https://x", code, "no", {}, io.BytesIO(b"no"))
                return io.BytesIO(b"[1]")

            with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep"):
                got = t.fetch_json("https://x")
            self.assertEqual(works, got == [1])
            self.assertEqual({503: min(tries, 5), 400: 1}[code], len(calls))

    def test_table_that_fills_the_row_limit_is_refused(self):
        with Replies([{"a": 1}, {"a": 2}]):
            self.assertEqual(2, len(t.fetch_cdc_table("x", limit=3)))
            self.assertIn("limit", t.fetch_cdc_table("x", limit=2).reason)

    def test_same_rows_in_another_order_are_not_saved_again(self):
        a, b = month("M03", "5.1"), month("M04", "5.3")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(t, "DATA_DIR", Path(tmp)):
            t.process(LAUS, "x", "BLS", [a, b], "2026-01-01")
            t.process(LAUS, "x", "BLS", [b, a], "2026-01-02")
            self.assertEqual(1, len(t.vintage_files(LAUS)))

    def test_refused_bls_request_marks_every_series_failed(self):
        with Replies({"status": "REQUEST_NOT_PROCESSED", "message": ["daily limit"], "Results": {}}):
            got = t.fetch_bls(["A", "B"])
        self.assertEqual(["A", "B"], sorted(got))
        self.assertIn("daily limit", got["A"].reason)

    def test_bad_reply_is_not_saved_and_the_next_poll_uses_the_last_good_one(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
                t, DATA_DIR=Path(tmp), DIFF_LOG=Path(tmp) / "r.csv", CHANGE_LOG=Path(tmp) / "c.csv"):
            poll = lambda data, day: t.process(LAUS, "x", "BLS", data, day)["status"]
            self.assertEqual("ok", poll([month("M03", "5.1")], "2026-01-01"))
            self.assertEqual("fetch_failed", poll([], "2026-01-02"))
            self.assertEqual("unchanged", poll([month("M03", "5.1")], "2026-01-03"))
            self.assertEqual("REVISED", poll([month("M03", "5.2")], "2026-01-04"))
            self.assertEqual(["2026-01-01", "2026-01-04"], [f.stem for f in t.vintage_files(LAUS)])


class History(unittest.TestCase):

    def test_first_seven_months_hold_76_revisions(self):
        kinds = [
            change["kind"]
            for folder in (ROOT / "data/vintages").iterdir()
            for date, change in recount.replay(folder.name)
            if date < "2026-12-24"
        ]
        self.assertEqual((76, 71, 42), tuple(
            kinds.count(k) for k in ("revision", "new_data", "label_change")))

    def test_dashboard_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(generate_dashboard, "OUTPUT", Path(tmp) / "index.html"):
                generate_dashboard.build()
                self.assertIn("Revision log", (Path(tmp) / "index.html").read_text())


if __name__ == "__main__":
    unittest.main()
