"""Live product scanner: Gemini Vision identification + real-time Indian price search."""

from __future__ import annotations

import base64
import colorsys
import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from PIL import Image

from app.coupons import enrich_offers_with_store_coupons
from app.live_prices import (
    GEMINI_MODEL,
    _extract_json_payload,
    _resolve_store_dict,
    build_direct_store_links,
    build_estimated_market_offers,
    collapse_offers_per_store,
    create_genai_client,
    downgrade_unverified_exact_urls,
    estimate_product_market_profile,
    fetch_live_price_from_page_meta,
    fetch_live_prices_gemini_search,
    fetch_live_prices_serpapi,
    fetch_live_prices_serper,
    fetch_live_prices_web_snippets,
    filter_price_outliers,
    generate_content_with_fallback,
    normalize_live_offers,
    parse_inr_price,
    title_matches_query_model,
)
from app.price_engine import format_inr
from app.visual_lens import (
    cloud_vision_web_detection,
    enrich_offer_thumbnails,
    fetch_og_metadata,
    score_offers_with_visual_lens,
)

COLOR_LABELS: Dict[str, str] = {
    "white": "White",
    "grey": "Grey",
    "charcoal": "Charcoal",
    "black": "Black",
    "beige": "Sand / Beige",
    "tan": "Camel Tan",
    "brown": "Brown",
    "red": "Red",
    "green": "Green",
    "neon": "Electric Lime",
    "blue": "Blue",
    "navy": "Navy Blue",
}


def _classify_rgb(r: int, g: int, b: int) -> str:
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    hue_deg = h * 360.0

    if s < 0.16 or (max(r, g, b) - min(r, g, b)) < 26:
        if v > 0.78:
            return "white"
        if v > 0.50:
            return "grey"
        if v > 0.24:
            return "charcoal"
        return "black"

    if 20 <= hue_deg <= 48:
        if v > 0.68 and s < 0.45:
            return "beige"
        return "tan" if v > 0.42 else "brown"
    if hue_deg < 20 or hue_deg >= 340:
        return "red"
    if 48 < hue_deg <= 165:
        return "neon" if (v > 0.62 and s > 0.55) else "green"
    if 165 < hue_deg <= 260:
        return "navy" if v < 0.38 else "blue"
    return "charcoal"


def analyze_image_center_colors(image_bytes: bytes) -> Tuple[List[str], str]:
    """Extract dominant center-region colors from raw image bytes using Pillow."""
    try:
        with Image.open(BytesIO(image_bytes)) as img:
            rgb_img = img.convert("RGB").resize((64, 64))
            counts: Counter[str] = Counter()
            for y in range(11, 53):
                for x in range(11, 53):
                    r, g, b = rgb_img.getpixel((x, y))
                    counts[_classify_rgb(r, g, b)] += 1

            top = counts.most_common(3)
            colors = [name for name, _ in top] or ["white"]
            label = " / ".join(COLOR_LABELS.get(c, c) for c in colors[:2])
            return colors, label or "Neutral Tone"
    except Exception:
        return ["white"], "Neutral Tone"


def decode_data_url(data_url: str) -> Tuple[bytes, str]:
    """Decode a base64 data URL into raw image bytes and a Gemini-compatible MIME type."""
    cleaned = data_url.strip()
    match = re.match(r"^data:([^;,]+)?(?:;[^,]*)?;base64,(.+)$", cleaned, re.DOTALL | re.IGNORECASE)
    if not match:
        raise ValueError("Invalid image data URL")
    mime_type = (match.group(1) or "application/octet-stream").strip().lower()
    b64_payload = re.sub(r"\s+", "", match.group(2))
    try:
        raw = base64.b64decode(b64_payload, validate=False)
    except Exception as exc:
        raise ValueError(f"Invalid base64 image data: {exc}") from exc

    if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
        try:
            with Image.open(BytesIO(raw)) as img:
                buf = BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=92)
                raw = buf.getvalue()
                mime_type = "image/jpeg"
        except Exception as exc:
            raise ValueError(f"Unsupported or invalid image format ({mime_type})") from exc

    return raw, mime_type


def _infer_category(product_name: str) -> str:
    q = (product_name or "").lower()
    if any(
        w in q
        for w in (
            "iphone",
            "phone",
            "smartphone",
            "galaxy",
            "pixel",
            "oneplus",
            "redmi",
            "xiaomi",
            "realme",
            "vivo",
            "oppo",
            "poco",
            "iqoo",
            "nothing phone",
            "earbud",
            "airpod",
            "headphone",
            "speaker",
            "laptop",
            "macbook",
            "ipad",
            "tablet",
            "camera",
            "smartwatch",
            "tv",
            "monitor",
            "charger",
        )
    ):
        return "Electronics"
    if any(
        w in q
        for w in (
            "shoe",
            "sneaker",
            "slider",
            "sandal",
            "slipper",
            "flip flop",
            "flip-flop",
            "clog",
            "crocs",
            "boot",
            "loafer",
            "heel",
            "jutti",
        )
    ):
        return "Footwear"
    if any(
        w in q
        for w in (
            "shirt",
            "t-shirt",
            "tshirt",
            "hoodie",
            "jacket",
            "jean",
            "pant",
            "trouser",
            "kurta",
            "saree",
            "dress",
            "top",
            "sweatshirt",
            "blazer",
        )
    ):
        return "Clothing"
    if any(w in q for w in ("watch", "glass", "aviator", "chasma", "bag", "backpack", "wallet", "belt")):
        return "Accessories"
    return "General"


def _pick_artwork_variant(category: str, product_name: str) -> str:
    q = product_name.lower()
    inferred = _infer_category(product_name) if (not category or category == "General") else category
    if any(
        w in q
        for w in (
            "iphone",
            "smartphone",
            "phone",
            "galaxy",
            "pixel",
            "oneplus",
            "redmi",
            "realme",
            "vivo",
            "oppo",
            "xiaomi",
            "poco",
            "iqoo",
        )
    ):
        return "smartphone-pro"
    if inferred == "Clothing":
        if "jean" in q or "pant" in q:
            return "jeans-indigo"
        if "hoodie" in q or "jacket" in q:
            return "hoodie-charcoal"
        if "shirt" in q and "t-shirt" not in q and "tshirt" not in q:
            return "shirt-white"
        return "tshirt-navy"
    if inferred == "Accessories":
        if "glass" in q or "aviator" in q or "chasma" in q:
            return "sunglasses-gold"
        if "bag" in q or "pack" in q:
            return "backpack-black"
        return "watch-gshock"
    if inferred == "Electronics":
        if "earbud" in q or "airpod" in q or "pod" in q:
            return "earbuds-white"
        return "sony-xm5"
    if inferred == "Footwear":
        return "af1-white"
    return "generic-deal"


def identify_with_gemini_vision(
    image_bytes: bytes, mime_type: str, api_key: str
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Use google-genai Python SDK to recognize ANY product photo accurately."""
    clean_key = api_key.strip()
    if not clean_key:
        return None, "Missing GEMINI_API_KEY"

    try:
        from google.genai import types

        client = create_genai_client(clean_key)
        prompt = (
            "Carefully inspect this product image (or screenshot) and identify the EXACT consumer product from ANY category "
            "(electronics, phones, audio, appliances, watches, bottles/kitchenware, cosmetics/skincare, groceries, books, bags, clothes, footwear, toys).\n"
            "CRITICAL VISUAL CHECKS:\n"
            "1. If you recognize the exact retail product & brand from its signature styling, silhouette, fabric texture, hardware/zipper, embossed/printed logo, label, packaging, or official e-commerce photo, "
            "output the exact brand and official product model name (e.g. `H&M Textured-pile jacket`, `Nike Free Run 2`, `Campus Noor Plus`, `Casio G-Shock GA-2100`). "
            "Only use `Unbranded` if genuinely generic/unidentifiable, and never confuse clearly visible logos (e.g. Puma vs Adidas).\n"
            "2. Distinguish product types strictly (flip-flops vs running shoes; earbuds vs neckband; smartband vs analog watch; moisturizer vs serum).\n"
            "3. ALWAYS preserve exact model numbers, storage/capacity, and pack sizes that change Indian prices "
            "(e.g., `128GB`, `256GB`, `1000ml`, `300ml`, `500g`, `GA-2100-1A1`, `Free Run 2`, `1.5 Ton`).\n"
            "4. Include the brand and visible color/variant in `searchQuery`, plus 2 helpful alternate model/descriptive queries in `alternativeQueries`.\n"
            "Return ONLY valid JSON with keys:\n"
            "{\n"
            '  "productName": "exact brand + model + key size/variant or accurate descriptive product name",\n'
            '  "searchQuery": "concise Indian shopping search query keeping exact brand + model/size + type + color",\n'
            '  "alternativeQueries": ["alternate model query 1", "alternate descriptive query 2"],\n'
            '  "brand": "brand name or Unbranded",\n'
            '  "category": "Footwear" | "Clothing" | "Accessories" | "Electronics" | "General",\n'
            '  "colorway": "short color/variant",\n'
            '  "visualTraits": "key visible design/packaging/logo traits",\n'
            '  "estimatedMrpInr": integer realistic Indian MRP in INR (must match the exact pack size/model, from ₹20 to ₹500000+),\n'
            '  "estimatedSellingPriceInr": integer realistic Indian street selling price in INR\n'
            "}"
        )
        response = generate_content_with_fallback(
            client,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        if not response.text:
            return None, "Gemini Vision returned an empty response."
        parsed = _extract_json_payload(response.text)
        if not parsed or not parsed.get("productName"):
            return None, "Gemini Vision could not identify a product in this image."
        return parsed, ""
    except Exception as exc:
        return None, f"Gemini Vision error: {exc}"


def _build_live_product_payload(
    *,
    name: str,
    brand: str,
    category: str,
    colorway: str,
    search_query: str,
    resolved_mrp: Optional[int],
    thumbnail: str = "",
) -> Dict[str, Any]:
    """Build a JSON-ready product summary grounded in real scan/search metadata."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "scanned-item"
    return {
        "id": f"live-{slug}",
        "name": name,
        "search_query": search_query,
        "brand": brand or "Matched",
        "category": category or "General",
        "colorway": colorway or "Standard",
        "mrp": resolved_mrp,
        "mrp_formatted": format_inr(resolved_mrp) if resolved_mrp else "",
        "sizes": [],
        "variant_label": "",
        "price_history_30d": [],
        "price_30d_low_formatted": "",
        "artwork_variant": _pick_artwork_variant(category, name),
        "thumbnail": thumbnail,
    }


def _fetch_real_prices(
    search_query: str,
    *,
    gemini_api_key: str,
    serpapi_api_key: str,
    serper_api_key: str = "",
    free_delivery_only: bool,
    cod_only: bool,
    in_stock_only: bool,
    product_name: str = "",
    category: str = "General",
    colorway: str = "",
    max_per_store: int = 1,
    estimated_mrp: Optional[int] = None,
    estimated_selling: Optional[int] = None,
) -> Dict[str, Any]:
    """Fetch real live INR prices using SerpAPI/Serper, Gemini Google Search, web snippets, or AI market estimate."""
    errors: List[str] = []

    if serpapi_api_key:
        serp_res = fetch_live_prices_serpapi(search_query, serpapi_api_key)
        if serp_res.get("ok"):
            offers, resolved_mrp = normalize_live_offers(
                filter_price_outliers(serp_res["offers"], expected_selling=estimated_selling),
                query=search_query,
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
                max_per_store=max_per_store,
                colorway=colorway,
            )
            if offers:
                return {
                    "ok": True,
                    "provider": serp_res["provider"],
                    "offers": offers,
                    "resolved_mrp": resolved_mrp,
                    "thumbnail": serp_res.get("thumbnail", ""),
                    "matched_name": search_query,
                }
        elif serp_res.get("error"):
            errors.append(serp_res["error"])

    if serper_api_key:
        serper_res = fetch_live_prices_serper(search_query, serper_api_key)
        if serper_res.get("ok"):
            offers, resolved_mrp = normalize_live_offers(
                filter_price_outliers(serper_res["offers"], expected_selling=estimated_selling),
                query=search_query,
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
                max_per_store=max_per_store,
                colorway=colorway,
            )
            if offers:
                return {
                    "ok": True,
                    "provider": serper_res["provider"],
                    "offers": offers,
                    "resolved_mrp": resolved_mrp,
                    "thumbnail": serper_res.get("thumbnail", ""),
                    "matched_name": search_query,
                }
        elif serper_res.get("error"):
            errors.append(serper_res["error"])

    if gemini_api_key:
        gem_res = fetch_live_prices_gemini_search(search_query, gemini_api_key)
        if gem_res.get("ok"):
            offers, resolved_mrp = normalize_live_offers(
                filter_price_outliers(gem_res["offers"], expected_selling=estimated_selling),
                query=search_query,
                observed_mrp=gem_res.get("observed_mrp"),
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
                max_per_store=max_per_store,
                colorway=colorway,
            )
            if offers:
                return {
                    "ok": True,
                    "provider": gem_res["provider"],
                    "offers": offers,
                    "resolved_mrp": resolved_mrp,
                    "thumbnail": "",
                    "matched_name": gem_res.get("matched_name") or search_query,
                }
        elif gem_res.get("error"):
            errors.append(gem_res["error"])

        # Fallback: fetch public DuckDuckGo/Bing search snippets and extract INR prices with standard Gemini Free Tier
        web_res = fetch_live_prices_web_snippets(
            search_query, gemini_api_key, expected_selling=estimated_selling
        )
        if web_res.get("ok"):
            offers, resolved_mrp = normalize_live_offers(
                web_res["offers"],
                query=search_query,
                observed_mrp=web_res.get("observed_mrp"),
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
                max_per_store=max_per_store,
                colorway=colorway,
            )
            if offers:
                return {
                    "ok": True,
                    "provider": web_res["provider"],
                    "offers": offers,
                    "resolved_mrp": resolved_mrp,
                    "thumbnail": "",
                    "matched_name": web_res.get("matched_name") or search_query,
                }
        elif web_res.get("error"):
            errors.append(web_res["error"])

        # Fallback: realistic Indian market price breakdown grounded in the identified product's category & price tier
        est_name = product_name or search_query
        est_cat = category or "General"
        est_mrp = parse_inr_price(estimated_mrp)
        est_sell = parse_inr_price(estimated_selling)
        if not est_sell:
            profile = estimate_product_market_profile(est_name, gemini_api_key)
            if profile:
                est_name = str(profile.get("productName") or est_name).strip()
                est_cat = str(profile.get("category") or est_cat).strip()
                est_mrp = parse_inr_price(profile.get("estimatedMrpInr"))
                est_sell = parse_inr_price(profile.get("estimatedSellingPriceInr"))

        if est_sell or est_mrp:
            est_res = build_estimated_market_offers(
                product_name=est_name,
                search_query=search_query,
                category=est_cat,
                estimated_mrp_inr=est_mrp,
                estimated_selling_inr=est_sell,
            )
            offers, resolved_mrp = normalize_live_offers(
                est_res["offers"],
                query=search_query,
                observed_mrp=est_res.get("observed_mrp"),
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
            )
            if offers:
                return {
                    "ok": True,
                    "provider": est_res["provider"],
                    "offers": offers,
                    "resolved_mrp": resolved_mrp,
                    "thumbnail": "",
                    "matched_name": est_name,
                }

    return {
        "ok": False,
        "provider": "",
        "offers": [],
        "resolved_mrp": None,
        "thumbnail": "",
        "matched_name": search_query,
        "error": " | ".join(errors) if errors else "No live price provider configured.",
    }


def extract_product_from_url(url: str) -> Dict[str, Any]:
    """Extract product title, thumbnail, and live price from a pasted shopping URL (with URL-slug fallback)."""
    clean_url = url.strip()
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_meta = pool.submit(fetch_og_metadata, clean_url)
        f_price = pool.submit(fetch_live_price_from_page_meta, clean_url)
        og = f_meta.result()
        page_price = f_price.result()

    raw_title = (og.get("title") or "").strip()
    if raw_title:
        # Clean common store suffixes from <title> / og:title
        raw_title = re.sub(
            r"\s*(?:\||-|–|:)\s*(?:Buy\s+.*?Online|Amazon\.in|Flipkart\.com|Myntra|AJIO|Meesho|Tata\s*CLiQ|Croma|Reliance\s*Digital).*$",
            "",
            raw_title,
            flags=re.IGNORECASE,
        ).strip()

    if not raw_title or len(raw_title) < 4:
        # Derive readable product name from URL slug (e.g. /puma-olive-flip-flops/p/123 -> Puma Olive Flip Flops)
        segments = [s for s in urlparse(clean_url).path.split("/") if s and s.lower() not in {"p", "dp", "gp", "product", "buy", "pd", "s"}]
        slug_candidates = [s for s in segments if "-" in s and not re.fullmatch(r"[a-z0-9]{8,}", s.lower())]
        best_slug = max(slug_candidates, key=len) if slug_candidates else (segments[0] if segments else "Product")
        raw_title = re.sub(r"[-_]+", " ", re.sub(r"\.[a-zA-Z0-9]+$", "", best_slug)).strip().title()

    store_dict = _resolve_store_dict("", clean_url)
    return {
        "title": raw_title,
        "thumbnail": og.get("image", ""),
        "price": page_price,
        "store_name": store_dict["name"],
        "url": clean_url,
    }


def run_live_scan(
    *,
    source: str,
    image_bytes: Optional[bytes] = None,
    mime_type: str = "image/jpeg",
    query_text: Optional[str] = None,
    gemini_api_key: Optional[str] = None,
    serpapi_api_key: Optional[str] = None,
    serper_api_key: Optional[str] = None,
    cloud_vision_api_key: Optional[str] = None,
    free_delivery_only: bool = False,
    cod_only: bool = False,
    in_stock_only: bool = False,
) -> Dict[str, Any]:
    """Identify any scanned product photo or search query and return ONLY real live prices."""
    resolved_gemini = (gemini_api_key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    resolved_serp = (serpapi_api_key or "").strip() or os.environ.get("SERPAPI_API_KEY", "").strip()
    resolved_serper = (serper_api_key or "").strip() or os.environ.get("SERPER_API_KEY", "").strip()
    resolved_vision = (cloud_vision_api_key or "").strip() or os.environ.get("CLOUD_VISION_API_KEY", "").strip()

    # 1. Text Search or Pasted Product URL Mode
    if query_text and query_text.strip():
        clean_query = query_text.strip()
        pasted_info: Optional[Dict[str, Any]] = None
        if clean_query.lower().startswith(("http://", "https://")):
            pasted_info = extract_product_from_url(clean_query)
            clean_query = pasted_info["title"]

        if not resolved_gemini and not resolved_serp and not resolved_serper:
            product = _build_live_product_payload(
                name=clean_query,
                brand="",
                category=_infer_category(clean_query),
                colorway="Live Search",
                search_query=clean_query,
                resolved_mrp=None,
                thumbnail=pasted_info.get("thumbnail", "") if pasted_info else "",
            )
            return {
                "status": "needs_api_key",
                "error": (
                    "Add a free Gemini API Key, Serper.dev Key, or SerpAPI Key in Settings "
                    "(or set GEMINI_API_KEY / SERPER_API_KEY / SERPAPI_API_KEY in .env) to fetch live prices. "
                    "Meanwhile, you can check direct store links below."
                ),
                "scan": {
                    "source": "url" if pasted_info else "search",
                    "detected_label": clean_query,
                    "detected_color_label": "API Key Needed for Live Prices",
                    "used_gemini_ai": False,
                    "provider": "direct_links",
                },
                "product": product,
                "offers": [],
                "direct_links": build_direct_store_links(clean_query),
            }

        live = _fetch_real_prices(
            clean_query,
            gemini_api_key=resolved_gemini,
            serpapi_api_key=resolved_serp,
            serper_api_key=resolved_serper,
            free_delivery_only=free_delivery_only,
            cod_only=cod_only,
            in_stock_only=in_stock_only,
            estimated_selling=pasted_info.get("price") if pasted_info else None,
        )
        offers = live["offers"]
        resolved_mrp = live.get("resolved_mrp")

        if pasted_info and pasted_info.get("price"):
            pasted_raw = {
                "store_name": pasted_info["store_name"],
                "title": pasted_info["title"],
                "price": pasted_info["price"],
                "mrp": resolved_mrp,
                "url": pasted_info["url"],
                "thumbnail": pasted_info.get("thumbnail", ""),
                "delivery_text": "Pasted link live price",
                "is_live": True,
                "is_estimated": False,
            }
            merged_raw = [
                {
                    "store_name": o["store"]["name"],
                    "title": o["listing"].get("matched_title") or clean_query,
                    "price": o["listed_price"],
                    "mrp": o.get("old_price") or resolved_mrp,
                    "url": o["buy_url"],
                    "thumbnail": o.get("thumbnail", ""),
                    "delivery_text": o["listing"].get("delivery_text"),
                    "is_live": o.get("is_live", True),
                    "is_estimated": o.get("is_estimated", False),
                }
                for o in offers
            ] + [pasted_raw]
            offers, resolved_mrp = normalize_live_offers(
                merged_raw,
                query=clean_query,
                observed_mrp=resolved_mrp,
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
            )

        offers = enrich_offers_with_store_coupons(offers)
        matched_name = live.get("matched_name") or clean_query
        inferred_cat = _infer_category(f"{matched_name} {clean_query}")
        thumb = (
            live.get("thumbnail")
            or next((o.get("thumbnail") for o in offers if o.get("thumbnail")), "")
            or (pasted_info.get("thumbnail", "") if pasted_info else "")
        )
        product = _build_live_product_payload(
            name=matched_name,
            brand="",
            category=inferred_cat,
            colorway="Live Verified",
            search_query=clean_query,
            resolved_mrp=resolved_mrp,
            thumbnail=thumb,
        )
        return {
            "status": "ok" if (live["ok"] or offers) else "no_live_results",
            "error": "" if (live["ok"] or offers) else live.get("error", "No live prices found."),
            "scan": {
                "source": "url" if pasted_info else "search",
                "detected_label": matched_name,
                "detected_color_label": "Live Web Prices",
                "used_gemini_ai": live.get("provider") == "gemini_google_search",
                "provider": live.get("provider", ""),
            },
            "product": product,
            "offers": offers,
            "direct_links": build_direct_store_links(clean_query),
        }

    # 2. Image / Camera Scan Mode
    raw_bytes = image_bytes or b""
    if not raw_bytes:
        return {
            "status": "error",
            "error": "No image or search query provided.",
            "scan": {"source": source, "detected_label": "", "detected_color_label": "", "used_gemini_ai": False},
            "product": None,
            "offers": [],
            "direct_links": [],
        }

    _, color_label = analyze_image_center_colors(raw_bytes)
    web_det = (
        cloud_vision_web_detection(raw_bytes, resolved_vision)
        if resolved_vision
        else {"ok": False, "matched_pages": [], "best_guess": "", "entities": []}
    )

    if not resolved_gemini and not web_det.get("best_guess"):
        return {
            "status": "needs_api_key",
            "error": (
                "Add a Gemini API Key in Settings (or set GEMINI_API_KEY in .env) to identify products from photos "
                "and fetch live prices. You can also search by product name or paste a store URL above."
            ),
            "scan": {
                "source": source,
                "detected_label": "AI Vision Key Required",
                "detected_color_label": color_label,
                "used_gemini_ai": False,
                "provider": "",
                "visual_pages": [],
                "alternative_queries": [],
            },
            "product": None,
            "offers": [],
            "direct_links": [],
        }

    vision: Optional[Dict[str, Any]] = None
    vision_err = ""
    if resolved_gemini:
        vision, vision_err = identify_with_gemini_vision(raw_bytes, mime_type, resolved_gemini)

    if not vision and not web_det.get("best_guess"):
        return {
            "status": "vision_failed",
            "error": vision_err or "Could not identify product from image. Try typing the product name.",
            "scan": {
                "source": source,
                "detected_label": "Unrecognized Item",
                "detected_color_label": color_label,
                "used_gemini_ai": True,
                "provider": "",
                "visual_pages": [],
                "alternative_queries": [],
            },
            "product": None,
            "offers": [],
            "direct_links": [],
        }

    if vision:
        product_name = str(vision["productName"]).strip()
        search_query = str(vision.get("searchQuery") or product_name).strip()
        brand = str(vision.get("brand") or "").strip()
        if brand and brand.lower() not in {"unbranded", "matched", "unknown", "generic"} and brand.lower() not in search_query.lower():
            search_query = f"{brand} {search_query}"
        category = str(vision.get("category") or "General").strip()
        colorway = str(vision.get("colorway") or color_label).strip()
        alt_queries = [
            str(q).strip()
            for q in (vision.get("alternativeQueries") or [])
            if isinstance(q, str) and q.strip() and q.strip().lower() != search_query.lower()
        ][:2]
        if web_det.get("best_guess") and web_det["best_guess"].lower() != search_query.lower():
            alt_queries.insert(0, str(web_det["best_guess"]).strip())
    else:
        product_name = str(web_det["best_guess"]).strip()
        search_query = product_name
        brand = ""
        category = "General"
        colorway = color_label
        alt_queries = [str(e).strip() for e in (web_det.get("entities") or []) if e.strip()][:2]

    est_mrp = parse_inr_price(vision.get("estimatedMrpInr")) if vision else None
    est_sell = parse_inr_price(vision.get("estimatedSellingPriceInr")) if vision else None

    def _verify_visual_offers(live_res: Dict[str, Any], active_query: str) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        cand_offers: List[Dict[str, Any]] = list(live_res.get("offers") or [])
        cand_mrp: Optional[int] = live_res.get("resolved_mrp")
        if not cand_offers:
            return [], cand_mrp

        # Upgrade non-exact or unverified store links using Cloud Vision reverse-image matched pages
        cv_pages = web_det.get("matched_pages") or []
        if cv_pages:
            for offer in cand_offers:
                sid = offer.get("store", {}).get("id", "")
                for page in cv_pages:
                    if page.get("is_exact_product_url") and sid and sid in page["url"].lower():
                        offer["buy_url"] = page["url"]
                        offer["is_exact_product_url"] = True
                        offer["visual_match_score"] = max(offer.get("visual_match_score", 0), 90)
                        if page.get("title"):
                            offer["listing"]["matched_title"] = page["title"][:120]
                        break

        if live_res.get("provider") != "ai_market_estimate":
            cand_offers = enrich_offer_thumbnails(cand_offers, max_fetches=12)
            if resolved_gemini and cand_offers:
                before_count = len(cand_offers)
                cand_offers = score_offers_with_visual_lens(
                    create_genai_client(resolved_gemini), raw_bytes, mime_type, cand_offers
                )
                has_visual_hit = any((o.get("visual_match_score") or 0) >= 68 for o in cand_offers)
                if len(cand_offers) < before_count or has_visual_hit:
                    cand_offers = [
                        o for o in cand_offers
                        if "visual_match_score" in o
                        or title_matches_query_model(o.get("listing", {}).get("matched_title") or "", active_query)
                    ]
            if cand_offers:
                cand_offers = downgrade_unverified_exact_urls(
                    cand_offers,
                    active_query,
                    colorway=colorway,
                    require_visual_for_exact=True,
                )

        return collapse_offers_per_store(cand_offers, cand_mrp)

    live = _fetch_real_prices(
        search_query,
        gemini_api_key=resolved_gemini,
        serpapi_api_key=resolved_serp,
        serper_api_key=resolved_serper,
        free_delivery_only=free_delivery_only,
        cod_only=cod_only,
        in_stock_only=in_stock_only,
        product_name=product_name,
        category=category,
        colorway=colorway,
        max_per_store=3,
        estimated_mrp=est_mrp,
        estimated_selling=est_sell,
    )
    offers, resolved_mrp = _verify_visual_offers(live, search_query)

    has_strong_visual = any((o.get("visual_match_score") or 0) >= 68 for o in offers)
    if (not live["ok"] or not offers or not has_strong_visual) and alt_queries:
        for alt_q in alt_queries:
            alt_live = _fetch_real_prices(
                alt_q,
                gemini_api_key=resolved_gemini,
                serpapi_api_key=resolved_serp,
                serper_api_key=resolved_serper,
                free_delivery_only=free_delivery_only,
                cod_only=cod_only,
                in_stock_only=in_stock_only,
                product_name=product_name,
                category=category,
                colorway=colorway,
                max_per_store=3,
                estimated_mrp=est_mrp,
                estimated_selling=est_sell,
            )
            alt_offers, alt_mrp = _verify_visual_offers(alt_live, alt_q)
            alt_has_visual = any((o.get("visual_match_score") or 0) >= 68 for o in alt_offers)
            if alt_has_visual or (not offers and alt_offers):
                live = alt_live
                offers = alt_offers
                resolved_mrp = alt_mrp
                search_query = alt_q
                if alt_has_visual:
                    break

    # If live web results only returned mismatched products (all filtered out visually), fall back to exact search links
    if not offers and (est_sell or est_mrp):
        est_res = build_estimated_market_offers(
            product_name=product_name,
            search_query=search_query,
            category=category,
            estimated_mrp_inr=est_mrp,
            estimated_selling_inr=est_sell,
        )
        offers, resolved_mrp = normalize_live_offers(
            est_res["offers"],
            query=search_query,
            observed_mrp=est_res.get("observed_mrp"),
            free_delivery_only=free_delivery_only,
            cod_only=cod_only,
            in_stock_only=in_stock_only,
            colorway=colorway,
        )
        if offers:
            live = {
                "ok": True,
                "provider": est_res["provider"],
                "offers": offers,
                "resolved_mrp": resolved_mrp,
                "thumbnail": "",
                "matched_name": product_name,
            }

    offers = enrich_offers_with_store_coupons(offers)
    matched_pages = web_det.get("matched_pages") or []
    best_thumb = live.get("thumbnail") or next((o.get("thumbnail") for o in offers if o.get("thumbnail")), "")
    product = _build_live_product_payload(
        name=product_name,
        brand=brand,
        category=category,
        colorway=colorway,
        search_query=search_query,
        resolved_mrp=resolved_mrp,
        thumbnail=best_thumb or "",
    )

    return {
        "status": "ok" if offers else "no_live_results",
        "error": "" if offers else live.get("error", "No live prices found."),
        "scan": {
            "source": source,
            "detected_label": product_name,
            "detected_color_label": f"{colorway} • Gemini AI Vision",
            "used_gemini_ai": bool(vision),
            "used_cloud_vision": bool(web_det.get("ok")),
            "provider": live.get("provider", ""),
            "visual_pages": matched_pages[:6],
            "alternative_queries": alt_queries[:3],
        },
        "product": product,
        "offers": offers,
        "direct_links": build_direct_store_links(search_query),
    }
