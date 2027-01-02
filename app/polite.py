"""Polite HTTP: one request at a time per site, with a gap, and a pause when a site asks us to slow down.

Our fetchers run several threads at once. Without this, one source could get 6–8 requests within a second, and
sites answered with 429 «too many requests» or a 403 block, so their jobs were lost for the whole run. Every
client made here shares one process-wide gate per host: different sites still load in parallel, but each site
sees at most one request per GAP seconds. A 429/503 makes that host wait (Retry-After when given) and the request
is tried again, up to twice.
"""
from __future__ import annotations

import os
import ssl
import threading
import time
from urllib.parse import urlsplit

import httpx

GAP = 0.4                      # seconds between two requests to the same site (blocks came at ~25 a second)
FAST_HOSTS = {                 # large services that serve many sites: a shorter gap is still gentle for them
    "docs.google.com": 0.2, "forms.gle": 0.2, "t.me": 1.2,
    "gulfsands.com": 10.0,     # its robots.txt asks for ten seconds
}
MAX_RETRIES = 2
MAX_PAUSE = 30.0

_lock = threading.Lock()
_hosts: dict[str, list] = {}   # host → [lock, next allowed time]


def _gate(host: str) -> list:
    with _lock:
        g = _hosts.get(host)
        if g is None:
            g = _hosts[host] = [threading.Lock(), 0.0]
        return g


def _gap(host: str) -> float:
    return FAST_HOSTS.get(host, GAP)


def _retry_after(resp: httpx.Response, attempt: int) -> float:
    raw = resp.headers.get("retry-after", "")
    try:
        wait = float(raw)
    except ValueError:
        wait = 5.0 * attempt
    return max(1.0, min(wait, MAX_PAUSE))


def wait_turn(host: str, sleep=time.sleep, clock=time.monotonic) -> None:
    """Block until this host may be asked again, and book the next slot."""
    g = _gate(host)
    with g[0]:
        now = clock()
        if g[1] > now:
            sleep(g[1] - now)
            now = clock()
        g[1] = now + _gap(host)


def pause(host: str, seconds: float, clock=time.monotonic) -> None:
    """The site asked us to slow down: nobody asks it again for `seconds`."""
    g = _gate(host)
    with g[0]:
        g[1] = max(g[1], clock() + seconds)


class PoliteTransport(httpx.HTTPTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        attempt = 0
        while True:
            wait_turn(host)
            resp = super().handle_request(request)
            if resp.status_code not in (429, 503) or attempt >= MAX_RETRIES:
                return resp
            attempt += 1
            pause(host, _retry_after(resp, attempt))
            resp.close()


def _env_proxy() -> str | None:
    return os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or os.environ.get("ALL_PROXY") or None


def _env_verify(verify):
    """Like httpx with trust_env: a custom CA bundle from SSL_CERT_FILE / REQUESTS_CA_BUNDLE is honoured."""
    if verify is True:
        bundle = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        if bundle and os.path.exists(bundle):
            return ssl.create_default_context(cafile=bundle)
    return verify


class Client(httpx.Client):
    """httpx.Client with the per-site gate. Same arguments as httpx.Client; proxy and CA settings from the
    environment are kept (a custom transport would otherwise ignore them)."""

    def __init__(self, *args, verify=True, **kw):
        kw.pop("transport", None)
        v = _env_verify(verify)
        transport = PoliteTransport(verify=v, retries=0, proxy=_env_proxy())
        super().__init__(*args, transport=transport, verify=v, **kw)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()
