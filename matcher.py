"""Turn (website locations, CRM accounts, CRM contacts) into reviewable proposals.

Hybrid matching (decision D2): the building address picks the candidate
accounts; a score over name, phone and administrator then sets a confidence
label the reviewer sees. Nothing here writes to the CRM.
"""
import hashlib
import json
import re
from datetime import date

from rapidfuzz import fuzz

from config import BELLHAVEN_PARENT_ID

TODAY = date.today().isoformat()
NOTE_PREFIX = f"[bellhaven-sync {TODAY}]"

# ---------------------------------------------------------------- normalising

STREET_WORDS = {
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln",
    "boulevard": "blvd", "court": "ct", "place": "pl", "pk": "pike", "pkwy": "parkway",
}


def norm_street(street):
    words = re.sub(r"[^a-z0-9 ]", " ", (street or "").lower()).split()
    return " ".join(STREET_WORDS.get(w, w) for w in words)


NAME_WORDS = {"rehab": "rehabilitation", "centre": "center", "&": "and"}
NAME_STOPWORDS = {"the", "of", "at", "and"}


def norm_name(name):
    text = (name or "").lower().replace("health care", "healthcare").replace("&", " and ")
    words = re.sub(r"[^a-z0-9 ]", " ", text).split()
    words = [NAME_WORDS.get(w, w) for w in words]
    return " ".join(w for w in words if w not in NAME_STOPWORDS)


def digits(phone):
    return re.sub(r"\D", "", phone or "")


def same_phone(a, b):
    return bool(digits(a)) and digits(a) == digits(b)


CARE_TYPE_MAP = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Memory Support": "Memory Care",
    "Assisted Living": "Assisted Living",
}

# ------------------------------------------------------------------ matching


def is_facility(acct):
    """Parent accounts have no address; they are never match candidates."""
    return bool(acct.get("billing_street"))


def is_retired(acct):
    """Already-resolved records (CHOW'd or marked duplicate) are history, not candidates."""
    return bool(acct.get("chow_current_account") or acct.get("duplicate_of_account"))


def address_evidence(loc, acct):
    same_street = norm_street(loc["street"]) == norm_street(acct["billing_street"])
    return {
        "street": same_street,
        "zip": loc["zip"] == acct["billing_zip"],
        "city": loc["city"].lower() == (acct["billing_city"] or "").lower(),
        "state": loc["state"] == acct["billing_state"],
    }


def is_candidate(loc, acct):
    ev = address_evidence(loc, acct)
    if not ev["state"]:
        return False
    if ev["street"] and (ev["zip"] or ev["city"]):
        return True
    # Fallback for bad address data (e.g. a PO Box): same zip AND near-identical name.
    return ev["zip"] and fuzz.token_sort_ratio(norm_name(loc["name"]), norm_name(acct["name"])) >= 90


def confidence(loc, acct, contacts_by_acct):
    ev = address_evidence(loc, acct)
    admin_names = {c["name"].lower() for c in contacts_by_acct.get(acct["account_id"], [])}
    name_sim = fuzz.token_sort_ratio(norm_name(loc["name"]), norm_name(acct["name"]))
    score = (40 * ev["street"] + 15 * ev["zip"] + 10 * ev["city"]
             + 20 * name_sim / 100
             + 5 * same_phone(loc["phone"], acct["phone"])
             + 10 * (loc["administrator"].lower() in admin_names))
    label = "High" if score >= 75 else "Medium" if score >= 50 else "Low"
    evidence = [
        f"Street {'matches' if ev['street'] else 'DIFFERS'}: site '{loc['street']}' vs CRM '{acct['billing_street']}'",
        f"Zip {'matches' if ev['zip'] else 'DIFFERS'}: {loc['zip']} vs {acct['billing_zip']}",
        f"Name similarity {name_sim:.0f}%: '{loc['name']}' vs '{acct['name']}'",
        f"Phone {'matches' if same_phone(loc['phone'], acct['phone']) else 'differs'}: {loc['phone']} vs {acct['phone']}",
        f"Administrator {loc['administrator']} {'IS' if loc['administrator'].lower() in admin_names else 'is not'} a CRM contact",
    ]
    return round(score), label, evidence


def pick_survivor(accts, contacts_by_acct, loc):
    """Decision D3: revenue/AR history -> already under Bellhaven -> most contacts
    -> closest address/phone -> lowest account id."""
    def rank(a):
        return (
            -(a["lifetime_revenue"] > 0 or a["outstanding_ar"] > 0),
            -(a["parent_id"] == BELLHAVEN_PARENT_ID),
            -len(contacts_by_acct.get(a["account_id"], [])),
            -(address_evidence(loc, a)["street"] + same_phone(loc["phone"], a["phone"])),
            a["account_id"],
        )
    ordered = sorted(accts, key=rank)
    return ordered[0], ordered[1:]


def needs_chow(acct):
    """CHOW SOP: revenue history AND outstanding AR > 0 means preserve the old account."""
    return acct["lifetime_revenue"] > 0 and acct["outstanding_ar"] > 0

# ----------------------------------------------------------------- proposals


def proposal(kind, title, account, changes, evidence, loc=None, priority="normal", conf=None, group=None):
    target = account["account_id"] if account else loc["slug"]
    key_src = json.dumps([kind, target, changes], sort_keys=True)
    return {
        "key": hashlib.sha1(key_src.encode()).hexdigest()[:16],
        "kind": kind,
        "title": title,
        "priority": priority,
        "confidence": conf,
        "account": account,
        "location": loc,
        "changes": changes,
        "evidence": evidence,
        "group": group,
    }


def new_account_fields(loc):
    return {
        "name": loc["name"],
        "parent_id": BELLHAVEN_PARENT_ID,
        "billing_street": loc["street"],
        "billing_city": loc["city"],
        "billing_state": loc["state"],
        "billing_zip": loc["zip"],
        "care_type": CARE_TYPE_MAP.get(loc["care_offerings"][0], loc["care_offerings"][0]) if loc["care_offerings"] else "",
        "phone": loc["phone"],
        "status": "Active",
        "note": f"{NOTE_PREFIX} Created from {loc['url']}",
    }


def live_accounts(accounts):
    return [a for a in accounts if is_facility(a) and not is_retired(a)]


def matched_account_ids(locations, accounts):
    """Every live CRM account that sits at (or is named like) a website location."""
    live = live_accounts(accounts)
    return {a["account_id"] for loc in locations for a in live if is_candidate(loc, a)}


def build_proposals(locations, accounts, contacts, missing_confirmed=lambda account_id: True):
    """missing_confirmed(account_id) -> True once an account has been missing from the
    website long enough to act on (see store.update_missing_streaks)."""
    contacts_by_acct = {}
    for c in contacts:
        contacts_by_acct.setdefault(c["account_id"], []).append(c)
    by_id = {a["account_id"]: a for a in accounts}
    live = live_accounts(accounts)
    matched_ids = set()
    out = []

    for loc in locations:
        cands = [a for a in live if is_candidate(loc, a)]
        matched_ids.update(a["account_id"] for a in cands)

        if not cands:
            out.append(proposal("CREATE", f"Create {loc['name']} ({loc['city']}, {loc['state']})", None,
                                {"create": new_account_fields(loc)},
                                ["On the website, no CRM account at this address or with this name in this zip"],
                                loc=loc))
            continue

        survivor, losers = pick_survivor(cands, contacts_by_acct, loc)
        score, label, evidence = confidence(loc, survivor, contacts_by_acct)

        if losers:
            # Decision D3 (revised): one card per building. The fixed rule pre-selects a
            # survivor; the reviewer confirms or switches it. Follow-up fixes (parent, name,
            # address) are proposed on the next run, once only one live account remains.
            group = [survivor] + losers
            out.append(proposal(
                "DUPLICATE_GROUP", f"{len(group)} CRM accounts for {loc['name']} ({loc['city']}, {loc['state']})", None,
                {"suggested_survivor": survivor["account_id"], "accounts": sorted(a["account_id"] for a in group)},
                [f"All at the same building as the website listing: {loc['street']}, {loc['city']} {loc['zip']}",
                 "Suggested survivor by fixed rule: revenue/AR history > already under Bellhaven > most contacts "
                 "> closest address/phone > lowest account id",
                 "Approving marks every other copy duplicate_of_account = survivor, status Inactive, with a note",
                 "Parent/name/address fixes for the survivor are proposed on the next pipeline run"],
                loc=loc, conf=score,
                group=[{**a, "contact_count": len(contacts_by_acct.get(a["account_id"], [])),
                        "parent_label": a.get("parent_name") or "none"} for a in group]))
            continue

        if survivor["parent_id"] != BELLHAVEN_PARENT_ID:
            money = f"revenue ${survivor['lifetime_revenue']:,}, AR ${survivor['outstanding_ar']:,}"
            if needs_chow(survivor):
                out.append(proposal(
                    "CHOW", f"CHOW: new Bellhaven account for {loc['name']}", survivor,
                    {"create": new_account_fields(loc), "old_account_unchanged_except": "chow_current_account"},
                    evidence + [f"Parent is {survivor.get('parent_name') or 'none'}, website says Bellhaven",
                                f"SOP: {money} -> both > 0, so preserve old account and create new"],
                    loc=loc, conf=score))
                continue  # the new account carries the website name/address
            out.append(proposal(
                "REPARENT", f"Move '{survivor['name']}' to Bellhaven", survivor,
                {"parent_id": BELLHAVEN_PARENT_ID},
                evidence + [f"Parent is {survivor.get('parent_name') or 'none'}, website says Bellhaven",
                            f"SOP: {money} -> not both > 0, so re-parent directly"],
                loc=loc, conf=score))

        if survivor["name"] != loc["name"]:
            cosmetic = norm_name(survivor["name"]) == norm_name(loc["name"])
            out.append(proposal(
                "RENAME", f"Rename '{survivor['name']}' -> '{loc['name']}'", survivor,
                {"name": loc["name"]},
                evidence + ["Cosmetic variant (same words once normalised)" if cosmetic else "Stale name: website uses a different name at this address"],
                loc=loc, priority="low" if cosmetic else "normal", conf=score))

        addr_ev = address_evidence(loc, survivor)
        if not addr_ev["street"] or not addr_ev["zip"]:
            out.append(proposal(
                "ADDRESS", f"Fix address for '{survivor['name']}'", survivor,
                {"billing_street": loc["street"], "billing_zip": loc["zip"]},
                evidence, loc=loc, conf=score))

    # CRM accounts under Bellhaven that the website no longer lists
    for acct in live:
        if acct["parent_id"] != BELLHAVEN_PARENT_ID or acct["account_id"] in matched_ids:
            continue
        if not missing_confirmed(acct["account_id"]):
            continue  # grace period: recently dropped off the website, wait for more runs
        successors = [a for a in live if a["account_id"] != acct["account_id"]
                      and a["parent_id"] != BELLHAVEN_PARENT_ID
                      and norm_street(a["billing_street"]) == norm_street(acct["billing_street"])
                      and a["billing_zip"] == acct["billing_zip"]]
        base_ev = [f"Under Bellhaven in CRM but not on the website ({acct['billing_city']}, {acct['billing_state']})",
                   f"Revenue ${acct['lifetime_revenue']:,}, AR ${acct['outstanding_ar']:,}"]
        if successors:
            succ = successors[0]
            ev = base_ev + [f"'{succ['name']}' under {succ.get('parent_name')} is at the same address: facility was sold"]
            if needs_chow(acct):
                out.append(proposal("CHOW_EXISTING", f"CHOW: '{acct['name']}' now owned via '{succ['name']}'", acct,
                                    {"chow_current_account": succ["account_id"]},
                                    ev + ["SOP: revenue and AR > 0, so keep old account; point CHOW at existing new-owner account (D6)"]))
            else:
                out.append(proposal("DUPLICATE", f"Retire '{acct['name']}' -> sold, now '{succ['name']}'", acct,
                                    {"duplicate_of_account": succ["account_id"], "status": "Inactive",
                                     "note": f"{NOTE_PREFIX} Sold; current record is {succ['account_id']}"}, ev))
        elif acct["status"] != "Needs Review":
            out.append(proposal("NOT_ON_WEBSITE", f"Flag '{acct['name']}' for review", acct,
                                {"status": "Needs Review",
                                 "note": f"{NOTE_PREFIX} Not listed on the Bellhaven website; no successor found in CRM"},
                                base_ev + ["No other account at this address (D5: flag, don't deactivate)"]))
    return out
