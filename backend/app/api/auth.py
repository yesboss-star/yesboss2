import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator

from ..core import crm_connections
from ..core.config import settings
from ..core.database import get_database
from ..core.invites import is_invited, require_invite
from ..core.org_domain import normalize_domain, org_domain_verified
from ..core.firebase_admin import (
    create_user,
    delete_user,
    generate_email_verification_link,
    generate_password_reset_link,
    get_user,
    get_user_by_email,
    get_user_by_phone,
    initialize_firebase,
    set_custom_user_claims,
    update_user,
)
from ..dependencies.auth import get_current_user

try:
    initialize_firebase()
except Exception as e:
    logging.warning(f"Firebase initialization deferred: {e}")

logger = logging.getLogger("yesboss.auth")

router = APIRouter()


def _expose_debug_otp() -> bool:
    """OTPs may only be echoed back / logged outside production (dev convenience)."""
    return settings.ENVIRONMENT != "production"


def _otp_hint(otp: str) -> str:
    return otp if _expose_debug_otp() else "<hidden>"


def _require_admin_key(request: Request) -> None:
    """Gate for operator-only endpoints: X-Admin-Key must match ADMIN_API_KEY.

    Fails closed (404) when no key is configured, so these endpoints stay dark by default.
    """
    expected = settings.ADMIN_API_KEY or ""
    provided = request.headers.get("X-Admin-Key", "")
    if not expected or not hmac.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


OTP_MAX_ATTEMPTS = 5            # wrong guesses before the code is burned
OTP_RESEND_COOLDOWN_SECONDS = 30  # minimum gap between codes for one address


def _otp_cooldown_active(record: dict | None) -> bool:
    created = (record or {}).get("created_at")
    return bool(
        created and OTP_RESEND_COOLDOWN_SECONDS
        and (datetime.utcnow() - created).total_seconds() < OTP_RESEND_COOLDOWN_SECONDS
    )


def _check_otp_attempt(db, collection: str, record: dict, supplied: str) -> bool:
    """Constant-time OTP comparison with a bounded number of guesses.

    A 6-digit code has only a million values, so unlimited guesses within the 10-minute
    window made it brute-forceable. After OTP_MAX_ATTEMPTS wrong tries the code is deleted
    and a new one must be requested. Returns True when the code matches.
    """
    if int(record.get("attempts") or 0) >= OTP_MAX_ATTEMPTS:
        db[collection].delete_one({"_id": record["_id"]})
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many incorrect attempts. Request a new code.")
    if hmac.compare_digest(str(record.get("otp") or "").encode(), supplied.encode()):
        return True
    attempts = int(record.get("attempts") or 0) + 1
    if attempts >= OTP_MAX_ATTEMPTS:
        db[collection].delete_one({"_id": record["_id"]})
    else:
        db[collection].update_one({"_id": record["_id"]}, {"$set": {"attempts": attempts}})
    return False


def _audit_log(action: str, uid: str, detail: str | None = None):
    try:
        db = get_database()
        if db is not None:
            db.audit_log.insert_one({
                "action": action,
                "uid": uid,
                "detail": detail,
                "ip": None,
                "timestamp": datetime.utcnow().isoformat(),
            })
    except Exception as e:
        logger.warning("Audit log write failed: %s", str(e))


class SignupRequest(BaseModel):
    email: str
    password: str
    full_name: str
    phone: str | None = None
    role: str = "owner"

    @field_validator("role")
    @classmethod
    def validate_role(cls, v: str) -> str:
        if v not in ("owner", "employee"):
            raise ValueError("Role must be 'owner' or 'employee'")
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 6:
            raise ValueError("Password must be at least 6 characters")
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        if not re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", v):
            raise ValueError("Invalid email address")
        return v.strip().lower()


class LoginRequest(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return v.strip().lower()


class SendOTPRequest(BaseModel):
    email: str | None = None
    phone: str | None = None

    @field_validator("email")
    @classmethod
    def validate_email(cls, v):
        return v.strip().lower() if v else v


class VerifyOTPRequest(BaseModel):
    email: str | None = None
    phone: str | None = None
    code: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, v):
        return v.strip().lower() if v else v


class ResetPasswordRequest(BaseModel):
    email: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return v.strip().lower()


class UserResponse(BaseModel):
    uid: str
    email: str | None = None
    full_name: str | None = None
    phone: str | None = None
    phone_verified: bool = False
    role: str | None = None
    organization_id: str | None = None
    created_at: str | None = None


class AuthResponse(BaseModel):
    success: bool
    message: str
    user: UserResponse | None = None
    uid: str | None = None


def _user_to_response(user, db_user: dict | None = None) -> UserResponse:
    return UserResponse(
        uid=user.uid,
        email=user.email,
        full_name=getattr(user, "display_name", None),
        phone=db_user.get("phone") if db_user else getattr(user, "phone_number", None),
        phone_verified=db_user.get("phone_verified", False) if db_user else False,
        created_at=str(user.user_meta.creation_timestamp) if hasattr(user, "user_meta") else None,
    )


def _owns_a_company(db, user) -> bool:
    """True when the account is the owner or a co-owner of any company (matched by user id or e-mail)."""
    uid = getattr(user, "id", None) or getattr(user, "uid", None)
    email = (getattr(user, "email", "") or "").strip().lower()
    q: dict = {"$or": []}
    if uid:
        q["$or"].append({"owner_id": uid})
        q["$or"].append({"co_owners": uid})
    if email:
        q["$or"].append({"owner_id": email})
        q["$or"].append({"co_owners": email})
    return bool(q["$or"] and db.organizations.find_one(q, {"_id": 1}))


async def _resolve_user_role(db, user) -> str:
    """Authoritative role resolution for a Firebase user.

    Order: Firebase custom claims -> db.users.role -> org ownership (owner /
    co-owner of any org) -> "employee". Never defaults to "owner" (least privilege).
    """
    return (await _resolve_role_with_source(db, user))[0]


async def _resolve_role_with_source(db, user) -> tuple[str, bool]:
    """Same as _resolve_user_role, plus whether the role is really known.

    The second value is False only for the last-resort "employee" guess (no claim, no saved profile, owns no
    company). That guess is fine to show, but it must never be saved: a brand-new sign-up is looked up here a moment
    before its profile is written, and saving the guess made a new owner an employee for good (claims win over the
    saved profile).
    """
    claims = getattr(user, "custom_claims", {}) or {}
    role = claims.get("role")
    if role in ("owner", "employee"):
        return role, True

    if db is not None:
        try:
            db_user = db.users.find_one({"uid": user.uid})
            stored = db_user.get("role") if db_user else None
            if stored in ("owner", "employee"):
                return stored, True
        except Exception as e:
            logger.warning("Role resolution (db.users) failed: %s", e)

        try:
            if _owns_a_company(db, user):
                return "owner", True
        except Exception as e:
            logger.warning("Role resolution (org ownership) failed: %s", e)

    return "employee", False


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def signup(request: SignupRequest):
    try:
        require_invite(request.email, get_database())
        existing = get_user_by_email(request.email)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered",
            )

        user = create_user(
            email=request.email,
            password=request.password,
            phone=request.phone,
            display_name=request.full_name,
        )

        set_custom_user_claims(user.uid, {"role": request.role})

        db = get_database()
        if db is not None:
            db.users.insert_one({
                "uid": user.uid,
                "email": request.email,
                "full_name": request.full_name,
                "phone": request.phone,
                "role": request.role,
                "created_at": datetime.utcnow().isoformat(),
                "organization_id": None,
                "organization_completed": False,
            })

        _audit_log("user.signup", user.uid, f"email={request.email} role={request.role}")
        logger.info("User signed up: %s (role=%s)", request.email, request.role)

        try:
            generate_email_verification_link(request.email)
            logger.info("Verification link generated for: %s", request.email)
        except Exception as e:
            logger.warning("Could not generate verification link: %s", str(e))

        return AuthResponse(
            success=True,
            message="Account created successfully",
            user=UserResponse(
                uid=user.uid,
                email=user.email,
                full_name=request.full_name,
                phone=request.phone,
                role=request.role,
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Signup failed for %s: %s", request.email, str(e))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.post("/login", response_model=AuthResponse)
async def login(request: LoginRequest, current_user=Depends(get_current_user)):
    # Passwords are verified by Firebase on the client; this endpoint never checked one,
    # so it is limited to returning the profile of the already-authenticated caller.
    if (getattr(current_user, "email", "") or "").strip().lower() != request.email.strip().lower():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    try:
        user = get_user_by_email(request.email)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        db = get_database()
        db_user = None
        if db is not None:
            db_user = db.users.find_one({"uid": user.uid})

        role = await _resolve_user_role(db, user)

        _audit_log("user.login", user.uid, f"email={request.email}")
        logger.info("User logged in: %s", request.email)

        return AuthResponse(
            success=True,
            message="Login successful",
            uid=user.uid,
            user=UserResponse(
                uid=user.uid,
                email=user.email,
                full_name=getattr(user, "display_name", None),
                phone=getattr(user, "phone_number", None),
                role=role,
                organization_id=db_user.get("organization_id") if db_user else None,
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Login failed for %s: %s", request.email, str(e))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )


@router.post("/send-otp", response_model=AuthResponse)
async def send_otp(request: SendOTPRequest):
    """Send a 6-digit OTP for email verification during signup.
    Stores OTP in signup_otps collection with MongoDB TTL auto-cleanup.
    Actually delivers the OTP via SMTP email."""
    try:
        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        if not request.email:
            raise HTTPException(status_code=400, detail="Email is required for OTP verification")

        email = request.email.strip().lower()
        require_invite(email, db)

        otp = f"{secrets.randbelow(1000000):06d}"
        expires_at = datetime.utcnow() + timedelta(minutes=10)

        if _otp_cooldown_active(db.signup_otps.find_one({"email": email})):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail="A code was just sent. Please wait a moment before requesting another.")

        db.signup_otps.delete_many({"email": email})
        db.signup_otps.insert_one({
            "email": email,
            "otp": otp,
            "attempts": 0,
            "verified": False,
            "expires_at": expires_at,
            "created_at": datetime.utcnow(),
        })

        from ..core.email_service import is_email_configured, send_otp_email
        if not is_email_configured():
            logger.warning("SMTP not configured - OTP not sent to %s. Debug OTP: %s", email, _otp_hint(otp))
            if not _expose_debug_otp():
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Email service not configured. Please set up SMTP credentials.",
                )
            # Local development without SMTP: the code is in the server log above.
            return AuthResponse(success=True, message="OTP generated (development: see the server log)")

        email_sent = send_otp_email(email, otp, purpose="verification")
        if email_sent:
            logger.info("Signup OTP sent to %s", email)
        else:
            logger.warning("SMTP send failed for %s. Debug OTP: %s", email, _otp_hint(otp))
            detail = "Failed to send OTP email. Check SMTP configuration."
            if _expose_debug_otp():
                detail += f" Debug OTP: {otp}"
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)

        return AuthResponse(
            success=True,
            message="OTP sent",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Send OTP failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.post("/verify-otp", response_model=AuthResponse)
async def verify_otp(request: VerifyOTPRequest):
    """Verify the 6-digit OTP for signup email verification.
    Returns a verification_token that must be sent with /sync-user to complete signup."""
    try:
        if not request.email:
            raise HTTPException(status_code=400, detail="Email is required")
        email = request.email.strip().lower()
        otp_code = request.code.strip()

        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        record = db.signup_otps.find_one({"email": email})
        if not record:
            raise HTTPException(status_code=400, detail="No OTP request found. Send OTP first.")

        if record.get("expires_at") and record["expires_at"] < datetime.utcnow():
            db.signup_otps.delete_one({"_id": record["_id"]})
            raise HTTPException(status_code=400, detail="OTP expired. Request a new one.")

        if not _check_otp_attempt(db, "signup_otps", record, otp_code):
            raise HTTPException(status_code=400, detail="Invalid OTP")

        verification_token = secrets.token_urlsafe(32)
        db.signup_otps.update_one(
            {"_id": record["_id"]},
            {"$set": {"verified": True, "verification_token": verification_token, "verified_at": datetime.utcnow()}},
        )

        logger.info("Signup OTP verified for %s", email)
        return AuthResponse(
            success=True,
            message="OTP verified",
            uid=verification_token,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Verify OTP failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.get("/me", response_model=AuthResponse)
async def get_me(current_user = Depends(get_current_user)):
    uid = current_user.id or current_user.sub

    try:
        user = get_user(uid)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        db = get_database()
        db_user = None
        if db is not None:
            db_user = db.users.find_one({"uid": uid})

        role = await _resolve_user_role(db, user)
        resp = _user_to_response(user, db_user)
        resp.role = role
        resp.organization_id = db_user.get("organization_id") if db_user else None
        return AuthResponse(success=True, message="User retrieved", user=resp)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Get user failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        )


class UpdatePhoneRequest(BaseModel):
    phone: str
    phone_verified: bool = False


@router.put("/me/phone", response_model=AuthResponse)
async def update_phone(request: UpdatePhoneRequest, current_user = Depends(get_current_user)):
    """Update the current user's phone number in Firebase + MongoDB."""
    from ..core.firebase_admin import update_user as fb_update_user
    uid = current_user.id or current_user.sub
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    try:
        fb_update_user(uid, phone=request.phone)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update Firebase: {e}")

    db.users.update_one(
        {"uid": uid},
        {"$set": {"phone": request.phone, "phone_verified": request.phone_verified, "updated_at": datetime.utcnow().isoformat()}},
    )

    user = db.users.find_one({"uid": uid})
    if user and user.get("email"):
        db.employees.update_one(
            {"email": user["email"]},
            {"$set": {"phone": request.phone}},
        )

    return AuthResponse(
        success=True,
        message="Phone updated",
        user=UserResponse(
            uid=uid,
            email=user.get("email") if user else None,
            phone=request.phone,
            phone_verified=request.phone_verified,
            role=user.get("role") if user else None,
            organization_id=user.get("organization_id") if user else None,
        ),
    )


class SetSessionRequest(BaseModel):
    id_token: str


@router.post("/set-session")
async def set_session(request: SetSessionRequest):
    from ..core.database import get_database
    from ..core.firebase_admin import verify_id_token

    user = verify_id_token(request.id_token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    _audit_log("session.create", user.uid, f"email={getattr(user, 'email', '')}")
    claims = getattr(user, "custom_claims", {}) or {}

    db = get_database()
    db_user = None
    if db is not None:
        db_user = db.users.find_one({"uid": user.uid})

    # Authoritative role: custom claims -> db.users.role -> org ownership -> employee.
    role, role_known = await _resolve_role_with_source(db, user)

    # Owns a company but is marked employee (for example someone who signed up as a team member, chose "I'm the owner" and
    # set up their company): ownership wins. Fix the saved role and the claim so every later request agrees.
    if db is not None and role == "employee" and role_known:
        try:
            if _owns_a_company(db, user):
                role = "owner"
                db.users.update_one({"uid": user.uid}, {"$set": {"role": "owner", "updated_at": datetime.utcnow().isoformat()}})
                set_custom_user_claims(user.uid, {"role": "owner"})
                claims = {}
                logger.info("Corrected %s to owner: they own a company", user.uid)
        except Exception as e:
            logger.warning("Could not correct the role of %s: %s", user.uid, e)

    # Self-heal: persist the resolved role as custom claims so future ID tokens
    # (and frontend role checks) resolve it directly. Only a role that is really known: right after a sign-up this
    # runs before /sync-user has saved the profile, and writing the "employee" guess here could land after sync-user
    # wrote "owner" and silently turn the new owner into an employee.
    if not claims.get("role") and role_known:
        try:
            set_custom_user_claims(user.uid, {"role": role})
            logger.info("Self-healed custom claims for %s: role=%s", user.uid, role)
        except Exception as e:
            logger.warning("Failed to self-heal custom claims for %s: %s", user.uid, e)

    # Web sign-ups never put the name on the sign-in account, so the saved profile is where the real name is
    full_name = getattr(user, "display_name", "") or ((db_user or {}).get("full_name") or "")
    email = getattr(user, "email", "")
    org_id = db_user.get("organization_id") if db_user else None
    org_completed = db_user.get("organization_completed", False) if db_user else False
    phone = getattr(user, "phone_number", None) or (db_user.get("phone") if db_user else None)
    phone_verified = db_user.get("phone_verified", False) if db_user else False

    user_data = {
        "uid": user.uid,
        "email": email,
        "full_name": full_name,
        "phone": phone,
        "phone_verified": phone_verified,
        "role": role,
        "role_known": role_known,  # False = a brand-new account whose profile is not saved yet: the caller should ask again shortly
        "organization_id": org_id,
        "organization_completed": org_completed,
        "account_exists": db_user is not None,
    }

    response = JSONResponse(content={
        "success": True,
        "message": "Session established",
        "user": user_data,
    })

    response.set_cookie(
        key="yesboss_token",
        value=request.id_token,
        httponly=True,
        secure=True,
        samesite="strict",
        max_age=604800,
        path="/",
    )

    return response


class ClearSessionRequest(BaseModel):
    uid: str | None = None


@router.post("/clear-session")
async def clear_session():
    response = JSONResponse(content={"success": True, "message": "Session cleared"})
    response.delete_cookie(key="yesboss_token", path="/")
    response.delete_cookie(key="yesboss_user", path="/")
    return response


@router.post("/logout", response_model=AuthResponse)
async def logout(uid: str = None):
    try:
        logger.info("User logged out: %s", uid)
        return AuthResponse(
            success=True,
            message="Logged out successfully",
        )
    except Exception as e:
        logger.error("Logout failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


class SyncUserRequest(BaseModel):
    uid: str
    email: str | None = None
    full_name: str | None = None
    phone: str | None = None
    role: str = "owner"
    phone_verified: bool = False
    verification_token: str | None = None


@router.post("/sync-user", response_model=AuthResponse)
async def sync_user(request: SyncUserRequest, current_user=Depends(get_current_user)):
    # A caller may only sync THEIR OWN profile, and the e-mail comes from the verified token.
    # This endpoint used to be anonymous and trust the body, so anyone could rewrite any user's
    # name / e-mail / phone, flip phone_verified, and set Firebase role claims for any uid.
    caller_uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    if not caller_uid or request.uid != caller_uid:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    token_email = (getattr(current_user, "email", "") or "").strip().lower()
    if token_email:
        request.email = token_email

    try:
        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        email_otp_proven = False

        # For email signups, validate the verification_token to prove OTP was verified
        if request.email and not request.phone_verified:
            if not request.verification_token:
                raise HTTPException(status_code=400, detail="Verification token required. Verify OTP first.")
            token_record = db.signup_otps.find_one({
                "email": request.email.strip().lower(),
                "verification_token": request.verification_token,
                "verified": True,
            })
            if not token_record:
                raise HTTPException(status_code=400, detail="Invalid or expired verification token. Verify OTP first.")
            db.signup_otps.delete_one({"_id": token_record["_id"]})
            email_otp_proven = True

        existing = db.users.find_one({"uid": request.uid})
        now = datetime.utcnow().isoformat()

        if existing:
            existing_role = existing.get("role", "employee")
            user_doc = {
                "uid": request.uid,
                "email": request.email or "",
                # a sync that carries no name (a later sign-in, say) must never blank the name saved at sign-up
                "full_name": request.full_name or existing.get("full_name") or "",
                "phone": request.phone or existing.get("phone") or "",
                "role": existing_role,
                "phone_verified": request.phone_verified,
                "organization_id": existing.get("organization_id"),
                "organization_completed": existing.get("organization_completed", False),
                "updated_at": now,
            }
            if email_otp_proven or existing.get("email_otp_verified"):
                user_doc["email_otp_verified"] = True
            db.users.update_one({"uid": request.uid}, {"$set": user_doc})
            logger.info("User synced (updated): %s", request.email)
            actual_role = existing_role
        else:
            # Invite-only beta: a brand-new account must be invited (existing users never reach this branch).
            # Google / phone sign-ups are created in Firebase directly by the browser, so this is where we stop them.
            if not is_invited(request.email, db):
                delete_user(request.uid)
                require_invite(request.email, db)
            role_val = request.role if request.role else "employee"
            user_doc = {
                "uid": request.uid,
                "email": request.email or "",
                "full_name": request.full_name or "",
                "phone": request.phone or "",
                "role": role_val,
                "phone_verified": request.phone_verified,
                "organization_id": None,
                "organization_completed": False,
                "created_at": now,
                "updated_at": now,
            }
            if email_otp_proven:
                user_doc["email_otp_verified"] = True
            db.users.insert_one(user_doc)
            logger.info("User synced (created): %s", request.email)
            actual_role = role_val

        # Write the role to Firebase custom claims so /set-session and
        # frontend role checks resolve the correct role (not the "owner" default).
        try:
            set_custom_user_claims(request.uid, {"role": actual_role})
            logger.info("Custom claims set for %s: role=%s", request.uid, actual_role)
        except Exception as e:
            logger.warning("Failed to set custom claims for %s: %s", request.uid, e)

        return AuthResponse(
            success=True,
            message="User synced to database",
            uid=request.uid,
            user=UserResponse(
                uid=request.uid,
                email=request.email,
                full_name=request.full_name,
                phone=request.phone,
                role=actual_role,
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Sync user failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        )


@router.post("/become-employee", response_model=AuthResponse)
async def become_employee(current_user=Depends(get_current_user)):
    """Someone an owner invited by email signed up with the Owner card selected (it is the default).
    If they own no company and are on a company's org chart, turn their account into a team member.
    Anyone who owns or co-owns a company, or is not on an org chart, is refused: this is not a way to change role."""
    uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    email = (getattr(current_user, "email", "") or "").strip().lower()
    if not uid or not email:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    profile = db.users.find_one({"uid": uid})
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Being on an org chart is matched by e-mail address, so the address must first be proven to be theirs: the sign-up
    # code (email_otp_verified) or an address Firebase has verified (a Google account). Without this, anyone could
    # register with a colleague's address and be moved into that colleague's company.
    if not (profile.get("email_otp_verified") or getattr(current_user, "email_verified", False)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verify your email address first")

    owns = db.organizations.find_one(
        {"$or": [{"owner_id": uid}, {"co_owners": uid}, {"owner_id": email}, {"co_owners": email}]}, {"_id": 1}
    )
    if owns:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You already own a company")

    rows = list(db.org_chart_members.find({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}, {"organization_id": 1}))
    if not rows:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not on a company's org chart")

    # Listed by more than one company: take the one whose domain is the address's own domain, else do not guess.
    org_ids = sorted({str(r["organization_id"]) for r in rows if r.get("organization_id")})
    if len(org_ids) > 1:
        domain = email.rsplit("@", 1)[-1]
        same_domain = []
        for o in org_ids:
            company = db.organizations.find_one({"_id": ObjectId(o)}, {"domain": 1, "domain_verified": 1, "owner_id": 1}) if ObjectId.is_valid(o) else None
            # only a domain the company has proved counts, otherwise a company that merely typed it would win the tie
            if company and normalize_domain(company.get("domain")) == domain and org_domain_verified(db, company):
                same_domain.append(o)
        if len(same_domain) != 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are listed by more than one company. Ask the company you want to join to confirm.",
            )
        org_ids = same_domain
    org_id = org_ids[0] if org_ids else None

    before = {"role": profile.get("role"), "organization_id": profile.get("organization_id"), "updated_at": profile.get("updated_at")}
    update: dict = {"role": "employee", "updated_at": datetime.utcnow().isoformat()}
    db.users.update_one({"uid": uid}, {"$set": update})
    if org_id:
        db.users.update_one({"uid": uid, "organization_id": None}, {"$set": {"organization_id": org_id}})
    try:
        set_custom_user_claims(uid, {"role": "employee"})
    except Exception as e:
        logger.warning("Failed to set employee claims for %s: %s", uid, e)
        # leave the account as it was: a role in the database that the sign-in token does not carry would split the two
        db.users.update_one({"uid": uid}, {"$set": before})
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not switch your account")

    logger.info("Invited user %s switched to employee (org %s)", email, org_id)
    return AuthResponse(success=True, message="Switched to team member", uid=uid)


@router.post("/become-owner", response_model=AuthResponse)
async def become_owner(current_user=Depends(get_current_user)):
    """Someone signed up as a team member, was told no company is registered for their email, and chose "I'm the owner".
    Their account becomes an owner account straight away (profile and sign-in claim), so the dashboard they land on is the owner's.
    Anyone listed on a company's org chart is a team member of that company and is refused: this is not a way to take a higher role."""
    uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    email = (getattr(current_user, "email", "") or "").strip().lower()
    if not uid or not email:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    profile = db.users.find_one({"uid": uid})
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if profile.get("role") != "owner":
        if db.org_chart_members.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}, {"_id": 1}):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are on a company's team. Ask the company owner for changes.")
        before = {"role": profile.get("role"), "updated_at": profile.get("updated_at")}
        db.users.update_one({"uid": uid}, {"$set": {"role": "owner", "updated_at": datetime.utcnow().isoformat()}})
        try:
            set_custom_user_claims(uid, {"role": "owner"})
        except Exception as e:
            logger.warning("Failed to set owner claims for %s: %s", uid, e)
            # a role in the database that the sign-in token does not carry would split the two, so put it back
            db.users.update_one({"uid": uid}, {"$set": before})
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not switch your account")
        logger.info("User %s switched to owner", email)

    return AuthResponse(success=True, message="Owner account", uid=uid)


@router.post("/reset-password", response_model=AuthResponse)
async def reset_password(request: ResetPasswordRequest):
    try:
        user = get_user_by_email(request.email)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        generate_password_reset_link(request.email)
        logger.info("Password reset link sent to: %s", request.email)

        return AuthResponse(
            success=True,
            message="Password reset email sent",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Password reset failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.put("/user/{uid}/role", response_model=AuthResponse)
async def update_user_role(uid: str, role: str, request: Request):
    _require_admin_key(request)
    if role not in ("owner", "employee"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid role",
        )

    try:
        set_custom_user_claims(uid, {"role": role})

        db = get_database()
        if db is not None:
            db.users.update_one({"uid": uid}, {"$set": {"role": role}})

        _audit_log("user.role_update", uid, f"new_role={role}")
        logger.info("User %s role updated to: %s", uid, role)

        return AuthResponse(
            success=True,
            message="Role updated successfully",
        )

    except Exception as e:
        logger.error("Update role failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.delete("/user/by-email/{email}", response_model=AuthResponse)
async def delete_firebase_user(email: str, request: Request):
    _require_admin_key(request)
    email = email.strip().lower()
    try:
        user = get_user_by_email(email)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found in Firebase",
            )

        uid = user.uid
        delete_user(uid)

        db = get_database()
        if db is not None:
            db.users.delete_one({"uid": uid})
            await crm_connections.forget(db, user_id=uid)
            db.organizations.delete_many({"owner_id": uid})

        _audit_log("user.delete", uid, f"email={email}")
        logger.info("User deleted from Firebase and MongoDB: %s (%s)", email, uid)

        return AuthResponse(
            success=True,
            message=f"User {email} deleted successfully",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Delete user failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        )


# ============================================================
# Phone verification endpoints (for Settings → Profile)
# ============================================================


class CheckPhoneResponse(BaseModel):
    exists: bool = False
    verified: bool = False
    email: str | None = None


@router.get("/check-phone", response_model=CheckPhoneResponse)
async def check_phone(phone: str):
    try:
        db = get_database()
        if db is None:
            return CheckPhoneResponse(exists=False, verified=False)

        # Normalize: strip all non-digit chars so format mismatches don't break matching
        digits = re.sub(r"\D", "", phone)
        if not digits:
            return CheckPhoneResponse(exists=False, verified=False)

        # Try exact match first, then digit-only match
        user_doc = db.users.find_one({"phone": phone})
        if not user_doc:
            # Fallback: find any doc whose phone contains the same digits
            all_phones = db.users.find({"phone": {"$exists": True, "$ne": ""}}, {"phone": 1, "phone_verified": 1, "email": 1})
            for doc in all_phones:
                doc_digits = re.sub(r"\D", "", doc.get("phone", ""))
                if doc_digits == digits:
                    user_doc = doc
                    break

        if user_doc:
            logger.info("Check-phone found: %s (matched %s)", user_doc.get("phone"), phone)
            return CheckPhoneResponse(
                exists=True,
                verified=user_doc.get("phone_verified", False),
                email=user_doc.get("email"),
            )
        logger.info("Check-phone not found for: %s (digits: %s)", phone, digits)
        return CheckPhoneResponse(exists=False, verified=False)
    except Exception as e:
        logger.error("Check phone failed: %s", str(e))
        return CheckPhoneResponse(exists=False, verified=False)


class UpdatePhoneRequest(BaseModel):
    uid: str
    phone: str


@router.post("/update-phone", response_model=AuthResponse)
async def update_phone_by_uid(request: UpdatePhoneRequest, current_user=Depends(get_current_user)):
    caller_uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    if not caller_uid or request.uid != caller_uid:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    try:
        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        # Update MongoDB users collection
        db.users.update_one(
            {"uid": request.uid},
            {"$set": {"phone": request.phone, "phone_verified": True, "updated_at": datetime.utcnow().isoformat()}},
        )

        # Also update employees collection so phone shows in settings
        user_doc = db.users.find_one({"uid": request.uid})
        if user_doc and user_doc.get("email"):
            db.employees.update_one(
                {"email": user_doc["email"]},
                {"$set": {"phone": request.phone, "phone_verified": True, "updated_at": datetime.utcnow().isoformat()}},
                upsert=True,
            )

        # Update Firebase user phone number
        try:
            update_user(request.uid, phone_number=request.phone)
        except Exception as e:
            logger.warning("Could not update Firebase phone for %s: %s", request.uid, str(e))

        _audit_log("user.phone_verified", request.uid, f"phone={request.phone}")
        logger.info("Phone verified for uid=%s: %s", request.uid, request.phone)

        return AuthResponse(
            success=True,
            message="Phone verified and saved",
            uid=request.uid,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Update phone failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        )


class RejectOrphanRequest(BaseModel):
    id_token: str


@router.post("/reject-orphan-session")
async def reject_orphan_session(request: RejectOrphanRequest):
    """Delete a throwaway Firebase user created by a phone-OTP sign-in whose
    phone number was never linked to a real account. Frees the phone number
    (Firebase dedupes phone numbers project-wide) so it can be linked to a
    real account later without hitting auth/credential-already-in-use."""
    from ..core.firebase_admin import verify_id_token

    user = verify_id_token(request.id_token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    db = get_database()
    db_user = db.users.find_one({"uid": user.uid}) if db is not None else None

    # Triple safety: only delete if there is truly no Mongo doc AND no email on
    # the Firebase user — never delete anything that looks like a real account.
    if db_user is not None or getattr(user, "email", None):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not an orphan session; refusing to delete")

    delete_user(user.uid)
    _audit_log("user.orphan_phone_rejected", user.uid, f"phone={getattr(user, 'phone_number', None)}")
    return {"success": True}


# ============================================================
# Forgot Password — OTP-based flow (email OR phone)
# ============================================================


class ForgotSendOTPRequest(BaseModel):
    email: str | None = None
    phone: str | None = None

    @field_validator("email")
    @classmethod
    def norm_email(cls, v):
        return v.strip().lower() if v else v


class ForgotVerifyOTPRequest(BaseModel):
    email: str | None = None
    phone: str | None = None
    otp: str


class ForgotResetRequest(BaseModel):
    reset_token: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 6:
            raise ValueError("Password must be at least 6 characters")
        return v


class ForgotTokenResponse(BaseModel):
    success: bool
    message: str
    channel: str
    reset_token: str | None = None
    debug_otp: str | None = None


EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
PHONE_RE = re.compile(r"^\+?\d[\d\s\-()]{6,}$")


def _detect_channel(req: ForgotSendOTPRequest) -> tuple[str | None, str | None, str]:
    """Returns (uid, contact, channel) where channel is 'email' or 'phone'."""
    if req.email and EMAIL_RE.match(req.email):
        user = get_user_by_email(req.email)
        if user:
            return user.uid, req.email, "email"
        return None, req.email, "email"
    if req.phone and PHONE_RE.match(req.phone):
        digits = re.sub(r"\D", "", req.phone)
        user = get_user_by_phone(f"+{digits}" if not req.phone.startswith("+") else req.phone)
        if user:
            return user.uid, req.phone, "phone"
        return None, req.phone, "phone"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Provide a valid email or phone number",
    )


@router.post("/forgot-password/send-otp", response_model=ForgotTokenResponse)
async def forgot_password_send_otp(request: ForgotSendOTPRequest):
    """Generate a 6-digit OTP and store it in MongoDB with a 10-minute TTL.

    The actual delivery (email/SMS) is wired to Firebase on the client side.
    For email we also generate the Firebase password-reset link so the
    frontend can fall back to it.
    """
    try:
        uid, contact, channel = _detect_channel(request)

        if channel == "phone" and not _expose_debug_otp():
            # There is no SMS delivery: the only way a phone user ever got the code was the
            # OTP echoed back in this response, which lets anyone reset any account.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password reset by phone is not available. Please use your email address.",
            )

        otp = f"{secrets.randbelow(1000000):06d}"
        expires_at = datetime.utcnow() + timedelta(minutes=10)
        token = secrets.token_urlsafe(32)

        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        if _otp_cooldown_active(db.password_reset_codes.find_one({"contact": contact})):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail="A code was just sent. Please wait a moment before requesting another.")

        db.password_reset_codes.delete_many({"contact": contact})
        db.password_reset_codes.insert_one({
            "contact": contact,
            "channel": channel,
            "uid": uid,
            "otp": otp,
            "attempts": 0,
            "reset_token": token,
            "verified": False,
            "expires_at": expires_at,
            "created_at": datetime.utcnow(),
        })

        if channel == "email":
            from ..core.email_service import is_email_configured, send_otp_email
            email_sent = False
            if is_email_configured():
                email_sent = send_otp_email(contact, otp, purpose="password_reset")
                if email_sent:
                    logger.info("Password reset OTP sent to %s", contact)
                else:
                    logger.warning("SMTP send failed - password reset OTP not sent to %s. Debug OTP: %s", contact, _otp_hint(otp))
            else:
                logger.warning("SMTP not configured - password reset OTP not sent to %s. Debug OTP: %s", contact, _otp_hint(otp))
            try:
                generate_password_reset_link(contact)
                logger.info("Password reset link also generated for: %s", contact)
            except Exception as e:
                logger.warning("Could not generate password reset link: %s", e)

        logger.info("Forgot-password OTP generated for %s (%s)", contact, channel)

        return ForgotTokenResponse(
            success=True,
            message="OTP sent" if uid else "OTP sent (user will be created at reset if needed)",
            channel=channel,
            debug_otp=otp if _expose_debug_otp() else None,
            reset_token=None,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Forgot-password send-otp failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/forgot-password/verify-otp", response_model=ForgotTokenResponse)
async def forgot_password_verify_otp(request: ForgotVerifyOTPRequest):
    """Verify the 6-digit OTP. If valid, mark the reset token as verified so
    the reset endpoint can accept it. The reset token is short-lived (10 min)."""
    try:
        contact = (request.email or request.phone or "").strip()
        if not contact or not request.otp:
            raise HTTPException(status_code=400, detail="Contact and OTP are required")

        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        record = db.password_reset_codes.find_one({"contact": contact})
        if not record:
            raise HTTPException(status_code=400, detail="No OTP request found. Send OTP first.")

        if record.get("expires_at") and record["expires_at"] < datetime.utcnow():
            db.password_reset_codes.delete_one({"_id": record["_id"]})
            raise HTTPException(status_code=400, detail="OTP expired. Request a new one.")

        if not _check_otp_attempt(db, "password_reset_codes", record, request.otp.strip()):
            raise HTTPException(status_code=400, detail="Invalid OTP")

        db.password_reset_codes.update_one(
            {"_id": record["_id"]},
            {"$set": {"verified": True, "verified_at": datetime.utcnow()}},
        )

        return ForgotTokenResponse(
            success=True,
            message="OTP verified",
            channel=record.get("channel", "email"),
            reset_token=record["reset_token"],
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Forgot-password verify-otp failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/forgot-password/reset", response_model=AuthResponse)
async def forgot_password_reset(request: ForgotResetRequest):
    """Consume the reset token and set the new password in Firebase."""
    try:
        db = get_database()
        if db is None:
            raise HTTPException(status_code=500, detail="Database not configured")

        record = db.password_reset_codes.find_one({"reset_token": request.reset_token})
        if not record:
            raise HTTPException(status_code=400, detail="Invalid or expired reset token")

        if record.get("expires_at") and record["expires_at"] < datetime.utcnow():
            db.password_reset_codes.delete_one({"_id": record["_id"]})
            raise HTTPException(status_code=400, detail="Reset token expired")

        if not record.get("verified"):
            raise HTTPException(status_code=400, detail="OTP not verified")

        uid = record.get("uid")
        if not uid:
            channel = record.get("channel")
            contact = record.get("contact")
            if channel == "email" and contact:
                existing = get_user_by_email(contact)
                if existing:
                    uid = existing.uid
        if not uid:
            raise HTTPException(
                status_code=400,
                detail="No user associated with this contact. Sign up first.",
            )

        update_user(uid, password=request.new_password)
        db.password_reset_codes.delete_one({"_id": record["_id"]})

        logger.info("Password reset for uid=%s via %s", uid, record.get("channel"))

        return AuthResponse(
            success=True,
            message="Password updated successfully",
            uid=uid,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Forgot-password reset failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e))
