"""
Clerk JWT Token Verification Module

Handles verification of Clerk-issued JWT tokens for API authentication.
Fetches Clerk's JWKS (JSON Web Key Set) and validates tokens using RS256.

Ported from Court Vision's backend/core/clerk_auth.py.
"""

import jwt
import requests
from functools import lru_cache
from fastapi import HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from sqlmate.backend.utils.constants import CLERK_JWKS_URL

security = HTTPBearer()

# For a route that also answers signed-out callers: it passes the credentials on
# to verify_clerk_token when what they ask for needs a user.
optional_security = HTTPBearer(auto_error=False)


@lru_cache(maxsize=1)
def get_clerk_jwks() -> dict:
    """Fetch and cache Clerk's JWKS public keys."""
    if not CLERK_JWKS_URL:
        raise HTTPException(
            status_code=500,
            detail="CLERK_JWKS_URL environment variable not configured"
        )

    try:
        response = requests.get(CLERK_JWKS_URL, timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        print(f"Failed to fetch Clerk JWKS: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to fetch authentication keys"
        )


def get_public_key_for_token(token: str):
    """Get the RSA public key matching the token's 'kid' header."""
    jwks = get_clerk_jwks()

    try:   
        unverified_header = jwt.get_unverified_header(token)
    except jwt.exceptions.DecodeError as e:
        print(f"Failed to decode token header: {e}")
        raise HTTPException(status_code=401, detail="Invalid token format")

    kid = unverified_header.get('kid')
    if not kid:
        raise HTTPException(status_code=401, detail="Token missing key ID")

    for key in jwks.get('keys', []):
        if key.get('kid') == kid:
            return jwt.algorithms.RSAAlgorithm.from_jwk(key)

    # Key not found - clear cache and retry once (handles key rotation)
    get_clerk_jwks.cache_clear()
    jwks = get_clerk_jwks()

    for key in jwks.get('keys', []):
        if key.get('kid') == kid:
            return jwt.algorithms.RSAAlgorithm.from_jwk(key)

    raise HTTPException(status_code=401, detail="Unable to find appropriate signing key")


def verify_clerk_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """
    Verify a Clerk JWT token and return the payload.

    Use as a FastAPI dependency:
        @router.get('/protected')
        def protected_route(current_user: dict = Depends(verify_clerk_token)):
            ...

    Returns dict with 'clerk_user_id'.
    """
    token = credentials.credentials

    try:
        public_key = get_public_key_for_token(token)

        payload = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            options={
                "verify_aud": False,
                "verify_iss": False,
            }
        )

        return {"clerk_user_id": payload.get("sub")}

    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidTokenError as e:
        print(f"Token validation error: {e}")
        raise HTTPException(status_code=401, detail="Invalid token")
    except HTTPException:
        raise
    except Exception as e:
        print(f"Unexpected authentication error: {e}")
        raise HTTPException(status_code=401, detail="Authentication failed")
