"""INR price formatting helpers."""

from __future__ import annotations

from typing import List


def format_inr(amount: int) -> str:
    """Format an integer amount in Indian Rupees (e.g. ₹12,499)."""
    s = str(int(amount))
    if len(s) <= 3:
        return f"₹{s}"
    last3 = s[-3:]
    rest = s[:-3]
    groups: List[str] = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return "₹" + ",".join(reversed(groups)) + "," + last3
