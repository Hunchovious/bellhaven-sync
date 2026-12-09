"""Thin client for the CRM sandbox API. Reads are free; writes are only ever
called from the review app after a human approves a proposal."""
import requests

from config import API_BASE, CRM_TOKEN

session = requests.Session()


def _headers():
    if not CRM_TOKEN:
        raise RuntimeError("Set the BH_TOKEN environment variable to your CRM token.")
    return {"Authorization": f"Bearer {CRM_TOKEN}"}


def _get_all(path, **params):
    rows, page = [], 1
    while True:
        resp = session.get(f"{API_BASE}{path}", headers=_headers(),
                           params={**params, "page": page, "page_size": 100}, timeout=30)
        resp.raise_for_status()
        body = resp.json()
        rows.extend(body["data"])
        if len(rows) >= body["total"] or not body["data"]:
            return rows
        page += 1


def list_accounts():
    return _get_all("/accounts")


def list_contacts(account_id=""):
    contacts = _get_all("/contacts", account_id=account_id) if account_id else _get_all("/contacts")
    return [c for c in contacts if not account_id or c["account_id"] == account_id]


def update_contact(contact_id, fields):
    resp = session.patch(f"{API_BASE}/contacts/{contact_id}", headers=_headers(), json=fields, timeout=30)
    resp.raise_for_status()
    return resp.json()


def get_account(account_id):
    resp = session.get(f"{API_BASE}/accounts/{account_id}", headers=_headers(), timeout=30)
    resp.raise_for_status()
    return resp.json()


def update_account(account_id, fields):
    resp = session.patch(f"{API_BASE}/accounts/{account_id}", headers=_headers(), json=fields, timeout=30)
    resp.raise_for_status()
    return resp.json()


def create_account(fields):
    resp = session.post(f"{API_BASE}/accounts", headers=_headers(), json=fields, timeout=30)
    resp.raise_for_status()
    return resp.json()
