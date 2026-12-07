"""Local issuer JWT validation. No public token issuance or implicit roles."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import jwt


class AuthenticationError(Exception):
    pass


@dataclass(frozen=True)
class JWTConfig:
    key: bytes = field(repr=False)
    issuer: str
    audience: str
    max_ttl_seconds: int = 900

    def __post_init__(self):
        if not isinstance(self.key, bytes) or len(self.key) < 32:
            raise ValueError("JWT requires at least 32 bytes of secret key material")
        if not self.issuer.strip() or not self.audience.strip() or not 1 <= self.max_ttl_seconds <= 3600:
            raise ValueError("invalid JWT configuration")


def authenticate(token: str, config: JWTConfig) -> str:
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise AuthenticationError("invalid bearer token")
    try:
        claims = jwt.decode(token, config.key, algorithms=["HS256"], issuer=config.issuer,
                            audience=config.audience, options={"require":["exp","iat","nbf","iss","aud","sub"],
                            "strict_aud": True})
        for field in ("exp","iat","nbf"):
            if type(claims[field]) is not int:
                raise ValueError("timestamps must be integers")
        if not claims["iat"] <= claims["nbf"] < claims["exp"]:
            raise ValueError("invalid token lifetime")
        if claims["exp"] - claims["iat"] > config.max_ttl_seconds:
            raise ValueError("token lifetime exceeds policy")
        subject = claims["sub"]
        if not isinstance(subject,str) or not subject.strip() or len(subject) > 255:
            raise ValueError("invalid subject")
        return subject
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise AuthenticationError("invalid bearer token") from None
