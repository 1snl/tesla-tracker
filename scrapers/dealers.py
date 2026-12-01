"""Read Tesla inventory from the dealers' public search pages."""

import json
import re
from datetime import datetime
from time import sleep
from urllib.parse import urlparse

import requests

from scrapers.base import BaseScraper


MODELS = {"Model 3", "Model S", "Model X", "Model Y"}
HEADERS = {"User-Agent": "Tesla Tracker (https://github.com/1snl/tesla-tracker)"}
COLORS = {
    "black": "Svart", "blue": "Blå", "brown": "Brun", "gray": "Grå",
    "green": "Grön", "grey": "Grå", "red": "Röd", "silver": "Silver",
    "silver/grey": "Grå", "white": "Vit", "yellow": "Gul",
}


def get_page(url, params=None):
    response = requests.get(url, params=params, headers=HEADERS, timeout=25)
    response.raise_for_status()
    return response.text


def read_json(html, pattern):
    match = re.search(pattern, html, re.DOTALL)
    if not match:
        raise ValueError("Expected inventory data missing from page")
    return json.loads(match[1])


def structured_data(html, kind):
    scripts = re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.DOTALL)
    for script in scripts:
        try:
            data = json.loads(script)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == kind:
            return data
    raise ValueError(f"{kind} structured data missing from page")


def inventory_number(value):
    # Reject fractional and negative values and accept integers encoded as strings.
    if not re.fullmatch(r"[0-9]+", str(value)):
        raise ValueError("Missing or invalid inventory number")
    return int(value)


def make_car(source, key, model, version, year, price, km, url, color=None,
             image=None, created_at=None, towbar=None):
    year, price, km = map(inventory_number, (year, price, km))
    if model not in MODELS or not key or price <= 0 or not 2008 <= year <= datetime.now().year + 1:
        raise ValueError("Invalid Tesla listing")
    return {
        "id": f"{source}:{key}",
        "source": source,
        "model": model,
        "version": version or "",
        "year": year,
        "price": price,
        "mileage": km,
        "url": url,
        "image_url": image if isinstance(image, str) and image.startswith("https://") else None,
        "color": COLORS.get(color.casefold(), color) if color else None,
        "created_at": created_at,
        "features": "",
        "towbar": towbar,
        "winter_wheels": None,
        "battery_range": None,
    }


class BiliaScraper(BaseScraper):
    name = "bilia.se"
    inventory_url = "https://www.bilia.se/bilar/sok-bil/tesla/"

    def fetch(self):
        index = structured_data(get_page(self.inventory_url), "ItemList")
        urls = list(dict.fromkeys(item["url"] for item in index["itemListElement"]))
        self.last_fetch_complete = len(urls) == inventory_number(index["numberOfItems"])
        cars = []
        for url in urls:
            if not re.fullmatch(r"https://www\.bilia\.se/bilar/sok-bil/tesla/model-[3sxy]/[a-z0-9]+/", url):
                self.last_fetch_complete = False
                continue
            sleep(0.7)
            try:
                car = self.fetch_car(url)
            except (requests.RequestException, ValueError, KeyError, TypeError) as error:
                print(f"[{self.name}] Could not read {url}: {error}")
                self.last_fetch_complete = False
                # A refusal should stop further requests to this source.
                if isinstance(error, requests.HTTPError) and error.response.status_code in {403, 429}:
                    break
                continue
            if car:
                cars.append(car)
        return cars

    def fetch_car(self, url):
        data = structured_data(get_page(url), "Car")
        offers = data["offers"]
        if (data["brand"]["name"].casefold() != "tesla"
                or data.get("itemCondition") != "https://schema.org/UsedCondition"
                or offers["availability"] != "https://schema.org/InStock"):
            return None
        mileage = data["mileageFromOdometer"]
        if offers["priceCurrency"] != "SEK" or mileage["unitCode"] != "KMT":
            raise ValueError("Unexpected currency or mileage unit")
        model = data["model"]
        version = data["name"].removeprefix(f"Tesla {model}").strip()
        image = data.get("image")
        if isinstance(image, list):
            image = next(iter(image), None)
        return make_car(self.name, urlparse(url).path.strip("/").split("/")[-1],
                        model, version, data["vehicleModelDate"], offers["price"],
                        mileage["value"], url, data.get("color"), image)


class KamuxScraper(BaseScraper):
    name = "kamux.se"
    inventory_url = "https://www.kamux.se/search"

    def fetch(self):
        cars = []
        seen = set()
        self.last_fetch_complete = False
        for page in range(1, 21):
            if page > 1:
                sleep(0.7)
            html = get_page(self.inventory_url, {"advanced": "true", "manufacturer": "Tesla", "page": page})
            data = read_json(html, r'<script\b[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>')
            props = data["props"]["pageProps"]
            query = props["initialSearchQuery"]
            if query.get("manufacturer") != "Tesla" or query.get("page") != str(page):
                break
            result = props["initialSearchResults"]
            rows = result["results"]
            ids = {row["id"] for row in rows}
            if len(ids) != len(rows) or seen.intersection(ids):
                break
            seen.update(ids)
            for row in rows:
                if (row["manufacturer"] != "Tesla" or row["akeneoChannel"] != "sweden"
                        or row["isDeleted"] or row["isUpForAuction"] or row["model"] not in MODELS):
                    continue
                model = row["model"]
                reg = row["regNo"]
                if not re.fullmatch(r"[A-Z0-9]+", reg):
                    raise ValueError("Invalid Kamux vehicle link")
                url = f'https://www.kamux.se/cars/tesla/{model.lower().replace(" ", "-")}/{reg}'
                cars.append(make_car(
                    self.name, row["id"], model, row.get("modelType"), row["modelYear"],
                    row["price"], row["mileage"], url, row.get("color"),
                    next(iter(row.get("photos") or []), None),
                    towbar="Ja" if row.get("hasTowBar") else None,
                ))
            count = inventory_number(result["resultCount"])
            if len(seen) >= count or not rows:
                self.last_fetch_complete = len(seen) == count
                break
        return cars


class KvdbilScraper(BaseScraper):
    name = "kvd.se"
    inventory_url = "https://www.kvd.se/begagnade-bilar"

    def fetch(self):
        html = get_page(self.inventory_url, {"auctionType": "BUY_NOW", "brand": "tesla"})
        data = read_json(html, r'window\.INITIAL_REDUX_STATE\s*=\s*(\{.*?\});?\s*</script>')
        store = data["storeObjects"]
        results = store["filtered"]["auctionType=BUY_NOW&brand=tesla&orderBy=-grade&vehicleType=car"]
        ids = results["ids"]
        self.last_fetch_complete = len(set(ids)) == len(ids) == inventory_number(results["hits"])
        cars = []
        for key in dict.fromkeys(ids):
            row = store["entities"][key]
            if (row["auctionType"] != "BUY_NOW" or row["state"] != "OPEN"
                    or not row["buyNowAvailable"] or row["isReserved"] or row["comingSoon"]):
                continue
            car = row["processObject"]["baseObject"]
            model = car["familyName"]
            if car["brand"] != "Tesla" or model not in MODELS:
                continue
            properties = row["processObject"]["properties"]
            url = row["auctionUrl"]
            if (row["currency"] != "SEK" or properties["odometerUnit"] != "km"
                    or not re.fullmatch(r"https://www\.kvd\.se/fast-pris/[a-z0-9-]+", url)):
                raise ValueError("Unexpected fixed-price listing format")
            cars.append(make_car(
                self.name, key, model, car["modelName"].removeprefix(model).strip(),
                car["year"], row["buyNowAmount"], properties["odometerReading"], url,
                car.get("exteriorColor"), row.get("previewImage"), row.get("publishedAt"),
            ))
        return cars
