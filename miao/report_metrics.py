"""Paid metrics shared by daily and hourly reports."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from fractions import Fraction


_CHANNELS = ("ztc", "crowd", "site", "video")
_CORE_CHANNELS = ("ztc", "crowd", "site")
_AD_FIELDS = ("impressions", "clicks", "ad_orders", "dir_orders", "carts", "collects")


def _amount(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def round_roi(attributed_amount, spend) -> float | None:
    """Round valid attributed revenue per unit of spend, half up."""
    attributed_amount = _amount(attributed_amount)
    spend = _amount(spend)
    if attributed_amount is None or attributed_amount < 0 or spend is None or spend <= 0:
        return None
    ratio = Fraction(attributed_amount) / Fraction(spend)
    cents, remainder = divmod(ratio.numerator * 100, ratio.denominator)
    if remainder * 2 >= ratio.denominator:
        cents += 1
    return cents / 100


def calculate_paid_metrics(metrics) -> dict:
    """Return spend, attributed_gmv, roi and fee_ratio (a fraction).

    A channel participates when its optional *_active flag is True or its
    ad metrics contain a value. Its missing fields make the matching totals
    unknown. A channel with *_active=False is explicitly absent. An entirely
    unknown promotion source leaves both totals unknown.
    """
    channels = []
    for prefix in _CHANNELS:
        active = metrics.get(f"{prefix}_active")
        if active is False:
            continue
        spend = _amount(metrics.get(f"{prefix}_spend"))
        gmv = _amount(metrics.get(f"{prefix}_gmv"))
        if active is True or spend is not None or gmv is not None or any(
            _amount(metrics.get(f"{prefix}_{field}")) is not None for field in _AD_FIELDS
        ):
            channels.append((spend, gmv))

    if (
        all(metrics.get(f"{prefix}_active") is False for prefix in _CORE_CHANNELS)
        and metrics.get("video_active") in (False, None)
        and not channels
    ):
        channels.append((Decimal(0), Decimal(0)))
    spend_values, gmv_values = zip(*channels) if channels else ((), ())
    spend = sum(spend_values) if spend_values and None not in spend_values else None
    gmv = sum(gmv_values) if gmv_values and None not in gmv_values else None
    pay = _amount(metrics.get("pay_amt"))
    return {
        "spend": float(spend) if spend is not None else None,
        "attributed_gmv": float(gmv) if gmv is not None else None,
        "roi": round_roi(gmv, spend),
        "fee_ratio": float(spend / pay) if spend is not None and spend > 0 and pay is not None and pay > 0 else None,
    }
