"""Bounded RFC 7662 introspection for pre-enrolled opaque pilot credentials."""
import base64
from dataclasses import replace
import http.client
import json
import ssl
from urllib.parse import quote_plus, urlencode, urlsplit

from .store import ProtocolError, token, uint


class Introspector:
    def __init__(self, *, url, issuer, audience, client_id, client_secret, ca_file=None):
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment):
            raise ValueError("introspection requires one trusted HTTPS endpoint")
        if not all(isinstance(v, str) and v for v in (issuer, client_id, client_secret)):
            raise ValueError("missing identity policy")
        self.endpoint = (parsed.hostname, parsed.port or 443, parsed.path or "/")
        self.context = ssl.create_default_context(cafile=ca_file)
        self.issuer, self.audience = issuer, token(audience)
        client = quote_plus(client_id) + ":" + quote_plus(client_secret)
        self.authorization = "Basic " + base64.b64encode(client.encode()).decode()
        self.binding = [url, issuer, self.audience, client_id]

    def resolve(self, principal, now):
        host, port, path = self.endpoint
        conn = http.client.HTTPSConnection(host, port, timeout=2, context=self.context)
        try:
            conn.request("POST", path, urlencode({"token": principal.secret}), headers={
                "Authorization": self.authorization, "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            })
            res = conn.getresponse()
            if res.status != 200 or res.getheader("Content-Type", "").split(";")[0] != "application/json":
                raise ProtocolError("identity_unavailable")
            raw = res.read(16385)
            if len(raw) > 16384:
                raise ProtocolError("identity_unavailable")
            def unique(pairs):
                values = dict(pairs)
                if len(values) != len(pairs):
                    raise ValueError("duplicate key")
                return values
            claims = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
        except ProtocolError:
            raise
        except (OSError, http.client.HTTPException, ValueError, RecursionError) as err:
            raise ProtocolError("identity_unavailable") from err
        finally:
            conn.close()
        if not isinstance(claims, dict) or claims.get("active") is not True:
            raise ProtocolError("unauthenticated")
        aud = claims.get("aud")
        audiences = [aud] if isinstance(aud, str) else aud
        if (claims.get("iss") != self.issuer or claims.get("sub") != principal.name
                or not isinstance(audiences, list) or self.audience not in audiences
                or type(claims.get("exp")) is not int or not 0 < claims["exp"] <= (2**53-1)//1000
                or type(claims.get("nbf", 0)) is not int or claims.get("nbf", 0)*1000 > now
                or not isinstance(claims.get("scope"), str)):
            raise ProtocolError("unauthenticated")
        scopes = set(claims["scope"].split())
        if "whp." + principal.role not in scopes:
            raise ProtocolError("forbidden")
        allowed = frozenset(s for s in principal.sources if "whp.source." + s in scopes)
        if not allowed:
            raise ProtocolError("forbidden")
        # Limit a decision's lifetime through the storage admission point.
        expires = min(uint(now) + 2000, claims["exp"]*1000, principal.expires_ms)
        if expires <= now:
            raise ProtocolError("unauthenticated")
        return replace(principal, sources=allowed, expires_ms=expires)
