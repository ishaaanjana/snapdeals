"""Editorial warm studio SVG artwork renderer inspired by Glint luxury aesthetic."""

from __future__ import annotations

from typing import Dict

SHOE_PALETTES: Dict[str, Dict[str, str]] = {
    "af1-white": {
        "upper": "#FFFFFF",
        "overlay": "#E6DDD0",
        "sole": "#F8F4EE",
        "accent": "#D4B26A",
        "laces": "#FFFFFF",
        "bg1": "#EAE4DB",
        "bg2": "#DFD6C7",
    },
    "ultraboost-black": {
        "upper": "#1E1B1C",
        "overlay": "#141414",
        "sole": "#F8F4EE",
        "accent": "#D4B26A",
        "laces": "#524B48",
        "bg1": "#EAE4DB",
        "bg2": "#DDD3C3",
    },
    "campus-neon": {
        "upper": "#6A1B2B",
        "overlay": "#490C1D",
        "sole": "#F8F4EE",
        "accent": "#D4B26A",
        "laces": "#F8F4EE",
        "bg1": "#EAE4DB",
        "bg2": "#E0D6C7",
    },
}


def _wrap_editorial_bg(uid: str, bg1: str, bg2: str, inner: str, class_name: str) -> str:
    cls_attr = f' class="{class_name}"' if class_name else ""
    return (
        f'<svg viewBox="0 0 220 150"{cls_attr} aria-hidden="true" fill="none">'
        "<defs>"
        f'<linearGradient id="ed-{uid}" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="{bg1}"/>'
        f'<stop offset="100%" stop-color="{bg2}"/>'
        "</linearGradient>"
        '<radialGradient id="spot-warm" cx="50%" cy="42%" r="55%">'
        '<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.55"/>'
        '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>'
        "</radialGradient>"
        "</defs>"
        f'<rect width="220" height="150" rx="10" fill="url(#ed-{uid})"/>'
        '<rect width="220" height="150" rx="10" fill="url(#spot-warm)"/>'
        f"{inner}"
        "</svg>"
    )


def render_artwork_svg(variant: str, class_name: str = "") -> str:
    """Return a warm editorial studio SVG for footwear, clothing, accessories, or tech."""
    if variant == "jeans-indigo":
        return _wrap_editorial_bg(
            "jeans", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="133" rx="46" ry="6" fill="#360C18" opacity="0.14"/>'
            '<path d="M74 22H146L154 128H120L110 66L100 128H66L74 22Z" fill="#23375B" stroke="#141414" stroke-opacity="0.16" stroke-width="1.6"/>'
            '<path d="M74 22H146V35H74V22Z" fill="#182742"/>'
            '<rect x="106" y="24" width="8" height="10" rx="2" fill="#D4B26A"/>'
            '<line x1="110" y1="35" x2="110" y2="65" stroke="#D4B26A" stroke-width="1.8" stroke-dasharray="3 3"/>',
            class_name,
        )

    if variant == "hoodie-charcoal":
        return _wrap_editorial_bg(
            "hoodie", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="133" rx="52" ry="6" fill="#360C18" opacity="0.14"/>'
            '<path d="M74 34C82 18 138 18 146 34L176 58L162 86L146 72V128H74V72L58 86L44 58L74 34Z" fill="#302B2D" stroke="#141414" stroke-opacity="0.15" stroke-width="1.6"/>'
            '<path d="M88 34C96 48 124 48 132 34C122 24 98 24 88 34Z" fill="#1D191A"/>'
            '<line x1="103" y1="45" x2="103" y2="68" stroke="#F8F4EE" stroke-width="2.4" stroke-linecap="round"/>'
            '<line x1="117" y1="45" x2="117" y2="68" stroke="#F8F4EE" stroke-width="2.4" stroke-linecap="round"/>',
            class_name,
        )

    if variant == "tshirt-navy":
        return _wrap_editorial_bg(
            "polo", "#EAE4DB", "#DDD3C4",
            '<path d="M76 28H144L178 52L162 78L144 66V128H76V66L58 78L42 52L76 28Z" fill="#6A1B2B" stroke="#360C18" stroke-opacity="0.2" stroke-width="1.6"/>'
            '<path d="M92 28L110 46L128 28" fill="#490C1D"/>'
            '<rect x="108" y="34" width="4" height="22" rx="2" fill="#F8F4EE" opacity="0.9"/>'
            '<circle cx="131" cy="60" r="4" fill="#D4B26A"/>',
            class_name,
        )

    if variant == "shirt-white":
        return _wrap_editorial_bg(
            "shirt", "#EAE4DB", "#DDD3C4",
            '<path d="M76 28H144L176 54L162 82L144 68V128H76V68L58 82L44 54L76 28Z" fill="#F8F4EE" stroke="#8C7F70" stroke-width="1.6"/>'
            '<path d="M90 28L110 48L130 28" stroke="#8C7F70" stroke-width="1.8"/>'
            '<line x1="110" y1="48" x2="110" y2="128" stroke="#C7BBA8" stroke-width="1.8"/>'
            '<rect x="122" y="58" width="14" height="16" rx="2" stroke="#C7BBA8" stroke-width="1.5"/>',
            class_name,
        )

    if variant == "watch-gshock":
        return _wrap_editorial_bg(
            "watch", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="136" rx="24" ry="5" fill="#141414" opacity="0.16"/>'
            '<rect x="92" y="12" width="36" height="126" rx="8" fill="#1E1B1C"/>'
            '<circle cx="110" cy="75" r="34" fill="#141414" stroke="#D4B26A" stroke-width="2.5"/>'
            '<circle cx="110" cy="75" r="24" fill="#231F20"/>'
            '<line x1="110" y1="75" x2="110" y2="57" stroke="#F8F4EE" stroke-width="3" stroke-linecap="round"/>'
            '<line x1="110" y1="75" x2="124" y2="80" stroke="#D4B26A" stroke-width="2.5" stroke-linecap="round"/>'
            '<circle cx="110" cy="75" r="3" fill="#F8F4EE"/>',
            class_name,
        )

    if variant == "sunglasses-gold":
        return _wrap_editorial_bg(
            "shades", "#EAE4DB", "#DDD3C4",
            '<path d="M40 62C40 52 50 48 70 48C92 48 98 56 98 72C98 92 84 102 68 102C48 102 40 84 40 62Z" fill="#263B2F" stroke="#B8903D" stroke-width="3.8"/>'
            '<path d="M122 72C122 56 128 48 150 48C170 48 180 52 180 62C180 84 172 102 152 102C136 102 122 92 122 72Z" fill="#263B2F" stroke="#B8903D" stroke-width="3.8"/>'
            '<path d="M96 56H124" stroke="#B8903D" stroke-width="3.8" stroke-linecap="round"/>'
            '<path d="M99 66H121" stroke="#B8903D" stroke-width="2.2" stroke-linecap="round"/>',
            class_name,
        )

    if variant == "backpack-black":
        return _wrap_editorial_bg(
            "bag", "#EAE4DB", "#DDD3C4",
            '<path d="M92 28C92 18 128 18 128 28" stroke="#6A1B2B" stroke-width="6" stroke-linecap="round"/>'
            '<rect x="66" y="30" width="88" height="98" rx="22" fill="#231D1F"/>'
            '<rect x="78" y="70" width="64" height="44" rx="11" fill="#141414"/>'
            '<line x1="86" y1="80" x2="134" y2="80" stroke="#D4B26A" stroke-width="3" stroke-linecap="round"/>',
            class_name,
        )

    if variant == "earbuds-white":
        return _wrap_editorial_bg(
            "pods", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="124" rx="44" ry="6" fill="#141414" opacity="0.14"/>'
            '<rect x="62" y="34" width="96" height="82" rx="26" fill="#FFFFFF" stroke="#C7BBA8" stroke-width="2"/>'
            '<line x1="62" y1="62" x2="158" y2="62" stroke="#E2D9CB" stroke-width="2"/>'
            '<rect x="92" y="57" width="36" height="5" rx="2.5" fill="#8C7F70"/>'
            '<circle cx="110" cy="82" r="3.5" fill="#6A1B2B"/>',
            class_name,
        )

    if variant == "sony-xm5":
        return _wrap_editorial_bg(
            "xm5", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="128" rx="56" ry="7" fill="#141414" opacity="0.15"/>'
            '<path d="M58 88C58 50 80 28 110 28C140 28 162 50 162 88" stroke="#1E1B1C" stroke-width="11" stroke-linecap="round"/>'
            '<rect x="44" y="76" width="28" height="44" rx="14" fill="#141414" stroke="#D4B26A" stroke-width="1.4"/>'
            '<rect x="148" y="76" width="28" height="44" rx="14" fill="#141414" stroke="#D4B26A" stroke-width="1.4"/>',
            class_name,
        )

    if variant == "smartphone-pro":
        return _wrap_editorial_bg(
            "phone", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="137" rx="34" ry="5" fill="#360C18" opacity="0.16"/>'
            '<rect x="76" y="18" width="68" height="114" rx="14" fill="#1A1618" stroke="#D4B26A" stroke-width="2"/>'
            '<rect x="81" y="24" width="58" height="102" rx="10" fill="#2B111B"/>'
            '<rect x="98" y="27" width="24" height="5" rx="2.5" fill="#141414"/>'
            '<circle cx="101" cy="54" r="14" fill="#6A1B2B" opacity="0.72"/>'
            '<path d="M110 42L113 51L122 54L113 57L110 66L107 57L98 54L107 51Z" fill="#D4B26A"/>'
            '<rect x="92" y="88" width="36" height="6" rx="3" fill="#F8F4EE" opacity="0.85"/>'
            '<rect x="98" y="99" width="24" height="5" rx="2.5" fill="#D4B26A" opacity="0.8"/>',
            class_name,
        )

    if variant == "generic-deal":
        return _wrap_editorial_bg(
            "deal", "#EAE4DB", "#DDD3C4",
            '<ellipse cx="110" cy="132" rx="44" ry="6" fill="#360C18" opacity="0.14"/>'
            '<rect x="66" y="34" width="88" height="84" rx="14" fill="#6A1B2B" stroke="#D4B26A" stroke-width="2"/>'
            '<path d="M66 58H154" stroke="#D4B26A" stroke-width="2" opacity="0.65"/>'
            '<path d="M110 56L114 71L129 75L114 79L110 94L106 79L91 75L106 71Z" fill="#D4B26A"/>',
            class_name,
        )

    p = SHOE_PALETTES.get(variant, SHOE_PALETTES["af1-white"])
    return _wrap_editorial_bg(
        f"shoe-{variant}", p["bg1"], p["bg2"],
        '<ellipse cx="112" cy="124" rx="76" ry="8" fill="#360C18" opacity="0.16"/>'
        f'<path d="M36 105C36 99 42 96 52 96H172C184 96 190 103 188 112C186 117 177 119 166 119H46C39 119 36 113 36 105Z" fill="{p["sole"]}" stroke="#141414" stroke-opacity="0.12" stroke-width="1.6"/>'
        f'<path d="M42 114H184C182 118 175 120 166 120H48C43 120 41 117 42 114Z" fill="{p["accent"]}" opacity="0.9"/>'
        f'<path d="M42 98L46 58C47 53 53 52 60 57C70 64 82 65 93 56L114 70C132 76 164 81 179 90C185 93 186 98 184 101H42V98Z" fill="{p["upper"]}" stroke="#141414" stroke-opacity="0.14" stroke-width="1.6"/>'
        f'<path d="M44 98L47 72C60 72 72 80 78 98H44Z" fill="{p["overlay"]}" opacity="0.9"/>'
        f'<path d="M72 86C94 92 122 85 144 74C129 88 99 98 70 92L72 86Z" fill="{p["accent"]}"/>'
        f'<line x1="104" y1="68" x2="117" y2="63" stroke="{p["laces"]}" stroke-width="3.2" stroke-linecap="round"/>'
        f'<line x1="112" y1="74" x2="125" y2="69" stroke="{p["laces"]}" stroke-width="3.2" stroke-linecap="round"/>'
        f'<line x1="121" y1="80" x2="134" y2="75" stroke="{p["laces"]}" stroke-width="3.2" stroke-linecap="round"/>',
        class_name,
    )
