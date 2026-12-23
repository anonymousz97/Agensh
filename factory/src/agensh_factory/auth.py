"""Single-operator local deployment auth using established password/session libraries."""

import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from itsdangerous import BadData, URLSafeTimedSerializer
from pwdlib import PasswordHash

from .schemas import Login

COOKIE = "factory_session"
MAX_AGE = 8 * 3600


class Auth:
    def __init__(self, settings):
        self.settings = settings
        self.signer = URLSafeTimedSerializer(settings.signing_key, salt="factory-operator-v1")
        self.failures = defaultdict(deque)
        self.lock = threading.Lock()

    def login(self, request: Request, payload: Login):
        address = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with self.lock:
            history = self.failures[address]
            while history and history[0] < now - 60:
                history.popleft()
            if len(history) >= 8:
                raise HTTPException(429, "Too many login attempts; retry in one minute")
            history.append(now)
        password_ok = PasswordHash.recommended().verify(payload.password, self.settings.password_hash)
        if not password_ok or not secrets.compare_digest(
            payload.username.encode(), self.settings.username.encode()
        ):
            raise HTTPException(401, "Invalid credentials")
        return self.signer.dumps({"username": self.settings.username})

    def require(self, request: Request):
        try:
            identity = self.signer.loads(request.cookies.get(COOKIE, ""), max_age=MAX_AGE)
            if identity.get("username") != self.settings.username:
                raise BadData("Unknown operator")
        except BadData:
            raise HTTPException(401, "Sign in to Factory") from None
        return self.settings.username
