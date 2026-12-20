"""API keys are random, stored only as a hash, and a revoked key authenticates no one."""

from jobqueue.auth import KEY_PREFIX, generate_api_key, hash_api_key, tenant_for_key
from jobqueue.models import ApiKey, utcnow


def test_generated_keys_are_unique_and_prefixed():
    keys = {generate_api_key() for _ in range(20)}
    assert len(keys) == 20
    assert all(key.startswith(KEY_PREFIX) and len(key) > 20 for key in keys)


def test_hash_is_sha256_hex_and_does_not_contain_the_key():
    key = generate_api_key()
    digest = hash_api_key(key)
    assert digest == hash_api_key(key)
    assert len(digest) == 64
    assert key not in digest
    assert hash_api_key(key + "x") != digest


def test_tenant_for_key_accepts_a_live_key_and_rejects_others(session_factory, tenant):
    from jobqueue.api.create_tenant import create_tenant

    with session_factory() as session:
        # The fixture's key was not returned, so make a second tenant whose key we know.
        created, key = create_tenant(session, "auth-tenant")
        found = tenant_for_key(session, key)
        assert found is not None and found.id == created.id

        assert tenant_for_key(session, "jq_not-a-real-key") is None
        assert tenant_for_key(session, "no-prefix") is None

        api_key = session.query(ApiKey).filter_by(tenant_id=created.id).one()
        api_key.revoked_at = utcnow()
        session.commit()
        assert tenant_for_key(session, key) is None
