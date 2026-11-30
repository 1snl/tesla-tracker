import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit

import requests

from scrapers.base import BaseScraper

SEARCH_URL = "https://www.wayke.se/sok/tesla"
PAGE_SIZE = 24
MAX_PAGES = 60
PAGE_DELAY = 1.0
MODEL_PATTERN = re.compile(r"^Tesla\s+(Model\s+[3YSX])\b\s*(.*)", re.IGNORECASE)
AD_PATH = re.compile(r"/objekt/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/?")


class SearchPage(HTMLParser):
    """Find the public schema.org inventory on a Wayke search page."""

    def __init__(self, html):
        super().__init__()
        self.blocks = []
        self.current = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.current = []

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.current is not None:
            self.blocks.append("".join(self.current))
            self.current = None

    def inventory(self):
        for block in self.blocks:
            schema = json.loads(block)
            if isinstance(schema, dict) and schema.get("@type") == "ItemList":
                listings = schema["itemListElement"]
                total = schema["numberOfItems"]
                if type(total) is int and total >= 0 and isinstance(listings, list):
                    return total, listings
        raise ValueError("Wayke search page is missing its listing data")


def listing_id(ad):
    link = urlsplit(ad.get("url") or "")
    match = AD_PATH.fullmatch(link.path)
    if link.scheme != "https" or link.netloc != "www.wayke.se" or not match:
        raise ValueError("Unexpected Wayke listing link")
    return match[1]


class WaykeScraper(BaseScraper):
    name = "wayke.se"

    def _fetch_page(self, session, page):
        response = session.get(SEARCH_URL, params={"page": page} if page > 1 else None,
                               timeout=(10, 25))
        response.raise_for_status()
        if urlsplit(response.url).path.rstrip("/") != "/sok/tesla":
            raise ValueError("Wayke redirected the Tesla search to another page")
        return SearchPage(response.text).inventory()

    def _convert(self, ad, ad_id):
        match = MODEL_PATTERN.match(ad.get("name") or "")
        offer = ad.get("offers") or {}
        price = offer.get("price")
        if (
            not match or offer.get("priceCurrency") != "SEK"
            or offer.get("availability") != "https://schema.org/InStock"
            or type(price) not in (int, float) or price <= 0
        ):
            return None
        year = ad.get("vehicleModelDate") or ""
        odometer = ad.get("mileageFromOdometer") or {}
        mileage = odometer.get("value")
        return {
            "id": ad_id,
            "model": "Model " + match[1].split()[-1].upper(),
            "version": match[2],
            "year": int(year) if re.fullmatch(r"[0-9]{4}", str(year)) else None,
            "price": round(price),
            "mileage": round(mileage) if odometer.get("unitCode") == "KMT"
            and type(mileage) in (int, float) and mileage >= 0 else None,
            "created_at": ad.get("datePublished"),
            "features": "",
            "image_url": None,
            "url": ad["url"],
            "color": ad.get("color"),
            "towbar": None,
            "winter_wheels": None,
            "battery_range": None,
            "source": self.name,
        }

    def fetch(self):
        self.last_fetch_complete = False
        cars = {}
        seen = set()
        page = 1
        expected_total = None
        total_changed = False

        with requests.Session() as session:
            session.headers["User-Agent"] = "TeslaTracker/1.0 (daily public inventory check)"
            while page <= MAX_PAGES:
                try:
                    total, listings = self._fetch_page(session, page)
                    if expected_total is None:
                        expected_total = total
                    total_changed |= total != expected_total
                    new_ids = set()
                    for item in listings:
                        ad = item["item"]
                        ad_id = listing_id(ad)
                        new_ids.add(ad_id)
                        car = self._convert(ad, ad_id)
                        if car is not None:
                            cars[ad_id] = car
                except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError) as error:
                    if not seen:
                        raise
                    print(f"  Wayke: interrupted on page {page}: {error}")
                    break
                if not new_ids.difference(seen):
                    break
                seen.update(new_ids)
                if page * PAGE_SIZE >= max(total, expected_total):
                    self.last_fetch_complete = not total_changed and len(seen) == expected_total
                    break
                page += 1
                time.sleep(PAGE_DELAY)

        print(f"  Wayke: verified {len(seen)} of {expected_total} public listings; {len(cars)} in stock with cash prices")
        return list(cars.values())
