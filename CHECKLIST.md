# Build checklist

Mirror of the running checklist in the review log (the review log is the master copy).

**Current step:** re-run pipeline (0 new), open the review app, 2 test approvals (Findlay, Batavia) before recording.

## Build
- [x] Draft all modules (scraper, crm, matcher, store, pipeline, app, schedule)
- [x] Grouped duplicate review card with survivor override; "Re-run pipeline" button
- [x] Address/naming standard (STANDARDS.md) + guards (3-run grace before NOT_ON_WEBSITE; stop if scrape drops >20%)
- [x] `python scraper.py` -> 35 locations incl. Bellhaven Meadows of Findlay
- [x] `python pipeline.py` -> 27 proposals, as predicted
- [ ] Re-run pipeline -> 0 new proposals
- [x] Move `schedule/daily-sync.yml` to `.github/workflows/`; delete stray top-level `crontab.txt`

## Execute
- [ ] Record demo while reviewing (Tiffin CHOW, Kettering group, Carlisle create, one reject, CRM browser)
- [ ] Approve/reject every card
- [ ] Re-run, approve follow-up fixes
- [ ] Verify CRM end state

## Submit
- [ ] Writeup, public repo (no token), demo link, time spent, form
