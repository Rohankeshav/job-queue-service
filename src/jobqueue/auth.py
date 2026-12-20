"""API keys: how they are made, hashed, and checked.

The plaintext key is shown once, when a tenant is created, and is never stored. The database
keeps only `sha256(key)`. A leaked database dump therefore does not contain usable keys.

SHA-256 is the right hash here because an API key is 32 random bytes, not a password a person
chose. Password hashes such as bcrypt are deliberately slow, to make guessing a weak password
expensive. Guessing a 256-bit random key is already infeasible, so a fast hash is enough, and
it keeps authentication cheap on every request.
"""

import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobqueue.models import ApiKey, Tenant

KEY_PREFIX = "jq_"


def generate_api_key() -> str:
    """A new key: `jq_` followed by 32 random bytes, URL-safe base64."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def tenant_for_key(session: Session, key: str) -> Tenant | None:
    """The tenant this key belongs to, or None if the key is unknown or revoked."""
    if not key.startswith(KEY_PREFIX):
        return None
    api_key = session.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(key)))
    if api_key is None or api_key.revoked_at is not None:
        return None
    return session.get(Tenant, api_key.tenant_id)
