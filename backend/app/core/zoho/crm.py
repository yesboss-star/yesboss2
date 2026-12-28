"""Zoho CRM client: read-only sign-in and the calls YesBoss needs.

Every permission asked for is a READ one and the only request made to the CRM API is a GET, so this connection cannot
create, change or delete anything in the CRM. Uses the same Zoho client and region as the Mail / Calendar / Cliq
connection, but its own sign-in, so connecting the CRM never touches that one.

Never puts a token in a message or a log.
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from ..config import settings

logger = logging.getLogger("yesboss.zoho.crm")

# Read-only, one permission per area. Asked for all at once so that people approve only once.
CRM_SCOPES = ",".join([
    "ZohoCRM.org.READ",              # which company's CRM this is
    "ZohoCRM.settings.fields.READ",  # the company's own field and stage names
    "ZohoCRM.coql.READ",
    "ZohoCRM.modules.leads.READ",
    "ZohoCRM.modules.accounts.READ",
    "ZohoCRM.modules.contacts.READ",
    "ZohoCRM.modules.deals.READ",
    "ZohoCRM.modules.calls.READ",
    "ZohoCRM.modules.events.READ",
])

TIMEOUT = 30
# The address Zoho tells us to call is used only when it really is Zoho's: the access token is sent there.
_API_DOMAIN = re.compile(r"^https://(www\.|sandbox\.|developer\.)?zohoapis\.(com|in|eu|com\.au|com\.cn|jp|ca|sa|uk)$")


class CrmError(Exception):
    """A problem with one Zoho CRM call. The message is safe to show the person."""


def configured() -> bool:
    return bool(settings.ZOHO_CLIENT_ID and settings.ZOHO_CLIENT_SECRET)


def _accounts() -> str:
    return settings.ZOHO_ACCOUNTS_URL.rstrip("/")


def safe_api_domain(value: Any) -> str:
    domain = str(value or "").rstrip("/")
    if not _API_DOMAIN.match(domain):
        raise CrmError("Zoho did not say where this CRM is. Please connect again.")
    return domain


def auth_url(state: str, redirect_uri: str) -> str:
    return (
        f"{_accounts()}/oauth/v2/auth?client_id={settings.ZOHO_CLIENT_ID}"
        f"&redirect_uri={quote(redirect_uri, safe='')}&scope={CRM_SCOPES}"
        f"&response_type=code&access_type=offline&prompt=consent&state={quote(state, safe='')}"
    )


async def exchange_code(code: str, redirect_uri: str) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(f"{_accounts()}/oauth/v2/token", data={
                "code": code,
                "client_id": settings.ZOHO_CLIENT_ID,
                "client_secret": settings.ZOHO_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
        body = resp.json() if resp.content else {}
    except (httpx.HTTPError, ValueError) as e:
        raise CrmError("Could not reach Zoho to sign in. Please try again.") from e
    if resp.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
        code_name = body.get("error") if isinstance(body, dict) else None
        raise CrmError(f"Zoho did not accept the sign-in ({code_name or resp.status_code}). Please connect again.")
    return body


async def org_details(api_domain: str, access_token: str) -> dict[str, str]:
    """The company this CRM belongs to: its Zoho id and name."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.get(f"{safe_api_domain(api_domain)}/crm/v8/org",
                                    headers={"Authorization": f"Zoho-oauthtoken {access_token}"})
        orgs = (resp.json() or {}).get("org") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError) as e:
        raise CrmError("Could not reach Zoho CRM. Please try again.") from e
    if not orgs or not orgs[0].get("zgid"):
        raise CrmError("This Zoho account has no access to Zoho CRM.")
    return {"zgid": str(orgs[0]["zgid"]), "company_name": str(orgs[0].get("company_name") or "")}


async def revoke(refresh_token: str) -> None:
    """Ask Zoho to cancel the connection. Best effort: disconnecting in YesBoss must work even if Zoho is unreachable."""
    if not refresh_token:
        return
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            await client.post(f"{_accounts()}/oauth/v2/token/revoke", params={"token": refresh_token})
    except httpx.HTTPError:
        logger.info("crm token revoke skipped (Zoho unreachable)")
