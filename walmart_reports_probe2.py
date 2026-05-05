"""
walmart_reports_probe2.py
=========================
Narrows down (a) the exact Content-Type the report-request endpoint
expects, and (b) the real path of the Listing Quality Details endpoint.
"""

import base64
import os
import sys
import uuid
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path.home() / ".env", override=False)
CLIENT_ID     = os.environ["WMT_CLIENT_ID"].strip()
CLIENT_SECRET = os.environ["WMT_CLIENT_SECRET"].strip()
ENV           = os.environ["WMT_ENV"].lower().strip()

BASE = "https://marketplace.walmartapis.com"

# Token
creds = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
TOKEN = requests.post(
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
).json()["access_token"]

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

def show(label, r):
    snip = ""
    try:
        j = r.json()
        if isinstance(j, dict):
            if "error" in j or "errors" in j:
                err = j.get("error") or j.get("errors")
                if isinstance(err, list) and err:
                    snip = (err[0].get("description") or err[0].get("message") or str(err[0]))[:140]
                elif isinstance(err, dict):
                    snip = (err.get("description") or err.get("message") or str(err))[:140]
            else:
                snip = "OK keys: " + ", ".join(list(j.keys())[:5])
        else:
            snip = str(j)[:120]
    except Exception:
        snip = r.text[:120]
    marker = "OK  " if 200 <= r.status_code < 300 else "FAIL"
    print(f"  [{marker}] {r.status_code}  {label}")
    if snip:
        print(f"          -> {snip}")
    print()

# ============================================================
# PART 1: Find the right Content-Type for report-request
# ============================================================
print("=" * 60)
print("PART 1: Content-Type variants for /v3/reports/reportRequests")
print("=" * 60 + "\n")

URL = f"{BASE}/v3/reports/reportRequests?reportType=ITEM&reportVersion=v1"

variants = [
    ("no body, no Content-Type",
     dict(headers=H())),
    ("no body, Content-Type: application/json",
     dict(headers=H({"Content-Type": "application/json"}))),
    ("body={}, Content-Type: application/json",
     dict(headers=H({"Content-Type": "application/json"}), json={})),
    ("Content-Type: application/xml, empty body",
     dict(headers=H({"Content-Type": "application/xml"}), data="")),
    ("Content-Type: text/plain, empty body",
     dict(headers=H({"Content-Type": "text/plain"}), data="")),
    ("Content-Length: 0, no Content-Type",
     dict(headers=H({"Content-Length": "0"}))),
]

for label, kw in variants:
    try:
        r = requests.post(URL, timeout=20, **kw)
        show(label, r)
    except Exception as e:
        print(f"  [ERR ]      {label}\n          -> {e}\n")

# ============================================================
# PART 2: Probe alternate Listing Quality paths
# ============================================================
print("=" * 60)
print("PART 2: Alternate paths for Listing Quality Details")
print("=" * 60 + "\n")

lq_candidates = [
    ("GET  /v3/insights/items/listingQuality/details?limit=1",
     "GET",  f"{BASE}/v3/insights/items/listingQuality/details?limit=1",
     dict(headers=H())),
    ("GET  /v3/insights/listingQuality/items?limit=1",
     "GET",  f"{BASE}/v3/insights/listingQuality/items?limit=1",
     dict(headers=H())),
    ("GET  /v3/insights/item/listingQuality/items?limit=1",
     "GET",  f"{BASE}/v3/insights/item/listingQuality/items?limit=1",
     dict(headers=H())),
    ("GET  /v3/insights/listingQuality?limit=1",
     "GET",  f"{BASE}/v3/insights/listingQuality?limit=1",
     dict(headers=H())),
    ("GET  /v3/insights/listingQuality",
     "GET",  f"{BASE}/v3/insights/listingQuality",
     dict(headers=H())),
    ("GET  /v3/insights",
     "GET",  f"{BASE}/v3/insights",
     dict(headers=H())),
]

for label, method, url, kw in lq_candidates:
    try:
        r = requests.request(method, url, timeout=20, **kw)
        show(label, r)
    except Exception as e:
        print(f"  [ERR ]      {label}\n          -> {e}\n")

# ============================================================
# PART 3: Sanity check — list our existing report requests
# ============================================================
print("=" * 60)
print("PART 3: Recent report-request history (proves what works for us)")
print("=" * 60 + "\n")

try:
    r = requests.get(f"{BASE}/v3/reports/reportRequests", headers=H(), timeout=20)
    if r.status_code == 200:
        j = r.json()
        total = j.get("totalCount", 0)
        recent = (j.get("requests") or [])[:5]
        print(f"  Total recent requests in your account: {total}")
        if recent:
            print("  Most recent:")
            for req in recent:
                print(f"    type={req.get('reportType', '?')}  "
                      f"status={req.get('requestStatus', req.get('status', '?'))}  "
                      f"id={req.get('requestId', req.get('requestID', '?'))[:16]}...  "
                      f"submitted={req.get('requestSubmissionDate', '?')}")
        else:
            print("  No recent report requests on file.")
    else:
        print(f"  list call returned {r.status_code}: {r.text[:200]}")
except Exception as e:
    print(f"  ERR: {e}")
