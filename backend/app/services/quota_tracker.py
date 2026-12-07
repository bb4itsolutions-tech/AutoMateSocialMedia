from datetime import date, datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from app.models import ProviderQuota

PROVIDER_ORDER: tuple[str, ...] = ("brightdata", "fastdl", "apify", "ytdlp")

PROVIDER_LIMITS: dict[str, Optional[int]] = {
    "brightdata": 5000,
    "fastdl": 50,
    "apify": 1850,
    "ytdlp": None,  # Unlimited fallback
}


def _next_month_first(today: Optional[date] = None) -> str:
    """Return ISO date string for the 1st day of the next month."""
    ref = today or datetime.now(timezone.utc).date()
    if ref.month == 12:
        return date(ref.year + 1, 1, 1).isoformat()
    return date(ref.year, ref.month + 1, 1).isoformat()


def ensure_default_quotas(session: Session) -> None:
    """Seed ProviderQuota rows for all known providers if missing."""
    existing = {q.provider for q in session.exec(select(ProviderQuota)).all()}
    next_reset = _next_month_first()
    created = False

    for provider in PROVIDER_ORDER:
        if provider not in existing:
            session.add(
                ProviderQuota(
                    provider=provider,
                    used_this_month=0,
                    monthly_limit=PROVIDER_LIMITS[provider],
                    reset_date=next_reset,
                )
            )
            created = True

    if created:
        session.commit()


def reset_if_new_month(session: Session) -> None:
    """Reset monthly usage counters if the current date has reached reset_date."""
    today = datetime.now(timezone.utc).date()
    next_reset = _next_month_first(today)
    quotas = session.exec(select(ProviderQuota)).all()
    changed = False

    for quota in quotas:
        try:
            reset_dt = date.fromisoformat(quota.reset_date)
        except ValueError:
            quota.used_this_month = 0
            quota.reset_date = next_reset
            session.add(quota)
            changed = True
            continue

        if today >= reset_dt:
            quota.used_this_month = 0
            quota.reset_date = next_reset
            session.add(quota)
            changed = True

    if changed:
        session.commit()


def get_quota(provider: str, session: Session) -> ProviderQuota:
    """Fetch the quota record for a provider, resetting or creating if needed."""
    reset_if_new_month(session)
    quota = session.exec(
        select(ProviderQuota).where(ProviderQuota.provider == provider)
    ).first()
    if quota is None:
        quota = ProviderQuota(
            provider=provider,
            used_this_month=0,
            monthly_limit=PROVIDER_LIMITS.get(provider),
            reset_date=_next_month_first(),
        )
        session.add(quota)
        session.commit()
        session.refresh(quota)
    return quota


def increment_quota(provider: str, session: Session) -> ProviderQuota:
    """Increment monthly usage count for a provider after a successful download."""
    quota = get_quota(provider, session)
    quota.used_this_month += 1
    session.add(quota)
    session.commit()
    session.refresh(quota)
    return quota


def get_all_quotas(session: Session) -> list[ProviderQuota]:
    """Return quota status for all providers ordered by fallback priority."""
    ensure_default_quotas(session)
    reset_if_new_month(session)
    quotas = session.exec(select(ProviderQuota)).all()
    order_index = {name: idx for idx, name in enumerate(PROVIDER_ORDER)}
    return sorted(quotas, key=lambda q: order_index.get(q.provider, len(PROVIDER_ORDER)))
