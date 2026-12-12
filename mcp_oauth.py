"""OAuth discovery and Auth0 access-token validation for DealerOS MCP."""
from dataclasses import dataclass
from functools import lru_cache
import os
from urllib.parse import urlsplit, urlunsplit

import jwt
from jwt import PyJWKClient
from starlette.concurrency import run_in_threadpool

READ_SCOPE = "dealeros:read"
WRITE_SCOPE = "dealeros:write"
SCOPES = (READ_SCOPE, WRITE_SCOPE)
METADATA_PATH = "/.well-known/oauth-protected-resource"


def scope_for(write: bool) -> str:
    return WRITE_SCOPE if write else READ_SCOPE


def https_url(value: str):
    url = urlsplit(value)
    if (
        url.scheme != "https" or not url.hostname or url.username is not None
        or url.password is not None or url.query or url.fragment
    ):
        raise ValueError("DealerOS OAuth URLs must be HTTPS without credentials, query or fragment")
    return url


@dataclass(frozen=True)
class MCPOAuth:
    issuer: str
    resource: str
    allowed_subjects: frozenset[str]
    jwks: PyJWKClient

    @classmethod
    def from_env(cls):
        issuer = os.getenv("AUTH0_ISSUER", "").strip()
        if not issuer:
            return None
        issuer_url = https_url(issuer)
        resource = os.getenv("AUTH0_AUDIENCE", "").strip()
        if issuer_url.path != "/" or https_url(resource).path != "/mcp":
            raise ValueError("DealerOS requires the canonical Auth0 issuer and /mcp resource URL")
        if os.getenv("AUTH0_ALGORITHMS", "RS256") != "RS256":
            raise ValueError("DealerOS Auth0 signing algorithm must be RS256")
        domain = os.getenv("AUTH0_DOMAIN", "").strip()
        if domain and issuer_url.netloc != domain:
            raise ValueError("AUTH0_DOMAIN and AUTH0_ISSUER must identify the same tenant")

        subjects = frozenset(os.getenv("AUTH0_ALLOWED_SUBJECTS", "").split())
        return cls(issuer, resource, subjects, PyJWKClient(issuer + ".well-known/jwks.json", timeout=5))

    @property
    def metadata(self):
        return {
            "resource": self.resource,
            "authorization_servers": [self.issuer],
            "scopes_supported": list(SCOPES),
            "bearer_methods_supported": ["header"],
        }

    @property
    def challenge(self):
        url = urlsplit(self.resource)
        metadata_url = urlunsplit((url.scheme, url.netloc, METADATA_PATH + url.path, "", ""))
        return f'Bearer resource_metadata="{metadata_url}"'

    async def authenticate(self, token: str):
        try:
            # Parse only the untrusted header before contacting the configured JWKS endpoint.
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
                return None
            key = await run_in_threadpool(self.jwks.get_signing_key_from_jwt, token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=self.resource,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.InvalidTokenError:
            return None
        except jwt.PyJWKClientError:
            return None
        scope = claims.get("scope")
        if claims["sub"] in self.allowed_subjects and "cnf" not in claims and isinstance(scope, str):
            return frozenset(scope.split())
        return None


@lru_cache(maxsize=1)
def oauth_config():
    return MCPOAuth.from_env()
