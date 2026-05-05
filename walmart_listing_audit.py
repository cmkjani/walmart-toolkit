"""
walmart_listing_audit.py  (v2 — corrected reports endpoints)
============================================================
Joins three sources from Walmart Marketplace into one prioritized fix-list:

    1. Item Report          -> every attribute for every SKU (blanks visible)
    2. Listing Quality API  -> Walmart's own quality scores per item
    3. Item Performance     -> revenue per SKU (so we fix money-makers first)

Output: ./walmart_audit/{env}/{timestamp}/prioritized_fix_list.csv

Reads credentials from ~/.env:
    WMT_ENV=production
    WMT_CLIENT_ID=...
    WMT_CLIENT_SECRET=...
"""

import base64
import gzip
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv

# ============================================================================
# CONFIG
# ============================================================================
load_dotenv(dotenv_path=Path.home() / ".env", override=False)

ENV           = os.environ.get("WMT_ENV", "").lower().strip()
CLIENT_ID     = os.environ.get("WMT_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("WMT_CLIENT_SECRET", "").strip()

if not CLIENT_ID or not CLIENT_SECRET:
    sys.exit("Missing WMT_CLIENT_ID / WMT_CLIENT_SECRET in ~/.env")
if ENV not in ("sandbox", "production"):
    sys.exit(f"WMT_ENV must be 'sandbox' or 'production' (got '{ENV}')")

print(f"=== Running against: {ENV.upper()} "
      f"(client_id fingerprint: {CLIENT_ID[:6]}...{CLIENT_ID[-4:]}) ===")

BASE = "https://marketplace.walmartapis.com"

RUN_ID  = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
OUT_DIR = Path("./walmart_audit") / ENV / RUN_ID
OUT_DIR.mkdir(parents=True, exist_ok=True)
print(f"    output -> {OUT_DIR.resolve()}")

PERF_DAYS_BACK = 90
W_BLANKS  = 0.35
W_QUALITY = 0.35
W_REVENUE = 0.30

SELLER_CONTROLLABLE = [
    "ProductName", "ShelfDescription", "LongDescription",
    "PrimaryImageUrl", "AdditionalImageUrls",
    "Brand", "ProductId", "ProductIdType",
    "Price", "ShippingWeight", "ShippingDimensions",
    "LagTime", "ProductCondition",
]

# ============================================================================
# AUTH (cached)
# ============================================================================
_token_cache = {"value": None, "exp": 0.0}

def get_token() -> str:
    if _token_cache["value"] and time.time() < _token_cache["exp"]:
        return _token_cache["value"]
    creds = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    r = requests.post(
        f"{BASE}/v3/token",
        headers={
            "Authorization": f"Basic {creds}",
            "WM_QOS.CORRELATION_ID": str(uuid.uuid4()),
            "WM_SVC.NAME": "Walmart Marketplace",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"grant_type": "client_credentials"},
        timeout=30,
    )
    r.raise_for_status()
    j = r.json()
    _token_cache["value"] = j["access_token"]
    _token_cache["exp"]   = time.time() + j["expires_in"] - 30
    return _token_cache["value"]

def headers(extra: dict | None = None) -> dict:
    h = {
        "WM_SEC.ACCESS_TOKEN": get_token(),
        "WM_QOS.CORRELATION_ID": str(uuid.uuid4()),
        "WM_SVC.NAME": "Walmart Marketplace",
        "Accept": "application/json",
    }
    if extra:
        h.update(extra)
    return h

# ============================================================================
# REPORTS  (corrected endpoints: /v3/reports/requests, not /reportRequests)
# ============================================================================
REPORTS_PATH = "/v3/reports/requests"

def request_report(report_type: str, extra: dict | None = None) -> str:
    body = {"reportType": report_type, "format": "CSV"}
    if extra:
        body.update(extra)
    r = requests.post(
        f"{BASE}{REPORTS_PATH}",
        headers=headers({"Content-Type": "application/json"}),
        json=body,
        timeout=60,
    )
    if r.status_code >= 400:
        raise RuntimeError(
            f"request_report({report_type}) HTTP {r.status_code}: {r.text[:400]}"
        )
    j = r.json()
    return j.get("requestId") or j.get("requestID")

def wait_for_report(request_id: str,
                    poll_secs: int = 60,
                    max_wait_min: int = 90) -> dict:
    deadline = time.time() + max_wait_min * 60
    while time.time() < deadline:
        r = requests.get(
            f"{BASE}{REPORTS_PATH}/{request_id}",
            headers=headers(),
            timeout=30,
        )
        if r.status_code >= 400:
            raise RuntimeError(
                f"status check HTTP {r.status_code}: {r.text[:400]}"
            )
        j = r.json()
        status = (j.get("status") or "").upper()
        print(f"  [{request_id[:8]}] status={status}")
        if status == "COMPLETED":
            return j
        if status in ("FAILED", "ERROR"):
            raise RuntimeError(f"Report {request_id} {status}: {json.dumps(j)[:300]}")
        time.sleep(poll_secs)
    raise TimeoutError(f"Report {request_id} not COMPLETED after {max_wait_min} min")

def download_report(status_payload: dict, out_path: Path) -> Path:
    url = status_payload.get("downloadUrl")
    if not url:
        raise RuntimeError(
            f"No downloadUrl in status payload: {json.dumps(status_payload)[:300]}"
        )
    r = requests.get(url, headers=headers(), timeout=300, stream=True)
    if r.status_code >= 400:
        # Some download URLs are pre-signed and reject our auth headers
        r = requests.get(url, timeout=300, stream=True)
        r.raise_for_status()
    raw = r.content
    try:
        raw = gzip.decompress(raw)
    except OSError:
        pass
    out_path.write_bytes(raw)
    return out_path

# ============================================================================
# LISTING QUALITY DETAILS
# ============================================================================
def fetch_listing_quality_all() -> list[dict]:
    items: list[dict] = []
    next_cursor: str | None = None
    page = 0
    while True:
        url = f"{BASE}/v3/insights/items/listingQuality/details?limit=200"
        if next_cursor:
            url += f"&nextCursor={next_cursor}"
        r = requests.post(
            url,
            headers=headers({"Content-Type": "application/json"}),
            json={},
            timeout=60,
        )
        if r.status_code == 429:
            time.sleep(5)
            continue
        if r.status_code >= 400:
            print(f"  listing-quality HTTP {r.status_code}: {r.text[:300]}")
            print("  (continuing without listing quality data)")
            return items
        j = r.json()
        batch = j.get("itemDetails") or j.get("items") or j.get("payload") or []
        items.extend(batch)
        page += 1
        print(f"  listing-quality page {page}: +{len(batch)} (total {len(items)})")
        next_cursor = j.get("nextCursor")
        if not next_cursor or not batch:
            break
        time.sleep(0.3)
    return items

# ============================================================================
# AUDIT LOGIC
# ============================================================================
def is_blank(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and pd.isna(v):
        return True
    s = str(v).strip()
    return s == "" or s.lower() in ("nan", "none", "null")

def build_priority(items_csv, perf_csv, lq_records):
    items = pd.read_csv(items_csv, dtype=str)
    items.columns = [c.strip() for c in items.columns]

    present = [c for c in SELLER_CONTROLLABLE if c in items.columns]
    if not present:
        raise RuntimeError(
            f"None of expected columns found. Got: {list(items.columns)[:15]}..."
        )
    blanks = items[present].applymap(is_blank).sum(axis=1)
    items["blank_field_count"] = blanks
    items["blank_field_pct"]   = blanks / len(present)

    if lq_records:
        lq = pd.json_normalize(lq_records)
        rename = {}
        for c in lq.columns:
            cl = c.lower()
            if cl == "sku" or cl.endswith(".sku"):
                rename[c] = "SKU"
            elif "overall" in cl and "score" in cl:
                rename[c] = "lq_overall"
            elif "content" in cl and "score" in cl:
                rename[c] = "lq_content"
            elif "offer" in cl and "score" in cl:
                rename[c] = "lq_offer"
            elif ("ratings" in cl or "review" in cl) and "score" in cl:
                rename[c] = "lq_ratings"
        lq = lq.rename(columns=rename)
        keep = [c for c in ("SKU", "lq_overall", "lq_content", "lq_offer", "lq_ratings")
                if c in lq.columns]
        if "SKU" in keep:
            items = items.merge(lq[keep].drop_duplicates("SKU"), on="SKU", how="left")
    if "lq_overall" not in items.columns:
        items["lq_overall"] = pd.NA

    if perf_csv.exists():
        perf = pd.read_csv(perf_csv, dtype=str)
        perf.columns = [c.strip() for c in perf.columns]
        rev_col = next(
            (c for c in perf.columns if c.lower() in (
                "grosssales", "gross_sales", "gmv",
                "revenue", "totalsales", "total_sales", "sales",
            )),
            None,
        )
        sku_col = next((c for c in perf.columns if c.lower() == "sku"), None)
        if rev_col and sku_col:
            perf["_rev"] = pd.to_numeric(perf[rev_col], errors="coerce").fillna(0)
            rev = (perf.groupby(sku_col, as_index=False)["_rev"]
                       .sum()
                       .rename(columns={sku_col: "SKU", "_rev": "revenue"}))
            items = items.merge(rev, on="SKU", how="left")
        else:
            print(f"  (no SKU/revenue cols in perf report; "
                  f"got {list(perf.columns)[:8]}...)")
            items["revenue"] = 0.0
    else:
        items["revenue"] = 0.0
    items["revenue"] = pd.to_numeric(items["revenue"], errors="coerce").fillna(0.0)

    blank_n = items["blank_field_pct"].fillna(0).clip(0, 1)
    lq_num  = pd.to_numeric(items["lq_overall"], errors="coerce")
    lq_n    = (1 - lq_num / 100).fillna(0).clip(0, 1)
    rev     = items["revenue"]
    rev_n   = (rev / rev.max()) if rev.max() > 0 else pd.Series(0, index=rev.index)

    items["priority_score"] = (
        W_BLANKS  * blank_n
      + W_QUALITY * lq_n
      + W_REVENUE * rev_n
    )
    items["likely_brand_locked"] = items.get("ProductName", "").apply(is_blank)
    return items.sort_values("priority_score", ascending=False)

# ============================================================================
# MAIN
# ============================================================================
def main():
    manifest = {
        "run_id": RUN_ID,
        "environment": ENV,
        "client_id_fingerprint": f"{CLIENT_ID[:6]}...{CLIENT_ID[-4:]}",
        "perf_window_days": PERF_DAYS_BACK,
        "weights": {"blanks": W_BLANKS, "quality": W_QUALITY, "revenue": W_REVENUE},
    }
    (OUT_DIR / "_manifest.json").write_text(json.dumps(manifest, indent=2))

    print("\n1/5 Requesting Item Report...")
    item_req = request_report("ITEM")
    print(f"    requestId: {item_req}")

    print(f"\n2/5 Requesting Item Performance Report (last {PERF_DAYS_BACK} days)...")
    end   = time.strftime("%Y-%m-%d", time.gmtime())
    start = time.strftime("%Y-%m-%d",
                          time.gmtime(time.time() - PERF_DAYS_BACK * 86400))
    perf_req = None
    try:
        perf_req = request_report(
            "ITEM_PERFORMANCE",
            {"startDate": start, "endDate": end},
        )
        print(f"    requestId: {perf_req}")
    except Exception as e:
        print(f"    skipped (revenue weight will be 0): {e}")

    print("\n3/5 Pulling Listing Quality Details...")
    lq_records = fetch_listing_quality_all()
    (OUT_DIR / "listing_quality_raw.json").write_text(json.dumps(lq_records, indent=2))
    print(f"    {len(lq_records)} records saved")

    print("\n4/5 Waiting for reports to finish (typically 15-45 min)...")
    item_status = wait_for_report(item_req)
    items_csv = download_report(item_status, OUT_DIR / "item_report.csv")
    print(f"    item report -> {items_csv}")

    perf_csv = OUT_DIR / "item_performance.csv"
    if perf_req:
        perf_status = wait_for_report(perf_req)
        download_report(perf_status, perf_csv)
        print(f"    perf report -> {perf_csv}")

    print("\n5/5 Building prioritized fix-list...")
    df = build_priority(items_csv, perf_csv, lq_records)
    out = OUT_DIR / "prioritized_fix_list.csv"
    df.to_csv(out, index=False)

    cols = [c for c in (
        "SKU", "ProductName", "blank_field_count",
        "lq_overall", "revenue", "priority_score",
    ) if c in df.columns]
    print("\nTop 20 to fix first:\n")
    print(df.head(20)[cols].to_string(index=False))
    print(f"\nFull list -> {out}")

if __name__ == "__main__":
    main()
