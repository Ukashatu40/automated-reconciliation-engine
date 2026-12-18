# src/recon/domain/wording.py
"""How amounts, percentages and desks are written in text a person reads.

Rationales, alert messages and event details are stored and shown as they are, so they are
written once, here and in the calling code, in the words an operations desk uses: rupees and
not paise, "compliance" and not "tier 4", and never an internal document code.
"""

from __future__ import annotations

from decimal import Decimal

from recon.domain.enums import EscalationTier
from recon.domain.money import currency_exponent

DESKS: dict[int, str] = {
    EscalationTier.TIER_1_AUTO.value: "the automatic resolver",
    EscalationTier.TIER_2_ANALYST.value: "the analysts",
    EscalationTier.TIER_3_SENIOR.value: "senior operations",
    EscalationTier.TIER_4_COMPLIANCE.value: "compliance",
}

_THOUSANDS = 3
_LAKH_GROUP = 2


def _group_indian(digits: str) -> str:
    """12345678 becomes 1,23,45,678: the last three digits, then pairs."""
    head, tail = digits[:-_THOUSANDS], digits[-_THOUSANDS:]
    groups: list[str] = []
    while head:
        groups.insert(0, head[-_LAKH_GROUP:])
        head = head[:-_LAKH_GROUP]
    return ",".join([*groups, tail])


def money_text(minor: int, currency: str) -> str:
    """ "INR 1,61,289.75" or "USD 3,194.08": exact, grouped as the currency's readers group it."""
    exponent = currency_exponent(currency)
    plain = f"{Decimal(abs(minor)).scaleb(-exponent):.{exponent}f}"
    whole, _, fraction = plain.partition(".")
    grouped = _group_indian(whole) if currency == "INR" else f"{int(whole):,}"
    sign = "-" if minor < 0 else ""
    return f"{currency} {sign}{grouped}" + (f".{fraction}" if fraction else "")


def percent_text(value: Decimal | float | str) -> str:
    """A value that is already a percentage, to two decimal places."""
    return f"{Decimal(str(value)):.2f}%"


def count_text(n: int, one: str, many: str | None = None) -> str:
    """ "1 day" or "3 days"."""
    return f"{n} {one if n == 1 else many or one + 's'}"


def desk(tier: int) -> str:
    return DESKS[tier]


def status_text(status: str) -> str:
    """ "WRITTEN_OFF" becomes "written off"."""
    return status.lower().replace("_", " ")
