"""Create issues, send portfolio digest emails, update Supabase send rows."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from flask import has_app_context, render_template

from digest_token import sign_digest_view_token
from mailgun_outbound import get_mailgun_outbound_params, send_mailgun_message
from outbound_digest_builder import (
    PORTFOLIO_DIGEST_SLUG,
    build_digest_payload,
    resolve_newsletter_type_id,
)
from supabase_client import SupabaseClient

logger = logging.getLogger(__name__)


def _public_base_url() -> str:
    return (os.getenv("PUBLIC_BASE_URL") or os.getenv("FLASK_PUBLIC_URL") or "").rstrip("/")


def _render_digest_thin_email(**template_vars: Any) -> str:
    """Jinja ``render_template`` requires a Flask application context (scheduler has none)."""
    if has_app_context():
        return render_template("email/digest_thin.html", **template_vars)
    # Lazy import avoids circular import while ``app`` module is still loading.
    from app import app as flask_app

    with flask_app.app_context():
        return render_template("email/digest_thin.html", **template_vars)


def _parse_ts(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def create_issue(
    triggered_by: str,
    *,
    newsletter_type_id: Optional[str] = None,
    ttl_days: int = 7,
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    client = SupabaseClient(use_service_role=True)
    ntid = newsletter_type_id or resolve_newsletter_type_id(client)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=ttl_days)
    row = {
        "newsletter_type_id": ntid,
        "triggered_by": triggered_by,
        "status": "sending",
        "sent_at": now.isoformat(),
        "expires_at": expires.isoformat(),
        "metadata": metadata or {},
    }
    ins = client.supabase.table("outbound_newsletter_issues").insert(row).execute()
    if not ins.data:
        raise RuntimeError("Failed to insert outbound_newsletter_issues")
    return ins.data[0]


def update_issue_status(issue_id: str, status: str) -> None:
    client = SupabaseClient(use_service_role=True)
    client.supabase.table("outbound_newsletter_issues").update({"status": status}).eq("id", issue_id).execute()


def get_user_email_service(user_id: str) -> Optional[str]:
    client = SupabaseClient(use_service_role=True)
    r = client.supabase.table("user_profiles").select("email").eq("user_id", user_id).limit(1).execute()
    if r.data and r.data[0].get("email"):
        return str(r.data[0]["email"])
    return None


# Until this system setting is true, digests go to full admins only.
OPEN_TO_ALL_SETTING = "portfolio_digest_open_to_all"


def digest_open_to_all() -> bool:
    from settings import get_system_setting

    return get_system_setting(OPEN_TO_ALL_SETTING, default=False) is True


def _admin_profiles() -> List[Dict[str, Any]]:
    client = SupabaseClient(use_service_role=True)
    return client.supabase.table("user_profiles").select("user_id,email").eq("role", "admin").limit(100).execute().data or []


def digest_available_to(user_id: str) -> bool:
    """Whether this user may subscribe and be emailed."""
    return digest_open_to_all() or str(user_id) in {str(p["user_id"]) for p in _admin_profiles()}


def _check_recipient_allowed(email: str) -> None:
    """Last check before any digest leaves, whoever triggered it."""
    if digest_open_to_all():
        return
    if email.strip().lower() not in {str(p.get("email") or "").strip().lower() for p in _admin_profiles()}:
        raise ValueError("The digest is not open to other users yet, so only admins can be emailed")


def send_digest_for_user(
    issue_id: str,
    user_id: str,
    *,
    to_email: Optional[str] = None,
) -> Dict[str, Any]:
    """Email one user's digest and record the result.

    ``to_email`` sends a test copy elsewhere and leaves the user's own schedule alone.
    """
    email = to_email or get_user_email_service(user_id)
    if not email:
        raise ValueError(f"No email for user {user_id}")
    _check_recipient_allowed(email)

    base = _public_base_url()
    if not base:
        raise ValueError("PUBLIC_BASE_URL is not set, so the email's links would not work")
    token = sign_digest_view_token(user_id, issue_id)
    digest_url = f"{base}/digest/view?token={token}"

    payload = build_digest_payload(user_id, issue_id=issue_id)
    thin_html = _render_digest_thin_email(
        as_of=payload["as_of"],
        week_label=payload["week_label"],
        digest_url=digest_url,
        dashboard_url=f"{base}/dashboard",
        manage_url=f"{base}/settings",
        market_brief=payload.get("market_brief"),
        kpi_value_url=f"{base}/digest/kpi.png?token={token}&kind=value",
        kpi_week_url=f"{base}/digest/kpi.png?token={token}&kind=week",
    )

    subject = os.getenv("OUTBOUND_DIGEST_SUBJECT", "Your portfolio digest")
    try:
        mg = send_mailgun_message(email, subject, thin_html, tags=["portfolio_digest"])
    except Exception as e:
        _record_send(issue_id, user_id, email, status="failed", error=str(e)[:500])
        raise

    # The email is out: a bookkeeping error must not make this look like a failed send.
    if not to_email:
        _mark_subscription_sent(user_id)
    _record_send(issue_id, user_id, email, status="sent", mailgun_message_id=mg.get("id"))
    return {"email": email, "mailgun": mg}


def _record_send(issue_id: str, user_id: str, email: str, **fields: Any) -> None:
    try:
        SupabaseClient(use_service_role=True).supabase.table("outbound_newsletter_sends").insert(
            {"issue_id": issue_id, "user_id": user_id, "email": email, **fields}
        ).execute()
    except Exception as e:
        logger.error("Could not record digest send for user %s: %s", user_id, e)


def _mark_subscription_sent(user_id: str) -> None:
    try:
        client = SupabaseClient(use_service_role=True)
        client.supabase.table("user_newsletter_subscriptions").update(
            {"last_sent_at": datetime.now(timezone.utc).isoformat()}
        ).eq("user_id", user_id).eq("newsletter_type_id", resolve_newsletter_type_id(client)).execute()
    except Exception as e:
        logger.error("Could not update the digest schedule for user %s: %s", user_id, e)


def validate_issue_not_expired(issue_id: str) -> Optional[Dict[str, Any]]:
    client = SupabaseClient(use_service_role=True)
    r = client.supabase.table("outbound_newsletter_issues").select("*").eq("id", issue_id).limit(1).execute()
    if not r.data:
        return None
    row = r.data[0]
    exp = _parse_ts(row.get("expires_at"))
    if exp and datetime.now(timezone.utc) > exp:
        return None
    return row


def list_due_subscriptions(cadence: str, newsletter_type_id: str) -> List[str]:
    """Return user_ids due for send (interval from last_sent_at)."""
    client = SupabaseClient(use_service_role=True)
    r = (
        client.supabase.table("user_newsletter_subscriptions")
        .select("user_id,last_sent_at,cadence")
        .eq("newsletter_type_id", newsletter_type_id)
        .eq("is_active", True)
        .eq("cadence", cadence)
        .execute()
    )
    if not r.data:
        return []

    delta = {
        "daily": timedelta(days=1),
        "weekly": timedelta(days=7),
        "biweekly": timedelta(days=14),
        "monthly": timedelta(days=30),
    }.get(cadence, timedelta(days=7))

    # The job runs once a day and sends at slightly different moments, so allow half a day
    # of slack: otherwise an email sent a few seconds later than usual skips the next run.
    delta -= timedelta(hours=12)
    now = datetime.now(timezone.utc)
    due: List[str] = []
    for row in r.data:
        last = _parse_ts(row.get("last_sent_at"))
        if last is None or (now - last) >= delta:
            due.append(str(row["user_id"]))
    return due


def run_scheduled_digest_wave(cadence: str = "weekly") -> Dict[str, Any]:
    """Phase 3 entry: one issue per cadence wave for portfolio_digest."""
    client = SupabaseClient(use_service_role=True)
    ntid = resolve_newsletter_type_id(client)
    user_ids = [uid for uid in list_due_subscriptions(cadence, ntid) if digest_available_to(uid)]
    if not user_ids:
        return {"issue": None, "sent": 0, "message": "no due subscribers"}
    if not get_mailgun_outbound_params():
        raise RuntimeError(f"{len(user_ids)} digest(s) due but Mailgun is not configured")

    issue = create_issue("scheduler", newsletter_type_id=ntid, ttl_days=7, metadata={"cadence": cadence})
    issue_id = str(issue["id"])
    sent = 0
    errors: List[str] = []
    for uid in user_ids:
        try:
            send_digest_for_user(issue_id, uid)
            sent += 1
        except Exception as e:
            logger.error("digest send failed %s: %s", uid, e, exc_info=True)
            errors.append(f"{uid}: {e}")
    update_issue_status(issue_id, "completed" if not errors else "failed")
    return {"issue_id": issue_id, "sent": sent, "errors": errors}
