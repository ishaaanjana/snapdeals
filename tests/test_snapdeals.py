"""Unit and FastAPI integration tests for live-price, no-catalog SnapDeals."""

from __future__ import annotations

import base64
from io import BytesIO
import os
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

from app.catalog import STORES
from app.coupons import _compute_rule_saving, _parse_coupon_rule, enrich_offers_with_store_coupons
from app.live_prices import (
    _extract_coupon_and_bank_from_text,
    _extract_inr_from_snippets_regex,
    _extract_json_payload,
    _listing_conflicts_with_query,
    _parse_bing_snippets,
    _parse_ddg_snippets,
    create_genai_client,
    downgrade_unverified_exact_urls,
    fetch_live_page_details,
    fetch_live_price_from_page_meta,
    fetch_live_prices_serper,
    fetch_live_prices_web_snippets,
    filter_price_outliers,
    is_direct_product_url,
    normalize_live_offers,
    parse_inr_price,
)
from app.scanner import analyze_image_center_colors, decode_data_url, extract_product_from_url
from app.visual_lens import cloud_vision_web_detection, fetch_og_metadata, score_offers_with_visual_lens
from main import app


def _make_png_bytes(rgb: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (64, 64), color=rgb)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class SnapDealsLiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_homepage_has_no_preseeded_catalog_and_favicon_works(self) -> None:
        fav = self.client.get("/favicon.ico")
        self.assertEqual(fav.status_code, 200)

        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("Scan anything", home.text)
        self.assertNotIn("Hinglish", home.text)
        self.assertNotIn("lang-toggle-btn", home.text)
        self.assertNotIn("catalog-section", home.text)
        self.assertNotIn("Adidas Ultraboost Light", home.text)
        self.assertNotIn("Nike Air Force 1", home.text)

    def test_parse_inr_and_normalize_live_offers_lowest_first(self) -> None:
        self.assertEqual(parse_inr_price("₹1,099"), 1099)
        self.assertEqual(parse_inr_price(999.0), 999)
        self.assertIsNone(parse_inr_price(None))

        raw = [
            {"store_name": "Flipkart", "price": 1249, "mrp": 1499, "title": "Wave Sandals"},
            {"store_name": "Amazon.in", "price": 999, "mrp": 1499, "title": "Wave Sandals"},
            {"store_name": "Amazon.in", "price": 1150, "mrp": 1499, "title": "Wave Sandals Alt"},
            {"store_name": "Myntra", "price": 1099, "mrp": 1499, "title": "Wave Sandals"},
        ]
        offers, resolved_mrp = normalize_live_offers(raw, query="Wave Sandals")
        self.assertEqual(resolved_mrp, 1499)
        self.assertEqual(len(offers), 3)
        self.assertEqual(offers[0]["store"]["id"], "amazon")
        self.assertEqual(offers[0]["effective_price"], 999)
        self.assertTrue(offers[0]["is_lowest"])
        self.assertEqual(offers[1]["store"]["id"], "myntra")
        self.assertEqual(offers[1]["delta_from_lowest"], 100)
        self.assertEqual(offers[2]["store"]["id"], "flipkart")

    def test_upload_without_api_key_never_returns_wrong_catalog_guess(self) -> None:
        b64 = base64.b64encode(_make_png_bytes((20, 20, 20))).decode("ascii")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "SERPAPI_API_KEY": ""}, clear=False):
            res = self.client.post(
                "/api/scan",
                json={
                    "source": "upload",
                    "data_url": f"data:image/png;base64,{b64}",
                    "file_name": "wave-sliders.png",
                    "gemini_api_key": "",
                },
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "needs_api_key")
        self.assertEqual(data["offers"], [])
        self.assertIsNone(data["product"])

    def test_search_without_api_key_returns_direct_store_links_not_fake_prices(self) -> None:
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "SERPAPI_API_KEY": ""}, clear=False):
            res = self.client.post(
                "/api/scan",
                json={"source": "search", "query_text": "Wave Sandals"},
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "needs_api_key")
        self.assertEqual(data["offers"], [])
        self.assertGreaterEqual(len(data["direct_links"]), 5)

    def test_mocked_vision_plus_serpapi_returns_real_slider_prices(self) -> None:
        b64 = base64.b64encode(_make_png_bytes((30, 30, 30))).decode("ascii")
        fake_vision = (
            {
                "productName": "Covert Wave Sandals",
                "searchQuery": "Covert Wave Sandals Black",
                "brand": "Covert",
                "category": "Footwear",
                "colorway": "Black",
            },
            "",
        )
        fake_serp = {
            "ok": True,
            "provider": "serpapi_google_shopping",
            "thumbnail": "https://example.com/wave.jpg",
            "offers": [
                {"store_name": "Myntra", "title": "Covert Wave Sandals", "price": 1199, "mrp": 1599, "url": "https://myntra.com/wave"},
                {"store_name": "Amazon.in", "title": "Covert Wave Sandals", "price": 999, "mrp": 1599, "url": "https://amazon.in/wave"},
            ],
        }

        with (
            patch("app.scanner.identify_with_gemini_vision", return_value=fake_vision),
            patch("app.scanner.fetch_live_prices_serpapi", return_value=fake_serp),
        ):
            res = self.client.post(
                "/api/scan",
                json={
                    "source": "upload",
                    "data_url": f"data:image/png;base64,{b64}",
                    "gemini_api_key": "fake-gem-key",
                    "serpapi_api_key": "fake-serp-key",
                },
            )

        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["product"]["name"], "Covert Wave Sandals")
        self.assertEqual(data["offers"][0]["store"]["id"], "amazon")
        self.assertEqual(data["offers"][0]["effective_price"], 999)
        self.assertTrue(data["offers"][0]["is_lowest"])

    def test_pillow_color_analyzer_still_works(self) -> None:
        white_colors, _ = analyze_image_center_colors(_make_png_bytes((245, 245, 245)))
        self.assertIn("white", white_colors)

    def test_create_genai_client_uses_gemini_api_for_auth_and_standard_keys(self) -> None:
        aq_client = create_genai_client("AQ.sample_auth_key")
        self.assertFalse(aq_client.vertexai)

        aiza_client = create_genai_client("AIzaSampleKey123")
        self.assertFalse(aiza_client.vertexai)

    def test_is_direct_product_url_rejects_category_and_search_pages(self) -> None:
        self.assertFalse(is_direct_product_url("https://www.ajio.com/search/?text=puma+flip+flops", "ajio"))
        self.assertFalse(is_direct_product_url("https://www.ajio.com/men-flip-flops/c/830216001", "ajio"))
        self.assertTrue(is_direct_product_url("https://www.ajio.com/puma-olive-flip-flops/p/469512345_olive", "ajio"))
        self.assertFalse(is_direct_product_url("https://www.amazon.in/s?k=puma+flip+flops", "amazon"))
        self.assertTrue(is_direct_product_url("https://www.amazon.in/dp/B09XYZ1234", "amazon"))
        self.assertTrue(is_direct_product_url("https://www.myntra.com/flip-flops/puma/12345/buy", "myntra"))

    def test_decode_data_url_handles_params_and_nonstandard_image_mime(self) -> None:
        png = _make_png_bytes((120, 120, 120))
        b64 = base64.b64encode(png).decode("ascii")
        raw, mime = decode_data_url(f"data:image/bmp;charset=utf-8;base64,{b64}")
        self.assertEqual(mime, "image/jpeg")
        self.assertGreater(len(raw), 100)

        raw2, mime2 = decode_data_url(f"data:application/octet-stream;base64,{b64}")
        self.assertEqual(mime2, "image/jpeg")
        self.assertGreater(len(raw2), 100)

    def test_cloud_vision_web_detection_parses_indian_product_pages(self) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "responses": [
                {
                    "webDetection": {
                        "bestGuessLabels": [{"label": "Puma Olive Flip Flops"}],
                        "webEntities": [{"description": "Puma", "score": 0.9}],
                        "pagesWithMatchingImages": [
                            {"url": "https://www.ajio.com/men-flip-flops/c/830216", "pageTitle": "Flip Flops"},
                            {"url": "https://www.ajio.com/puma-olive-flip-flops/p/469001_olive", "pageTitle": "Puma Olive Flip Flops | AJIO"},
                        ],
                    }
                }
            ]
        }
        with patch("app.visual_lens.httpx.post", return_value=mock_resp):
            res = cloud_vision_web_detection(b"imgbytes", "fake-cv-key")
        self.assertTrue(res["ok"])
        self.assertEqual(res["best_guess"], "Puma Olive Flip Flops")
        self.assertTrue(res["matched_pages"][0]["is_exact_product_url"])
        self.assertIn("/p/", res["matched_pages"][0]["url"])

    def test_visual_lens_scorer_filters_mismatched_candidate_and_keeps_lowest(self) -> None:
        raw = [
            {"store_name": "Flipkart", "price": 799, "title": "Adidas Running Shoe", "thumbnail": "https://example.com/shoe.jpg"},
            {"store_name": "AJIO", "price": 999, "title": "Puma Olive Flip Flops", "thumbnail": "https://example.com/flip.jpg"},
        ]
        offers, _ = normalize_live_offers(raw, query="Puma Olive Flip Flops")
        # Pretend Flipkart had an Adidas sneaker thumbnail that slipped through
        offers.append(
            {
                "store": {"id": "meesho", "name": "Meesho", "short_tag": "MS"},
                "listing": {"in_stock": True, "matched_title": "Wrong Sneaker"},
                "effective_price": 599,
                "effective_price_formatted": "₹599",
                "is_lowest": False,
                "delta_from_lowest": 0,
                "delta_formatted": "₹0",
                "thumbnail": "https://example.com/wrong.jpg",
            }
        )

        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = MagicMock(
            text='{"matches": [{"candidateIndex": 1, "score": 94, "reason": "Exact Puma olive flip flop"}, {"candidateIndex": 2, "score": 15, "reason": "Different shoe"}]}'
        )
        png = _make_png_bytes((70, 85, 50))
        with patch("app.visual_lens._download_thumbnail_bytes", return_value=(png, "image/png")):
            filtered = score_offers_with_visual_lens(mock_client, png, "image/png", offers)

        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["store"]["id"], "ajio")
        self.assertEqual(filtered[0]["visual_match_score"], 94)
        self.assertTrue(filtered[0]["is_lowest"])

    def test_fetch_og_metadata_handles_403_gracefully(self) -> None:
        mock_stream_cm = MagicMock()
        mock_resp = MagicMock(status_code=403)
        mock_stream_cm.__enter__.return_value = mock_resp
        with patch("app.visual_lens.httpx.stream", return_value=mock_stream_cm):
            self.assertEqual(fetch_og_metadata("https://www.flipkart.com/item/p/123"), {})

    def test_web_snippets_fallback_extracts_real_inr_prices_when_gemini_search_429(self) -> None:
        ddg_html = """
        <table>
          <tr><td><a class="result-link" href="https://www.flipkart.com/nike-zoom-vomero-5/p/itm123">Nike Zoom Vomero 5 Black Volt</a></td></tr>
          <tr><td class="result-snippet">Buy Nike Zoom Vomero 5 Black Volt at ₹14,995 on Flipkart.</td></tr>
          <tr><td><a class="result-link" href="https://www.ajio.com/nike-zoom-vomero-5/p/469001">Nike Zoom Vomero 5</a></td></tr>
          <tr><td class="result-snippet">Shop Nike Zoom Vomero 5 for ₹12,499 at AJIO India.</td></tr>
        </table>
        """
        mock_ddg = MagicMock(status_code=200, text=ddg_html)
        with patch("app.live_prices.httpx.post", return_value=mock_ddg):
            res = fetch_live_prices_web_snippets("Nike Zoom Vomero 5 Black Volt", gemini_api_key="")
        self.assertTrue(res["ok"])
        offers, _ = normalize_live_offers(res["offers"], query="Nike Zoom Vomero 5 Black Volt")
        self.assertEqual(offers[0]["store"]["id"], "ajio")
        self.assertEqual(offers[0]["effective_price"], 12499)
        self.assertTrue(offers[0]["is_lowest"])
        self.assertEqual(offers[1]["store"]["id"], "flipkart")
        self.assertEqual(offers[1]["effective_price"], 14995)

    def test_serper_google_shopping_parses_inr_offers(self) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "shopping": [
                {"source": "Myntra", "title": "Nike Zoom Vomero 5", "price": "₹13,995", "link": "https://www.myntra.com/shoes/nike/1/buy", "imageUrl": "https://example.com/v.jpg"}
            ]
        }
        with patch("app.live_prices.httpx.post", return_value=mock_resp):
            res = fetch_live_prices_serper("Nike Zoom Vomero 5", "fake-serper-key")
        self.assertTrue(res["ok"])
        self.assertEqual(res["offers"][0]["price"], 13995)

    def test_bing_snippet_parser_and_schema_price_extractor(self) -> None:
        bing_html = """
        <ul>
          <li class="b_algo">
            <h2><a href="https://www.ajio.com/nike-zoom-vomero/p/469001">Nike Zoom Vomero 5</a></h2>
            <p>Shop Nike Zoom Vomero 5 at ₹13,495 on AJIO.</p>
          </li>
        </ul>
        """
        rows = _parse_bing_snippets(bing_html)
        self.assertEqual(len(rows), 1)
        self.assertIn("ajio.com", rows[0]["url"])

        mock_stream_cm = MagicMock()
        mock_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        mock_resp.iter_bytes.return_value = [
            b'<html><head><meta property="product:price:amount" content="12999"></head></html>'
        ]
        mock_stream_cm.__enter__.return_value = mock_resp
        with patch("app.live_prices.httpx.stream", return_value=mock_stream_cm):
            self.assertEqual(fetch_live_price_from_page_meta("https://www.ajio.com/nike/p/469001"), 12999)

    def test_scan_falls_back_to_accurate_tier_prices_when_live_search_429s(self) -> None:
        b64 = base64.b64encode(_make_png_bytes((70, 85, 50))).decode("ascii")
        fake_vision = (
            {
                "productName": "Puma Olive Flip Flops",
                "searchQuery": "Puma Olive Flip Flops",
                "brand": "Puma",
                "category": "Footwear",
                "colorway": "Olive Green",
                "estimatedMrpInr": 1299,
                "estimatedSellingPriceInr": 899,
            },
            "",
        )
        with (
            patch("app.scanner.identify_with_gemini_vision", return_value=fake_vision),
            patch("app.scanner.fetch_live_prices_gemini_search", return_value={"ok": False, "offers": [], "error": "429"}),
            patch("app.scanner.fetch_live_prices_web_snippets", return_value={"ok": False, "offers": [], "error": "empty"}),
        ):
            res = self.client.post(
                "/api/scan",
                json={
                    "source": "upload",
                    "data_url": f"data:image/png;base64,{b64}",
                    "gemini_api_key": "fake-gem-key",
                },
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["scan"]["provider"], "ai_market_estimate")
        self.assertGreaterEqual(len(data["offers"]), 5)
        self.assertTrue(data["offers"][0]["is_lowest"])
        self.assertTrue(data["offers"][0]["is_estimated"])
        self.assertLessEqual(data["offers"][0]["effective_price"], 1299)

    def test_noise_stripper_and_outlier_filter_keep_true_selling_price(self) -> None:
        snippets = [
            {
                "title": "Nike Free Run 2",
                "url": "https://www.myntra.com/shoes/nike/1/buy",
                "snippet": "Buy for ₹4,147. EMI from ₹399/mo. Save ₹500 on orders above ₹1,999. ₹200 cashback.",
            }
        ]
        offers = _extract_inr_from_snippets_regex("Nike Free Run 2", snippets)
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]["price"], 4147)

        mixed = [
            {"store_name": "Amazon.in", "price": 199, "title": "Shoe Laces"},
            {"store_name": "Myntra", "price": 4147, "title": "Nike Free Run 2"},
            {"store_name": "Flipkart", "price": 4499, "title": "Nike Free Run 2"},
        ]
        cleaned = filter_price_outliers(mixed, expected_selling=4200)
        self.assertEqual(len(cleaned), 2)
        self.assertTrue(all(o["price"] >= 4000 for o in cleaned))

    def test_extract_product_from_url_uses_og_or_slug_fallback(self) -> None:
        with (
            patch("app.scanner.fetch_og_metadata", return_value={}),
            patch("app.scanner.fetch_live_price_from_page_meta", return_value=None),
        ):
            info = extract_product_from_url("https://www.ajio.com/puma-olive-flip-flops/p/469001")
        self.assertEqual(info["title"], "Puma Olive Flip Flops")
        self.assertEqual(info["store_name"], "AJIO")

        with (
            patch("app.scanner.fetch_og_metadata", return_value={"title": "Nike Zoom Vomero 5 - Buy Online | Flipkart.com", "image": "https://img/v.jpg"}),
            patch("app.scanner.fetch_live_price_from_page_meta", return_value=13995),
        ):
            info2 = extract_product_from_url("https://www.flipkart.com/nike-zoom-vomero-5/p/itm123")
        self.assertEqual(info2["title"], "Nike Zoom Vomero 5")
        self.assertEqual(info2["price"], 13995)

    def test_extract_json_payload_unwraps_single_item_list_response(self) -> None:
        unwrapped = _extract_json_payload('[{"productName": "Puma Olive Flip Flops", "brand": "Puma"}]')
        self.assertIsInstance(unwrapped, dict)
        self.assertEqual(unwrapped["productName"], "Puma Olive Flip Flops")

    def test_fetch_live_page_details_prefers_discounted_price_and_extracts_mrp_and_image(self) -> None:
        mock_stream_cm = MagicMock()
        mock_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        mock_resp.iter_bytes.return_value = [
            b'<html><head><meta property="og:image" content="https://img.example.com/puma.jpg"></head>'
            b'<body><script>{"mrp":1399,"discountedPrice":700}</script></body></html>'
        ]
        mock_stream_cm.__enter__.return_value = mock_resp
        with patch("app.live_prices.httpx.stream", return_value=mock_stream_cm):
            details = fetch_live_page_details("https://www.nykaafashion.com/puma-flymo/p/23570694")
        self.assertEqual(details["price"], 700)
        self.assertEqual(details["mrp"], 1399)
        self.assertEqual(details["image"], "https://img.example.com/puma.jpg")

    def test_conflict_filters_reject_wrong_model_version_wrong_color_and_wrong_type(self) -> None:
        self.assertTrue(
            _listing_conflicts_with_query(
                "Buy Nike Free Run 5.0 Men's Running Shoes",
                "https://www.myntra.com/sports-shoes/nike/15384846/buy",
                "Nike Free Run 2 Black Volt",
            )
        )
        self.assertFalse(
            _listing_conflicts_with_query(
                "Nike Free Run 2 Black Green Men's Running Shoes",
                "https://www.flipkart.com/nike-free-run-2/p/itm123",
                "Nike Free Run 2 Black Volt",
            )
        )
        self.assertTrue(
            _listing_conflicts_with_query(
                "Wave Women's Flip-Flops | Vivid Violet | PUMA India",
                "https://in.puma.com/in/en/pd/wave-womens-flip-flops/395845",
                "Puma Wave Flip Flops Olive",
                colorway="Olive Green",
            )
        )
        self.assertTrue(
            _listing_conflicts_with_query(
                "Nike Air Max Running Shoes",
                "https://www.flipkart.com/nike-air-max/p/itm1",
                "Nike Olive Flip Flops",
            )
        )

    def test_scan_picks_visually_matching_shoe_over_cheaper_wrong_shoe_on_same_store(self) -> None:
        b64 = base64.b64encode(_make_png_bytes((40, 40, 40))).decode("ascii")
        fake_vision = (
            {
                "productName": "Nike Dunk Low Panda",
                "searchQuery": "Nike Dunk Low Panda Black White",
                "brand": "Nike",
                "category": "Footwear",
                "colorway": "Black White",
                "estimatedMrpInr": 8695,
                "estimatedSellingPriceInr": 7495,
            },
            "",
        )
        fake_web = {
            "ok": True,
            "provider": "live_web_snippets",
            "matched_name": "Nike Dunk Low Panda",
            "observed_mrp": 8695,
            "offers": [
                {
                    "store_name": "Myntra",
                    "title": "Nike Court Vision Low Black White Sneakers",
                    "price": 4495,
                    "mrp": 5695,
                    "url": "https://www.myntra.com/casual-shoes/nike/wrong/111/buy",
                    "thumbnail": "https://img.example.com/wrong.jpg",
                },
                {
                    "store_name": "Myntra",
                    "title": "Nike Dunk Low Retro Panda Black White",
                    "price": 7495,
                    "mrp": 8695,
                    "url": "https://www.myntra.com/casual-shoes/nike/dunk-panda/222/buy",
                    "thumbnail": "https://img.example.com/exact.jpg",
                },
            ],
        }

        def fake_lens(_client, _bytes, _mime, offers):
            for o in offers:
                if "wrong" in o["buy_url"]:
                    o["visual_match_score"] = 22
                    o["visual_match_reason"] = "Different silhouette"
                else:
                    o["visual_match_score"] = 96
                    o["visual_match_reason"] = "Exact match"
            return [o for o in offers if o["visual_match_score"] >= 58]

        with (
            patch("app.scanner.identify_with_gemini_vision", return_value=fake_vision),
            patch("app.scanner.fetch_live_prices_gemini_search", return_value={"ok": False, "offers": [], "error": "429"}),
            patch("app.scanner.fetch_live_prices_web_snippets", return_value=fake_web),
            patch("app.scanner.score_offers_with_visual_lens", side_effect=fake_lens),
        ):
            res = self.client.post(
                "/api/scan",
                json={
                    "source": "upload",
                    "data_url": f"data:image/png;base64,{b64}",
                    "gemini_api_key": "fake-gem-key",
                },
            )

        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(len(data["offers"]), 1)
        self.assertEqual(data["offers"][0]["buy_url"], "https://www.myntra.com/casual-shoes/nike/dunk-panda/222/buy")
        self.assertEqual(data["offers"][0]["effective_price"], 7495)
        self.assertTrue(data["offers"][0]["is_exact_product_url"])

    def test_downgrade_unverified_exact_urls_replaces_unmatched_pdp_with_search(self) -> None:
        raw = [
            {
                "store_name": "Flipkart",
                "price": 3999,
                "title": "Nike Sportswear Essentials",
                "url": "https://www.flipkart.com/nike-other-shoe/p/itm999",
            }
        ]
        offers, _ = normalize_live_offers(raw, query="Nike Dunk Low Panda")
        self.assertTrue(offers[0]["is_exact_product_url"])
        downgrade_unverified_exact_urls(offers, "Nike Dunk Low Panda")
        self.assertFalse(offers[0]["is_exact_product_url"])
        self.assertIn("flipkart.com/search", offers[0]["buy_url"])

    def test_fetch_live_page_details_extracts_flipkart_finalprice_beyond_256kb_and_skips_trackers(self) -> None:
        padding = b"x" * 300_000
        mock_stream_cm = MagicMock()
        mock_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        mock_resp.iter_bytes.return_value = [
            b"<html><head>",
            padding,
            b'<meta property="og:image" content="https://rukminim2.flixcart.com/shoe.jpg"></head>'
            b'<body><script>{"ppd":{"fsp":879,"finalPrice":879,"mrp":1099}}</script></body></html>',
        ]
        mock_stream_cm.__enter__.return_value = mock_resp
        with patch("app.live_prices.httpx.stream", return_value=mock_stream_cm):
            details = fetch_live_page_details("https://www.flipkart.com/campus-noor-plus/p/itm123")
        self.assertEqual(details["price"], 879)
        self.assertEqual(details["mrp"], 1099)
        self.assertEqual(details["image"], "https://rukminim2.flixcart.com/shoe.jpg")

        snippets = [
            {
                "title": "Campus Noor Plus Price History",
                "url": "https://www.pricebefore.com/noor-plus-s209196.html",
                "snippet": "Lowest ₹464, currently ₹879 on Flipkart.",
            },
            {
                "title": "CAMPUS NOOR PLUS Running Shoes",
                "url": "https://www.flipkart.com/campus-noor-plus/p/itm123",
                "snippet": "Buy only for ₹879.",
            },
        ]
        offers = _extract_inr_from_snippets_regex("Campus Noor Plus", snippets)
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]["price"], 879)
        self.assertIn("flipkart.com", offers[0]["url"])

    def test_myntra_search_url_uses_raw_query_and_downgrades_unverified_color_mismatch(self) -> None:
        myntra_url = STORES["myntra"].build_search_url("Campus Noor Plus Grey Pink")
        self.assertIn("?rawQuery=Campus+Noor+Plus+Grey+Pink", myntra_url)

        raw = [
            {
                "store_name": "Myntra",
                "price": 799,
                "title": "Campus Noor Plus Women Lace Up Running Shoe",
                "url": "https://www.myntra.com/shoes/campus/13769392/buy",
            }
        ]
        offers, _ = normalize_live_offers(raw, query="Campus Noor Plus", colorway="Grey Pink")
        downgrade_unverified_exact_urls(offers, "Campus Noor Plus", colorway="Grey Pink")
        self.assertFalse(offers[0]["is_exact_product_url"])
        self.assertIn("?rawQuery=", offers[0]["buy_url"])

    def test_universal_ddg_lite_href_before_class_and_amazon_price_and_budget_items(self) -> None:
        ddg_lite_html = """
        <table>
          <tr><td><a rel="nofollow" href="https://www.amazon.in/Casio-Watch/dp/B07YCTCMFK" class='result-link'>Casio G-Shock GA-2100</a></td></tr>
          <tr><td class='result-snippet'>Buy Casio G-Shock GA-2100 at ₹9,195 on Amazon India.</td></tr>
        </table>
        """
        rows = _parse_ddg_snippets(ddg_lite_html)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://www.amazon.in/Casio-Watch/dp/B07YCTCMFK")

        mock_stream_cm = MagicMock()
        mock_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        mock_resp.iter_bytes.return_value = [
            b'<html><head><title>Casio G-Shock GA-2100</title></head><body>'
            b'"desktop_buybox_group_1":[{"priceAmount":9195.00}]'
            b'"hiRes":"https://m.media-amazon.com/images/I/61E+kMgwUVL._SL1100_.jpg"</body></html>'
        ]
        mock_stream_cm.__enter__.return_value = mock_resp
        with patch("app.live_prices.httpx.stream", return_value=mock_stream_cm):
            details = fetch_live_page_details("https://www.amazon.in/Casio-Watch/dp/B07YCTCMFK")
        self.assertEqual(details["price"], 9195)
        self.assertEqual(details["image"], "https://m.media-amazon.com/images/I/61E+kMgwUVL._SL1100_.jpg")

        budget_offers, _ = normalize_live_offers(
            [{"store_name": "Amazon.in", "price": 45, "title": "Cello Butterflow Ball Pen"}],
            query="Cello Butterflow Ball Pen",
        )
        self.assertEqual(len(budget_offers), 1)
        self.assertEqual(budget_offers[0]["effective_price"], 45)

    def test_kids_noise_hm_aliases_and_require_visual_for_exact(self) -> None:
        self.assertTrue(
            _listing_conflicts_with_query(
                "Buy H&M Blue Pile Jacket (4-6 Months)",
                "https://www.nykaafashion.com/h-m-blue-pile-jacket/p/23358319",
                "H&M Textured-pile jacket navy blue",
            )
        )
        self.assertFalse(
            _listing_conflicts_with_query(
                "Buy H&M Pile Jacket - Jackets for Women 45334271 | Myntra",
                "https://www.myntra.com/jackets/h26m/hm-pile-jacket/45334271/buy",
                "H&M Textured-pile jacket navy blue",
            )
        )
        self.assertTrue(
            _listing_conflicts_with_query(
                "Buy FIG Women Zip-Up Fitted Jacket Online",
                "https://www.ajio.com/fig-zip-up-jacket/p/123",
                "H&M Textured-pile jacket navy blue",
            )
        )

        # Search-result pages must be rejected from regex snippet prices
        search_snippets = [
            {
                "title": "Amazon.in : fleece full zip jacket for women",
                "url": "https://www.amazon.in/s?k=fleece+jacket",
                "snippet": "Deals starting from ₹747.",
            }
        ]
        self.assertEqual(_extract_inr_from_snippets_regex("H&M Pile Jacket", search_snippets), [])

        # require_visual_for_exact=True downgrades unverified PDP URLs even when title matches
        raw = [
            {
                "store_name": "AJIO",
                "price": 1999,
                "title": "H&M Textured-pile jacket navy blue",
                "url": "https://www.ajio.com/hm-pile-jacket/p/469999_navy",
            }
        ]
        offers, _ = normalize_live_offers(raw, query="H&M Textured-pile jacket navy blue")
        downgrade_unverified_exact_urls(
            offers,
            "H&M Textured-pile jacket navy blue",
            colorway="Navy Blue",
            require_visual_for_exact=True,
        )
        self.assertFalse(offers[0]["is_exact_product_url"])
        self.assertIn("ajio.com/search/", offers[0]["buy_url"])

    def test_coupon_code_and_discount_extraction_and_effective_price_math(self) -> None:
        promo1 = _extract_coupon_and_bank_from_text(
            "Use Code MYNTRA150 to get Best Price ₹849. 5% cashback on Flipkart Axis Bank Card.",
            selling_price=999,
        )
        self.assertEqual(promo1["coupon_code"], "MYNTRA150")
        self.assertEqual(promo1["coupon_discount"], 150)
        self.assertIn("Flipkart Axis Bank Card", promo1["bank_offer_text"])

        promo2 = _extract_coupon_and_bank_from_text("Apply ₹200 coupon on product page", selling_price=1299)
        self.assertEqual(promo2["coupon_discount"], 200)

        offers, _ = normalize_live_offers(
            [
                {
                    "store_name": "Myntra",
                    "price": 999,
                    "mrp": 1499,
                    "title": "Puma Wave Sandals",
                    "coupon_code": "MYNTRA150",
                    "coupon_discount": 150,
                    "bank_offer_text": "5% cashback on Axis Card",
                },
                {
                    "store_name": "Amazon.in",
                    "price": 920,
                    "mrp": 1499,
                    "title": "Puma Wave Sandals",
                },
            ],
            query="Puma Wave Sandals",
        )
        self.assertEqual(offers[0]["store"]["id"], "myntra")
        self.assertEqual(offers[0]["listed_price"], 999)
        self.assertEqual(offers[0]["coupon_discount"], 150)
        self.assertEqual(offers[0]["effective_price"], 849)
        self.assertEqual(offers[0]["listing"]["coupon_code"], "MYNTRA150")
        self.assertTrue(offers[0]["is_lowest"])

    def test_store_coupon_rule_eligibility_and_flipkart_nep_bank_offer(self) -> None:
        rule_flat = _parse_coupon_rule(
            "CLIQDEAL", "FLAT ₹150 OFF", "Exclusive Discount: Flat Rs 150 OFF On Orders Above Rs 999"
        )
        self.assertEqual(_compute_rule_saving(rule_flat, 899), 0)
        self.assertEqual(_compute_rule_saving(rule_flat, 1199), 150)

        rule_pct = _parse_coupon_rule(
            "MYNTRA300", "FLAT 30% OFF", "30% OFF - Min Rs 300 (Max ₹300)"
        )
        self.assertEqual(_compute_rule_saving(rule_pct, 899), 270)
        self.assertEqual(_compute_rule_saving(rule_pct, 1999), 300)

        mock_stream_cm = MagicMock()
        mock_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        mock_resp.iter_bytes.return_value = [
            b'<html><head><title>Campus Shoe</title></head><body>'
            b'"ppd":{"fsp":879,"finalPrice":879,"mrp":1099,"nepPrice":835}</body></html>'
        ]
        mock_stream_cm.__enter__.return_value = mock_resp
        with patch("app.live_prices.httpx.stream", return_value=mock_stream_cm):
            fk = fetch_live_page_details("https://www.flipkart.com/campus/p/itm1")
        self.assertEqual(fk["bank_discount"], 44)
        self.assertIn("835", fk["bank_offer_text"])

        sample_offers, _ = normalize_live_offers(
            [{"store_name": "Tata CLiQ", "price": 1299, "title": "Watch"}],
            query="Watch",
        )
        with patch("app.coupons.fetch_store_coupons", return_value=[rule_flat]):
            enriched = enrich_offers_with_store_coupons(sample_offers)
        self.assertEqual(enriched[0]["coupon_code"], "CLIQDEAL")
        self.assertEqual(enriched[0]["coupon_discount"], 150)
        self.assertEqual(enriched[0]["net_after_coupon"], 1149)

        restricted_bag_rule = _parse_coupon_rule(
            "CHECKOUTNOW", "FLAT ₹200 OFF", "Flat Rs 200 OFF On Purchases Over Rs 1990 Miraggio Bags"
        )
        self.assertEqual(restricted_bag_rule["min_order"], 1990)
        self.assertEqual(_compute_rule_saving(restricted_bag_rule, 2500), 0)

        home_res = self.client.get("/")
        self.assertIn("/static/app.js?v=", home_res.text)
        self.assertIn("/static/app.css?v=", home_res.text)

    def test_mobile_scanner_controls_and_viewport_rendered(self) -> None:
        home_res = self.client.get("/")
        self.assertEqual(home_res.status_code, 200)
        self.assertIn("viewport-fit=cover", home_res.text)
        self.assertIn('id="camera-capture-input"', home_res.text)
        self.assertIn('capture="environment"', home_res.text)
        self.assertIn('id="mobile-bottom-dock"', home_res.text)
        self.assertIn('id="mobile-nav-popover"', home_res.text)
        self.assertIn("Shopping Preferences", home_res.text)
        self.assertIn('name="pref_cards"', home_res.text)
        self.assertNotIn("Gemini API Key", home_res.text)
        self.assertNotIn("Serper.dev Key", home_res.text)
        self.assertNotIn("SerpAPI Key", home_res.text)
        self.assertNotIn("Cloud Vision Key", home_res.text)

    def test_iphone_search_rejects_editorial_spec_pages_search_urls_and_uses_phone_artwork(self) -> None:
        from app.scanner import _infer_category, _pick_artwork_variant

        self.assertEqual(_infer_category("Apple iPhone X"), "Electronics")
        self.assertEqual(_pick_artwork_variant("General", "Apple iPhone X"), "smartphone-pro")
        self.assertEqual(_pick_artwork_variant("General", "Random Item"), "generic-deal")

        self.assertFalse(is_direct_product_url("https://www.amazon.in/iphone-x/s?k=iphone+x", "amazon"))
        self.assertTrue(is_direct_product_url("https://www.amazon.in/Apple-iPhone-Space-Grey-64GB/dp/B0711T2L8K", "amazon"))

        raw = [
            {
                "store_name": "Bajajfinservmarkets",
                "title": "iPhone X Price in India 2026 - Specifications & Review",
                "price": 63630,
                "url": "https://www.bajajfinservmarkets.in/emi-card/iphone-x-price-in-india",
            },
            {
                "store_name": "Amazon.in",
                "title": "Silicone Back Cover Case for iPhone X",
                "price": 299,
                "url": "https://www.amazon.in/dp/B09CASE123",
            },
            {
                "store_name": "Croma",
                "title": "iPhone X Refurbished (64 GB, Space Grey) Online - Croma",
                "price": 25199,
                "url": "https://www.croma.com/refurbished-apple-iphone-x-64gb-space-grey-/p/250954",
            },
        ]
        offers, _ = normalize_live_offers(raw, query="iphone 10")
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]["store"]["id"], "croma")
        self.assertEqual(offers[0]["effective_price"], 25199)

        oos_cm = MagicMock()
        oos_resp = MagicMock(status_code=200, headers={"content-type": "text/html"})
        oos_resp.iter_bytes.return_value = [
            b'<html><head><title>Apple iPhone X</title></head><body>'
            b'"finalPrice":91900,"availability":"http://schema.org/OutOfStock"</body></html>'
        ]
        oos_cm.__enter__.return_value = oos_resp
        with patch("app.live_prices.httpx.stream", return_value=oos_cm):
            details = fetch_live_page_details("https://www.flipkart.com/apple-iphone-x/p/itm1")
        self.assertEqual(details.get("price"), 91900)
        self.assertIs(details.get("in_stock"), False)


if __name__ == "__main__":
    unittest.main()
