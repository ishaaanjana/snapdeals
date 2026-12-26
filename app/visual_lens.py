"""Google Lens-style visual product matching: Cloud Vision Web Detection, OG thumbnails, and Gemini visual verification."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import html
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from app.live_prices import (
    _extract_json_payload,
    _recompute_offer_rankings,
    generate_content_with_fallback,
    is_direct_product_url,
)
from app.price_engine import format_inr

_INDIAN_SHOPPING_HOSTS = (
    "amazon.in",
    "flipkart.com",
    "myntra.com",
    "ajio.com",
    "meesho.com",
    "tatacliq.com",
    "nykaa.com",
    "nykaafashion.com",
    "croma.com",
    "reliancedigital.in",
    "in.puma.com",
    "nike.com",
    "adidas.co.in",
    "bata.com",
    "decathlon.in",
)


def cloud_vision_web_detection(image_bytes: bytes, api_key: str) -> Dict[str, Any]:
    """Run Google Cloud Vision WEB_DETECTION directly on uploaded bytes (reverse-image search)."""
    clean_key = api_key.strip()
    if not clean_key or not image_bytes:
        return {"ok": False, "matched_pages": [], "best_guess": "", "entities": [], "error": "Missing key"}

    payload = {
        "requests": [
            {
                "image": {"content": base64.b64encode(image_bytes).decode("ascii")},
                "features": [{"type": "WEB_DETECTION", "maxResults": 15}],
            }
        ]
    }
    try:
        resp = httpx.post(
            "https://vision.googleapis.com/v1/images:annotate",
            params={"key": clean_key},
            json=payload,
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "matched_pages": [], "best_guess": "", "entities": [], "error": str(exc)}

    responses = data.get("responses") or []
    if not responses:
        return {"ok": False, "matched_pages": [], "best_guess": "", "entities": [], "error": "Empty response"}

    web = responses[0].get("webDetection") or {}
    labels = [str(x.get("label") or "").strip() for x in (web.get("bestGuessLabels") or []) if x.get("label")]
    entities = [
        str(x.get("description") or "").strip()
        for x in (web.get("webEntities") or [])
        if x.get("description") and float(x.get("score") or 0) >= 0.45
    ]

    matched_pages: List[Dict[str, Any]] = []
    for page in web.get("pagesWithMatchingImages") or []:
        url = str(page.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        host = urlparse(url).netloc.lower()
        is_indian_store = any(s in host for s in _INDIAN_SHOPPING_HOSTS)
        is_product = is_direct_product_url(url)
        if is_indian_store or is_product:
            matched_pages.append(
                {
                    "url": url,
                    "title": html.unescape(str(page.get("pageTitle") or "").strip()),
                    "is_indian_store": is_indian_store,
                    "is_exact_product_url": is_product,
                }
            )

    matched_pages.sort(key=lambda p: (not p["is_indian_store"], not p["is_exact_product_url"]))
    return {
        "ok": bool(matched_pages or labels or entities),
        "matched_pages": matched_pages[:10],
        "best_guess": labels[0] if labels else (entities[0] if entities else ""),
        "entities": entities[:6],
        "error": "",
    }


def _extract_meta_tag(html_text: str, prop_name: str) -> str:
    """Extract content from OpenGraph/meta tag cleanly."""
    patterns = [
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop_name)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{re.escape(prop_name)}["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html_text, re.IGNORECASE)
        if m:
            return html.unescape(m.group(1).strip())
    return ""


def fetch_og_metadata(url: str) -> Dict[str, str]:
    """Fetch public OpenGraph image/title from a direct product URL without bypassing protections."""
    if not url or not url.startswith("http"):
        return {}
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml",
        }
        with httpx.stream(
            "GET",
            url,
            headers=headers,
            follow_redirects=True,
            timeout=httpx.Timeout(4.0, connect=2.5, read=3.0),
        ) as resp:
            if resp.status_code >= 400:
                return {}
            ctype = resp.headers.get("content-type", "").lower()
            if "html" not in ctype:
                return {}
            chunks: List[bytes] = []
            total = 0
            deadline = time.monotonic() + 4.0
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total >= 655360 or time.monotonic() >= deadline:
                    break
            text = b"".join(chunks).decode("utf-8", errors="ignore")
    except Exception:
        return {}

    og_image = _extract_meta_tag(text, "og:image") or _extract_meta_tag(text, "twitter:image")
    if not og_image:
        amz_m = re.search(
            r'"hiRes"\s*:\s*"(https://m\.media-amazon\.com/images/I/[^"]+)"|data-old-hires="(https://m\.media-amazon\.com/images/I/[^"]+)"',
            text,
            re.IGNORECASE,
        )
        if amz_m:
            og_image = amz_m.group(1) or amz_m.group(2) or ""
    og_title = _extract_meta_tag(text, "og:title") or _extract_meta_tag(text, "twitter:title")
    result: Dict[str, str] = {}
    if og_image.startswith("http"):
        result["image"] = og_image
    if og_title:
        result["title"] = og_title
    return result


def enrich_offer_thumbnails(offers: List[Dict[str, Any]], max_fetches: int = 5) -> List[Dict[str, Any]]:
    """Populate missing product thumbnails for offers that have verified direct product URLs."""
    targets = [
        o for o in offers if not o.get("thumbnail") and o.get("is_exact_product_url") and o.get("buy_url")
    ][:max_fetches]
    if not targets:
        return offers

    with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
        metas = list(pool.map(lambda o: fetch_og_metadata(o["buy_url"]), targets))

    for offer, meta in zip(targets, metas):
        if meta.get("image"):
            offer["thumbnail"] = meta["image"]
        if meta.get("title") and len(meta["title"]) > 5:
            offer["listing"]["matched_title"] = meta["title"][:120]
    return offers


def _download_thumbnail_bytes(url: str) -> Optional[Tuple[bytes, str]]:
    if not url or not url.startswith("http"):
        return None
    try:
        resp = httpx.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            },
            follow_redirects=True,
            timeout=4.0,
        )
        if resp.status_code >= 400 or len(resp.content) > 4_000_000:
            return None
        ctype = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip().lower()
        if ctype not in {"image/jpeg", "image/png", "image/webp"}:
            ctype = "image/jpeg"
        return resp.content, ctype
    except Exception:
        return None


def score_offers_with_visual_lens(
    client: Any,
    user_image_bytes: bytes,
    user_mime: str,
    offers: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Compare uploaded photo against candidate offer thumbnails using Gemini multimodal vision."""
    if not client or not user_image_bytes or not offers:
        return offers

    with_thumbs = [(idx, o) for idx, o in enumerate(offers) if o.get("thumbnail")][:15]
    if not with_thumbs:
        return offers

    with ThreadPoolExecutor(max_workers=min(6, len(with_thumbs))) as pool:
        downloaded = list(pool.map(lambda pair: _download_thumbnail_bytes(pair[1]["thumbnail"]), with_thumbs))

    valid_candidates: List[Tuple[int, Dict[str, Any], bytes, str]] = []
    for (idx, offer), img_res in zip(with_thumbs, downloaded):
        if img_res is not None:
            valid_candidates.append((idx, offer, img_res[0], img_res[1]))

    if not valid_candidates:
        return offers

    try:
        from google.genai import types

        parts: List[Any] = [
            "Image 0 is the USER'S UPLOADED PRODUCT PHOTO. Strictly compare Image 0 against each numbered candidate store thumbnail below.\n"
            "Score each candidate 0-100 for whether it is the EXACT SAME product:\n"
            "- 80-100: Exact same model silhouette, sole/midsole pattern, strap/lace design, logo placement, and colorway.\n"
            "- 68-79: Same exact product model with very minor lighting/angle difference.\n"
            "- 30-67: Same brand or general style, OR similar color, but DIFFERENT shoe model / different sole grooves / different heel/collar accent / different colorway.\n"
            "- 0-29: Different product type or completely wrong product.\n"
            "Be VERY STRICT: if it looks like a different shoe model or different colorway (even same brand & category), score it BELOW 60.\n"
            "Return ONLY valid JSON: {\"matches\": [{\"candidateIndex\": int, \"score\": int, \"reason\": \"short reason\"}]}\n\n"
            "Image 0 (User Photo):",
            types.Part.from_bytes(data=user_image_bytes, mime_type=user_mime),
        ]

        for c_num, (_, offer, c_bytes, c_mime) in enumerate(valid_candidates, start=1):
            title = offer.get("listing", {}).get("matched_title") or offer.get("store", {}).get("name", "Store")
            parts.append(f"Candidate {c_num} ({title}):")
            parts.append(types.Part.from_bytes(data=c_bytes, mime_type=c_mime))

        resp = generate_content_with_fallback(
            client,
            contents=parts,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0,
            ),
        )
        parsed = _extract_json_payload(getattr(resp, "text", "") or "") or {}
        score_map = {
            int(m["candidateIndex"]): (int(m.get("score", 0)), str(m.get("reason") or ""))
            for m in (parsed.get("matches") or [])
            if isinstance(m, dict) and "candidateIndex" in m
        }
    except Exception:
        return offers

    if not score_map:
        return offers

    for c_num, (_, offer, _, _) in enumerate(valid_candidates, start=1):
        if c_num in score_map:
            sc, reason = score_map[c_num]
            offer["visual_match_score"] = max(0, min(100, sc))
            offer["visual_match_reason"] = reason

    # Drop every candidate whose thumbnail was visually judged a mismatch (<68)
    kept = [
        o for o in offers
        if "visual_match_score" not in o or o["visual_match_score"] >= 68
    ]
    kept, _ = _recompute_offer_rankings(kept)
    return kept
