"""Checks that a request really comes from Amazon's Alexa service, for our skill.

Follows Amazon's rules for skills hosted as a web service:
- the signing certificate URL is https://s3.amazonaws.com:443/echo.api/...
- the certificate is current, chains to a trusted root and names echo-api.amazon.com
- the Signature-256 header is a valid SHA-256 RSA signature of the raw body
- the request timestamp is within 150 seconds
- the request is for our skill ID
"""

from __future__ import annotations

import base64
import binascii
import logging
import posixpath
import time
import warnings
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import aiohttp
import certifi
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.x509.verification import PolicyBuilder, Store
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import MAX_TIMESTAMP_SKEW

_LOGGER = logging.getLogger(__name__)

ECHO_DNS_NAME = "echo-api.amazon.com"
CERT_CACHE_SECONDS = 3600


class VerificationError(Exception):
    """The request failed a check; the message says which."""


def _check_cert_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise VerificationError("certificate URL is not https")
    if (parsed.hostname or "").lower() != "s3.amazonaws.com":
        raise VerificationError("certificate URL host is not s3.amazonaws.com")
    if parsed.port not in (None, 443):
        raise VerificationError("certificate URL port is not 443")
    path = posixpath.normpath(parsed.path)
    if not path.startswith("/echo.api/"):
        raise VerificationError("certificate URL path is not under /echo.api/")


def _load_roots() -> Store:
    with open(certifi.where(), "rb") as fh, warnings.catch_warnings():
        # A few old roots in the bundle have non-positive serials; harmless here.
        warnings.simplefilter("ignore")
        return Store(x509.load_pem_x509_certificates(fh.read()))


def _verify_chain(pem: bytes, roots: Store) -> x509.Certificate:
    certs = x509.load_pem_x509_certificates(pem)
    if not certs:
        raise VerificationError("no certificate in the chain")
    leaf, intermediates = certs[0], certs[1:]
    verifier = (
        PolicyBuilder()
        .store(roots)
        .time(datetime.now(timezone.utc))
        .build_server_verifier(x509.DNSName(ECHO_DNS_NAME))
    )
    try:
        verifier.verify(leaf, intermediates)
    except Exception as err:  # cryptography raises VerificationError of its own
        raise VerificationError(f"certificate chain rejected: {err}") from err
    return leaf


class AlexaVerifier:
    """Verifies requests; caches Amazon's certificate between requests."""

    def __init__(self, hass: HomeAssistant, skill_id: str) -> None:
        self._hass = hass
        self._skill_id = skill_id
        self._roots: Store | None = None
        self._cache: dict[str, tuple[float, x509.Certificate]] = {}

    async def _leaf_for(self, url: str) -> x509.Certificate:
        cached = self._cache.get(url)
        now = time.monotonic()
        if cached and now - cached[0] < CERT_CACHE_SECONDS:
            leaf = cached[1]
            if leaf.not_valid_after_utc > datetime.now(timezone.utc):
                return leaf
        if self._roots is None:
            self._roots = await self._hass.async_add_executor_job(_load_roots)
        session = async_get_clientsession(self._hass)
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as resp:
            if resp.status != 200:
                raise VerificationError(f"certificate download failed ({resp.status})")
            pem = await resp.read()
        leaf = await self._hass.async_add_executor_job(_verify_chain, pem, self._roots)
        self._cache = {url: (now, leaf)}
        return leaf

    async def verify(
        self, headers: Any, body: bytes, payload: dict[str, Any]
    ) -> None:
        """Raise VerificationError unless the request passes every check."""
        cert_url = headers.get("SignatureCertChainUrl") or ""
        signature = headers.get("Signature-256") or ""
        if not cert_url or not signature:
            raise VerificationError("missing signature headers")
        _check_cert_url(cert_url)

        leaf = await self._leaf_for(cert_url)
        try:
            sig = base64.b64decode(signature)
        except (binascii.Error, ValueError) as err:
            raise VerificationError("signature is not base64") from err
        try:
            leaf.public_key().verify(sig, body, padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature as err:
            raise VerificationError("signature does not match the body") from err

        stamp = (payload.get("request") or {}).get("timestamp") or ""
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError as err:
            raise VerificationError("bad timestamp") from err
        if abs((datetime.now(timezone.utc) - when).total_seconds()) > MAX_TIMESTAMP_SKEW:
            raise VerificationError("timestamp too old or in the future")

        system = (payload.get("context") or {}).get("System") or {}
        app_id = (system.get("application") or {}).get("applicationId") or (
            ((payload.get("session") or {}).get("application") or {}).get("applicationId")
        )
        if app_id != self._skill_id:
            raise VerificationError("request is for a different skill")
