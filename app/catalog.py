"""Indian e-commerce store metadata and search URL builders for SnapDeals."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict
from urllib.parse import quote, quote_plus


@dataclass(frozen=True)
class StoreInfo:
    id: str
    name: str
    short_tag: str
    accent_color: str
    bg_tint: str

    def build_search_url(self, query: str) -> str:
        if self.id == "flipkart":
            return f"https://www.flipkart.com/search?q={quote_plus(query)}"
        if self.id == "amazon":
            return f"https://www.amazon.in/s?k={quote_plus(query)}"
        if self.id == "myntra":
            slug = quote(query.lower().replace(" ", "-"))
            return f"https://www.myntra.com/{slug}?rawQuery={quote_plus(query)}"
        if self.id == "ajio":
            return f"https://www.ajio.com/search/?text={quote_plus(query)}"
        if self.id == "meesho":
            return f"https://www.meesho.com/search?q={quote_plus(query)}"
        if self.id == "tatacliq":
            return f"https://www.tatacliq.com/search/?searchCategory=all&text={quote_plus(query)}"
        if self.id == "nykaa":
            return f"https://www.nykaafashion.com/catalogsearch/result/?q={quote_plus(query)}"
        if self.id == "croma":
            return f"https://www.croma.com/searchB?q={quote_plus(query)}%3Arelevance"
        if self.id == "reliancedigital":
            return f"https://www.reliancedigital.in/search?q={quote_plus(query)}:relevance"
        return f"https://www.google.com/search?q={quote_plus(f'{query} official store india')}"


STORES: Dict[str, StoreInfo] = {
    "flipkart": StoreInfo("flipkart", "Flipkart", "FK", "#2874F0", "rgba(40, 116, 240, 0.10)"),
    "amazon": StoreInfo("amazon", "Amazon.in", "AZ", "#D97706", "rgba(217, 119, 6, 0.11)"),
    "myntra": StoreInfo("myntra", "Myntra", "MY", "#E11D74", "rgba(225, 29, 116, 0.10)"),
    "ajio": StoreInfo("ajio", "AJIO", "AJ", "#0F766E", "rgba(15, 118, 110, 0.10)"),
    "meesho": StoreInfo("meesho", "Meesho", "MS", "#9333EA", "rgba(147, 51, 234, 0.10)"),
    "tatacliq": StoreInfo("tatacliq", "Tata CLiQ", "TC", "#BE123C", "rgba(190, 18, 60, 0.10)"),
    "nykaa": StoreInfo("nykaa", "Nykaa Fashion", "NF", "#DB2777", "rgba(219, 39, 119, 0.10)"),
    "croma": StoreInfo("croma", "Croma", "CR", "#059669", "rgba(5, 150, 105, 0.10)"),
    "reliancedigital": StoreInfo("reliancedigital", "Reliance Digital", "RD", "#DC2626", "rgba(220, 38, 38, 0.10)"),
    "brand": StoreInfo("brand", "Official Store", "OF", "#1E293B", "rgba(30, 41, 59, 0.10)"),
}
