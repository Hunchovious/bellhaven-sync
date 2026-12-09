"""Daily job: scrape -> read CRM -> match -> queue proposals. Never writes to the CRM.

Re-run safety comes from two layers:
  1. Proposals are computed from the CRM's *current* state, so a change that has
     already landed simply isn't proposed again.
  2. Each proposal has a fingerprint key; anything already in the store
     (pending, approved or rejected) is not re-queued.

Two automation guards:
  * Scrape-drop stop: if the website returns >20% fewer locations than the last run,
    stop before queuing anything (a broken scrape must not look like closures).
  * Missing-from-website grace period: see store.update_missing_streaks.
"""
import crm
import matcher
import scraper
import store
from config import BELLHAVEN_PARENT_ID

MAX_DROP = 0.20


class ScrapeDropError(RuntimeError):
    pass


def run():
    locations = scraper.scrape()
    previous = store.last_location_count()
    if previous and len(locations) < previous * (1 - MAX_DROP):
        raise ScrapeDropError(f"Scraped {len(locations)} locations vs {previous} last run (>20% drop). "
                              "Stopping without queuing proposals; check the website/scraper.")

    accounts, contacts = crm.list_accounts(), crm.list_contacts()
    print(f"CRM: {len(accounts)} accounts, {len(contacts)} contacts")

    bellhaven_ids = [a["account_id"] for a in matcher.live_accounts(accounts)
                     if a["parent_id"] == BELLHAVEN_PARENT_ID]
    confirmed = store.update_missing_streaks(bellhaven_ids, matcher.matched_account_ids(locations, accounts))

    proposals = matcher.build_proposals(locations, accounts, contacts, missing_confirmed=confirmed)
    new = store.upsert_proposals(proposals)
    store.record_run(len(locations), new)
    print(f"{len(proposals)} proposals this run, {new} new in the review queue")
    return new


if __name__ == "__main__":
    run()
