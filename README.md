# Walmart Marketplace Toolkit

Internal toolkit for Walmart Marketplace data analysis.

## Setup

1. Install Python 3.12+
2. `pip install -r requirements.txt`
3. Copy `.env.example` to `~/.env` and fill in production credentials
4. `chmod 600 ~/.env`
5. Verify connectivity: `python walmart_connection_test.py`

## Security

- Credentials live in `~/.env`, NEVER in this repo
- Audit outputs (`audits/`) are gitignored — they contain catalog and revenue data
- See `SECURITY.md` for credential rotation procedure

## Scripts

- `walmart_connection_test.py` — verify API connectivity
- `walmart_audit_v4.py` — pull most recent ITEM report and analyze blanks
- (more to come)
