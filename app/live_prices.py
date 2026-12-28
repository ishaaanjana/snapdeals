"""Real-time Indian e-commerce price fetching via SerpAPI Google Shopping or Gemini Search Grounding."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import html
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

from app.catalog import STORES, StoreInfo
from app.price_engine import format_inr

GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_FALLBACK_MODELS: Tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
)
_GEMINI_SEARCH_429_UNTIL = 0.0


def generate_content_with_fallback(client: Any, *, contents: Any, config: Any) -> Any:
    """Call Gemini generate_content, automatically falling back on transient 503/404 model unavailability."""
    last_exc: Optional[Exception] = None
    for model_name in GEMINI_FALLBACK_MODELS:
        try:
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            last_exc = exc
            msg = str(exc).upper()
            if any(tok in msg for tok in ("503", "UNAVAILABLE", "404", "NOT_FOUND", "OVERLOADED")):
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini model succeeded")

_STORE_DOMAIN_MAP: List[Tuple[str, str]] = [
    ("amazon.in", "amazon"),
    ("amazon", "amazon"),
    ("flipkart.com", "flipkart"),
    ("flipkart", "flipkart"),
    ("myntra.com", "myntra"),
    ("myntra", "myntra"),
    ("ajio.com", "ajio"),
    ("ajio", "ajio"),
    ("meesho.com", "meesho"),
    ("meesho", "meesho"),
    ("tatacliq.com", "tatacliq"),
    ("tata cliq", "tatacliq"),
    ("tatacliq", "tatacliq"),
    ("nykaa", "nykaa"),
    ("croma.com", "croma"),
    ("croma", "croma"),
    ("reliancedigital", "reliancedigital"),
    ("reliance digital", "reliancedigital"),
]


def parse_inr_price(value: Any) -> Optional[int]:
    """Parse an INR price integer from numeric or formatted string values."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = int(round(float(value)))
        return num if num > 0 else None
    text = str(value).strip()
    if not text:
        return None
    cleaned = re.sub(r"[^\d.]", "", text)
    if not cleaned:
        return None
    try:
        num = int(round(float(cleaned)))
        return num if num > 0 else None
    except ValueError:
        return None


def _resolve_store_dict(source_name: str, url: str = "") -> Dict[str, Any]:
    """Map a live merchant name/URL to known StoreInfo or build a dynamic store badge."""
    haystack = f"{source_name} {url}".lower()
    for needle, store_id in _STORE_DOMAIN_MAP:
        if needle in haystack and store_id in STORES:
            return asdict(STORES[store_id])

    clean_name = source_name.strip() or _domain_label(url) or "Online Store"
    words = [w for w in re.split(r"[^a-zA-Z0-9]+", clean_name) if w]
    if len(words) >= 2:
        tag = (words[0][0] + words[1][0]).upper()
    elif words:
        tag = words[0][:2].upper()
    else:
        tag = "ST"

    slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "store"
    return {
        "id": slug,
        "name": clean_name,
        "short_tag": tag,
        "accent_color": "#6B1D3A",
        "bg_tint": "rgba(107, 29, 58, 0.10)",
    }


def _domain_label(url: str) -> str:
    if not url:
        return ""
    try:
        host = urlparse(url).netloc.lower()
        host = re.sub(r"^www\.", "", host)
        return host.split(".")[0].capitalize() if host else ""
    except Exception:
        return ""


def _resolve_redirect_url(url: str) -> str:
    """Resolve Google grounding redirect URLs to their real destination URL."""
    clean = url.strip()
    if not clean.startswith("http"):
        return clean
    if "vertexaisearch.cloud.google.com/grounding-api-redirect" not in clean:
        return clean
    try:
        with httpx.stream("GET", clean, follow_redirects=True, timeout=1.8) as resp:
            final_url = str(resp.url)
            if final_url.startswith("http"):
                return final_url
    except Exception:
        pass
    return clean


def _url_path_key(url: str) -> Tuple[str, str]:
    try:
        p = urlparse(url)
        return re.sub(r"^www\.", "", p.netloc.lower()), p.path.rstrip("/").lower()
    except Exception:
        return "", ""


def is_direct_product_url(url: str, store_id: str = "") -> bool:
    """Return True only if URL points to a single product page rather than a search/category page."""
    if not url or not url.startswith("http"):
        return False
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    path = parsed.path.lower()
    query = parsed.query.lower()

    if "vertexaisearch.cloud.google.com" in host:
        return False

    # Reject obvious search / category / collection / homepage URLs
    if path in ("", "/") and not query:
        return False
    bad_markers = (
        "/search",
        "/catalogsearch",
        "/category",
        "/categories",
        "/collection",
        "/collections",
        "/emi-card/",
        "/news/",
        "/review/",
        "/reviews/",
        "/specs/",
        "/specifications/",
        "/price-in-india",
        "/blog/",
        "/article/",
        "/compare/",
        "tbm=shop",
        "search?",
    )
    if any(m in f"{path}?{query}" for m in bad_markers):
        return False
    if "amazon." in host and (
        path == "/s"
        or path.startswith("/s/")
        or path.endswith("/s")
        or "/b/" in path
        or "k=" in query
    ) and "/dp/" not in path and "/gp/product/" not in path and "/gp/aw/d/" not in path:
        return False
    if "flipkart." in host and "/p/" not in path and "pid=" not in query:
        return False
    if "ajio." in host and "/p/" not in path:
        return False
    if "myntra." in host and "/buy" not in path:
        return False
    if "meesho." in host and "/p/" not in path:
        return False
    if "tatacliq." in host and "/p-" not in path and "/p/" not in path:
        return False
    if "puma." in host and "/pd/" not in path:
        return False
    if store_id == "ajio" and "/p/" not in path:
        return False

    return len(path.strip("/")) >= 3


_CONFLICTING_BRANDS = (
    "adidas",
    "nike",
    "puma",
    "reebok",
    "crocs",
    "bata",
    "campus",
    "sparx",
    "skechers",
    "fila",
    "asics",
    "woodland",
    "red tape",
    "levi",
    "h&m",
    "zara",
    "uniqlo",
    "fig",
    "allen solly",
    "van heusen",
    "louis philippe",
    "peter england",
    "roadster",
    "hrx",
    "wrogn",
    "us polo",
    "marks & spencer",
    "vero moda",
    "boat",
    "noise",
    "fire-boltt",
    "jbl",
    "oneplus",
    "realme",
    "xiaomi",
    "redmi",
    "milton",
    "cello",
    "borosil",
    "nivea",
    "minimalist",
    "lakme",
    "maybelline",
    "loreal",
    "casio",
    "apple",
    "samsung",
    "sony",
)
_BRAND_ALIASES: Dict[str, Tuple[str, ...]] = {
    "h&m": ("h&m", "h & m", "hm-", "h26m", "/hm/"),
    "us polo": ("us polo", "u.s. polo"),
    "loreal": ("loreal", "l'oreal"),
}
_KIDS_NOISE_WORDS = (
    "months",
    "0-3m",
    "3-6m",
    "6-12m",
    "newborn",
    "infant",
    "toddler",
    "baby",
    "kids",
    "junior",
)


_SANDAL_TYPE_WORDS = (
    "flip flop",
    "flip-flop",
    "flipflops",
    "slider",
    "sliders",
    "slide sandal",
    "thong sandal",
    "slipper",
    "slippers",
    "clog",
    "clogs",
)
_SHOE_TYPE_WORDS = (
    "sneaker",
    "sneakers",
    "running shoe",
    "running shoes",
    "training shoe",
    "training shoes",
    "basketball shoe",
    "walking shoe",
    "sports shoe",
    "sports shoes",
    "loafer",
    "loafers",
    "boot",
    "boots",
)
_ACCESSORY_NOISE_WORDS = (
    "shoe lace",
    "shoelace",
    "laces",
    "insole",
    "insoles",
    "shoe bag",
    "shoe cleaner",
    "shoe rack",
    "shoe cover",
    "socks",
    "keychain",
    "back cover",
    "phone case",
    "mobile cover",
    "silicone case",
    "flip cover",
    "bumper case",
    "tempered glass",
    "screen guard",
    "screen protector",
    "camera lens protector",
    "usb cable",
    "charging cable",
    "power adapter",
)
_COLOR_CANONICAL: Dict[str, str] = {
    "white": "white",
    "off white": "white",
    "black": "black",
    "olive": "green",
    "green": "green",
    "lime": "green",
    "volt": "green",
    "neon": "green",
    "blue": "blue",
    "navy": "blue",
    "red": "red",
    "maroon": "red",
    "pink": "pink",
    "rose": "pink",
    "violet": "purple",
    "purple": "purple",
    "lavender": "purple",
    "yellow": "yellow",
    "orange": "orange",
    "grey": "grey",
    "gray": "grey",
    "silver": "grey",
    "brown": "brown",
    "tan": "tan",
    "beige": "tan",
    "khaki": "tan",
    "gold": "gold",
}
_GENERIC_TITLE_WORDS = {
    "men",
    "mens",
    "women",
    "womens",
    "unisex",
    "kids",
    "boys",
    "girls",
    "buy",
    "online",
    "india",
    "price",
    "flipkart",
    "amazon",
    "myntra",
    "ajio",
    "meesho",
    "tatacliq",
    "nykaa",
    "shoe",
    "shoes",
    "running",
    "walking",
    "sports",
    "training",
    "casual",
    "sneaker",
    "sneakers",
    "flip",
    "flop",
    "flops",
    "sandal",
    "sandals",
    "slider",
    "sliders",
    "slipper",
    "slippers",
    "footwear",
    "for",
    "with",
    "and",
    "the",
    "from",
    "best",
    "new",
    "original",
    "official",
    "store",
}


def _extract_canonical_colors(text: str) -> set[str]:
    lower = f" {text.lower()} "
    found: set[str] = set()
    for word, canon in _COLOR_CANONICAL.items():
        if re.search(rf"\b{re.escape(word)}\b", lower):
            found.add(canon)
    return found


def _has_model_version_conflict(query: str, title: str) -> bool:
    """Reject clearly different model versions of the same line (e.g. Free Run 2 vs Free Run 5.0 / Free 2025)."""
    q_clean = re.sub(r"[+]+", " ", query.lower())
    t_clean = title.lower()
    # iPhone X / iPhone 10 equivalence check (reject iPhone 11/12/13/14/15/16/XR/XS when searching iPhone 10/X)
    if re.search(r"\biphone\s+(?:10|x)\b", q_clean) and "iphone" in t_clean:
        if not re.search(r"\biphone\s+(?:10|x)\b", t_clean):
            if re.search(r"\biphone\s+(?:\d{1,2}|xr|xs|se)\b", t_clean):
                return True

    # Find <word> <version> in query, ignoring UK/US/EU size tokens
    pairs = re.findall(r"\b([a-z]{3,})\s+(\d{1,2}(?:\.\d)?)\b", q_clean)
    for word, ver in pairs:
        if word in {"size", "pack", "pair", "mens", "inch", "series"}:
            continue
        if word == "iphone" and ver == "10" and re.search(r"\biphone\s+x\b", t_clean):
            continue
        if word not in t_clean:
            continue
        # If query version (e.g. "2") is already present in title, no conflict
        if re.search(rf"\b{re.escape(ver)}\b", t_clean):
            continue
        # Check if title pairs the same series word (or prefix word like "free") with a DIFFERENT version/year
        t_vers = re.findall(rf"\b{re.escape(word)}(?:\s+[a-z]+){{0,2}}\s+(\d{{1,4}}(?:\.\d)?)\b", t_clean)
        for tv in t_vers:
            if tv != ver:
                return True
    return False


def _distinctive_model_tokens(query: str) -> List[str]:
    tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9]+", query) if len(t) >= 2]
    color_words = set(_COLOR_CANONICAL.keys())
    brand_words = {b.strip() for b in _CONFLICTING_BRANDS}
    return [
        t for t in tokens
        if t not in _GENERIC_TITLE_WORDS and t not in color_words and t not in brand_words
    ]


def title_matches_query_model(title: str, query: str) -> bool:
    """Return True if matched listing title explicitly contains key distinctive model tokens."""
    model_tokens = _distinctive_model_tokens(query)
    if not model_tokens:
        return True
    t_lower = title.lower()
    hits = sum(1 for tok in model_tokens if re.search(rf"\b{re.escape(tok)}\b", t_lower))
    needed = 1 if len(model_tokens) == 1 else min(2, len(model_tokens))
    return hits >= needed


def _listing_conflicts_with_query(title: str, url: str, query: str, colorway: str = "") -> bool:
    """Reject offers with conflicting brand, product type, color, accessory noise, or model version."""
    q_lower = query.lower()
    t_lower = title.lower()
    hay = f"{title} {url}".lower()

    # 1. Brand conflict (handling H&M/hm aliases)
    query_brands = [b for b in _CONFLICTING_BRANDS if b in q_lower]
    if query_brands:
        matched_q_brand = False
        for b in query_brands:
            aliases = _BRAND_ALIASES.get(b, (b,))
            if any(a in hay for a in aliases):
                matched_q_brand = True
                break
        if not matched_q_brand and any(b in hay for b in _CONFLICTING_BRANDS if b not in query_brands):
            return True

    # 1b. Kids/baby sizing conflict when query is not kids/baby
    if any(re.search(rf"\b{re.escape(k)}\b", t_lower) for k in _KIDS_NOISE_WORDS) and not any(
        k in q_lower for k in _KIDS_NOISE_WORDS
    ):
        return True

    # 2. Accessory conflict (e.g. shoe laces / insoles when searching for shoes)
    if any(acc in t_lower for acc in _ACCESSORY_NOISE_WORDS) and not any(acc in q_lower for acc in _ACCESSORY_NOISE_WORDS):
        return True

    # 3. Footwear product-type conflict (sandal/flip-flop vs sneakers/running shoes)
    q_is_sandal = any(w in q_lower for w in _SANDAL_TYPE_WORDS)
    q_is_shoe = any(w in q_lower for w in _SHOE_TYPE_WORDS)
    t_is_sandal = any(w in t_lower for w in _SANDAL_TYPE_WORDS)
    t_is_shoe = any(w in t_lower for w in _SHOE_TYPE_WORDS)
    if q_is_sandal and not q_is_shoe and t_is_shoe and not t_is_sandal:
        return True
    if q_is_shoe and not q_is_sandal and t_is_sandal and not t_is_shoe:
        return True

    # 4. Explicit color conflict when both query/colorway and title declare colors
    q_colors = _extract_canonical_colors(f"{query} {colorway}")
    t_colors = _extract_canonical_colors(title)
    if q_colors and t_colors and not (q_colors & t_colors):
        return True

    # 5. Model version conflict (e.g. Free Run 2 vs Free Run 5.0 / 2025)
    if _has_model_version_conflict(query, title):
        return True

    return False


def _extract_json_payload(text: str) -> Optional[Dict[str, Any]]:
    """Extract a JSON object from model text, tolerating fenced markdown blocks."""
    raw = text.strip()
    if not raw:
        return None

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    candidates = [fenced.group(1)] if fenced else []
    candidates.append(raw)

    brace_start = raw.find("{")
    brace_end = raw.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(raw[brace_start : brace_end + 1])

    for cand in candidates:
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                return parsed[0]
        except Exception:
            continue
    return None


def build_direct_store_links(query: str) -> List[Dict[str, str]]:
    """Return real search URLs for major Indian shopping apps (no fake prices)."""
    q = query.strip()
    links: List[Dict[str, str]] = []
    for sid in ("amazon", "flipkart", "myntra", "ajio", "meesho", "tatacliq", "croma", "reliancedigital"):
        store: StoreInfo = STORES[sid]
        links.append(
            {
                "store_id": store.id,
                "store_name": store.name,
                "short_tag": store.short_tag,
                "search_url": store.build_search_url(q),
            }
        )
    return links


def _recompute_offer_rankings(
    offers: List[Dict[str, Any]], resolved_mrp: Optional[int] = None
) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    """Sort offers lowest-first (prioritizing visually verified matches when present) and recompute MRP & savings."""
    has_verified_visual = any((o.get("visual_match_score") or 0) >= 68 for o in offers)
    offers.sort(
        key=lambda item: (
            not item["listing"]["in_stock"],
            0 if (not has_verified_visual or (item.get("visual_match_score") or 0) >= 68) else 1,
            item["effective_price"],
        )
    )

    candidate_mrps = [o["old_price"] for o in offers if o.get("old_price", 0) > 0]
    if resolved_mrp and resolved_mrp > 0:
        candidate_mrps.append(resolved_mrp)
    final_mrp = max(candidate_mrps) if candidate_mrps else None

    lowest_in_stock = next((item for item in offers if item["listing"]["in_stock"]), None)
    lowest_price = lowest_in_stock["effective_price"] if lowest_in_stock else 0

    for idx, item in enumerate(offers):
        in_stock = item["listing"]["in_stock"]
        item["is_lowest"] = idx == 0 and in_stock
        delta = max(0, item["effective_price"] - lowest_price) if (in_stock and lowest_in_stock) else 0
        item["delta_from_lowest"] = delta
        item["delta_formatted"] = format_inr(delta)

        ref_mrp = item["old_price"] if item.get("old_price", 0) > item["effective_price"] else final_mrp
        if ref_mrp and ref_mrp > item["effective_price"]:
            savings = ref_mrp - item["effective_price"]
            item["savings_vs_mrp"] = savings
            item["savings_vs_mrp_formatted"] = format_inr(savings)
            item["discount_percent_from_mrp"] = round((savings / ref_mrp) * 100)
        else:
            item["savings_vs_mrp"] = 0
            item["savings_vs_mrp_formatted"] = "₹0"
            item["discount_percent_from_mrp"] = 0

    return offers, final_mrp


def collapse_offers_per_store(
    offers: List[Dict[str, Any]], resolved_mrp: Optional[int] = None
) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    """After visual scoring, keep the best (highest visual score, then lowest price) offer per store."""
    best_per_store: Dict[str, Dict[str, Any]] = {}
    for offer in offers:
        key = offer.get("store", {}).get("id") or "store"
        existing = best_per_store.get(key)
        if existing is None:
            best_per_store[key] = offer
            continue
        cur_score = offer.get("visual_match_score") or 0
        ext_score = existing.get("visual_match_score") or 0
        # Prefer visually verified match over unverified; tie-break by lowest effective price
        cur_rank = (cur_score >= 68, offer.get("is_exact_product_url", False), -offer["effective_price"])
        ext_rank = (ext_score >= 68, existing.get("is_exact_product_url", False), -existing["effective_price"])
        if cur_rank > ext_rank:
            best_per_store[key] = offer

    return _recompute_offer_rankings(list(best_per_store.values()), resolved_mrp)


def downgrade_unverified_exact_urls(
    offers: List[Dict[str, Any]],
    query: str,
    colorway: str = "",
    *,
    require_visual_for_exact: bool = False,
) -> List[Dict[str, Any]]:
    """Prevent opening a wrong /p/ product URL when visual verification is missing/failed or title lacks model/color."""
    q_colors = _extract_canonical_colors(f"{query} {colorway}")
    for offer in offers:
        if not offer.get("is_exact_product_url"):
            continue
        score = offer.get("visual_match_score")
        if score is not None and score >= 68:
            continue
        if not require_visual_for_exact:
            title = offer.get("listing", {}).get("matched_title") or ""
            hay_colors = _extract_canonical_colors(f"{title} {offer.get('buy_url', '')}")
            color_ok = (not q_colors) or bool(q_colors & hay_colors)
            if score is None and color_ok and _distinctive_model_tokens(query) and title_matches_query_model(title, query):
                continue
        store_id = offer.get("store", {}).get("id", "")
        known = STORES.get(store_id)
        offer["buy_url"] = (
            known.build_search_url(query)
            if known
            else f"https://www.google.com/search?tbm=shop&q={quote_plus(query)}"
        )
        offer["is_exact_product_url"] = False
        offer["listing"]["delivery_text"] = "Search exact match on store"
    return offers


def normalize_live_offers(
    raw_offers: List[Dict[str, Any]],
    *,
    query: str,
    observed_mrp: Optional[int] = None,
    free_delivery_only: bool = False,
    cod_only: bool = False,
    in_stock_only: bool = False,
    max_per_store: int = 1,
    colorway: str = "",
) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    """Deduplicate, filter, and sort real live offers strictly lowest price first."""
    per_store_buckets: Dict[str, List[Dict[str, Any]]] = {}

    for entry in raw_offers:
        price = parse_inr_price(entry.get("price"))
        if not price or price < 15:
            continue

        matched_title = str(entry.get("title") or query).strip()
        raw_url = str(entry.get("url") or "").strip()
        if _is_tracker_url(raw_url) or _is_editorial_or_spec_listing(matched_title, raw_url):
            continue
        if _listing_conflicts_with_query(matched_title, raw_url, query, colorway=colorway):
            continue

        shipping_fee = parse_inr_price(entry.get("shipping_fee")) or 0
        raw_coupon_code = str(entry.get("coupon_code") or "").strip().upper()
        coupon_code = raw_coupon_code if re.fullmatch(r"[A-Z0-9_-]{3,20}", raw_coupon_code) else None
        raw_coupon_disc = parse_inr_price(entry.get("coupon_discount")) or 0
        coupon_discount = raw_coupon_disc if 0 < raw_coupon_disc <= int(price * 0.70) else 0
        raw_bank_disc = parse_inr_price(entry.get("bank_discount")) or 0
        bank_discount = raw_bank_disc if 0 < raw_bank_disc <= int(price * 0.55) else 0
        effective_price = max(15, price + shipping_fee - coupon_discount)
        in_stock = bool(entry.get("in_stock", True))
        cod_available = bool(entry.get("cod_available", True))
        delivery_text = str(entry.get("delivery_text") or "Check delivery on store").strip()
        source_name = str(entry.get("store_name") or "").strip()
        store_dict = _resolve_store_dict(source_name, raw_url)

        exact_url = is_direct_product_url(raw_url, store_dict["id"])
        if exact_url:
            buy_url = raw_url
        else:
            known = STORES.get(store_dict["id"])
            search_term = query if len(query) >= 4 else matched_title
            buy_url = (
                known.build_search_url(search_term)
                if known
                else f"https://www.google.com/search?tbm=shop&q={quote_plus(search_term)}"
            )

        if in_stock_only and not in_stock:
            continue
        if free_delivery_only and shipping_fee > 0:
            continue
        if cod_only and not cod_available:
            continue

        store_key = store_dict["id"]
        old_price = parse_inr_price(entry.get("mrp")) or 0
        rating_raw = entry.get("rating")
        try:
            rating_val = round(float(rating_raw), 1) if rating_raw else 4.3
        except (TypeError, ValueError):
            rating_val = 4.3

        offer_obj = {
            "store": store_dict,
            "listing": {
                "store_id": store_dict["id"],
                "base_price": price,
                "shipping_fee": shipping_fee,
                "delivery_text": delivery_text,
                "cod_available": cod_available,
                "seller_name": str(entry.get("seller_name") or store_dict["name"]),
                "seller_rating": rating_val,
                "in_stock": in_stock,
                "last_checked_minutes_ago": 0,
                "coupon_code": coupon_code,
                "coupon_discount": coupon_discount,
                "bank_offer_text": entry.get("bank_offer_text"),
                "bank_discount": bank_discount,
                "size_variance": {},
                "matched_title": matched_title,
            },
            "listed_price": price,
            "shipping_fee": shipping_fee,
            "coupon_code": coupon_code,
            "coupon_discount": coupon_discount,
            "coupon_discount_formatted": format_inr(coupon_discount) if coupon_discount > 0 else "₹0",
            "bank_discount": bank_discount,
            "net_after_bank": max(15, effective_price - bank_discount) if bank_discount > 0 else None,
            "effective_price": effective_price,
            "effective_price_formatted": format_inr(effective_price),
            "listed_price_formatted": format_inr(price),
            "old_price": old_price,
            "discount_percent_from_mrp": 0,
            "savings_vs_mrp": 0,
            "savings_vs_mrp_formatted": "₹0",
            "delta_from_lowest": 0,
            "delta_formatted": "₹0",
            "is_lowest": False,
            "buy_url": buy_url,
            "is_exact_product_url": exact_url,
            "thumbnail": str(entry.get("thumbnail") or ""),
            "is_live": bool(entry.get("is_live", True)),
            "is_estimated": bool(entry.get("is_estimated", False)),
            "is_page_verified": bool(entry.get("is_page_verified", False)),
        }

        bucket = per_store_buckets.setdefault(store_key, [])
        # Avoid duplicate exact URLs inside the same store bucket
        if any(o["buy_url"] == offer_obj["buy_url"] and o["effective_price"] == offer_obj["effective_price"] for o in bucket):
            continue
        bucket.append(offer_obj)
        if len(bucket) > max(1, max_per_store):
            bucket.sort(key=lambda x: (not x["is_exact_product_url"], not bool(x["thumbnail"]), x["effective_price"]))
            del bucket[max(1, max_per_store) :]

    computed = [item for bucket in per_store_buckets.values() for item in bucket]
    return _recompute_offer_rankings(computed, observed_mrp)


def fetch_live_prices_serpapi(query: str, serpapi_key: str) -> Dict[str, Any]:
    """Fetch real Google Shopping India prices using SerpAPI."""
    clean_key = serpapi_key.strip()
    if not clean_key:
        return {"ok": False, "offers": [], "error": "Missing SERPAPI_API_KEY"}

    try:
        resp = httpx.get(
            "https://serpapi.com/search.json",
            params={
                "engine": "google_shopping",
                "q": query,
                "gl": "in",
                "hl": "en",
                "num": 20,
                "api_key": clean_key,
            },
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "offers": [], "error": f"SerpAPI request failed: {exc}"}

    raw_items = data.get("shopping_results") or []
    offers: List[Dict[str, Any]] = []
    thumbnails: List[str] = []

    for item in raw_items:
        price = parse_inr_price(item.get("extracted_price") or item.get("price"))
        if not price:
            continue
        old_price = parse_inr_price(item.get("extracted_old_price") or item.get("old_price"))
        thumb = str(item.get("thumbnail") or "").strip()
        if thumb:
            thumbnails.append(thumb)
        offers.append(
            {
                "store_name": item.get("source") or "Online Store",
                "title": item.get("title") or query,
                "price": price,
                "mrp": old_price,
                "shipping_fee": 0,
                "delivery_text": item.get("delivery") or "Check store for delivery",
                "rating": item.get("rating"),
                "url": item.get("product_link") or item.get("link") or "",
                "thumbnail": thumb,
                "in_stock": True,
                "cod_available": True,
            }
        )

    return {
        "ok": len(offers) > 0,
        "provider": "serpapi_google_shopping",
        "offers": offers,
        "thumbnail": thumbnails[0] if thumbnails else "",
        "error": "" if offers else "No live Google Shopping INR results found for this query.",
    }


def _extract_grounding_urls(response: Any) -> List[Tuple[str, str]]:
    """Collect (title, uri) pairs from Gemini grounding metadata chunks."""
    urls: List[Tuple[str, str]] = []
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return urls
    grounding = getattr(candidates[0], "grounding_metadata", None)
    if not grounding:
        return urls
    chunks = getattr(grounding, "grounding_chunks", None) or []
    for chunk in chunks:
        web = getattr(chunk, "web", None)
        if web:
            uri = str(getattr(web, "uri", "") or "").strip()
            title = str(getattr(web, "title", "") or "").strip()
            if uri:
                urls.append((title, uri))
    return urls


def _coerce_grounded_text_to_json(client: Any, query: str, grounded_text: str) -> Optional[Dict[str, Any]]:
    """Fallback pass: extract strict JSON from a grounded prose response without inventing prices."""
    from google.genai import types

    try:
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=(
                f'Extract ONLY the real Indian store prices already mentioned in the text below for "{query}". '
                "Do NOT invent or add any price that is not explicitly written in the text.\n\n"
                f"TEXT:\n{grounded_text}\n\n"
                'Return JSON: {"matchedProductName": str, "observedMrpInr": int|null, '
                '"offers": [{"storeName": str, "title": str, "priceInr": int, "mrpInr": int|null, "deliveryText": str, "url": str}]}'
            ),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0,
            ),
        )
        return _extract_json_payload(getattr(resp, "text", "") or "")
    except Exception:
        return None


def create_genai_client(api_key: str) -> Any:
    """Create a google-genai Client for Gemini Developer API (supports AIza... and AQ... auth keys)."""
    from google import genai

    clean_key = api_key.strip()
    return genai.Client(api_key=clean_key)


def fetch_live_prices_gemini_search(query: str, gemini_api_key: str) -> Dict[str, Any]:
    """Fetch real live Indian store prices using Gemini with Google Search grounding."""
    global _GEMINI_SEARCH_429_UNTIL
    clean_key = gemini_api_key.strip()
    if not clean_key:
        return {"ok": False, "offers": [], "error": "Missing GEMINI_API_KEY"}
    if time.monotonic() < _GEMINI_SEARCH_429_UNTIL:
        return {
            "ok": False,
            "offers": [],
            "error": "Gemini Google Search quota cooldown active (429).",
        }

    try:
        from google.genai import types

        client = create_genai_client(clean_key)
        prompt = (
            f'Search Google for current selling prices in India (in INR ₹) for "{query}". '
            "Check Indian stores like Amazon.in, Flipkart, Myntra, AJIO, Meesho, Tata CLiQ, Nykaa, Croma, Reliance Digital, "
            "or the brand's official India store.\n"
            "CRITICAL RULES:\n"
            "1. Use Google Search to look up real live single-product pages (e.g., AJIO `/p/`, Amazon `/dp/`, Flipkart `/p/`, Myntra `/buy`, Puma `/pd/`). NEVER guess, invent, or estimate a price.\n"
            "2. Include ONLY stores where an actual INR price for this EXACT product appeared in the search results.\n"
            "3. NEVER return a category page or search results page listing 5-10 different products as the product `url`. If you do not have the exact single-product URL, leave `url` as empty string `""`.\n"
            "4. Match the exact product brand, type, and color (for example, do NOT include Adidas if the query is Puma, and do NOT include ₹12,000 sneakers if the item is a ₹1,000 flip-flop).\n"
            "4. Return ONLY valid JSON in this exact format:\n"
            "{\n"
            '  "matchedProductName": "exact product name found",\n'
            '  "observedMrpInr": integer or null,\n'
            '  "offers": [\n'
            "    {\n"
            '      "storeName": "Amazon.in",\n'
            '      "title": "listing title",\n'
            '      "priceInr": 999,\n'
            '      "mrpInr": 1499 or null,\n'
            '      "deliveryText": "short delivery note if shown or Check store",\n'
            '      "url": "exact URL from search results or empty string"\n'
            "    }\n"
            "  ]\n"
            "}"
        )
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.1,
            ),
        )
    except Exception as exc:
        msg = str(exc)
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
            _GEMINI_SEARCH_429_UNTIL = time.monotonic() + 120.0
            return {
                "ok": False,
                "offers": [],
                "error": "Gemini Google Search quota reached (429).",
            }
        return {"ok": False, "offers": [], "error": f"Gemini live search failed: {exc}"}

    raw_text = getattr(response, "text", "") or ""
    parsed = _extract_json_payload(raw_text)
    if not parsed and raw_text.strip():
        parsed = _coerce_grounded_text_to_json(client, query, raw_text)
    if not parsed:
        return {
            "ok": False,
            "offers": [],
            "error": "Could not parse structured live price results from Google Search.",
        }

    raw_grounding_urls = _extract_grounding_urls(response)[:8]
    if raw_grounding_urls:
        with ThreadPoolExecutor(max_workers=min(6, len(raw_grounding_urls))) as pool:
            resolved_uris = list(pool.map(lambda pair: _resolve_redirect_url(pair[1]), raw_grounding_urls))
        resolved_grounding: List[Tuple[str, str]] = [
            (g_title, r_uri) for (g_title, _), r_uri in zip(raw_grounding_urls, resolved_uris)
        ]
    else:
        resolved_grounding = []
    grounded_keys = {_url_path_key(g_uri) for _, g_uri in resolved_grounding if g_uri.startswith("http")}

    offers: List[Dict[str, Any]] = []
    for item in parsed.get("offers") or []:
        if not isinstance(item, dict):
            continue
        price = parse_inr_price(item.get("priceInr"))
        if not price:
            continue
        store_name = str(item.get("storeName") or "Online Store").strip()
        title = str(item.get("title") or parsed.get("matchedProductName") or query).strip()
        raw_item_url = _resolve_redirect_url(str(item.get("url") or "").strip())
        store_dict = _resolve_store_dict(store_name, raw_item_url)

        # Only accept a direct product URL if its host+path matched Google Search grounding results
        url = (
            raw_item_url
            if (
                _url_path_key(raw_item_url) in grounded_keys
                and is_direct_product_url(raw_item_url, store_dict["id"])
                and not _listing_conflicts_with_query(title, raw_item_url, query)
            )
            else ""
        )
        if not url:
            store_token = re.sub(r"[^a-z0-9]", "", store_name.lower())
            for g_title, g_uri in resolved_grounding:
                hay = f"{g_title} {g_uri}".lower()
                if (
                    store_token
                    and store_token[:5] in re.sub(r"[^a-z0-9]", "", hay)
                    and is_direct_product_url(g_uri, store_dict["id"])
                    and not _listing_conflicts_with_query(title, g_uri, query)
                ):
                    url = g_uri
                    break

        offers.append(
            {
                "store_name": store_name,
                "title": title,
                "price": price,
                "mrp": parse_inr_price(item.get("mrpInr")),
                "shipping_fee": 0,
                "delivery_text": item.get("deliveryText") or "Check store for delivery",
                "url": url,
                "in_stock": True,
                "cod_available": True,
            }
        )

    return {
        "ok": len(offers) > 0,
        "provider": "gemini_google_search",
        "matched_name": str(parsed.get("matchedProductName") or query).strip(),
        "observed_mrp": parse_inr_price(parsed.get("observedMrpInr")),
        "offers": offers,
        "error": "" if offers else "No verified live prices found in search results for this product.",
    }


def fetch_live_prices_serper(query: str, serper_key: str) -> Dict[str, Any]:
    """Fetch real Google Shopping India prices via Serper.dev (optional free-tier key)."""
    clean_key = serper_key.strip()
    if not clean_key:
        return {"ok": False, "offers": [], "error": "Missing SERPER_API_KEY"}

    try:
        resp = httpx.post(
            "https://google.serper.dev/shopping",
            headers={"X-API-KEY": clean_key, "Content-Type": "application/json"},
            json={"q": query, "gl": "in", "hl": "en", "num": 20},
            timeout=12.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "offers": [], "error": f"Serper request failed: {exc}"}

    raw_items = data.get("shopping") or []
    offers: List[Dict[str, Any]] = []
    thumbnails: List[str] = []
    for item in raw_items:
        price = parse_inr_price(item.get("price"))
        if not price:
            continue
        thumb = str(item.get("imageUrl") or "").strip()
        if thumb:
            thumbnails.append(thumb)
        offers.append(
            {
                "store_name": item.get("source") or "Online Store",
                "title": item.get("title") or query,
                "price": price,
                "mrp": None,
                "shipping_fee": 0,
                "delivery_text": item.get("delivery") or "Check store for delivery",
                "rating": item.get("rating"),
                "url": item.get("link") or "",
                "thumbnail": thumb,
                "in_stock": True,
                "cod_available": True,
            }
        )

    return {
        "ok": len(offers) > 0,
        "provider": "serper_google_shopping",
        "offers": offers,
        "thumbnail": thumbnails[0] if thumbnails else "",
        "error": "" if offers else "No live Serper Google Shopping results found.",
    }


def _unwrap_ddg_url(raw_url: str) -> str:
    clean = html.unescape(raw_url.strip())
    if clean.startswith("//"):
        clean = "https:" + clean
    try:
        parsed = urlparse(clean)
        if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
            uddg = parse_qs(parsed.query).get("uddg")
            if uddg and uddg[0].startswith("http"):
                return unquote(uddg[0])
    except Exception:
        pass
    return clean


def _strip_html(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def _extract_attr(attrs: str, name: str) -> str:
    m = re.search(rf'\b{name}\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', attrs, re.IGNORECASE)
    return (m.group(1) if m and m.group(1) is not None else (m.group(2) if m else "")) or ""


def _parse_ddg_snippets(page_html: str) -> List[Dict[str, str]]:
    """Extract (title, url, snippet) rows from DuckDuckGo Lite or HTML results regardless of attribute order."""
    results: List[Dict[str, str]] = []
    anchors = re.findall(r"<a\b([^>]*)>(.*?)</a>", page_html, re.DOTALL | re.IGNORECASE)

    # Pattern 1: DuckDuckGo Lite
    lite_links = [
        (_extract_attr(attrs, "href"), title_html)
        for attrs, title_html in anchors
        if "result-link" in _extract_attr(attrs, "class").lower()
    ]
    lite_snips = re.findall(
        r'<td[^>]*class=["\'][^"\']*result-snippet[^"\']*["\'][^>]*>(.*?)</td>',
        page_html,
        re.DOTALL | re.IGNORECASE,
    )
    for idx, (href, title_html) in enumerate(lite_links):
        url = _unwrap_ddg_url(href)
        if not url.startswith("http"):
            continue
        snip = _strip_html(lite_snips[idx]) if idx < len(lite_snips) else ""
        results.append({"title": _strip_html(title_html), "url": url, "snippet": snip})

    if results:
        return results[:15]

    # Pattern 2: DuckDuckGo HTML
    html_links = [
        (_extract_attr(attrs, "href"), title_html)
        for attrs, title_html in anchors
        if "result__a" in _extract_attr(attrs, "class").lower()
    ]
    html_snips = [
        snip_html
        for attrs, snip_html in anchors
        if "result__snippet" in _extract_attr(attrs, "class").lower()
    ]
    for idx, (href, title_html) in enumerate(html_links):
        url = _unwrap_ddg_url(href)
        if not url.startswith("http"):
            continue
        snip = _strip_html(html_snips[idx]) if idx < len(html_snips) else ""
        results.append({"title": _strip_html(title_html), "url": url, "snippet": snip})

    return results[:15]


_NON_PRICE_NOISE_RE = re.compile(
    r"(?:"
    r"(?:emi|installment|per\s*month|/mo\b|/month\b)[^₹\n]{0,20}(?:₹|rs\.?|inr)\s*[\d,]+"
    r"|(?:₹|rs\.?|inr)\s*[\d,]+\s*(?:/\s*mo(?:nth)?|per\s*month|emi)"
    r"|(?:save|flat|extra|get|upto|up\s*to|discount|cashback|exchange(?:\s+bonus)?|bank\s+(?:offer|discount)|coupon|worth|off\s+on|orders?\s+(?:above|over)|min\.?\s*order|above)\s+(?:of\s+)?(?:₹|rs\.?|inr)\s*[\d,]+"
    r"|(?:₹|rs\.?|inr)\s*[\d,]+\s*(?:off|cashback|discount|instant\s+discount|exchange)"
    r")",
    re.IGNORECASE,
)


def _strip_non_price_noise(text: str) -> str:
    """Remove EMI, cashback, discount, exchange, and shipping-threshold amounts so only selling/MRP prices remain."""
    return _NON_PRICE_NOISE_RE.sub(" ", text)


def filter_price_outliers(
    offers: List[Dict[str, Any]], expected_selling: Optional[int] = None
) -> List[Dict[str, Any]]:
    """Drop obvious accessory/EMI outlier prices (<0.28x or >3.5x) while keeping valid real prices."""
    if not offers:
        return offers

    anchor = parse_inr_price(expected_selling)
    if not anchor and len(offers) >= 3:
        sorted_prices = sorted(p for o in offers if (p := parse_inr_price(o.get("price"))))
        if sorted_prices:
            anchor = sorted_prices[len(sorted_prices) // 2]

    if not anchor or anchor < 50:
        return offers

    low_bound = max(15, int(anchor * 0.28))
    high_bound = int(anchor * 3.5)
    filtered = [
        o for o in offers
        if (p := parse_inr_price(o.get("price"))) and low_bound <= p <= high_bound
    ]
    return filtered or offers


_TRACKER_DOMAINS = (
    "pricebefore.com",
    "pricehistory.app",
    "pricehistory.in",
    "pricee.com",
    "buyhatke.com",
    "mysmartprice.com",
    "91mobiles.com",
    "smartprix.com",
    "desidime.com",
    "gadgets360.com",
    "digit.in",
    "bajajfinservmarkets.in",
    "bajajfinserv.in",
    "bajajmall.in",
    "gsmarena.com",
    "gizbot.com",
    "beebom.com",
    "fonearena.com",
    "versus.com",
    "kimovil.com",
    "indiatoday.in",
    "hindustantimes.com",
    "timesofindia.com",
    "indianexpress.com",
    "livemint.com",
    "moneycontrol.com",
    "zeebiz.com",
)


def _is_tracker_url(url: str) -> bool:
    host = urlparse(url).netloc.lower() if url else ""
    return any(dom in host for dom in _TRACKER_DOMAINS)


def _is_editorial_or_spec_listing(title: str, url: str = "") -> bool:
    """Reject review, specification, EMI card, and price-guide articles that are not buyable retail listings."""
    t_lower = (title or "").lower()
    u_lower = (url or "").lower()
    if any(
        marker in t_lower
        for marker in (
            "specifications & review",
            "specifications and review",
            "specs & features",
            "full specifications",
            "full specs",
            "features, price",
            "review, specs",
        )
    ):
        return True
    if re.search(r"\bprice in india\s+20\d{2}\b", t_lower):
        return True
    if any(
        seg in u_lower
        for seg in ("/emi-card/", "/price-in-india", "/specifications", "/review/", "/news/", "/blog/")
    ):
        return True
    return False


_FALSE_COUPON_CODES = {
    "BORDER",
    "CENTER",
    "MARGIN",
    "HIDDEN",
    "BUTTON",
    "SCRIPT",
    "WINDOW",
    "OBJECT",
    "STRING",
    "NUMBER",
    "HEADER",
    "FOOTER",
    "HEIGHT",
    "WIDTH",
    "COLOR",
    "STYLE",
    "HTTPS",
}


def _extract_coupon_and_bank_from_text(text: str, selling_price: Optional[int] = None) -> Dict[str, Any]:
    """Extract verified coupon code, flat INR coupon discount, and bank offer text from page/snippet text."""
    out: Dict[str, Any] = {}
    if not text:
        return out

    code: Optional[str] = None
    for cpat in (
        r'"couponCode"\s*:\s*"([A-Z0-9_-]{3,20})"',
        r'"promoCode"\s*:\s*"([A-Z0-9_-]{3,20})"',
        r'"bestCoupon"\s*:\s*\{[^}]{0,140}"code"\s*:\s*"([A-Z0-9_-]{3,20})"',
        r'\b(?i:use\s+code|coupon\s+code|promo\s+code|apply\s+code)\s*[:\-]?\s*([A-Z][A-Z0-9_-]{3,16})\b',
    ):
        cm = re.search(cpat, text)
        if cm:
            cand = cm.group(1).strip().upper()
            if cand not in _FALSE_COUPON_CODES and not cand.isdigit():
                code = cand
                break

    discount: Optional[int] = None
    for dpat in (
        r'"couponDiscount"\s*:\s*"?([\d.,]+)"?',
        r'"couponAmount"\s*:\s*"?([\d.,]+)"?',
        r'\bapply\s+(?:₹|rs\.?|inr)\s*([\d,]{2,6})\s*coupon\b',
        r'\bsave\s+(?:₹|rs\.?|inr)\s*([\d,]{2,6})\s*(?:with|using)\s*coupon\b',
        r'\b(?:extra|flat)\s+(?:₹|rs\.?|inr)\s*([\d,]{2,6})\s*off\b[^.\n]{0,45}\b(?:code|coupon)\b',
    ):
        dm = re.search(dpat, text, re.IGNORECASE)
        if dm:
            d = parse_inr_price(dm.group(1))
            if d and d >= 10 and (not selling_price or d <= int(selling_price * 0.70)):
                discount = d
                break

    if not discount and selling_price and selling_price >= 100:
        for bpat in (
            r'\b(?:best\s*price|get\s*it\s*for)\s*[:\-]?\s*(?:₹|rs\.?|inr)\s*([\d,]{2,6})\b',
            r'"bestPrice"\s*:\s*"?([\d.,]+)"?',
        ):
            bm = re.search(bpat, text, re.IGNORECASE)
            if bm:
                bp = parse_inr_price(bm.group(1))
                if bp and 15 <= bp < selling_price:
                    diff = selling_price - bp
                    if 10 <= diff <= int(selling_price * 0.65):
                        discount = diff
                        break

    bank_text: Optional[str] = None
    for kpat in (
        r'\b((?:\d+%|flat\s*(?:₹|rs\.?)\s*[\d,]+)\s+(?:instant\s+discount|cashback)\s+on\s+[A-Za-z0-9\s]{3,28}(?:card|bank|upi))',
        r'\b((?:₹|rs\.?)\s*[\d,]+\s+(?:instant\s+)?discount\s+with\s+[A-Za-z0-9\s]{3,28}(?:card|bank))',
    ):
        km = re.search(kpat, text, re.IGNORECASE)
        if km:
            bank_text = re.sub(r"\s+", " ", km.group(1)).strip()[:60]
            break

    if code:
        out["coupon_code"] = code
    if discount:
        out["coupon_discount"] = discount
    if bank_text:
        out["bank_offer_text"] = bank_text
    return out


def _extract_inr_from_snippets_regex(query: str, snippets: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """Fallback deterministic INR price extraction directly from fetched search snippets."""
    offers: List[Dict[str, Any]] = []
    inr_pattern = re.compile(r"(?:₹|Rs\.?|INR)\s*([\d,]{2,7})", re.IGNORECASE)
    for row in snippets:
        url = row["url"]
        if _is_tracker_url(url) or _is_editorial_or_spec_listing(row["title"], url) or not is_direct_product_url(url):
            continue
        raw_text = f"{row['title']} {row['snippet']}"
        cleaned_text = _strip_non_price_noise(raw_text)
        matches = inr_pattern.findall(cleaned_text)
        prices = [p for m in matches if (p := parse_inr_price(m)) and 15 <= p <= 1_000_000]
        if not prices:
            continue
        price = min(prices)
        promo = _extract_coupon_and_bank_from_text(raw_text, selling_price=price)
        store_dict = _resolve_store_dict("", url)
        offers.append(
            {
                "store_name": store_dict["name"],
                "title": row["title"] or query,
                "price": price,
                "mrp": max(prices) if len(prices) > 1 and max(prices) > price else None,
                "shipping_fee": 0,
                "delivery_text": "Live web listing",
                "url": url,
                "coupon_code": promo.get("coupon_code"),
                "coupon_discount": promo.get("coupon_discount", 0),
                "bank_offer_text": promo.get("bank_offer_text"),
                "in_stock": True,
                "cod_available": True,
            }
        )
    return offers


def _parse_bing_snippets(page_html: str) -> List[Dict[str, str]]:
    """Extract (title, url, snippet) rows from Bing India web search HTML."""
    results: List[Dict[str, str]] = []
    blocks = re.findall(r'<li[^>]*class=["\'][^"\']*\bb_algo\b[^"\']*["\'][^>]*>(.*?)</li>', page_html, re.DOTALL | re.IGNORECASE)
    for block in blocks[:12]:
        link_m = re.search(r'<h2[^>]*>.*?<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', block, re.DOTALL | re.IGNORECASE)
        if not link_m:
            continue
        href = html.unescape(link_m.group(1).strip())
        if not href.startswith("http"):
            continue
        title = _strip_html(link_m.group(2))
        snip_m = re.search(r'<p[^>]*>(.*?)</p>', block, re.DOTALL | re.IGNORECASE)
        snip = _strip_html(snip_m.group(1)) if snip_m else _strip_html(block)
        results.append({"title": title, "url": href, "snippet": snip[:320]})
    return results


def _fetch_search_snippets_batch(search_q: str, headers: Dict[str, str]) -> List[Dict[str, str]]:
    """Fetch public search snippets from DuckDuckGo Lite/HTML or Bing India without bypassing protections."""
    for endpoint in ("https://lite.duckduckgo.com/lite/", "https://html.duckduckgo.com/html/"):
        try:
            resp = httpx.post(
                endpoint,
                data={"q": search_q, "kl": "in-en"},
                headers=headers,
                timeout=6.0,
                follow_redirects=True,
            )
            body_lower = resp.text.lower()
            if resp.status_code == 200 and "anomaly" not in body_lower and "captcha" not in body_lower:
                parsed = _parse_ddg_snippets(resp.text)
                if parsed:
                    return parsed
        except Exception:
            continue

    try:
        resp = httpx.get(
            "https://www.bing.com/search",
            params={"q": search_q, "cc": "IN", "setlang": "en-IN"},
            headers=headers,
            timeout=6.0,
            follow_redirects=True,
        )
        body_lower = resp.text.lower()
        if resp.status_code == 200 and "captcha" not in body_lower and "challenge" not in body_lower:
            return _parse_bing_snippets(resp.text)
    except Exception:
        pass
    return []


def fetch_live_page_details(url: str) -> Dict[str, Any]:
    """Read live selling price, MRP, and thumbnail from a public product page without bypassing protections."""
    if not url or not url.startswith("http"):
        return {}
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-IN,en;q=0.9",
        }
        with httpx.stream(
            "GET",
            url,
            headers=headers,
            follow_redirects=True,
            timeout=httpx.Timeout(4.5, connect=2.5, read=3.5),
        ) as resp:
            if resp.status_code >= 400:
                return {}
            ctype = resp.headers.get("content-type", "").lower()
            if "html" not in ctype:
                return {}
            chunks: List[bytes] = []
            total = 0
            deadline = time.monotonic() + 4.5
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total >= 2_800_000 or time.monotonic() >= deadline:
                    break
            text = b"".join(chunks).decode("utf-8", errors="ignore")
    except Exception:
        return {}

    title_m = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    title_lower = (title_m.group(1) if title_m else "").lower()
    if any(w in title_lower for w in ("captcha", "verify you are human", "just a moment", "access denied", "robot")):
        return {}

    price: Optional[int] = None
    for pat in (
        r'"finalPrice"\s*:\s*"?([\d.,]+)"?',
        r'"fsp"\s*:\s*"?([\d.,]+)"?',
        r'"sellingPrice"\s*:\s*"?([\d.,]+)"?',
        r'"specialPrice"\s*:\s*\{\s*"value"\s*:\s*"?([\d.,]+)"?',
        r'"desktop_buybox_group_1"[^}]*?"priceAmount"\s*:\s*([\d.]+)',
        r'"priceAmount"\s*:\s*([\d.]+)',
        r'"discountedPrice"\s*:\s*"?([\d.,]+)"?',
        r'"discounted"\s*:\s*"?([\d.,]+)"?',
        r'"offerPrice"\s*:\s*"?([\d.,]+)"?',
        r'<meta[^>]+property=["\'](?:product|og):price:amount["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\'](?:product|og):price:amount["\']',
        r'"priceCurrency"\s*:\s*"INR"[^}]*?"lowPrice"\s*:\s*"?([\d.,]+)"?',
        r'"priceCurrency"\s*:\s*"INR"[^}]*?"price"\s*:\s*"?([\d.,]+)"?',
        r'"price"\s*:\s*"?([\d.,]+)"?[^}]*?"priceCurrency"\s*:\s*"INR"',
        r'class=["\'][^"\']*a-price-whole[^"\']*["\'][^>]*>\s*([\d,]+)',
    ):
        m = re.search(pat, text, re.IGNORECASE | re.DOTALL)
        if m:
            p = parse_inr_price(m.group(1))
            if p and 15 <= p <= 1_000_000:
                price = p
                break

    mrp: Optional[int] = None
    m_mrp = re.search(r'"mrp"\s*:\s*"?([\d.,]+)"?', text, re.IGNORECASE)
    if m_mrp:
        cand_mrp = parse_inr_price(m_mrp.group(1))
        if cand_mrp and 15 <= cand_mrp <= 1_000_000:
            mrp = cand_mrp

    img = ""
    for ipat in (
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'"hiRes"\s*:\s*"(https://m\.media-amazon\.com/images/I/[^"]+)"',
        r'data-old-hires="(https://m\.media-amazon\.com/images/I/[^"]+)"',
    ):
        im = re.search(ipat, text, re.IGNORECASE)
        if im and html.unescape(im.group(1).strip()).startswith("http"):
            img = html.unescape(im.group(1).strip())
            break

    promo = _extract_coupon_and_bank_from_text(text, selling_price=price)
    if price:
        m_nep = re.search(r'"nepPrice"\s*:\s*"?([\d.,]+)"?', text)
        if m_nep:
            nep = parse_inr_price(m_nep.group(1))
            if nep and 15 <= nep < price and (price - nep) <= int(price * 0.55):
                b_disc = price - nep
                promo["bank_discount"] = b_disc
                promo.setdefault("bank_offer_text", f"Bank Offer (−{format_inr(b_disc)} → {format_inr(nep)})")
        if not promo.get("bank_offer_text"):
            m_amz_bank = re.search(
                r'Bank Offer\s+((?:Upto|Up to)\s*(?:₹|Rs\.?)\s*[\d,]+(?:\.\d+)?\s+discount\s+on[^<\n]{5,45})',
                re.sub(r"<[^>]+>", " ", text),
                re.IGNORECASE,
            )
            if m_amz_bank:
                promo["bank_offer_text"] = re.sub(r"\s+", " ", m_amz_bank.group(1)).strip()[:58]
    out: Dict[str, Any] = {}
    body_lower = text.lower()
    if (
        "schema.org/outofstock" in body_lower
        or '"availability":"outofstock"' in body_lower.replace(" ", "")
        or '"isavailable":false' in body_lower.replace(" ", "")
        or "currently unavailable" in body_lower
        or ">sold out<" in body_lower
    ):
        out["in_stock"] = False
    if price:
        out["price"] = price
    if mrp:
        out["mrp"] = mrp
    if img:
        out["image"] = img
    if promo.get("coupon_code"):
        out["coupon_code"] = promo["coupon_code"]
    if promo.get("coupon_discount"):
        out["coupon_discount"] = promo["coupon_discount"]
    if promo.get("bank_offer_text"):
        out["bank_offer_text"] = promo["bank_offer_text"]
    if promo.get("bank_discount"):
        out["bank_discount"] = promo["bank_discount"]
    if title_m and title_m.group(1):
        clean_title = _strip_html(title_m.group(1))
        if len(clean_title) >= 4:
            out["title"] = clean_title[:140]
    return out


def fetch_live_price_from_page_meta(url: str) -> Optional[int]:
    """Read public schema.org / OpenGraph INR price from a product page if served without bot blocks."""
    return fetch_live_page_details(url).get("price")


def fetch_live_prices_web_snippets(
    query: str, gemini_api_key: str = "", expected_selling: Optional[int] = None
) -> Dict[str, Any]:
    """Fetch live Indian store prices from parallel public search snippets + schema metadata."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    queries = [
        f"{query} price in india",
        f"{query} flipkart amazon.in",
        f"{query} myntra ajio nykaa",
        f"{query} croma reliance digital tatacliq",
        f"{query} meesho snapdeal buy online",
    ]

    with ThreadPoolExecutor(max_workers=min(5, len(queries))) as pool:
        batches = list(pool.map(lambda q: _fetch_search_snippets_batch(q, headers), queries))

    seen_keys = set()
    snippets: List[Dict[str, str]] = []
    for batch in batches:
        for row in batch:
            key = _url_path_key(row["url"])
            if key not in seen_keys:
                seen_keys.add(key)
                snippets.append(row)

    if not snippets:
        return {
            "ok": False,
            "offers": [],
            "error": "No public web price snippets returned (search endpoint rate-limited or empty).",
        }

    # Verify live prices directly from accessible product pages so stale cached snippets get updated
    direct_snippets = [
        s for s in snippets if is_direct_product_url(s["url"]) and not _is_tracker_url(s["url"])
    ][:16]
    page_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if direct_snippets:
        with ThreadPoolExecutor(max_workers=min(8, len(direct_snippets))) as pool:
            details_list = list(pool.map(lambda s: fetch_live_page_details(s["url"]), direct_snippets))
        for row, details in zip(direct_snippets, details_list):
            if details:
                page_cache[_url_path_key(row["url"])] = details
                if details.get("price"):
                    # Prepend verified live price and remove stale snippet INR numbers (like Flipkart MRP)
                    clean_snip = re.sub(r"(?:₹|Rs\.?|INR)\s*[\d,]{3,7}", "", row["snippet"], flags=re.IGNORECASE)
                    row["snippet"] = f"Verified Live Price ₹{details['price']}. {clean_snip}".strip()

    grounded_keys = {_url_path_key(s["url"]) for s in snippets}
    offers: List[Dict[str, Any]] = []
    matched_name = query
    observed_mrp: Optional[int] = None

    clean_key = gemini_api_key.strip()
    if clean_key:
        try:
            from google.genai import types

            client = create_genai_client(clean_key)
            snippet_lines = "\n".join(
                f"- [{s['url']}] {s['title']} :: {s['snippet']}" for s in snippets[:28]
            )
            prompt = (
                f'Extract ONLY real CURRENT Indian selling prices (in INR ₹) for "{query}" from the web search results below.\n'
                "RULES:\n"
                "1. NEVER invent or guess a price that is not explicitly written in the snippet.\n"
                "2. Prefer `Verified Live Price` over old snippet numbers. NEVER return historical 'Lowest' prices from tracker sites, "
                "monthly EMI amounts, cashback/discount amounts, or unrelated accessories.\n"
                "3. Keep ONLY actual retail stores (Amazon.in, Flipkart, Myntra, AJIO, Nykaa, Meesho, Snapdeal, Tata CLiQ, Official Brand Store). "
                "NEVER output `PriceBefore` or `PriceHistory` as a storeName; if a tracker snippet reports a store's CURRENT price (e.g. 'is ₹879 on Flipkart'), attribute storeName to that store and prefer the real store URL.\n"
                "4. Keep ONLY listings for the EXACT same product, model number/version, and color/style as the query.\n"
                "5. Copy the exact URL from the matching result line.\n"
                "6. ONLY include couponCode / couponDiscountInr / bankOfferText if explicitly shown in the snippet (NEVER invent or guess a coupon).\n"
                'Return ONLY JSON: {"matchedProductName": str, "observedMrpInr": int|null, '
                '"offers": [{"storeName": str, "title": str, "priceInr": int, "mrpInr": int|null, '
                '"couponCode": str|null, "couponDiscountInr": int|null, "bankOfferText": str|null, "url": str}]}\n\n'
                f"SEARCH RESULTS:\n{snippet_lines}"
            )
            resp = generate_content_with_fallback(
                client,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0,
                ),
            )
            parsed = _extract_json_payload(getattr(resp, "text", "") or "")
            if parsed:
                matched_name = str(parsed.get("matchedProductName") or query).strip()
                observed_mrp = parse_inr_price(parsed.get("observedMrpInr"))
                snippet_by_key = {_url_path_key(s["url"]): f"{s['title']} {s['snippet']}" for s in snippets}
                for item in parsed.get("offers") or []:
                    if not isinstance(item, dict):
                        continue
                    price = parse_inr_price(item.get("priceInr"))
                    if not price:
                        continue
                    store_name = str(item.get("storeName") or "Online Store").strip()
                    if any(
                        t in store_name.lower()
                        for t in ("pricebefore", "pricehistory", "buyhatke", "pricee", "gadgets360")
                    ):
                        continue
                    url = str(item.get("url") or "").strip()
                    u_key = _url_path_key(url)
                    item_title = str(item.get("title") or matched_name).strip()
                    if (
                        u_key not in grounded_keys
                        or _is_tracker_url(url)
                        or _is_editorial_or_spec_listing(item_title, url)
                        or not is_direct_product_url(url)
                    ):
                        continue
                    snippet_promo = _extract_coupon_and_bank_from_text(
                        snippet_by_key.get(u_key, ""), selling_price=price
                    )
                    c_code = str(item.get("couponCode") or snippet_promo.get("coupon_code") or "").strip().upper() or None
                    c_disc = parse_inr_price(item.get("couponDiscountInr")) or snippet_promo.get("coupon_discount") or 0
                    b_text = str(item.get("bankOfferText") or snippet_promo.get("bank_offer_text") or "").strip() or None
                    offers.append(
                        {
                            "store_name": store_name,
                            "title": str(item.get("title") or matched_name).strip(),
                            "price": price,
                            "mrp": parse_inr_price(item.get("mrpInr")),
                            "shipping_fee": 0,
                            "delivery_text": "Live web listing",
                            "url": url,
                            "coupon_code": c_code,
                            "coupon_discount": c_disc,
                            "bank_offer_text": b_text,
                            "in_stock": True,
                            "cod_available": True,
                        }
                    )
        except Exception:
            offers = []

    if not offers:
        offers = _extract_inr_from_snippets_regex(query, snippets)

    # Ensure verified live direct product pages from page_cache are never dropped if Gemini omitted them
    seen_offer_keys = {_url_path_key(o.get("url", "")) for o in offers if o.get("url")}
    for row in direct_snippets:
        r_key = _url_path_key(row["url"])
        details = page_cache.get(r_key)
        if not details or not details.get("price") or r_key in seen_offer_keys:
            continue
        p_title = details.get("title") or row["title"] or matched_name
        if _is_editorial_or_spec_listing(p_title, row["url"]) or _listing_conflicts_with_query(p_title, row["url"], query):
            continue
        store_dict = _resolve_store_dict("", row["url"])
        offers.append(
            {
                "store_name": store_dict["name"],
                "title": p_title,
                "price": details["price"],
                "mrp": details.get("mrp"),
                "shipping_fee": 0,
                "delivery_text": "Verified live on store" if details.get("in_stock", True) else "Out of stock on store",
                "url": row["url"],
                "thumbnail": details.get("image", ""),
                "coupon_code": details.get("coupon_code"),
                "coupon_discount": details.get("coupon_discount", 0),
                "bank_offer_text": details.get("bank_offer_text"),
                "bank_discount": details.get("bank_discount", 0),
                "in_stock": details.get("in_stock", True),
                "cod_available": True,
            }
        )
        seen_offer_keys.add(r_key)

    # Fetch live page details for any selected direct product URL not yet in page_cache
    missing_urls = [
        o["url"]
        for o in offers
        if o.get("url") and is_direct_product_url(o["url"]) and _url_path_key(o["url"]) not in page_cache
    ][:5]
    if missing_urls:
        with ThreadPoolExecutor(max_workers=min(4, len(missing_urls))) as pool:
            extra_details = list(pool.map(fetch_live_page_details, missing_urls))
        for u, details in zip(missing_urls, extra_details):
            if details:
                page_cache[_url_path_key(u)] = details

    # Ensure any offer pointing to a verified live page attaches thumbnail, title, coupons, and today's live price
    for o in offers:
        details = page_cache.get(_url_path_key(o.get("url", "")))
        if details:
            if details.get("image") and not o.get("thumbnail"):
                o["thumbnail"] = details["image"]
            if details.get("title") and len(details["title"]) >= 5:
                o["title"] = details["title"]
            if details.get("coupon_code") and not o.get("coupon_code"):
                o["coupon_code"] = details["coupon_code"]
            if details.get("coupon_discount") and not o.get("coupon_discount"):
                o["coupon_discount"] = details["coupon_discount"]
            if details.get("bank_offer_text") and not o.get("bank_offer_text"):
                o["bank_offer_text"] = details["bank_offer_text"]
            if details.get("bank_discount") and not o.get("bank_discount"):
                o["bank_discount"] = details["bank_discount"]
        if details and details.get("price"):
            o["price"] = details["price"]
            if details.get("mrp") and details["mrp"] >= details["price"]:
                o["mrp"] = details["mrp"]
            if details.get("in_stock") is False:
                o["in_stock"] = False
                o["delivery_text"] = "Out of stock on store"
            else:
                o["delivery_text"] = "Verified live on store"
            o["is_page_verified"] = True
        else:
            o["delivery_text"] = "Web snippet • Check store"
            o["is_page_verified"] = False

    offers = filter_price_outliers(offers, expected_selling=expected_selling)

    return {
        "ok": len(offers) > 0,
        "provider": "live_web_snippets",
        "matched_name": matched_name,
        "observed_mrp": observed_mrp,
        "offers": offers,
        "error": "" if offers else "Web snippets did not contain explicit INR prices for this item.",
    }


_CATEGORY_STORES: Dict[str, Tuple[str, ...]] = {
    "Footwear": ("ajio", "myntra", "flipkart", "amazon", "meesho", "tatacliq"),
    "Clothing": ("myntra", "ajio", "flipkart", "amazon", "meesho", "nykaa"),
    "Accessories": ("tatacliq", "myntra", "amazon", "flipkart", "ajio", "meesho"),
    "Electronics": ("amazon", "flipkart", "croma", "reliancedigital", "tatacliq", "brand"),
    "General": ("flipkart", "amazon", "meesho", "myntra", "ajio", "tatacliq"),
}


def build_estimated_market_offers(
    *,
    product_name: str,
    search_query: str,
    category: str,
    estimated_mrp_inr: Optional[int],
    estimated_selling_inr: Optional[int],
) -> Dict[str, Any]:
    """Build category-grounded Indian store price estimates when live search is rate-limited."""
    selling = parse_inr_price(estimated_selling_inr) or parse_inr_price(estimated_mrp_inr) or 1999
    mrp = parse_inr_price(estimated_mrp_inr)
    if not mrp or mrp < selling:
        mrp = int(round((selling * 1.25) / 10.0) * 10) - 1

    store_ids = _CATEGORY_STORES.get(category, _CATEGORY_STORES["General"])
    seed = sum(ord(ch) * (idx + 1) for idx, ch in enumerate(product_name))

    # Realistic Indian store spread around the product's estimated market price (never out-of-tier)
    multipliers = [0.94, 0.97, 1.00, 1.03, 1.07, 1.12]
    raw_offers: List[Dict[str, Any]] = []
    for idx, sid in enumerate(store_ids):
        store = STORES[sid]
        shift = (((seed + idx * 19) % 5) - 2) * 0.01
        raw_price = int(round((selling * (multipliers[idx % len(multipliers)] + shift)) / 10.0) * 10) - 1
        clamped_price = max(15, min(mrp, raw_price))
        raw_offers.append(
            {
                "store_name": store.name,
                "title": product_name,
                "price": clamped_price,
                "mrp": mrp,
                "shipping_fee": 0,
                "delivery_text": "Est. market price • Verify on store",
                "url": store.build_search_url(search_query),
                "in_stock": True,
                "cod_available": True,
                "is_live": False,
                "is_estimated": True,
            }
        )

    return {
        "ok": True,
        "provider": "ai_market_estimate",
        "matched_name": product_name,
        "observed_mrp": mrp,
        "offers": raw_offers,
        "error": "",
    }


def estimate_product_market_profile(query: str, gemini_api_key: str) -> Optional[Dict[str, Any]]:
    """Ask standard Gemini (non-grounded) for realistic Indian MRP & street price for a text query."""
    clean_key = gemini_api_key.strip()
    if not clean_key:
        return None
    try:
        from google.genai import types

        client = create_genai_client(clean_key)
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=(
                f'For the product "{query}" in India, provide its accurate product category and realistic Indian market price in INR.\n'
                'Return ONLY JSON: {"productName": str, "category": "Footwear"|"Clothing"|"Accessories"|"Electronics"|"General", '
                '"estimatedMrpInr": int, "estimatedSellingPriceInr": int}'
            ),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        return _extract_json_payload(getattr(resp, "text", "") or "")
    except Exception:
        return None
