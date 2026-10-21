"""Private-key loading, access-token decryption, and access-token caching.

Aplos authenticates with public-key cryptography. ``GET auth/{client_id}`` returns an access
token encrypted with the client's public key (RSA, PKCS #1 v1.5). Only the holder of the
private key can decrypt it. The decrypted token is valid for 30 minutes, and Aplos warns that
accounts requesting tokens too often may be deactivated, so tokens are cached and reused.
"""

from __future__ import annotations

import base64
import binascii
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Final

import anyio
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import (
    load_der_private_key,
    load_pem_private_key,
)

from aplos._exceptions import TokenDecryptionError

if TYPE_CHECKING:
    from collections.abc import Callable

PrivateKeyInput = str | bytes | rsa.RSAPrivateKey

#: Documented lifetime of an access token, in seconds.
TOKEN_LIFETIME: Final = 30 * 60
#: Refresh this many seconds before the token expires, to absorb latency and clock drift.
REFRESH_MARGIN: Final = 60
#: Server-reported lifetimes shorter than this are treated as bogus. Always > REFRESH_MARGIN.
MIN_TRUSTED_LIFETIME: Final = 5 * 60

log = logging.getLogger("aplos")


def load_private_key(key: PrivateKeyInput) -> rsa.RSAPrivateKey:
    """Load an RSA private key in any format Aplos users are likely to have.

    Accepts a PEM string or bytes (PKCS #8 ``BEGIN PRIVATE KEY`` or PKCS #1
    ``BEGIN RSA PRIVATE KEY``), the base64-encoded PKCS #8 DER file that Aplos's settings page
    downloads, raw DER bytes, or an already-loaded key object.
    """
    if isinstance(key, rsa.RSAPrivateKey):
        return key
    raw = key.encode() if isinstance(key, str) else key
    # Only the text formats may be stripped: raw DER can legitimately end in a whitespace byte.
    text = raw.strip()
    try:
        if text.startswith(b"-----BEGIN"):
            loaded = load_pem_private_key(text, password=None)
        else:
            try:
                der = base64.b64decode(b"".join(text.split()), validate=True)
            except binascii.Error:
                der = raw
            loaded = load_der_private_key(der, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as exc:
        msg = (
            "Could not load the Aplos private key. Expected a PEM key, the base64 key file "
            "downloaded from Aplos, or DER bytes, without a password."
        )
        raise ValueError(msg) from exc
    if not isinstance(loaded, rsa.RSAPrivateKey):
        msg = f"The Aplos private key must be an RSA key, not {type(loaded).__name__}."
        raise TypeError(msg)
    return loaded


def decrypt_token(encrypted_token: str, private_key: rsa.RSAPrivateKey) -> str:
    """Decrypt a base64-encoded access token from the auth endpoint."""
    try:
        plaintext = private_key.decrypt(base64.b64decode(encrypted_token), padding.PKCS1v15())
        # OpenSSL 3.2+ returns random bytes rather than raising when padding is invalid
        # (implicit rejection), so a wrong key usually surfaces here as undecodable text.
        token = plaintext.decode("utf-8")
    except ValueError as exc:
        msg = (
            "Could not decrypt the access token; check that the private key matches the client ID."
        )
        raise TokenDecryptionError(msg) from exc
    if not token or not token.isprintable():
        msg = "Decrypted access token is not valid text; check that the private key is correct."
        raise TokenDecryptionError(msg)
    return token


def token_ttl(expires: str | None, server_date: str | None) -> float:
    """Return how many seconds to keep using a token before refreshing it.

    The expiry is measured against the server's ``Date`` header rather than the local clock,
    so a skewed local clock can't cause premature (and possibly account-threatening) refreshes.
    An implausibly short expiry is ignored for the same reason: trusting it could mean fetching
    a new token for every request. If a token really does expire early, the API rejects it and
    the client refreshes it then.
    """
    lifetime = float(TOKEN_LIFETIME)
    if expires and server_date:
        try:
            remaining = (
                datetime.fromisoformat(expires) - parsedate_to_datetime(server_date)
            ).total_seconds()
        except (ValueError, TypeError):
            pass
        else:
            if remaining < MIN_TRUSTED_LIFETIME:
                log.warning(
                    "Ignoring implausible access token expiry %r (server time %r); "
                    "assuming the documented %d-minute lifetime",
                    expires,
                    server_date,
                    TOKEN_LIFETIME // 60,
                )
            else:
                lifetime = min(lifetime, remaining)
    return lifetime - REFRESH_MARGIN


@dataclass(frozen=True, slots=True)
class _CachedToken:
    value: str
    refresh_at: float


class _TokenCache:
    """Holds the current access token. Shared by a client and its ``with_options`` copies."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._token: _CachedToken | None = None

    def get(self) -> str | None:
        token = self._token
        if token is None or self._clock() >= token.refresh_at:
            return None
        return token.value

    def set(self, value: str, ttl: float) -> None:
        self._token = _CachedToken(value, self._clock() + ttl)

    def invalidate(self, value: str) -> None:
        """Drop ``value`` if still current; a concurrent refresh may have replaced it already."""
        if self._token is not None and self._token.value == value:
            self._token = None


class SyncTokenCache(_TokenCache):
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(clock)
        self.lock = threading.Lock()


class AsyncTokenCache(_TokenCache):
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(clock)
        self._lock: anyio.Lock | None = None

    @property
    def lock(self) -> anyio.Lock:
        # Created on first use, from inside an event loop, rather than when the client is built.
        # Check-then-set has no await in between, so tasks can't race to create two locks.
        if self._lock is None:
            self._lock = anyio.Lock()
        return self._lock
