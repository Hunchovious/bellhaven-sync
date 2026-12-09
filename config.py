"""Shared settings. The CRM token is read from the environment so it never lands in git."""
import os

SITE_BASE = "https://analyst-assessment-production.up.railway.app"
API_BASE = f"{SITE_BASE}/api/v1"
CRM_TOKEN = os.environ.get("BH_TOKEN", "")

BELLHAVEN_PARENT_ID = "0015QAPLGS3FVYEEEM"

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
DB_PATH = os.path.join(DATA_DIR, "proposals.db")
os.makedirs(DATA_DIR, exist_ok=True)

# Parent accounts, for readable labels in the review app
PARENT_NAMES = {
    "0015QAPLGS3FVYEEEM": "Bellhaven Senior Living",
    "001FJZYHR7MLFMNPLL": "Harborview Care Group",
    "001FWSQ30SFW6S7604": "Cedar Trail Communities",
    "001YRHHXQ5HJ0TCL2U": "Millstone Health Partners",
    "001DAAUWV2J3SHQJ34": "Juniper Point Healthcare",
    "00139TNDS8HNLUZ5A6": "Stonebridge Eldercare",
}
