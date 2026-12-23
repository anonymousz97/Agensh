"""Revocable signed browser sessions for the file owner and database accounts."""

import hashlib
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from itsdangerous import BadData, URLSafeTimedSerializer
from pwdlib import PasswordHash
from sqlalchemy import delete, select

from .models import Account, LoginSession
from .schemas import Login

COOKIE = "factory_session"
MAX_AGE = 8 * 3600
HASHER = PasswordHash.recommended()


def password_hash(password):
    if not 12 <= len(password) <= 1000:
        raise ValueError("Password must be 12–1000 characters")
    return HASHER.hash(password)


def create_account(db, settings, username, password):
    if not re.fullmatch("[a-z0-9][a-z0-9_.-]{0,119}", username):
        raise ValueError("Use 1–120 lowercase ASCII letters, digits, dots, underscores or hyphens")
    if username == settings.username.casefold() or db.get(Account, username):
        raise ValueError("Account name unavailable")
    db.add(Account(username=username, password_hash=password_hash(password)))
    db.flush()


def reset_operator(sessions, settings, password):
    """Maintenance has stopped login requests. Revoke existing sessions
    before replacing the password so an interrupted update never retains access.
    """
    from .domain import audit
    from .execution import private_json
    from .models import Project

    new_hash = password_hash(password)
    with sessions.begin() as db:
        db.execute(delete(LoginSession).where(LoginSession.username == settings.username))
        for project_id in db.scalars(select(Project.id)):
            audit(db, project_id, "operator.sessions_revoked", settings.username)
    private_json(
        settings.data / "operator.json",
        dict(username=settings.username, password_hash=new_hash, signing_key=settings.signing_key),
    )


def reset_password(db, username, password):
    row = db.get(Account, username, with_for_update=True)
    if row is None or row.username != username:
        raise ValueError("Unknown account")
    row.password_hash = password_hash(password)
    db.execute(delete(LoginSession).where(LoginSession.username == username))


def digest(nonce):
    return hashlib.sha256(nonce.encode()).hexdigest()


class Auth:
    def __init__(self, settings):
        self.settings = settings
        self.signer = URLSafeTimedSerializer(settings.signing_key, salt="factory-session-v2")
        self.failures = defaultdict(deque)
        self.lock = threading.Lock()

    def login(self, db, request: Request, payload: Login):
        address = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with self.lock:
            history = self.failures[address]
            while history and history[0] < now - 60:
                history.popleft()
            if len(history) >= 8:
                raise HTTPException(429, "Too many login attempts. Retry in one minute")
            history.append(now)
        username = payload.username
        owner = username == self.settings.username
        account = None if owner else db.get(Account, username, with_for_update=True)
        valid = owner or (account is not None and account.username == username)
        # Unknown names cost the same password work as existing accounts.
        expected = account.password_hash if account else self.settings.password_hash
        if not HASHER.verify(payload.password, expected) or not valid:
            raise HTTPException(401, "Invalid credentials")
        with self.lock:
            if now in history:
                history.remove(now)
        self.logout(db, request)
        db.execute(delete(LoginSession).where(LoginSession.expires_at <= time.time()))
        nonce = secrets.token_urlsafe(32)
        db.add(LoginSession(digest=digest(nonce), username=username, expires_at=time.time() + MAX_AGE))
        db.flush()
        return self.signer.dumps(nonce)

    def _session(self, db, request):
        try:
            nonce = self.signer.loads(request.cookies.get(COOKIE, ""), max_age=MAX_AGE)
        except BadData:
            return None
        if not isinstance(nonce, str):
            return None
        return db.get(LoginSession, digest(nonce))

    def logout(self, db, request):
        session = self._session(db, request)
        if session:
            db.delete(session)

    def require(self, db, request: Request):
        session = self._session(db, request)
        if not session or session.expires_at <= time.time():
            raise HTTPException(401, "Sign in to Factory")
        if session.username != self.settings.username and not db.scalar(
            select(Account.username).where(Account.username == session.username)
        ):
            raise HTTPException(401, "Sign in to Factory")
        return session.username
