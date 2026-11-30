import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import requests

from scrapers.base import BaseScraper

SITE_URL = "https://www.riddermarkbil.se"
SEARCH_PATH = "/kopa-bil/"
PAGE_LIMIT = 40
PAGE_DELAY = 1.5
# These are the options exposed by Riddermark's public Färg menu.
SEARCH_COLORS = ("vit", "svart", "grå", "beige", "röd", "gul", "grön", "blå")


class InventoryPage(HTMLParser):
    """Read the inventory and pagination embedded in the public search page."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.reading_inventory = False
        self.inventory = []
        self.page_numbers = set()
        self.listing_paths = set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("id") == "__NEXT_DATA__":
            self.reading_inventory = True
        if tag != "a":
            return

        link = urlsplit(attrs.get("href") or "")
        if link.netloc not in ("", "www.riddermarkbil.se"):
            return
        if re.fullmatch(r"/kopa-bil/tesla/[a-z0-9-]+/", link.path):
            self.listing_paths.add(link.path)
        if link.path != SEARCH_PATH:
            return

        query = parse_qs(link.query)
        page = query.get("page", [""])[0]
        if query.get("brands") == ["tesla"] and page.isascii() and page.isdigit():
            self.page_numbers.add(int(page))

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading_inventory = False

    def handle_data(self, data):
        if self.reading_inventory:
            self.inventory.append(data)


class RiddermarkScraper(BaseScraper):
    name = "riddermarkbil.se"

    def _fetch_page(self, session, page_number, color=None):
        params = {"brands": "tesla", "forSale": "true", "incoming": "false", "page": page_number}
        if color is not None:
            params["carColors"] = color
        response = session.get(
            SITE_URL + SEARCH_PATH,
            params=params,
            timeout=(10, 25),
        )
        response.raise_for_status()
        page = InventoryPage(response.text)
        data = json.loads("".join(page.inventory))
        if color is not None and data.get("query", {}).get("carColors") != color:
            raise ValueError("Riddermark did not apply the color filter")
        listings = data["props"]["pageProps"]["carsJson"]
        if not isinstance(listings, list):
            raise ValueError("Unexpected Riddermark inventory format")
        return page, listings

    def _assign_colors(self, session, cars):
        if not cars:
            return
        assignments = {}
        for color in SEARCH_COLORS:
            ids = set()
            last_page = 1
            for page_number in range(1, PAGE_LIMIT + 1):
                time.sleep(PAGE_DELAY)
                try:
                    page, listings = self._fetch_page(session, page_number, color)
                    page_ids = {f"riddermark:{listing['id']}" for listing in listings}
                except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError) as error:
                    print(f"  Riddermark: could not finish fetching color {color}: {error}")
                    break
                if page_number > 1 and not page_ids.difference(ids):
                    break
                ids.update(page_ids)
                last_page = max(last_page, max(page.page_numbers, default=1))
                if page_number >= last_page:
                    break
            for ad_id in ids.intersection(cars):
                assignments.setdefault(ad_id, set()).add(color)

        for ad_id, colors in assignments.items():
            if len(colors) == 1:
                cars[ad_id]["color"] = next(iter(colors)).capitalize()
        print(f"  Riddermark: matched a color to {sum(car['color'] is not None for car in cars.values())} listings")

    def _convert_listing(self, listing, listing_paths):
        make = listing.get("make")
        if isinstance(make, str) and make.casefold() != "tesla":
            return None
        if listing.get("isSold") is True or listing.get("isBeingPriced") is True:
            return None

        listing_id = listing.get("id")
        model = listing.get("series") or listing.get("model")
        year = listing.get("modelYear")
        price = listing.get("price")
        mileage_mil = listing.get("mileage")
        plate = listing.get("licenseplate") or ""
        path = f"/kopa-bil/tesla/{plate.lower()}/"
        if (
            not isinstance(make, str)
            or type(listing_id) is not int
            or not isinstance(model, str)
            or type(year) is not int
            or type(price) is not int
            or price <= 0
            or type(mileage_mil) is not int
            or mileage_mil < 0
            or path not in listing_paths
        ):
            raise ValueError("Incomplete Riddermark listing")

        towbar = (listing.get("towbarDetails") or {}).get("hasTowbar")
        return {
            "id": f"riddermark:{listing_id}",
            "model": model,
            "version": (listing.get("title") or "").removeprefix(f"Tesla {model} "),
            "year": year,
            "price": price,
            "mileage": mileage_mil * 10,
            "created_at": listing.get("publishedAt"),
            "features": "",
            "image_url": listing.get("coverImage"),
            "url": SITE_URL + path,
            "color": None,
            "towbar": "INCLUDED" if towbar is True else None,
            "winter_wheels": None,
            "battery_range": listing.get("electricWltpRange"),
            "source": self.name,
        }

    def fetch(self):
        self.last_fetch_complete = False
        cars = {}
        page_ids_seen = set()
        last_page = 1

        with requests.Session() as session:
            session.headers["User-Agent"] = "TeslaTracker/1.0 (daily public inventory check)"
            for page_number in range(1, PAGE_LIMIT + 1):
                try:
                    page, listings = self._fetch_page(session, page_number)
                    page_ids = frozenset(listing["id"] for listing in listings)
                    if not listings or page_ids in page_ids_seen:
                        break
                    page_ids_seen.add(page_ids)
                    for listing in listings:
                        car = self._convert_listing(listing, page.listing_paths)
                        if car is not None:
                            cars[car["id"]] = car
                except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError) as error:
                    print(f"  Riddermark: incomplete inventory on page {page_number}: {error}")
                    break

                last_page = max(last_page, *page.page_numbers) if page.page_numbers else last_page
                if page_number >= last_page:
                    self.last_fetch_complete = True
                    break
                time.sleep(PAGE_DELAY)
            self._assign_colors(session, cars)

        return list(cars.values())
