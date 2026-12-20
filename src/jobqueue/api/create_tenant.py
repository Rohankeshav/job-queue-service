"""Create a tenant and its first API key.

    uv run jobqueue-create-tenant --name acme

The key is printed once. It is not stored, so it cannot be shown again. Losing it means
creating a new key (revoking the old one is a column update, `revoked_at`).
"""

import argparse
import sys

from jobqueue.auth import generate_api_key, hash_api_key
from jobqueue.db import make_engine, make_session_factory
from jobqueue.models import ApiKey, Tenant
from jobqueue.settings import Settings


def create_tenant(session, name: str) -> tuple[Tenant, str]:
    """Insert a tenant and one API key. Returns the tenant and the plaintext key."""
    tenant = Tenant(name=name)
    session.add(tenant)
    session.flush()
    key = generate_api_key()
    session.add(ApiKey(tenant_id=tenant.id, key_hash=hash_api_key(key)))
    session.commit()
    session.refresh(tenant)
    return tenant, key


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a tenant and print its API key once.")
    parser.add_argument("--name", required=True, help="tenant name, for your own records")
    args = parser.parse_args()
    if not args.name.strip() or len(args.name) > 100:
        parser.error("--name must be 1 to 100 characters")

    factory = make_session_factory(make_engine(Settings.from_env().database_url))
    with factory() as session:
        tenant, key = create_tenant(session, args.name.strip())

    print(f"tenant_id: {tenant.id}")
    print(f"api_key:   {key}")
    print("Store the API key now. It is not saved and cannot be shown again.", file=sys.stderr)
