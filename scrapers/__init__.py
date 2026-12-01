from scrapers.carla import CarlaScraper
from scrapers.dealers import BiliaScraper, KamuxScraper, KvdbilScraper
from scrapers.riddermark import RiddermarkScraper
from scrapers.wayke import WaykeScraper

# Register all scrapers here. Each must implement fetch() -> list[dict]
ALL_SCRAPERS = [
    CarlaScraper(),
    WaykeScraper(),
    RiddermarkScraper(),
    KvdbilScraper(),
    BiliaScraper(),
    KamuxScraper(),
]
