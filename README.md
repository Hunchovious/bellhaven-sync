# Bellhaven CRM sync

Keeps the CRM's Bellhaven ownership links in line with the Bellhaven website.

```
scraper.py   -> every community on the site (directory pages + homepage-only links)
crm.py       -> thin API client (reads; writes only called from the review app)
matcher.py   -> hybrid matching + classification into proposals (no writes)
store.py     -> SQLite queue; fingerprint keys make re-runs safe
pipeline.py  -> the daily job: scrape -> read CRM -> match -> queue
app.py       -> local review app; Approve executes the API calls, Reject records the decision
```

## Run it

```
pip install -r requirements.txt
set BH_TOKEN=your-token          # PowerShell: $env:BH_TOKEN="your-token"   macOS/Linux: export BH_TOKEN=...
python scraper.py                # check: 35 locations incl. Bellhaven Meadows of Findlay
python pipeline.py               # queues proposals
python app.py                    # open http://localhost:5000
```

Run `python pipeline.py` again: it should report 0 new proposals.

## Proposal types

| Kind | Meaning | CRM write on approve |
|---|---|---|
| CHOW | Wrong parent, revenue AND AR > 0 | POST new account under Bellhaven; PATCH old `chow_current_account` |
| REPARENT | Wrong/missing parent, not both revenue and AR | PATCH `parent_id` |
| RENAME | Stale name (or low-priority cosmetic variant) | PATCH `name` |
| ADDRESS | Street or zip differs from website | PATCH `billing_street`, `billing_zip` |
| DUPLICATE_GROUP | Several accounts at one building. Rule pre-selects a survivor; reviewer confirms or switches | PATCH each other copy: `duplicate_of_account`, `status=Inactive`, `note`. Survivor fixes follow on the next run |
| DUPLICATE | Bellhaven account sold, no AR, new owner's account exists | PATCH `duplicate_of_account`, `status=Inactive`, `note` |
| CREATE | On website, not in CRM | POST new account |
| CHOW_EXISTING | Under Bellhaven, sold; new owner's account exists, AR > 0 | PATCH `chow_current_account` |
| NOT_ON_WEBSITE | Under Bellhaven, not on website, no successor | PATCH `status=Needs Review`, `note` |

## Scheduling

`.github/workflows/daily-sync.yml` (GitHub Actions, 6 AM Central) or `schedule/crontab.txt` (cron).
