"""Live Indian store coupon & bank-discount lookup with eligibility math."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import html
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

_COUPON_TTL_SECONDS = 1800.0
_COUPON_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}

_STORE_COUPON_SLUGS: Dict[str, str] = {
    "myntra": "myntra-coupons",
    "ajio": "ajio-coupons",
    "tatacliq": "tatacliq-coupons",
    "nykaa": "nykaa-coupons",
    "flipkart": "flipkart-coupons",
    "amazon": "amazon-coupons",
    "meesho": "meesho-coupons",
    "croma": "croma-coupons",
    "reliancedigital": "reliance-digital-coupons",
    "puma": "puma-coupons",
    "nike": "nike-coupons",
    "adidas": "adidas-coupons",
    "boat-lifestyle": "boat-coupons",
    "boat": "boat-coupons",
    "hm": "hm-coupons",
}

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}


def _parse_int(val: str) -> Optional[int]:
    cleaned = re.sub(r"[^\d]", "", val or "")
    return int(cleaned) if cleaned else None


def _parse_coupon_rule(code: str, badge: str, title: str) -> Dict[str, Any]:
    """Parse structured flat/percentage discount rules, min order, and cap from coupon text."""
    combined = f"{badge} {title}".strip()
    lower = combined.lower()

    min_order = 0
    for mpat in (
        r"(?:min\.?|minimum|(?:orders?|purchases?|cart|spend)\s*(?:above|over|of))\s*(?:rs\.?|₹|inr)?\s*([\d,]{2,6})",
        r"\b(?:above|over)\s*(?:rs\.?|₹|inr)\s*([\d,]{2,6})",
        r"(?:rs\.?|₹|inr)\s*([\d,]{2,6})\s*(?:purchases?\s*above|&\s*above|and\s*above)",
    ):
        mm = re.search(mpat, lower)
        if mm:
            val = _parse_int(mm.group(1))
            if val and val >= 50:
                min_order = val
                break

    max_cap = 0
    for cpat in (
        r"(?:max\.?|maximum|up\s*to)\s*(?:discount\s*)?(?:rs\.?|₹|inr)\s*([\d,]{2,6})",
    ):
        cm = re.search(cpat, lower)
        if cm:
            val = _parse_int(cm.group(1))
            if val and val >= 25:
                max_cap = val
                break

    flat_inr = 0
    for fpat in (
        r"(?:flat|extra|save|\+)\s*(?:rs\.?|₹|inr)\s*([\d,]{2,5})\s*(?:off|extra|discount)?",
        r"(?:rs\.?|₹|inr)\s*([\d,]{2,5})\s*(?:extra\s+)?off\b",
    ):
        fm = re.search(fpat, lower)
        if fm:
            val = _parse_int(fm.group(1))
            if val and 20 <= val <= 15000:
                flat_inr = val
                break

    pct = 0
    for ppat in (
        r"(?:flat|extra|up\s*to|get)\s*(\d{1,2})\s*%\s*off",
        r"\+\s*(?:extra\s*)?(\d{1,2})\s*%\s*off",
    ):
        pm = re.search(ppat, lower)
        if pm:
            val = int(pm.group(1))
            # Only treat realistic checkout coupon percentages (5%-35%), not 50%-90% markdown banners
            if 5 <= val <= 35:
                pct = val
                break

    is_new_user = any(k in lower for k in ("new user", "first order", "first purchase", "first ajio"))
    short_rule = re.sub(r"\s+", " ", re.sub(r"[^\w\s₹%+\-()/.,]", " ", title)).strip()
    if len(short_rule) > 64:
        short_rule = short_rule[:61].rstrip() + "..."

    return {
        "code": code,
        "flat_inr": flat_inr,
        "pct": pct,
        "min_order": min_order,
        "max_cap": max_cap,
        "is_new_user": is_new_user,
        "rule_text": short_rule,
    }


def fetch_store_coupons(store_id: str) -> List[Dict[str, Any]]:
    """Fetch and cache active verified coupon rules for a given Indian store ID."""
    clean_id = (store_id or "").strip().lower()
    slug = _STORE_COUPON_SLUGS.get(clean_id)
    if not slug:
        return []

    now = time.monotonic()
    cached = _COUPON_CACHE.get(clean_id)
    if cached and (now - cached[0]) < _COUPON_TTL_SECONDS:
        return cached[1]

    url = f"https://www.grabon.in/{slug}/"
    try:
        resp = httpx.get(url, headers=_HEADERS, follow_redirects=True, timeout=3.0)
        body_lower = resp.text.lower()
        if resp.status_code != 200 or "captcha" in body_lower or "verify you are human" in body_lower:
            _COUPON_CACHE[clean_id] = (now - _COUPON_TTL_SECONDS + 180.0, [])
            return []
    except Exception:
        return []

    raw_cards = re.findall(
        r'data-code="([A-Z0-9_-]{3,20})".*?<span class="bm">(.*?)</span>.*?<p class="title"[^>]*>(.*?)</p>',
        resp.text,
        re.DOTALL,
    )
    rules: List[Dict[str, Any]] = []
    seen_codes = set()
    for code, badge_html, title_html in raw_cards:
        code_clean = code.strip().upper()
        if not code_clean or code_clean in seen_codes:
            continue
        badge_txt = re.sub(r"<[^>]+>", " ", html.unescape(badge_html)).strip()
        title_txt = re.sub(r"<[^>]+>", " ", html.unescape(title_html)).strip()
        rule = _parse_coupon_rule(code_clean, badge_txt, title_txt)
        if rule["flat_inr"] > 0 or rule["pct"] > 0:
            seen_codes.add(code_clean)
            rules.append(rule)
        if len(rules) >= 12:
            break

    _COUPON_CACHE[clean_id] = (now, rules)
    return rules


_RESTRICTED_CATEGORY_WORDS = (
    "home essentials",
    "flights",
    "hotels",
    "grocery",
    "groceries",
    "medicines",
    "pharmacy",
    "gold coins",
    "jewellery",
    "miraggio",
    "bags",
    "beauty",
    "skincare",
    "makeup",
    "luggage",
    "ethnic",
)


def _compute_rule_saving(rule: Dict[str, Any], price: int) -> int:
    """Compute exact INR saving if price satisfies min_order; otherwise 0."""
    if price < 100:
        return 0
    if rule["min_order"] and price < rule["min_order"]:
        return 0
    rule_lower = rule["rule_text"].lower()
    if any(k in rule_lower for k in _RESTRICTED_CATEGORY_WORDS):
        return 0

    candidates: List[int] = []
    if rule["flat_inr"] > 0:
        flat_disc = rule["flat_inr"]
        if flat_disc <= int(price * 0.55):
            candidates.append(flat_disc)
    if rule["pct"] > 0:
        pct_disc = round((price * rule["pct"]) / 100.0)
        cap = rule["max_cap"] if rule["max_cap"] > 0 else min(500, int(price * 0.35))
        pct_disc = min(pct_disc, cap, int(price * 0.45))
        if pct_disc >= 15:
            candidates.append(pct_disc)

    return max(candidates) if candidates else 0


def pick_best_store_coupon(store_id: str, price: int) -> Optional[Dict[str, Any]]:
    """Select the highest-saving eligible coupon for a store and item price."""
    rules = fetch_store_coupons(store_id)
    if not rules:
        return None

    best_existing: Optional[Tuple[int, Dict[str, Any]]] = None
    best_any: Optional[Tuple[int, Dict[str, Any]]] = None
    for rule in rules:
        saving = _compute_rule_saving(rule, price)
        if saving <= 0:
            continue
        if not rule["is_new_user"] and (best_existing is None or saving > best_existing[0]):
            best_existing = (saving, rule)
        if best_any is None or saving > best_any[0]:
            best_any = (saving, rule)

    chosen = best_existing or best_any
    if not chosen:
        return None
    saving, rule = chosen
    return {
        "coupon_code": rule["code"],
        "coupon_discount": saving,
        "coupon_rule": rule["rule_text"],
        "is_new_user": rule["is_new_user"],
    }


def enrich_offers_with_store_coupons(offers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Attach active eligible store coupon codes & rupee savings to offers lacking a verified discount."""
    store_ids = sorted(
        {
            o.get("store", {}).get("id", "")
            for o in offers
            if o.get("store", {}).get("id") in _STORE_COUPON_SLUGS
            and not (o.get("listing", {}).get("coupon_code") and (o.get("listing", {}).get("coupon_discount") or 0) > 0)
        }
    )
    if not store_ids:
        return offers

    with ThreadPoolExecutor(max_workers=min(5, len(store_ids))) as pool:
        list(pool.map(fetch_store_coupons, store_ids))

    for offer in offers:
        listing = offer.get("listing", {})
        if listing.get("coupon_code") and (listing.get("coupon_discount") or 0) > 0:
            continue
        sid = offer.get("store", {}).get("id", "")
        listed_price = int(offer.get("listed_price") or offer.get("effective_price") or 0)
        best = pick_best_store_coupon(sid, listed_price)
        if not best:
            continue
        disc = best["coupon_discount"]
        net_after_coupon = max(15, listed_price + int(offer.get("shipping_fee") or 0) - disc)
        listing["coupon_code"] = best["coupon_code"]
        listing["coupon_discount"] = disc
        listing["coupon_rule"] = best["coupon_rule"]
        offer["coupon_code"] = best["coupon_code"]
        offer["coupon_discount"] = disc
        offer["coupon_rule"] = best["coupon_rule"]
        offer["net_after_coupon"] = net_after_coupon
        offer["is_store_coupon"] = True

    return offers
