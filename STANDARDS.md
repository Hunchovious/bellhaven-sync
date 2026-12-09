# Data standards (applied automatically by matcher.py)

**Source of truth.** The Bellhaven website wins for facility name and physical address.
The CRM wins for everything else (billing, contacts, status history).

**Names.** CRM name = website name, verbatim. If the two are identical after normalising
(`&`/and, Rehab/Rehabilitation, Centre/Center, Health Care/Healthcare, dropping of/at/the and
punctuation) the rename is proposed as *low priority (cosmetic)*; otherwise it is a normal rename.

**Addresses.** Compared in USPS Publication 28 form: Street->St, Avenue->Ave, Road->Rd,
Drive->Dr, Lane->Ln, Boulevard->Blvd, Pk->Pike, North/South/East/West->N/S/E/W,
Northwest->NW etc., case and punctuation ignored, 5-digit zip. A fix is proposed only when the
*normalised* street or the zip differs, so formatting-only differences are never "errors".
New accounts store the address as written on the website.

**PO Boxes.** `billing_street` holds the building's physical address (every other account does,
and matching depends on it). A PO Box is replaced with the website's street address.

**Duplicates.** Same building = same normalised street + (zip or city) + state. Suggested survivor:
revenue/AR history > already under Bellhaven > most contacts > closest address/phone > lowest id.
The reviewer confirms or switches it. Losers: `duplicate_of_account` = survivor, `status` Inactive, note.

**Ownership changes (CHOW SOP).** Moving to a new parent: if `lifetime_revenue` > 0 AND
`outstanding_ar` > 0, leave the old account untouched, create a new one under the new parent and set
`chow_current_account` on the old one. If the new owner's account already exists, point to it
instead of creating another. Otherwise re-parent directly.

**Missing from the website.** Flag as Needs Review (never deactivate) with a dated note. An account
that was on the website before must be missing for 3 consecutive runs first.

**Guards.** A run that scrapes >20% fewer locations than the previous run stops before queuing.
Every CRM write needs an approval in the review app, and is refused if the account changed since it was proposed.

**Notes.** Every note written by the pipeline starts with `[bellhaven-sync YYYY-MM-DD]`.
