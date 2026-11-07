"""Google OIDC 순수 부분 — id_token 클레임 검증·오픈 리디렉트 방지·PKCE."""
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.core import oidc

CID = "client-123.apps.googleusercontent.com"
NOW = 1_800_000_000


def _token(**over) -> str:
    claims = {"iss": "https://accounts.google.com", "aud": CID, "exp": NOW + 600, "nonce": "n1",
              "sub": "g-1", "email": "Me@Example.com", "email_verified": True, "name": "Me"}
    claims.update(over)
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.sig"


def test_valid_token_gives_identity_with_lowercased_email():
    ident = oidc.verify_id_token(_token(), client_id=CID, nonce="n1", now=NOW)
    assert ident == oidc.GoogleIdentity("g-1", "me@example.com", "Me")


@pytest.mark.parametrize("over", [
    {"iss": "https://evil.example"},
    {"aud": "other-client"},
    {"exp": NOW - 3600},
    {"nonce": "other"},
    {"email_verified": False},
    {"sub": ""},
])
def test_rejects_bad_claims(over):
    with pytest.raises(oidc.OIDCError):
        oidc.verify_id_token(_token(**over), client_id=CID, nonce="n1", now=NOW)


def test_rejects_malformed_token():
    with pytest.raises(oidc.OIDCError):
        oidc.verify_id_token("not-a-jwt", client_id=CID, nonce="n1", now=NOW)


@pytest.mark.parametrize("path,expected", [
    ("/graph?node=1", "/graph?node=1"), (None, "/"), ("", "/"),
    ("https://evil.com", "/"), ("//evil.com", "/"), ("/\\evil.com", "/"),
])
def test_safe_next_only_allows_relative_paths(path, expected):
    assert oidc.safe_next(path) == expected


def test_authorize_url_carries_state_nonce_and_s256_challenge():
    flow = oidc.new_flow("/review")
    q = parse_qs(urlparse(oidc.authorize_url(flow, CID, "http://localhost:8000/cb")).query)
    assert q["state"] == [flow.state] and q["nonce"] == [flow.nonce]
    assert q["code_challenge_method"] == ["S256"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [digest]
    assert "client_secret" not in q
