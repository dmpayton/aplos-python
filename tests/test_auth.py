from __future__ import annotations

import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

import aplos
from aplos._auth import (
    MIN_TRUSTED_LIFETIME,
    REFRESH_MARGIN,
    TOKEN_LIFETIME,
    AsyncTokenCache,
    SyncTokenCache,
    decrypt_token,
    load_private_key,
    token_ttl,
)
from tests.conftest import encrypt_token


def _der(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _pem(key: rsa.RSAPrivateKey, fmt: serialization.PrivateFormat) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, fmt, serialization.NoEncryption())


def _same_key(a: rsa.RSAPrivateKey, b: rsa.RSAPrivateKey) -> bool:
    return a.private_numbers() == b.private_numbers()


class TestLoadPrivateKey:
    def test_key_object_is_returned_as_is(self, private_key: rsa.RSAPrivateKey) -> None:
        assert load_private_key(private_key) is private_key

    @pytest.mark.parametrize(
        "fmt", [serialization.PrivateFormat.PKCS8, serialization.PrivateFormat.TraditionalOpenSSL]
    )
    def test_pem_bytes_and_str(
        self, private_key: rsa.RSAPrivateKey, fmt: serialization.PrivateFormat
    ) -> None:
        pem = _pem(private_key, fmt)

        assert _same_key(load_private_key(pem), private_key)
        assert _same_key(load_private_key(pem.decode()), private_key)

    def test_base64_der_as_downloaded_from_aplos(self, private_key: rsa.RSAPrivateKey) -> None:
        downloaded = base64.b64encode(_der(private_key)).decode() + "\n"

        assert _same_key(load_private_key(downloaded), private_key)

    def test_base64_der_wrapped_across_lines(self, private_key: rsa.RSAPrivateKey) -> None:
        encoded = base64.b64encode(_der(private_key)).decode()
        wrapped = "\n".join(encoded[i : i + 64] for i in range(0, len(encoded), 64))

        assert _same_key(load_private_key(wrapped), private_key)

    def test_raw_der_bytes(self, private_key: rsa.RSAPrivateKey) -> None:
        assert _same_key(load_private_key(_der(private_key)), private_key)

    def test_raw_der_ending_in_a_whitespace_byte(self) -> None:
        # About 1 key in 40 ends in a byte like 0x0a; stripping it used to corrupt the key.
        while not (der := _der(key := rsa.generate_private_key(65537, 1024)))[-1:].isspace():  # noqa: S505
            pass

        assert _same_key(load_private_key(der), key)

    @pytest.mark.parametrize("garbage", ["not a key", b"\x00\x01\x02", ""])
    def test_invalid_key_raises_value_error(self, garbage: str | bytes) -> None:
        with pytest.raises(ValueError, match="Could not load the Aplos private key"):
            load_private_key(garbage)

    def test_encrypted_key_raises_value_error(self, private_key: rsa.RSAPrivateKey) -> None:
        pem = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"password"),
        )

        with pytest.raises(ValueError, match="without a password"):
            load_private_key(pem)

    def test_non_rsa_key_raises_type_error(self) -> None:
        ec_pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

        with pytest.raises(TypeError, match="must be an RSA key"):
            load_private_key(ec_pem)


class TestDecryptToken:
    def test_round_trip(self, private_key: rsa.RSAPrivateKey) -> None:
        assert decrypt_token(encrypt_token(private_key, "abc123"), private_key) == "abc123"

    @pytest.mark.parametrize(
        "encrypted",
        [
            "not base64!",
            base64.b64encode(b"too short for the key size").decode(),
        ],
    )
    def test_undecryptable_token(self, private_key: rsa.RSAPrivateKey, encrypted: str) -> None:
        with pytest.raises(aplos.TokenDecryptionError, match="check that the private key"):
            decrypt_token(encrypted, private_key)

    @pytest.mark.parametrize("plaintext", ["", "line\nbreak"])
    def test_non_printable_plaintext(self, private_key: rsa.RSAPrivateKey, plaintext: str) -> None:
        with pytest.raises(aplos.TokenDecryptionError, match="not valid text"):
            decrypt_token(encrypt_token(private_key, plaintext), private_key)

    def test_non_utf8_plaintext(self, private_key: rsa.RSAPrivateKey) -> None:
        # What a wrong key typically yields under OpenSSL's implicit rejection.
        from cryptography.hazmat.primitives.asymmetric import padding

        encrypted = base64.b64encode(
            private_key.public_key().encrypt(b"\xff\xfe\xfd", padding.PKCS1v15())
        ).decode()

        with pytest.raises(aplos.TokenDecryptionError):
            decrypt_token(encrypted, private_key)


class TestTokenTtl:
    def test_defaults_to_documented_lifetime(self) -> None:
        assert token_ttl(None, None) == TOKEN_LIFETIME - REFRESH_MARGIN

    def test_uses_server_clock_not_local_clock(self) -> None:
        ttl = token_ttl("2015-12-31T23:10:00.000-0700", "Fri, 01 Jan 2016 06:00:00 GMT")

        assert ttl == 10 * 60 - REFRESH_MARGIN

    def test_never_exceeds_documented_lifetime(self) -> None:
        ttl = token_ttl("2016-01-02T00:00:00.000-0700", "Fri, 01 Jan 2016 06:00:00 GMT")

        assert ttl == TOKEN_LIFETIME - REFRESH_MARGIN

    @pytest.mark.parametrize(
        "expires",
        [
            "2016-01-01T06:04:59.000+0000",  # just under the trusted minimum
            "2016-01-01T06:00:00.000+0000",  # expires "now"
            "2015-01-01T00:00:00.000+0000",  # already expired
        ],
    )
    def test_implausible_expiry_is_ignored(
        self, expires: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Trusting these would mean a new token for nearly every request.
        ttl = token_ttl(expires, "Fri, 01 Jan 2016 06:00:00 GMT")

        assert ttl == TOKEN_LIFETIME - REFRESH_MARGIN
        assert "Ignoring implausible access token expiry" in caplog.text

    def test_shortest_trusted_expiry(self) -> None:
        ttl = token_ttl("2016-01-01T06:05:00.000+0000", "Fri, 01 Jan 2016 06:00:00 GMT")

        assert ttl == MIN_TRUSTED_LIFETIME - REFRESH_MARGIN

    @pytest.mark.parametrize(
        ("expires", "date"),
        [("garbage", "Fri, 01 Jan 2016 06:00:00 GMT"), ("2016-01-01T06:00:00.000+0000", "nope")],
    )
    def test_unparseable_values_fall_back(self, expires: str, date: str) -> None:
        assert token_ttl(expires, date) == TOKEN_LIFETIME - REFRESH_MARGIN


class TestTokenCache:
    def test_async_lock_is_created_lazily_and_reused(self) -> None:
        cache = AsyncTokenCache()

        assert cache._lock is None
        assert cache.lock is cache.lock

    def test_get_set_and_expire(self) -> None:
        now = [100.0]
        cache = SyncTokenCache(clock=lambda: now[0])

        assert cache.get() is None
        cache.set("token", 60)
        assert cache.get() == "token"
        now[0] = 159.9
        assert cache.get() == "token"
        now[0] = 160.0
        assert cache.get() is None

    def test_invalidate_only_drops_the_named_token(self) -> None:
        cache = SyncTokenCache()
        cache.set("new", 60)

        cache.invalidate("old")
        assert cache.get() == "new"
        cache.invalidate("new")
        assert cache.get() is None
