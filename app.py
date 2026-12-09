"""Local review app. Every CRM write happens here, and only after a human clicks Approve."""
import json
import re

from flask import Flask, redirect, render_template, request, url_for

import crm
import pipeline
import store
from config import SITE_BASE, CRM_TOKEN, PARENT_NAMES
from matcher import NOTE_PREFIX

app = Flask(__name__)

SHOWN_FIELDS = ["name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip",
                "status", "duplicate_of_account", "chow_current_account", "note"]


def dup_patch(survivor_id, loc):
    return {"duplicate_of_account": survivor_id, "status": "Inactive",
            "note": f"{NOTE_PREFIX} Duplicate of {survivor_id}, same building as {loc['url']}"}


def parent_label(pid):
    return f"{PARENT_NAMES.get(pid, 'unknown')} ({pid})" if pid else "(no parent)"


def summary(p):
    """One plain-English line saying what approval actually does."""
    a, loc, ch = p["account"] or {}, p["location"] or {}, p["changes"]
    k = p["kind"]
    if k == "CHOW":
        return (f"Ownership change with open billing. The existing account '{a['name']}' stays exactly as it is "
                f"under {PARENT_NAMES.get(a['parent_id'], 'its current parent')} for billing history. A NEW account is "
                f"created under Bellhaven, and the old account gets chow_current_account pointing to it.")
    if k == "CHOW_EXISTING":
        return (f"'{a['name']}' was sold. It stays exactly as it is (open billing); only chow_current_account is set, "
                f"pointing to the new owner's existing account {ch['chow_current_account']}.")
    if k == "REPARENT":
        return f"Move '{a['name']}' from {parent_label(a['parent_id'])} to Bellhaven. No billing hold, so it moves directly."
    if k == "RENAME":
        return f"Rename '{a['name']}' to match the website: '{ch['name']}'." + (" Cosmetic only." if p["priority"] == "low" else "")
    if k == "ADDRESS":
        return f"Correct the address on '{a['name']}' to match the website."
    if k == "CREATE":
        return f"Create a NEW account '{loc['name']}' under Bellhaven. No existing CRM account matches this building."
    if k == "DUPLICATE_GROUP":
        return ("Several CRM accounts for one building. Keep the selected one; every other copy is marked "
                "duplicate_of_account = survivor and set Inactive, and its contacts move to the survivor. Nothing is deleted.")
    if k == "DUPLICATE":
        return f"Retire '{a['name']}' as a duplicate of {ch['duplicate_of_account']} (set Inactive). Nothing is deleted."
    if k == "NOT_ON_WEBSITE":
        return f"'{a['name']}' is under Bellhaven in the CRM but not on the website. Flag it Needs Review with a note; nothing else changes."
    return ""


def planned_calls(p):
    """Human-readable list of the exact API calls approval will make."""
    ch, acct = p["changes"], p["account"]
    if p["kind"] == "DUPLICATE_GROUP":
        surv = ch["suggested_survivor"]
        return [("PATCH", f"/accounts/{a}", dup_patch(surv, p["location"])) for a in ch["accounts"] if a != surv]
    if p["kind"] == "CREATE":
        return [("POST", "/accounts", ch["create"])]
    if p["kind"] == "CHOW":
        return [("POST", "/accounts", ch["create"]),
                ("PATCH", f"/accounts/{acct['account_id']}", {"chow_current_account": "<new account id>"})]
    return [("PATCH", f"/accounts/{acct['account_id']}", ch)]


def apply(p, survivor_id=None):
    """Execute an approved proposal. Refuses if an account changed since it was proposed."""
    if p["kind"] == "DUPLICATE_GROUP":
        survivor_id = survivor_id or p["changes"]["suggested_survivor"]
        if survivor_id not in p["changes"]["accounts"]:
            raise RuntimeError("Chosen survivor is not part of this group.")
        for a in p["group"]:
            live = crm.get_account(a["account_id"])
            if live.get("duplicate_of_account") or live.get("status") != a.get("status"):
                raise RuntimeError(f"{a['account_id']} was retired or changed status since this was proposed. Re-run the pipeline.")
        results, moved = [], []
        for loser in p["changes"]["accounts"]:
            if loser == survivor_id:
                continue
            results.append(crm.update_account(loser, dup_patch(survivor_id, p["location"])))
            # Decision (0:13): contacts on a retired copy move to the survivor so reps still find them.
            for c in crm.list_contacts(loser):
                crm.update_contact(c["contact_id"], {"account_id": survivor_id})
                moved.append({"contact_id": c["contact_id"], "name": c["name"], "from": loser})
        return results + [{"moved_contacts": moved}]
    acct = p["account"]
    ch = p["changes"]
    if acct:
        # Field-level safety check: refuse only if a field this proposal touches was changed by
        # someone else since it was proposed. (Two proposals on one account, e.g. re-parent and
        # rename, must both be approvable.)
        live = crm.get_account(acct["account_id"])
        touched = ["chow_current_account"] if p["kind"] == "CHOW" else [f for f in ch if f != "note"]
        drift = [f for f in touched if live.get(f) != acct.get(f) and live.get(f) != ch.get(f)]
        if drift:
            raise RuntimeError(f"{', '.join(drift)} changed in the CRM since this was proposed. Re-run the pipeline.")
    if p["kind"] in ("CREATE", "CHOW"):
        # After an undo we re-activate the account created the first time, never create a second one.
        reuse = p.get("reuse_account_id")
        new = crm.update_account(reuse, ch["create"]) if reuse else crm.create_account(ch["create"])
        if p["kind"] == "CREATE":
            return [new]
        old = crm.update_account(acct["account_id"], {"chow_current_account": new["account_id"]})
        return [new, old]
    return [crm.update_account(acct["account_id"], ch)]


UNDO_NOTE = f"{NOTE_PREFIX} Undone by reviewer; kept to avoid a duplicate if re-approved"


def undo(row):
    """Reverse a decision. Approved changes are written back to the values captured when the
    proposal was made; an account this app created is set Inactive (the API has no delete) and
    re-used if the proposal is approved again."""
    p = row["body"]
    if row["status"] == "approved":
        results = json.loads(row["result"] or "[]")
        if p["kind"] == "DUPLICATE_GROUP":
            retired = {r["account_id"] for r in results if "account_id" in r}
            for a in p["group"]:
                if a["account_id"] in retired:
                    crm.update_account(a["account_id"], {f: a.get(f, "") for f in ("duplicate_of_account", "status", "note")})
            for r in results:
                for c in r.get("moved_contacts", []):
                    crm.update_contact(c["contact_id"], {"account_id": c["from"]})
        elif p["kind"] in ("CREATE", "CHOW"):
            created = results[0]["account_id"]
            crm.update_account(created, {"status": "Inactive", "note": UNDO_NOTE})
            if p["kind"] == "CHOW":
                crm.update_account(p["account"]["account_id"], {"chow_current_account": p["account"].get("chow_current_account", "")})
            p["reuse_account_id"] = created
        else:
            a = p["account"]
            crm.update_account(a["account_id"], {f: a.get(f, "") for f in p["changes"]})
    # refresh snapshots so the stale-data check passes on the next approval
    if p.get("account"):
        p["account"] = {**p["account"], **crm.get_account(p["account"]["account_id"])}
    if p.get("group"):
        p["group"] = [{**a, **crm.get_account(a["account_id"])} for a in p["group"]]
    store.reset(row["key"], p)


KIND_LABELS = {
    "CHOW": "Ownership change (CHOW)", "CHOW_EXISTING": "Sold (CHOW to new owner)",
    "DUPLICATE_GROUP": "Duplicate accounts", "DUPLICATE": "Duplicate", "REPARENT": "Move to Bellhaven",
    "CREATE": "New account", "RENAME": "Rename", "ADDRESS": "Fix address", "NOT_ON_WEBSITE": "Not on website",
}
# Review order: highest business impact first, cosmetic last
KIND_ORDER = ["CHOW", "CHOW_EXISTING", "DUPLICATE_GROUP", "REPARENT", "CREATE", "RENAME", "ADDRESS",
              "NOT_ON_WEBSITE", "DUPLICATE"]
FIELD_LABELS = {"name": "Name", "parent_id": "Parent", "billing_street": "Street", "billing_city": "City",
                "billing_state": "State", "billing_zip": "Zip", "status": "Status", "care_type": "Care type",
                "phone": "Phone", "note": "Note", "duplicate_of_account": "Duplicate of",
                "chow_current_account": "CHOW current account"}
CORE_FIELDS = ["name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip", "status"]
KEY_EVIDENCE = ("SOP", "Parent is", "Stale name", "Cosmetic", "DIFFERS", "not on the website", "Under Bellhaven",
                "sold", "No other account", "no CRM account", "Suggested survivor", "All at the same building")


def show(field, value):
    return parent_label(value) if field == "parent_id" else (value if value not in (None, "") else "(empty)")


def view(p):
    """Everything the card needs, reduced to what a reviewer must see."""
    a, ch = p["account"] or {}, p["changes"]
    v = {"label": KIND_LABELS.get(p["kind"], p["kind"]), "where": "", "changes": [], "new_fields": [],
         "key": [], "more": []}
    if p["location"]:
        v["where"] = f"{p['location']['city']}, {p['location']['state']}"
    elif a:
        v["where"] = f"{a.get('billing_city')}, {a.get('billing_state')}"
    if p["kind"] in ("CREATE", "CHOW"):
        v["new_fields"] = [(FIELD_LABELS[f], show(f, ch["create"][f])) for f in
                           ["name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip", "care_type"]]
    if a and p["kind"] != "DUPLICATE_GROUP":
        # All core fields; each row flagged so unchanged ones render greyed out.
        after = {"chow_current_account": "id of the NEW account"} if p["kind"] == "CHOW" else ch
        fields = CORE_FIELDS + [f for f in after if f in FIELD_LABELS and f not in CORE_FIELDS]
        for f in fields:
            if f == "note" and "note" in after:
                v["changes"].append(("Note", show(f, a.get(f)), after["note"], True))
            elif f in after and after[f] != a.get(f):
                v["changes"].append((FIELD_LABELS[f], show(f, a.get(f)), show(f, after[f]) if f != "chow_current_account" or p["kind"] != "CHOW" else after[f], True))
            else:
                v["changes"].append((FIELD_LABELS[f], show(f, a.get(f)), "", False))
    if p["kind"] == "CHOW":
        v["short"] = "New Bellhaven account; old account kept for billing"
    elif p["kind"] == "CREATE":
        v["short"] = "New account under Bellhaven"
    elif p["kind"] == "DUPLICATE_GROUP":
        v["short"] = f"{len(p['group'])} CRM copies of one building: keep 1, retire {len(p['group']) - 1}"
    else:
        v["short"] = re.sub(r" \(\w{18}\)", "", "; ".join(
            f"{f}: {o} \u2192 {n}" for f, o, n, c in v["changes"] if c and f != "Note"))
    match_bits = [e.split(":")[0].replace(" matches", "") for e in p["evidence"] if " matches" in e.split(":")[0]]
    if match_bits:
        v["key"].append("Matched on " + " + ".join(match_bits).lower())
    for e in p["evidence"]:
        (v["key"] if any(k in e for k in KEY_EVIDENCE) else v["more"]).append(e)
    if a:
        v["money"] = f"${a['lifetime_revenue']:,} revenue / ${a['outstanding_ar']:,} AR"
    return v


@app.route("/")
def index():
    status = request.args.get("status", "pending")
    kind = request.args.get("kind", "")
    q = request.args.get("q", "").strip().lower()
    rows = store.list_proposals(None if status == "all" else status)
    for r in rows:
        r["summary"] = summary(r["body"])
        r["v"] = view(r["body"])
        b = r["body"]
        r["haystack"] = " ".join(str(x) for x in [
            r["title"], r["status"], r["reviewer_note"], r["result"], r["v"]["label"], r["v"]["where"], r["v"]["short"],
            (b["location"] or {}).get("name"), (b["account"] or {}).get("name"), (b["account"] or {}).get("account_id"),
            " ".join(a["name"] for a in (b.get("group") or []))]).lower()
    if q:
        rows = [r for r in rows if all(word in r["haystack"] for word in q.split())]
    kinds = [k for k in KIND_ORDER if any(r["kind"] == k for r in rows)]
    kind_counts = {k: sum(r["kind"] == k for r in rows) for k in kinds}
    if kind:
        rows = [r for r in rows if r["kind"] == kind]
    if status == "pending":
        rows.sort(key=lambda r: (r["priority"] == "low", KIND_ORDER.index(r["kind"]) if r["kind"] in KIND_ORDER else 99, r["title"]))
    else:
        rows.sort(key=lambda r: r["decided_at"] or "", reverse=True)
    counts = {s_: len(store.list_proposals(s_)) for s_ in ["pending", "approved", "rejected", "failed"]}
    counts["all"] = sum(counts.values())
    return render_template("index.html", msg=request.args.get("msg", ""), rows=rows, status=status, kind=kind, q=q,
                           kinds=kinds, kind_counts=kind_counts, kind_labels=KIND_LABELS, counts=counts,
                           crm_url=f"{SITE_BASE}/crm/{CRM_TOKEN}/accounts")


@app.post("/decide/<key>")
def decide(key):
    p = store.get_proposal(key)
    note = request.form.get("note", "")
    if request.form["action"] == "reject":
        store.decide(key, "rejected", note)
    else:
        survivor = request.form.get("survivor")
        if survivor and p["body"]["kind"] == "DUPLICATE_GROUP" and survivor != p["body"]["changes"]["suggested_survivor"]:
            note = f"Reviewer switched survivor to {survivor}. {note}".strip()
        try:
            results = apply(p["body"], survivor)
            store.decide(key, "approved", note, json.dumps(results))
        except Exception as e:  # keep the reviewer in the loop rather than crash
            store.decide(key, "failed", note, str(e))
    return redirect(url_for("index", status=request.args.get("status", "pending"), kind=request.args.get("kind", ""),
                            q=request.args.get("q", "")))


@app.post("/undo/<key>")
def undo_decision(key):
    row = store.get_proposal(key)
    try:
        undo(row)
        msg = f"Undone: {row['title']} is back in Pending"
    except Exception as e:
        msg = f"Undo failed: {e}"
    return redirect(url_for("index", status=request.args.get("status", "pending"), q=request.args.get("q", ""), msg=msg))


@app.post("/run")
def run_pipeline():
    """Re-run the daily pipeline from the UI (scrape + match + queue; no CRM writes)."""
    try:
        new = pipeline.run()
        msg = f"Pipeline re-run: {new} new proposals"
    except pipeline.ScrapeDropError as e:
        msg = f"Pipeline stopped: {e}"
    return redirect(url_for("index", msg=msg))


if __name__ == "__main__":
    app.run(debug=True, port=5000)
