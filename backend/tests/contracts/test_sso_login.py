"""OIDC login with signed tokens, real isolated state, and no external requests."""

import base64
import hashlib
import json
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.database.sessions import SessionRepository
from app.database.sso import SsoRequestRepository
from app.database.users import UserRepository
from app.modules.auth.sso import SsoError, SsoService
from app.modules.auth.worker import WorkerAuthService
from tests.site import SHANGHAI, Site

ISSUER = "https://auth.test"
CALLBACK = "https://report.test/api/v1/auth/sso/callback"


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Provider:
    def __init__(self, key):
        self.key = key
        self.codes = {}

        self.jwk = {**jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "test-key"}

    def callback(self, url, **overrides):
        params = parse_qs(urlsplit(url).query)
        code = f"code-{len(self.codes)}"
        self.codes[code] = (params, overrides)
        return "/api/v1/auth/sso/callback?" + urlencode({"state": params["state"][0], "code": code})

    def request(self, request):

        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": ISSUER + "/authorize",
                    "token_endpoint": ISSUER + "/token",
                    "jwks_uri": ISSUER + "/jwks.json",
                },
            )
        if request.url.path == "/jwks.json":
            return httpx.Response(200, json={"keys": [self.jwk]})
        assert request.url.path == "/token" and request.method == "POST"
        assert (
            request.headers["Authorization"]
            == "Basic " + base64.b64encode(b"report-system:client-secret").decode()
        )
        body = parse_qs(request.content.decode())
        params, overrides = self.codes.pop(body["code"][0])
        assert body["redirect_uri"] == [CALLBACK]
        assert body["grant_type"] == ["authorization_code"]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"][0].encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        assert params["code_challenge"] == [challenge]
        now = int(datetime.now(timezone.utc).timestamp())
        claims = {
            "iss": ISSUER,
            "sub": "person-1",
            "aud": "report-system",
            "iat": now,
            "exp": now + 300,
            "nonce": params["nonce"][0],
            **overrides,
        }
        return httpx.Response(
            200,
            json={"id_token": jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-key"})},
        )


@pytest.fixture
def sso(site: Site, signing_key):
    worker = site.account("welder")
    cfg = replace(
        site.settings,
        sso_enabled=True,
        sso_issuer=ISSUER,
        sso_client_id="report-system",
        sso_client_secret="client-secret",
        sso_redirect_uri=CALLBACK,
        sso_account_bindings_json=json.dumps([{"sub": "person-1", "user_id": worker["user_id"]}]),
    )
    provider = Provider(signing_key)
    service = SsoService(
        cfg,
        SsoRequestRepository(site.db),
        UserRepository(site.db),
        transport=httpx.MockTransport(provider.request),
    )

    def authorize(return_to="/worker/tasks", **claims):
        login = service.begin(return_to, None)
        params = parse_qs(urlsplit(provider.callback(login.url, **claims)).query)
        return dict(
            state=params["state"][0],
            code=params["code"][0],
            browser=login.browser,
            error="",
            worker_auth=WorkerAuthService(cfg),
            session_hours=8,
        )

    return service, authorize, worker


def test_callback_opens_one_session_for_the_bound_worker_and_cannot_be_replayed(site: Site, sso):
    service, authorize, worker = sso
    flow = authorize("/worker/tasks?day=2026-11-09")
    session = service.finish(**flow)
    assert session.return_to == "/worker/tasks?day=2026-11-09"
    user = SessionRepository(site.db).user_for_session(
        session.token, now=datetime.now(SHANGHAI).isoformat()
    )
    assert (user["user_id"], user["role"]) == (worker["user_id"], "worker")
    with pytest.raises(SsoError) as replay:
        service.finish(**flow)
    assert replay.value.code == "state"


@pytest.mark.parametrize(
    "claims,reason",
    [
        pytest.param({"sub": "new-account"}, "account", id="unbound-subject"),
        pytest.param({"aud": "other-system"}, "token", id="different-client"),
        pytest.param({"nonce": "unrelated"}, "token", id="other-login"),
        pytest.param({"exp": 1}, "token", id="expired-token"),
    ],
)
def test_rejected_identity_does_not_create_an_account_and_consumes_the_login(
    site: Site, sso, claims, reason
):
    service, authorize, worker = sso
    flow = authorize(**claims)
    with pytest.raises(SsoError) as rejected:
        service.finish(**flow)
    assert rejected.value.code == reason
    assert [u["user_id"] for u in UserRepository(site.db).list_users()] == [worker["user_id"]]
    with pytest.raises(SsoError) as replay:
        service.finish(**flow)
    assert replay.value.code == "state"


@pytest.mark.parametrize("target", ["//other.invalid", "/%2Fother.invalid", "/api/v1/auth/logout"])
def test_login_return_cannot_leave_site_or_invoke_an_api(sso, target):
    service, authorize, _ = sso
    assert service.finish(**authorize(target)).return_to == "/"
