"""
What an admin can do from the operations pages, beyond reading the service's figures
(kairo/api/ops.py): turn parts of the service off, look up an account and disable or delete it,
invite a beta tester, read the turns users reported as wrong, and read back the record of all of it.

Every route needs an admin with two-step sign-in on (`require_admin`), and every one of them is
written to the admin log, a look included. An account is found by its exact email only: there is
no list of accounts to browse, and nothing an account stored is shown here. The one place that
shows what a user wrote is the reported turns, which the user chose to send.
"""
from __future__ import annotations

import os
from dataclasses import asdict

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from pydantic import BaseModel, Field

from kairo.api import account_data
from kairo.api import account_mail as mail
from kairo.api.auth import is_admin, is_email, require_admin
from kairo.api.rate_limit import RateLimitRule, enforce_rate_limit, user_bucket
from kairo.storage import admin_store, identity
from kairo.storage.admin_store import Admin
from kairo.storage.identity import IdentityUnavailable
from kairo.storage.user_store import (INVITE_DAYS, AccountRecord, User, account_record, beta_daily_credits,
                                      create_invite, delete_user, get_user_by_id, pending_invites, revoke_invite,
                                      set_account_disabled, set_beta, user_daily_credits)

router = APIRouter(prefix="/ops", tags=["ops"])

PROTECTED = "This is an admin account. Take it out of ADMIN_EMAILS before disabling or deleting it."


def _data_dir() -> str:
    return os.environ.get("DATA_DIR", "./data")


def _admin(request: Request) -> Admin:
    user = require_admin(request)
    return Admin(id=user.id, email=user.email)


# ── Emergency switches ────────────────────────────────────────────────────────

class SwitchRequest(BaseModel):
    off: bool


def _switch_json(switch: admin_store.Switch) -> dict:
    return {**asdict(switch), "message": admin_store.SWITCHES[switch.name]}


@router.get("/switches")
def list_switches(request: Request) -> dict:
    _admin(request)
    return {"switches": [_switch_json(switch) for switch in admin_store.switches(_data_dir())]}


@router.post("/switches/{name}")
def set_switch(name: str, body: SwitchRequest, request: Request) -> dict:
    """Turn sign-ups, the demo or chat off or back on. It takes effect on the next request."""
    admin = _admin(request)
    if name not in admin_store.SWITCHES:
        raise HTTPException(status_code=404, detail="No such switch")
    return _switch_json(admin_store.set_switch(_data_dir(), name, body.off, admin))


# ── Accounts ──────────────────────────────────────────────────────────────────

def _account_json(account: AccountRecord) -> dict:
    security = identity.status(_data_dir(), account.id)
    user = get_user_by_id(_data_dir(), account.id)
    return {**asdict(account), "email_verified": security["email_verified"],
            "mfa_enabled": security["mfa_enabled"], "is_admin": bool(user and is_admin(user))}


def _target(user_id: str) -> AccountRecord:
    """The account an admin is acting on. Another admin's account, their own included, is refused."""
    account = account_record(_data_dir(), user_id=user_id)
    if account is None:
        raise HTTPException(status_code=404, detail="No such account")
    user = get_user_by_id(_data_dir(), account.id)
    if user and is_admin(user):
        raise HTTPException(status_code=400, detail=PROTECTED)
    return account


class FindAccountRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


@router.post("/accounts/find")
def find_account(body: FindAccountRequest, request: Request) -> dict:
    """The account with exactly this email: how it stands, and nothing it stored. The email comes
    in the body, not the address, so it is not written to any access log on the way."""
    admin = _admin(request)
    account = account_record(_data_dir(), email=body.email)
    admin_store.record(_data_dir(), admin, "account.lookup", account.id if account else "",
                       "" if account else "no account with the email asked for")
    return {"account": _account_json(account) if account else None}


@router.post("/accounts/{user_id}/disable")
@router.post("/accounts/{user_id}/enable")
def set_disabled(user_id: str, request: Request, background: BackgroundTasks) -> dict:
    """Stop an account signing in, and sign it out everywhere, or let it back in. What it stored stays."""
    admin = _admin(request)
    disable = request.url.path.endswith("/disable")
    account = _target(user_id)
    set_account_disabled(_data_dir(), account.id, disable)
    admin_store.record(_data_dir(), admin, "account.disable" if disable else "account.enable", account.id)
    background.add_task(mail.send_security_notice, account.email,
                        "Your Kairo account was disabled by the Kairo team. You cannot sign in until it is "
                        "enabled again. Nothing stored in it was changed." if disable else
                        "Your Kairo account was enabled again by the Kairo team. You can sign in as before.")
    return {"account": _account_json(account_record(_data_dir(), user_id=account.id) or account)}


@router.post("/accounts/{user_id}/beta")
@router.post("/accounts/{user_id}/standard")
def set_beta_tester(user_id: str, request: Request) -> dict:
    """Make an account a beta tester, with the larger daily allowance, or an ordinary account again."""
    admin = _admin(request)
    beta = request.url.path.endswith("/beta")
    account = account_record(_data_dir(), user_id=user_id)
    if account is None or not set_beta(_data_dir(), account.id, beta):
        raise HTTPException(status_code=404, detail="No such account")
    admin_store.record(_data_dir(), admin, "account.beta" if beta else "account.standard", account.id)
    return {"account": _account_json(account_record(_data_dir(), user_id=account.id) or account)}


# ── Invitations ───────────────────────────────────────────────────────────────

class InviteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


def _public_origin(request: Request) -> str:
    """Where the web app is, for a link an admin hands to someone: the configured address, else
    the one this request came from."""
    try:
        return mail.configuration()["origin"]
    except IdentityUnavailable:
        configured = os.environ.get("AUTH_PUBLIC_URL", "").strip().rstrip("/")
        return configured or (request.headers.get("origin") or str(request.base_url)).rstrip("/")


def _send_invite(email: str, link: str) -> bool:
    """Email the invitation. False if account email is not set up or the provider did not take it;
    the admin is shown the link either way, to send it themselves."""
    try:
        mail.configuration()
        mail.send_message(email, "You're invited to try Kairo", "\n".join([
            "You've been invited to try Kairo, a planning assistant for your calendar and tasks.", "",
            "Choose a name and a password here, and you're in:", link, "",
            f"The link is for this address only, works once, and expires in {INVITE_DAYS} days.", "",
            "Kairo is in beta. Your conversations are recorded in full, and the person who runs Kairo can read "
            "them to find and fix faults. The privacy policy on the page has the detail.", "",
            "If you were not expecting this, ignore this email and nothing happens.",
        ]))
    except Exception:
        return False        # the address and the link are not to be logged
    return True


@router.get("/invites")
def list_invites(request: Request) -> dict:
    """Invitations that have not been accepted, withdrawn or expired."""
    _admin(request)
    return {"invites": [asdict(invite) for invite in pending_invites(_data_dir())], "days": INVITE_DAYS,
            "beta_daily": beta_daily_credits(), "standard_daily": user_daily_credits()}


@router.post("/invites")
def invite(body: InviteRequest, request: Request) -> dict:
    """Invite one address to be a beta tester. The link makes an account with that address and no
    other, already verified. An address that has an account is made a beta tester on the spot."""
    admin = _admin(request)
    enforce_rate_limit(_data_dir(), [user_bucket(admin.id, "admin_invite")],
                       [RateLimitRule(30, 3600, "admin/invite/hour")], detail="Too many invitations. Please try again later.")
    email = body.email.strip().lower()
    if not is_email(email):
        raise HTTPException(status_code=400, detail="That does not look like an email address.")
    if is_admin(User(id="", email=email, display_name="")):
        # An invited account is verified on the admin's word. An admin address has to prove itself.
        raise HTTPException(status_code=400, detail="That address is in ADMIN_EMAILS. An admin account signs up the "
                                                    "usual way and verifies its own email.")
    account = account_record(_data_dir(), email=email)
    if account is not None:
        if not set_beta(_data_dir(), account.id, True):
            raise HTTPException(status_code=400, detail="A demo account cannot be made a beta tester.")
        admin_store.record(_data_dir(), admin, "account.beta", account.id, "invited an address that had an account")
        return {"status": "made_beta", "account": _account_json(account_record(_data_dir(), user_id=account.id) or account)}
    made, token = create_invite(_data_dir(), email, admin.email)
    link = f"{_public_origin(request)}/invite#token={token}"      # in the fragment: it reaches no server log
    emailed = _send_invite(email, link)
    admin_store.record(_data_dir(), admin, "invite.create", made.id, "emailed" if emailed else "not emailed")
    return {"status": "invited", "invite": asdict(made), "link": link, "emailed": emailed}


@router.post("/invites/{invite_id}/revoke")
def withdraw_invite(invite_id: str, request: Request) -> dict:
    admin = _admin(request)
    if not revoke_invite(_data_dir(), invite_id):
        raise HTTPException(status_code=404, detail="No such invitation")
    admin_store.record(_data_dir(), admin, "invite.revoke", invite_id)
    return {"detail": "The invitation was withdrawn. Its link no longer works."}


class DeleteAccountRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)        # the account's email, typed again
    password: str = Field(min_length=1, max_length=1024)    # the admin's own
    code: str = Field(default="", max_length=64)


@router.post("/accounts/{user_id}/delete")
def delete_account(user_id: str, body: DeleteAccountRequest, request: Request, background: BackgroundTasks) -> dict:
    """Delete an account and everything stored for it, as its owner could. There is no undo, so the
    admin types the account's email again and gives their own password and second factor."""
    admin = _admin(request)
    enforce_rate_limit(_data_dir(), [user_bucket(admin.id, "admin_delete")],
                       [RateLimitRule(5, 900, "admin/delete/15m")], detail="Too many attempts. Please try again later.")
    account = _target(user_id)
    if body.email.strip().lower() != account.email:
        raise HTTPException(status_code=400, detail="The email typed does not match this account.")
    try:
        identity.confirm_identity(_data_dir(), admin.id, request.cookies.get("kairo_session", ""),
                                  body.password, body.code)
    except identity.IdentityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except identity.IdentityUnavailable as exc:
        raise HTTPException(status_code=503, detail="Account security is temporarily unavailable") from exc
    # Data first, the account last: if erasing fails the account is still there to try again.
    account_data.erase_account_data(_data_dir(), account.id)
    delete_user(_data_dir(), account.id)
    admin_store.record(_data_dir(), admin, "account.delete", account.id)
    background.add_task(mail.send_security_notice, account.email,
                        "Your Kairo account was deleted by the Kairo team, along with everything stored in it. "
                        "This cannot be undone. If you did not ask for this, contact the Kairo team.")
    return {"detail": "The account and everything stored in it were deleted."}


# ── Turns reported as wrong ───────────────────────────────────────────────────

@router.get("/feedback")
def list_feedback(request: Request, resolved: bool = False) -> dict:
    """The turns users reported, newest first. Each carries the `session` value its thread's traces
    are tagged with, so the turn can be found in LangSmith."""
    admin = _admin(request)
    admin_store.record(_data_dir(), admin, "feedback.view", "", "resolved" if resolved else "open")
    return {"feedback": [entry.as_json() for entry in admin_store.list_feedback(_data_dir(), resolved=resolved)],
            "retention_days": admin_store.FEEDBACK_RETENTION_DAYS}


@router.post("/feedback/{feedback_id}/resolve")
def resolve_feedback(feedback_id: str, request: Request) -> dict:
    admin = _admin(request)
    if not admin_store.resolve_feedback(_data_dir(), feedback_id, admin):
        raise HTTPException(status_code=404, detail="No open report with this id")
    return {"detail": "Marked as resolved."}


# ── The record of admin actions ───────────────────────────────────────────────

@router.get("/log")
def admin_log(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    _admin(request)
    return {"log": [asdict(entry) for entry in admin_store.recent_log(_data_dir(), limit)],
            "retention_days": admin_store.LOG_RETENTION_DAYS}
