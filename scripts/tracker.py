"""
tracker.py — Government Statistics Vintage Tracker
────────────────────────────────────────────────────
Fetches government data series from BLS, BEA, Census, CDC, EPA, HUD.
Compares each pull against the last good vintage, record by record
(same state, same month, same measure), and labels every change:

  revision      a number already published for a record was changed
  new_data      new records appeared, or old ones left the window we poll
  label_change  only notes, names or formatting changed

Only "revision" goes in revision_log.csv. Every change goes in change_log.csv.
Error messages, empty replies and partial replies are never saved as data.
"""

import os
import json
import hashlib
import math
import datetime
import time
import urllib.request
import urllib.parse
import urllib.error
import csv

from pathlib import Path


DATA_DIR     = Path("data/vintages")
DIFF_LOG     = Path("data/revision_log.csv")
CHANGE_LOG   = Path("data/change_log.csv")
META_FILE    = Path("data/meta.json")
SUMMARY_FILE = Path("data/latest_summary.json")


BLS_API_KEY    = os.getenv("BLS_API_KEY", "")
BEA_API_KEY    = os.getenv("BEA_API_KEY", "")
CENSUS_API_KEY = os.getenv("CENSUS_API_KEY", "")
EPA_AQS_EMAIL  = os.getenv("EPA_AQS_EMAIL", "")
EPA_AQS_KEY    = os.getenv("EPA_AQS_KEY", "")
HUD_API_TOKEN  = os.getenv("HUD_API_TOKEN", "")


ACS_YEAR           = 2023
SAMPLE_STATES      = ["06", "36", "48", "17", "12"]
SAMPLE_STATE_NAMES = [
    "California",
    "New York",
    "Texas",
    "Illinois",
    "Florida"
]


# ── Fetch helpers ─────────────────────────────────────────────────────────────

class Failed:
    """A fetch that gave no usable data, with the reason."""

    def __init__(self, reason):
        self.reason = redact(str(reason))[:300]


def redact(text):
    """Remove API keys and the EPA email, plain or URL-encoded."""

    for secret in (
        BLS_API_KEY, BEA_API_KEY, CENSUS_API_KEY,
        EPA_AQS_EMAIL, EPA_AQS_KEY, HUD_API_TOKEN
    ):
        if secret:
            text = text.replace(secret, "***")
            text = text.replace(urllib.parse.quote(secret, safe=""), "***")

    return text


def request_json(req, timeout, waits=(3, 6, 12, 24)):
    """Fetch JSON. waits: seconds before each new try if the server is busy."""

    try:

        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8")

        return json.loads(body)

    except json.JSONDecodeError:
        failed = Failed(f"not JSON: {' '.join(body.split())[:200]}")

    except urllib.error.HTTPError as e:

        # BEA often answers 503 and then works a few seconds later.
        if e.code in (500, 502, 503, 504) and waits:
            time.sleep(waits[0])
            return request_json(req, timeout, waits[1:])

        # The body usually says what is wrong (bad key, bad parameter).
        body = " ".join(e.read(2000).decode("utf-8", "replace").split())
        failed = Failed(f"HTTP {e.code} {e.reason}: {body}")

    except Exception as e:
        failed = Failed(e)

    print(f"  [FETCH ERROR] {redact(req.full_url)[:80]}... → {failed.reason}")

    return failed


def fetch_json(url, headers=None, timeout=30):

    return request_json(
        urllib.request.Request(url, headers=headers or {}),
        timeout
    )


def fetch_encoded(base_url, params, headers=None, timeout=30):
    """
    URL-encode params safely.
    Do NOT use for URLs containing @ in parameter values.
    """

    url = base_url + "?" + urllib.parse.urlencode(params)

    return fetch_json(url, headers=headers, timeout=timeout)


def post_json(url, payload, timeout=30):

    return request_json(
        urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"}
        ),
        timeout
    )


# ── Agency-specific fetchers ──────────────────────────────────────────────────

def fetch_bls(series_ids):

    payload = {
        "seriesid":  series_ids,
        "startyear": str(datetime.date.today().year - 1),
        "endyear":   str(datetime.date.today().year),
    }

    if BLS_API_KEY:
        payload["registrationkey"] = BLS_API_KEY

    d = post_json(
        "https://api.bls.gov/publicAPI/v2/timeseries/data/",
        payload
    )

    if isinstance(d, Failed):
        return {sid: d for sid in series_ids}

    # Every series asked for gets a result, so none can drop out unnoticed.
    message = " ".join(d.get("message") or []) or d.get("status")
    got = {
        s.get("seriesID"): s.get("data")
        for s in (d.get("Results") or {}).get("series", [])
    }

    return {
        sid: got.get(sid) or Failed(f"BLS sent no data: {message}")
        for sid in series_ids
    }


def fetch_bea(table, line, geo):

    if not BEA_API_KEY:
        return Failed("no BEA_API_KEY secret set")

    url = (
        f"https://apps.bea.gov/api/data/?UserID={BEA_API_KEY}"
        f"&method=GetData"
        f"&datasetname=Regional"
        f"&TableName={table}"
        f"&LineCode={line}"
        f"&GeoFips={geo}"
        f"&Year=LAST5"
        f"&ResultFormat=JSON"
    )

    d = fetch_json(url)

    if isinstance(d, Failed):
        return d

    # BEA reports errors with HTTP 200, and repeats the user ID and the time of
    # the request in every reply. Keep the data rows only.
    api = d.get("BEAAPI", {})
    results = api.get("Results", {})
    error = api.get("Error") or results.get("Error")

    if error:
        return Failed(f"BEA: {error.get('APIErrorDescription', error)}")

    return results.get("Data") or Failed("BEA sent no data rows")


def fetch_aqs(state, year, param="88101"):

    if not (EPA_AQS_EMAIL and EPA_AQS_KEY):
        return Failed("no EPA_AQS_EMAIL + EPA_AQS_KEY secrets set")

    d = fetch_json(
        f"https://aqs.epa.gov/data/api/annualData/byState"
        f"?email={EPA_AQS_EMAIL}"
        f"&key={EPA_AQS_KEY}"
        f"&param={param}"
        f"&bdate={year}0101"
        f"&edate={year}1231"
        f"&state={state}",
        timeout=120
    )

    if isinstance(d, Failed):
        return d

    # The header repeats the email, key and time of the request.
    return d.get("Data") or Failed(f"EPA sent no data: {d.get('Header')}")


def fetch_census_acs(year, variables, geo):

    params = {
        "get": variables,
        "for": geo
    }

    if CENSUS_API_KEY:
        params["key"] = CENSUS_API_KEY

    return fetch_encoded(
        f"https://api.census.gov/data/{year}/acs/acs1",
        params
    )


def fetch_cdc(resource_id, params):

    return fetch_encoded(
        f"https://data.cdc.gov/resource/{resource_id}.json",
        params
    )


def fetch_cdc_table(resource_id, limit=50000, **query):
    """Every matching row of a CDC table, in a fixed order."""

    d = fetch_encoded(
        f"https://data.cdc.gov/resource/{resource_id}.json",
        {
            "$limit": str(limit),
            "$order": ":id",
            **{f"${k}": v for k, v in query.items()}
        },
        timeout=120
    )

    if isinstance(d, list) and len(d) >= limit:
        return Failed(f"table has outgrown the {limit}-row limit, raise it")

    return d


# ── What each feed holds ──────────────────────────────────────────────────────
# key    : fields that say which record this is
# values : the published numbers; a change in one of these is a revision
# Any other field is a note, name or quality flag.

RENTS = [
    "Efficiency", "One-Bedroom", "Two-Bedroom",
    "Three-Bedroom", "Four-Bedroom", "FMR Percentile"
]

FEEDS = {
    "bls_": {
        "key": ["year", "period"],
        "values": ["value"],
    },
    "bea_": {
        "key": ["Code", "GeoFips", "TimePeriod"],
        "values": ["DataValue"],
    },
    "census_acs_poverty": {
        "key": ["state"],
        "values": ["B17001_001E", "B17001_002E"],
    },
    "census_acs_income": {
        "key": ["state"],
        "values": ["B19013_001E"],
    },
    "census_saipe_schdist": {
        "key": ["YEAR", "state", "school district (unified)"],
        "values": ["SAEPOV5_17RV_PT", "SAEPOVRAT5_17RV_PT"],
    },
    "census_saipe_2023": {
        "key": ["time", "state"],
        "values": ["SAEPOVRT0_17_PT", "SAEPOVRTALL_PT"],
    },
    "cdc_overdose": {
        "key": ["state", "year", "month", "period", "indicator"],
        "values": ["data_value", "predicted_value"],
    },
    "cdc_weekly_flu_pneumonia": {
        "key": [
            "group", "state", "year", "mmwr_week",
            "start_date", "end_date"
        ],
        "values": [
            "total_deaths", "covid_19_deaths", "influenza_deaths",
            "pneumonia_deaths", "pneumonia_and_covid_19_deaths",
            "pneumonia_influenza_or_covid_19_deaths",
            "percent_of_expected_deaths"
        ],
    },
    "cdc_brfss": {
        "key": [
            "year", "locationabbr", "questionid", "responseid",
            "breakoutid", "data_value_type"
        ],
        "values": [
            "data_value", "confidence_limit_low",
            "confidence_limit_high", "sample_size"
        ],
    },
    "epa_aqs": {
        "key": [
            "state_code", "county_code", "site_number", "parameter_code",
            "poc", "year", "sample_duration_code", "pollutant_standard",
            "metric_used", "method", "event_type"
        ],
        "values": [
            "arithmetic_mean", "ninety_eighth_percentile",
            "first_max_value", "observation_count"
        ],
    },
    # Facility names and contacts. This feed holds no release amounts.
    "epa_tri": {
        "key": ["tri_facility_id"],
        "values": [],
    },
    "hud_fmr_ca": {
        "key": ["year", "list", "code"],
        "values": RENTS,
    },
    "hud_fmr_states": {
        "key": ["state_code"],
        "values": [],
    },
}


def feed_for(series_id):

    for prefix, feed in FEEDS.items():
        if series_id.startswith(prefix):
            return feed

    raise KeyError(f"add {series_id} to FEEDS")


def to_records(series_id, data):
    """Turn a reply into {record key: {field: value}}."""

    if series_id.startswith("hud_fmr_ca"):

        d = data.get("data", {})

        rows = [
            {**r, "year": d.get("year"), "list": part,
             "code": r.get("fips_code") or r.get("code")}
            for part in ("counties", "metroareas")
            for r in d.get(part) or []
        ]

    elif data and isinstance(data[0], list):

        # Census: a header row, then values. Joined replies repeat the header.
        head = data[0]
        rows = [dict(zip(head, r)) for r in data if r != head]

    else:
        rows = data

    key = feed_for(series_id)["key"]
    records = {}

    for r in rows:

        k = tuple(str(r.get(f, "")) for f in key)

        # Never let two rows share a key: one would hide the other's changes.
        n = 2
        while k in records:
            k = k[:len(key)] + (f"#{n}",)
            n += 1

        records[k] = r

    return records


def problem_with(series_id, data):
    """Why this reply is not usable data, or None if it is fine."""

    if isinstance(data, Failed):
        return data.reason

    if not data:
        return "empty reply"

    if isinstance(data, dict) and (
        "BEAAPI" in data or "error" in data or "Header" in data
    ):
        return "an error message, not data"

    records = to_records(series_id, data)

    if not records:
        return "no records in the reply"

    # If the agency renames a field, matching records would silently go wrong.
    fields = {f for r in records.values() for f in r}
    feed = feed_for(series_id)
    renamed = [f for f in feed["key"] + feed["values"] if f not in fields]

    if renamed:
        return f"expected fields are missing: {', '.join(renamed)}"

    if series_id.startswith("census_saipe_schdist"):

        got = {r.get("state") for r in records.values()}
        missing = sorted(set(SAMPLE_STATES) - got)

        if missing:
            return f"partial reply, no data for states {', '.join(missing)}"

    return None


# ── Vintage management ────────────────────────────────────────────────────────

def vintage_files(series_id):

    safe = (
        series_id
        .replace("/", "_")
        .replace(" ", "_")
    )

    return sorted((DATA_DIR / safe).glob("*.json"))


def get_latest_vintage(series_id):
    """The newest saved vintage that holds usable data."""

    for f in reversed(vintage_files(series_id)):

        data = json.loads(f.read_text())

        if problem_with(series_id, data) is None:
            return data

    return None


def save_vintage(series_id, date, data):

    safe = (
        series_id
        .replace("/", "_")
        .replace(" ", "_")
    )

    p = DATA_DIR / safe / f"{date}.json"

    p.parent.mkdir(parents=True, exist_ok=True)

    p.write_text(
        json.dumps(data, indent=2, sort_keys=True)
    )


def compute_hash(data):

    return hashlib.sha256(
        json.dumps(
            data,
            sort_keys=True,
            default=str
        ).encode()
    ).hexdigest()[:16]


def as_text(value):
    """Text to compare by. The order of parts inside a field means nothing."""

    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)

    return str(value)


def same_value(before, after):
    """True if two published values are the same number, however written."""

    if as_text(before) == as_text(after):
        return True

    # Agencies resend 68.9 as 68.89999999999999, or 1200 as 1,200.
    try:
        return math.isclose(
            float(str(before).replace(",", "")),
            float(str(after).replace(",", "")),
            rel_tol=1e-9,
            abs_tol=1e-9
        )
    except ValueError:
        return False


def compare(series_id, old, new):
    """Compare two vintages record by record. None if nothing changed."""

    old = to_records(series_id, old)
    new = to_records(series_id, new)
    values = feed_for(series_id)["values"]

    revised = []
    labels = 0

    for k in old:

        if k not in new:
            continue

        for f in sorted(set(old[k]) | set(new[k])):

            before, after = old[k].get(f), new[k].get(f)

            if f in values and same_value(before, after):
                continue

            if as_text(before) == as_text(after):
                continue

            if f in values:
                revised.append((k, f, before, after))
            else:
                labels += 1

    added = [k for k in new if k not in old]
    gone = [k for k in old if k not in new]

    if revised:
        kind = "revision"
        sample = "; ".join(
            f"{' '.join(x for x in k if x).replace('T00:00:00.000', '')} "
            f"{f}: {before} → {after}"
            for k, f, before, after in revised[:3]
        )
    elif added or gone:
        kind = "new_data"
        sample = f"{len(added)} new records, {len(gone)} no longer listed"
    elif labels:
        kind = "label_change"
        sample = f"{labels} notes or labels changed, no numbers"
    else:
        return None

    return {
        "kind": kind,
        "values_revised": len(revised),
        "records_added": len(added),
        "records_gone": len(gone),
        "labels_changed": labels,
        "sample": sample[:300],
    }


CHANGE_COLUMNS = [
    "date", "series_id", "series_name", "agency", "kind",
    "values_revised", "records_added", "records_gone",
    "labels_changed", "sample"
]

REVISION_COLUMNS = [
    "date", "series_id", "series_name", "agency",
    "diff_count", "sample_diff"
]


def append_csv(path, columns, row):

    exists = path.exists()

    with open(path, "a", newline="", encoding="utf-8") as f:

        w = csv.writer(f)

        if not exists:
            w.writerow(columns)

        w.writerow([row[c] for c in columns])


def log_change(date, sid, name, agency, change):

    row = {
        "date": date,
        "series_id": sid,
        "series_name": name,
        "agency": agency,
        "diff_count": change["values_revised"],
        "sample_diff": change["sample"],
        **change,
    }

    append_csv(CHANGE_LOG, CHANGE_COLUMNS, row)

    if change["kind"] == "revision":
        append_csv(DIFF_LOG, REVISION_COLUMNS, row)


def process(series_id, name, agency, data, today):

    r = {
        "series_id":   series_id,
        "series_name": name,
        "agency":      agency,
        "status":      "ok",
        "diff_count":  0,
        "is_new":      False,
    }

    problem = problem_with(series_id, data)

    if problem:

        r["status"] = "fetch_failed"
        r["reason"] = problem

        # Shown as a warning on the run's page on GitHub.
        print(f"::warning::{series_id} not saved: {problem}")

        return r

    prev = get_latest_vintage(series_id)

    if prev is None:

        save_vintage(series_id, today, data)

        r["is_new"] = True

        return r

    if compute_hash(prev) == compute_hash(data):

        r["status"] = "unchanged"

        return r

    change = compare(series_id, prev, data)

    if change is None:

        # Same records in a different order.
        r["status"] = "unchanged"

        return r

    save_vintage(series_id, today, data)

    log_change(today, series_id, name, agency, change)

    r["diff_count"] = change["values_revised"]

    r["status"] = (
        "REVISED" if change["kind"] == "revision" else change["kind"]
    )

    print(f"  {change['kind']}: {change['sample'][:120]}")

    return r


# ── Main ──────────────────────────────────────────────────────────────────────

def run():

    today = datetime.date.today().isoformat()

    print(
        f"\n{'='*65}\n"
        f"  Vintage Tracker — {today}\n"
        f"{'='*65}"
    )

    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    results = []

    # ── BLS: State unemployment ───────────────────────────────────────────

    print("\n[BLS] State unemployment (LAUS)...")

    d = fetch_bls([
        f"LASST{f}0000000000003"
        for f in SAMPLE_STATES
    ])

    for sid, data in d.items():

        results.append(process(
            f"bls_laus_{sid}",
            f"State unemployment — {sid}",
            "BLS",
            data,
            today
        ))

    time.sleep(2)

    # ── BLS: State nonfarm payroll ────────────────────────────────────────

    print("\n[BLS] State nonfarm payroll (CES)...")

    d = fetch_bls([
        f"SMS{f}000000000000001"
        for f in SAMPLE_STATES
    ])

    for sid, data in d.items():

        results.append(process(
            f"bls_ces_{sid}",
            f"State payroll — {sid}",
            "BLS",
            data,
            today
        ))

    time.sleep(2)

    # ── BLS: Metro CPI ────────────────────────────────────────────────────

    print("\n[BLS] Metro CPI...")

    d = fetch_bls([
        "CUURS49ASA0",
        "CUURS12ASA0",
        "CUURS35ASA0",
        "CUURS23ASA0"
    ])

    for sid, data in d.items():

        results.append(process(
            f"bls_cpi_{sid}",
            f"Metro CPI — {sid}",
            "BLS",
            data,
            today
        ))

    time.sleep(2)

    # ── BEA: State GDP + personal income ──────────────────────────────────

    print("\n[BEA] State GDP + personal income...")

    for fips, name in zip(
        SAMPLE_STATES,
        SAMPLE_STATE_NAMES
    ):

        results.append(process(
            f"bea_sgdp_{fips}",
            f"State GDP — {name}",
            "BEA",
            fetch_bea("SQGDP9", "1", fips + "000"),
            today
        ))

        time.sleep(1)

        results.append(process(
            f"bea_pinc_{fips}",
            f"Personal income — {name}",
            "BEA",
            fetch_bea("CAINC1", "1", fips + "000"),
            today
        ))

        time.sleep(1)

    # ── Census: ACS poverty ───────────────────────────────────────────────

    print(f"\n[Census] ACS poverty ({ACS_YEAR})...")

    results.append(process(
        f"census_acs_poverty_{ACS_YEAR}",
        f"ACS poverty — {ACS_YEAR}",
        "Census",
        fetch_census_acs(
            ACS_YEAR,
            "B17001_001E,B17001_002E,NAME",
            "state:*"
        ),
        today
    ))

    time.sleep(2)

    # ── Census: ACS median income ─────────────────────────────────────────

    print(f"\n[Census] ACS median income ({ACS_YEAR})...")

    results.append(process(
        f"census_acs_income_{ACS_YEAR}",
        f"ACS median income — {ACS_YEAR}",
        "Census",
        fetch_census_acs(
            ACS_YEAR,
            "B19013_001E,NAME",
            "state:*"
        ),
        today
    ))

    time.sleep(2)

# ── Census: SAIPE poverty estimates ───────────────────────────────────

    print("\n[Census] SAIPE poverty estimates (2023)...")

    results.append(process(
        "census_saipe_2023",
        "SAIPE state poverty estimates 2023",
        "Census",
        fetch_encoded(
            "https://api.census.gov/data/timeseries/poverty/saipe",
            {
                "get": "NAME,SAEPOVRT0_17_PT,SAEPOVRTALL_PT",
                "for": "state:*",
                "time": "2023",
                **({"key": CENSUS_API_KEY} if CENSUS_API_KEY else {})
            }
        ),
        today
    ))

    time.sleep(2)

    # ── Census: SAIPE school district poverty ─────────────────────────────

    print("\n[Census] SAIPE school district poverty estimates (2023)...")

    _saipe_key = f"&key={CENSUS_API_KEY}" if CENSUS_API_KEY else ""
    _all_districts = []
    for _fips in SAMPLE_STATES:
        _url = (
            "https://api.census.gov/data/timeseries/poverty/saipe/schdist"
            "?get=SD_NAME,SAEPOV5_17RV_PT,SAEPOVRAT5_17RV_PT"
            f"&for=school%20district%20(unified):*"
            f"&in=state:{_fips}"
            "&YEAR=2023"
            + _saipe_key
        )
        _data = fetch_json(_url)
        if not isinstance(_data, Failed):
            _all_districts.extend(_data)
        time.sleep(1)

    results.append(process(
        "census_saipe_schdist_2023",
        "SAIPE school district poverty estimates 2023",
        "Census",
        _all_districts,
        today
    ))

    time.sleep(2)

    # ── CDC: Provisional drug overdose deaths ─────────────────────────────

    print("\n[CDC] Provisional drug overdose deaths...")

    results.append(process(
        "cdc_overdose_provisional",
        "Provisional drug overdose deaths",
        "CDC",
        fetch_cdc(
            "xkb8-kh2a",
            {
                "$limit": "5000",
                "$order": "year DESC, month DESC"
            }
        ),
        today
    ))

    # ── CDC: Weekly flu/pneumonia/COVID deaths by state ──────────────────

    print("\n[CDC] Weekly flu/pneumonia/COVID deaths by state...")

    results.append(process(
        "cdc_weekly_flu_pneumonia",
        "Weekly flu/pneumonia/COVID deaths by state",
        "CDC",
        fetch_cdc_table("r8kw-7aab"),
        today
    ))

    time.sleep(2)

    # ── CDC: BRFSS behavioral risk ────────────────────────────────────────

    print("\n[CDC] BRFSS behavioral risk...")

    results.append(process(
        "cdc_brfss",
        "BRFSS behavioral risk estimates",
        "CDC",
        # Results for all adults. The full table also splits them by age, sex,
        # race, income and education: over a million rows since 2021.
        fetch_cdc_table(
            "dttw-5yxu",
            limit=100000,
            where="year>2020 AND breakoutid='BO1'",
            select=(
                "year,locationabbr,topic,questionid,question,responseid,"
                "response,breakoutid,break_out,data_value_type,data_value,"
                "confidence_limit_low,confidence_limit_high,sample_size,"
                "data_value_footnote"
            )
        ),
        today
    ))

    time.sleep(2)

    # ── EPA: AQS PM2.5 ────────────────────────────────────────────────────

    print("\n[EPA] AQS PM2.5...")

    results.append(process(
        "epa_aqs_pm25_ca",
        "AQS PM2.5 — California",
        "EPA",
        fetch_aqs("06", 2023),
        today
    ))

    time.sleep(2)

    # ── EPA: TRI toxic releases ───────────────────────────────────────────

    print("\n[EPA] TRI toxic releases...")

    results.append(process(
        "epa_tri_ca_2022",
        "TRI toxic releases — CA 2022",
        "EPA",
        fetch_json(
            "https://data.epa.gov/efservice/tri_facility/state_abbr/=/CA/reporting_year/=/2022/rows/0:100/JSON"
        ),
        today
    ))

    time.sleep(2)

    # ── HUD: Fair Market Rents (state list) ──────────────────────────────

    print("\n[HUD] Fair Market Rents...")

    if HUD_API_TOKEN:

        results.append(process(
            "hud_fmr_states",
            "Fair Market Rents — states",
            "HUD",
            fetch_json(
                "https://www.huduser.gov/hudapi/public/fmr/listStates",
                headers={
                    "Authorization": f"Bearer {HUD_API_TOKEN}"
                }
            ),
            today
        ))

    else:
        print("  [SKIP] set HUD_API_TOKEN")

    time.sleep(2)

    # ── HUD: Fair Market Rents (California detail) ────────────────────────

    print("\n[HUD] Fair Market Rents — California detail...")

    if HUD_API_TOKEN:

        results.append(process(
            "hud_fmr_ca_detail",
            "Fair Market Rents — California detail",
            "HUD",
            fetch_json(
                "https://www.huduser.gov/hudapi/public/fmr/statedata/CA",
                headers={
                    "Authorization": f"Bearer {HUD_API_TOKEN}"
                }
            ),
            today
        ))

    else:
        print("  [SKIP] set HUD_API_TOKEN")

    time.sleep(2)

    # ── Summary ───────────────────────────────────────────────────────────

    print(f"\n{'─'*65}")

    revised = [
        r for r in results
        if r["status"] == "REVISED"
    ]

    failed = [
        r for r in results
        if r["status"] == "fetch_failed"
    ]

    new_ = [
        r for r in results
        if r.get("is_new")
    ]

    unchanged = [
        r for r in results
        if r["status"] == "unchanged"
    ]

    updated = [
        r for r in results
        if r["status"] in ("new_data", "label_change")
    ]

    print(f"  Polled    : {len(results)}")
    print(f"  New       : {len(new_)}")
    print(f"  Unchanged : {len(unchanged)}")
    print(f"  Updated   : {len(updated)}")
    print(f"  REVISED ⚠️ : {len(revised)}")
    print(f"  Failed    : {len(failed)}")

    summary = {
        "date": today,
        "total": len(results),
        "new": len(new_),
        "unchanged": len(unchanged),
        "updated": len(updated),
        "revised": len(revised),
        "failed": len(failed),
        "revisions": [
            {
                "series": r["series_id"],
                "name": r["series_name"],
                "agency": r["agency"],
                "diffs": r["diff_count"]
            }
            for r in revised
        ],
        "results": results,
    }

    SUMMARY_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    SUMMARY_FILE.write_text(
        json.dumps(summary, indent=2)
    )

    meta = (
        json.loads(META_FILE.read_text())
        if META_FILE.exists()
        else {}
    )

    if "started" not in meta:
        meta["started"] = today

    meta["last_run"] = today

    meta["total_runs"] = (
        meta.get("total_runs", 0) + 1
    )

    meta["total_revisions_detected"] = (
        meta.get("total_revisions_detected", 0)
        + len(revised)
    )

    META_FILE.write_text(
        json.dumps(meta, indent=2)
    )

    print(
        f"\n✓ Done — {DATA_DIR}\n"
        f"{'='*65}\n"
    )


if __name__ == "__main__":
    run()
