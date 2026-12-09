"""Scrape every Bellhaven community from the public website.

Two sources of community links, because the directory alone is incomplete:
  1. /communities?page=N, walked until a page has no community links.
  2. The homepage, which links newly acquired communities (e.g. Findlay)
     before they are added to the directory.
Each detail page is then parsed for name, address and care offerings.
"""
import json
import os
import re

import requests
from bs4 import BeautifulSoup

from config import DATA_DIR, SITE_BASE

session = requests.Session()
session.headers["User-Agent"] = "bellhaven-sync/1.0"


def get_soup(path):
    resp = session.get(SITE_BASE + path, timeout=30)
    resp.raise_for_status()
    return BeautifulSoup(resp.text, "html.parser")


def community_links(soup):
    """All /communities/<slug> links on a page, in page order."""
    links = []
    for a in soup.select("a[href^='/communities/']"):
        href = a["href"].split("?")[0]
        if href not in links:
            links.append(href)
    return links


def discover_community_paths():
    paths = []
    page = 1
    while True:
        found = community_links(get_soup(f"/communities?page={page}"))
        new = [p for p in found if p not in paths]
        if not new:
            break
        paths.extend(new)
        page += 1
    directory_count = len(paths)
    for p in community_links(get_soup("/")):
        if p not in paths:
            paths.append(p)
    print(f"Directory: {directory_count} communities, homepage-only: {len(paths) - directory_count}")
    return paths


ADDRESS_RE = re.compile(r"^(?P<city>.+),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})")


def parse_community(path):
    soup = get_soup(path)
    fields = {dt.get_text(strip=True): dt.find_next_sibling("dd") for dt in soup.select("dl.detail dt")}

    # Address <dd> is "street<br>City, ST 12345"
    addr_lines = [s.strip() for s in fields["Address"].stripped_strings]
    street, city_line = addr_lines[0], addr_lines[-1]
    m = ADDRESS_RE.match(city_line)
    if not m:
        raise ValueError(f"Unparseable address on {path}: {addr_lines}")

    care = [b.get_text(strip=True) for b in fields["Care Offerings"].select(".badge")]

    def text(label):
        return fields[label].get_text(" ", strip=True) if label in fields else ""

    return {
        "slug": path.rsplit("/", 1)[-1],
        "url": SITE_BASE + path,
        "name": soup.select_one("h1").get_text(strip=True),
        "street": street,
        "city": m["city"].strip(),
        "state": m["state"],
        "zip": m["zip"],
        "care_offerings": care,
        "administrator": text("Administrator"),
        "phone": text("Phone"),
    }


def scrape():
    locations = [parse_community(p) for p in discover_community_paths()]
    out = os.path.join(DATA_DIR, "locations.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(locations, f, indent=2)
    print(f"Scraped {len(locations)} locations -> {out}")
    return locations


if __name__ == "__main__":
    for loc in scrape():
        print(f"  {loc['name']:<52} {loc['city']}, {loc['state']} {loc['zip']}  {'/'.join(loc['care_offerings'])}")
