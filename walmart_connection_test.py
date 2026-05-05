"""
walmart_connection_test.py
==========================
Smoke test for Walmart Marketplace API connectivity.

What it does:
  1. Loads WMT_CLIENT_ID / WMT_CLIENT_SECRET / WMT_ENV from ~/.env
  2. Requests an OAuth access token
  3. Calls a harmless health endpoint to confirm the token works
  4. Prints a clear PASS/FAIL summary and exits 0 (success) or non-zero (fail)

This script is READ-ONLY and makes no changes to your catalog.

Usage:
    pip install requests python-dotenv
    python walmart_connection_test.py

Exit codes:
    0  = connection successful, safe to run the full audit
    1  = missing or malformed credentials in .env
    2  = OAuth token request failed (bad credentials, network, etc.)
    3  = token obtained but API call failed
"""

import base64
import os
import sys
import uuid
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE = "https://marketplace.walmartapis.com"


def fail(code: int, msg: str) -> None:
    print(f"\n  FAIL: {msg}\n")
    sys.exit(code)


def ok(msg: str) -> None:
    print(f"  OK   {msg}")


# ---------------------------------------------------------------------------
# 1. Load credentials
# ---------------------------------------------------------------------------
print("Walmart Marketplace API connection test")
print("=" * 50)

env_path = Path.home() / ".env"
if not env_path.exists():
    fail(1, f"No .env file found at {env_path}")

load_dotenv(dotenv_path=env_path, override=False)

ENV           = os.environ.get("WMT_ENV", "").lower().strip()
CLIENT_ID     = os.environ.get("WMT_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("WMT_CLIENT_SECRET", "").strip()

if not CLIENT_ID or not CLIENT_SECRET:
    fail(1, "WMT_CLIENT_ID and/or WMT_CLIENT_SECRET missing from ~/.env")
if ENV not in ("sandbox", "production"):
    fail(1, f"WMT_ENV must be 'sandbox' or 'production' (got: '{ENV}')")

ok(f"Loaded creds from {env_path}")
ok(f"Environment:    {ENV.upper()}")
ok(f"Client ID:      {CLIENT_ID[:6]}...{CLIENT_ID[-4:]}  (length {len(CLIENT_ID)})")

# ---------------------------------------------------------------------------
# 2. Request OAuth token
# ---------------------------------------------------------------------------
print("\nStep 1/2: Requesting OAuth access token...")

creds_b64 = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
try:
    r = requests.post(
        f"{BASE}/v3/token",
        headers={
            "Authorization": f"Basic {creds_b64}",
            "WM_QOS.CORRELATION_ID": str(uuid.uuid4()),
            "WM_SVC.NAME": "Walmart Marketplace",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"grant_type": "client_credentials"},
        timeout=15,
    )
except requests.exceptions.ConnectionError as e:
    fail(2, f"Network error reaching {BASE}: {e}")
except requests.exceptions.Timeout:
    fail(2, "Token request timed out after 15s -- check your network")

if r.status_code == 401:
    fail(2, "401 Unauthorized -- credentials rejected. Check WMT_CLIENT_ID / "
            "WMT_CLIENT_SECRET match the environment in WMT_ENV.")
if r.status_code != 200:
    fail(2, f"Token request returned HTTP {r.status_code}: {r.text[:300]}")

try:
    token_data = r.json()
    access_token = token_data["access_token"]
    expires_in   = token_data.get("expires_in", "?")
except (ValueError, KeyError) as e:
    fail(2, f"Token response malformed: {e}\nBody: {r.text[:300]}")

ok(f"Token obtained (expires in {expires_in}s)")

# ---------------------------------------------------------------------------
# 3. Verify token with a real API call
# ---------------------------------------------------------------------------
print("\nStep 2/2: Verifying token with a live API call...")

# Pull just 1 item -- minimal payload, confirms auth + scope work end-to-end.
try:
    r = requests.get(
        f"{BASE}/v3/items?limit=1",
        headers={
            "WM_SEC.ACCESS_TOKEN": access_token,
            "WM_QOS.CORRELATION_ID": str(uuid.uuid4()),
            "WM_SVC.NAME": "Walmart Marketplace",
            "Accept": "application/json",
        },
        timeout=30,
    )
except requests.exceptions.RequestException as e:
    fail(3, f"API call failed: {e}")

if r.status_code == 401:
    fail(3, "401 on items call -- token rejected. Possible scope issue.")
if r.status_code == 403:
    fail(3, "403 Forbidden -- account lacks permission for /v3/items.")
if r.status_code != 200:
    fail(3, f"Items call returned HTTP {r.status_code}: {r.text[:300]}")

try:
    j = r.json()
    total_items = j.get("totalItems", "unknown")
    sample = (j.get("ItemResponse") or [{}])[0]
    sample_sku = sample.get("sku", "(none)")
except ValueError:
    fail(3, f"Items response not valid JSON: {r.text[:300]}")

ok(f"API responded successfully")
ok(f"Total items in catalog: {total_items}")
ok(f"Sample SKU returned:    {sample_sku}")

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print("\n" + "=" * 50)
print(f"  PASS: Connected to Walmart Marketplace [{ENV.upper()}]")
print("=" * 50)

if ENV == "production" and isinstance(total_items, int) and total_items < 10:
    print("\n  WARNING: production env reports very few items. Either your")
    print("  catalog really is small, or these may be sandbox keys mislabeled.")
elif ENV == "sandbox" and isinstance(total_items, int) and total_items > 100:
    print("\n  WARNING: sandbox env reports many items. Verify these are not")
    print("  production keys mislabeled in WMT_ENV.")

print("\nSafe to proceed with the full audit script.")
sys.exit(0)
