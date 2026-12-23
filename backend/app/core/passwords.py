import hashlib
import hmac
import secrets


_SALT_BYTES = 16
_HASH_BYTES = 64
_SCRYPT_N = 1 << 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DUMMY_SALT = secrets.token_bytes(_SALT_BYTES)
_DUMMY_HASH = hashlib.scrypt(
    b"twiggy-genie-invalid-user",
    salt=_DUMMY_SALT,
    n=_SCRYPT_N,
    r=_SCRYPT_R,
    p=_SCRYPT_P,
    dklen=_HASH_BYTES,
    maxmem=64 * 1024 * 1024,
)


def hash_password(password: str) -> tuple[bytes, bytes]:
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_HASH_BYTES,
        maxmem=64 * 1024 * 1024,
    )
    return salt, digest


def verify_password(password: str, salt: bytes | None, expected: bytes | None) -> bool:
    if salt is None or expected is None:
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_DUMMY_SALT,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=_HASH_BYTES,
            maxmem=64 * 1024 * 1024,
        )
        hmac.compare_digest(candidate, _DUMMY_HASH)
        return False

    candidate = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_HASH_BYTES,
        maxmem=64 * 1024 * 1024,
    )
    return hmac.compare_digest(candidate, expected)
