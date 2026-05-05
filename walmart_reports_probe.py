"""
walmart_reports_probe.py
========================
Walmart's docs show 3 different paths for "create a report request".
Their gateway is rejecting two of them. This script tries all known
variants and tells us which one your account actually accepts.

Read-only. Nothing is saved to disk. No reports are actually generated
unless an endpoint accepts the request -- in which case we cancel/ignore
and just record the success.

Usage:
    python walmart_reports_probe.py
"""

import base64
import json
import os
import sys
import uuid
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path.home() / ".env", override=False)

CLIENT_ID     = os.environ.get("WMT_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("WMT_CLIENT_SECRET", "").strip()
ENV           = os.environ.get("WMT_ENV", "").lower().strip()

if not CLIENT_ID or not CLIENT_SECRET or ENV not in ("sandbox", "production"):
    sys.exit("Set WMT_CLIENT_ID / WMT_CLIENT_SECRET / WMT_ENV in ~/.env")

BASE = "https://marketplace.walmartapis.com"
print(f"=== Probing {ENV.upper()} (client {CLIENT_ID[:6]}...{CLIENT_ID[-4:]}) ===\n")

# ---- Get a token ----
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
TOKEN = r.json()["access_token"]
print(f"Token OK\n")

def H(extra=None):
    h = {
        "WM_SEC.ACCESS_TOKEN": TOKEN,
        "WM_QOS.CORRELATION_ID": str(uuid.uuid4()),
        "WM_SVC.NAME": "Walmart Marketplace",
        "Accept": "application/json",
    }
    if extra:
        h.update(extra)
    return h

# Each candidate is (label, method, url, kwargs)
CANDIDATES = [
    # Variant A: legacy path with query-string params (per Buy Box doc)
    (
        "A. POST /v3/reports/reportRequests?reportType=ITEM&reportVersion=v1",
        "POST",
        f"{BASE}/v3/reports/reportRequests?reportType=ITEM&reportVersion=v1",
        {"headers": H()},
    ),
    # Variant B: legacy path with JSON body (per old item-report doc)
    (
        "B. POST /v3/reports/reportRequests  (JSON body)",
        "POST",
        f"{BASE}/v3/reports/reportRequests",
        {
            "headers": H({"Content-Type": "application/json"}),
            "json": {"reportType": "ITEM", "format": "CSV"},
        },
    ),
    # Variant C: new path with JSON body (per current workflow doc)
    (
        "C. POST /v3/reports/requests  (JSON body)",
        "POST",
        f"{BASE}/v3/reports/requests",
        {
            "headers": H({"Content-Type": "application/json"}),
            "json": {"reportType": "ITEM", "format": "CSV"},
        },
    ),
    # Variant D: GET-based legacy "getReport" pattern (used for buy-box, recon)
    (
        "D. GET  /v3/getReport?type=item&version=4",
        "GET",
        f"{BASE}/v3/getReport?type=item&version=4",
        {"headers": H()},
    ),
    # Variant E: the LIST endpoint (just to see what your account exposes)
    (
        "E. GET  /v3/reports/reportRequests  (list)",
        "GET",
        f"{BASE}/v3/reports/reportRequests",
        {"headers": H()},
    ),
    # Variant F: same list endpoint, new path
    (
        "F. GET  /v3/reports/requests  (list)",
        "GET",
        f"{BASE}/v3/reports/requests",
        {"headers": H()},
    ),
    # Variant G: Listing Quality Details — the OTHER endpoint our audit needs
    (
        "G. POST /v3/insights/items/listingQuality/details",
        "POST",
        f"{BASE}/v3/insights/items/listingQuality/details?limit=1",
        {
            "headers": H({"Content-Type": "application/json"}),
            "json": {},
        },
    ),
]

results = []
for label, method, url, kw in CANDIDATES:
    try:
        r = requests.request(method, url, timeout=20, **kw)
        status = r.status_code
        # Try to extract error message succinctly
        snippet = ""
        try:
            j = r.json()
            if isinstance(j, dict):
                if "error" in j:
                    err = j["error"]
                    if isinstance(err, list) and err:
                        snippet = err[0].get("description", "")[:120]
                    elif isinstance(err, dict):
                        snippet = err.get("description", "")[:120]
                else:
                    # Success — show a few keys
                    snippet = "keys: " + ", ".join(list(j.keys())[:5])
            else:
                snippet = str(j)[:100]
        except Exception:
            snippet = r.text[:100]
        marker = "OK  " if 200 <= status < 300 else "FAIL"
        print(f"  [{marker}] {status}  {label}")
        if snippet:
            print(f"          -> {snippet}")
        results.append((label, status, snippet))
    except Exception as e:
        print(f"  [ERR ] ---  {label}")
        print(f"          -> {e}")
        results.append((label, None, str(e)))
    print()

# ---- Summary ----
print("=" * 60)
print("SUMMARY")
print("=" * 60)
working = [(l, s) for l, s, _ in results if s and 200 <= s < 300]
if not working:
    print("\n  No report endpoint is accepting requests for this account.")
    print("  This usually means one of:")
    print("    1. Your account doesn't have the 'Reports' API scope enabled.")
    print("       Go to Seller Center -> Settings -> Permissions -> API role")
    print("       and confirm Reports access is granted.")
    print("    2. Your account is too new -- new sellers sometimes wait 24-48h")
    print("       after first item ingestion before reports become available.")
    print("    3. You're authenticated as a Solution Provider, not directly")
    print("       as a seller, which requires a different endpoint flow.")
    print("\n  In any case, we can pivot the audit to use the Items API")
    print("  directly (GET /v3/items + GET /v3/items/{sku}) which we know")
    print("  works for your account. That will pull all attributes for all")
    print("  7,842 SKUs in ~15-20 minutes via direct API calls instead of")
    print("  going through the report system.")
else:
    print("\n  The following endpoints WORK for your account:\n")
    for label, status in working:
        print(f"    [{status}] {label}")
    print("\n  We'll update the audit script to use the working variant.")
