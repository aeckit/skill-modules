from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
from typing import Any, Callable, Dict, Optional
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

USGS_ASCE7_22_URL = "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate"

USGS_VALID_SITE_CLASSES = {
    "DEFAULT": "Default",
    "A": "A",
    "B": "B",
    "BC": "BC",
    "C": "C",
    "CD": "CD",
    "D": "D",
    "DE": "DE",
    "E": "E",
}

UsgsFetcher = Callable[[float, float, str, str, str], Optional[Dict[str, Any]]]


def build_ssl_context() -> ssl.SSLContext:
    """Build an SSL context combining system/SSL_CERT_FILE CAs with certifi's root bundle."""
    ctx = ssl.create_default_context()
    try:
        import certifi  # type: ignore[import-untyped]

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


def _optional_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_usgs_asce7_22_url(
    lat: float,
    lon: float,
    risk_category: str = "II",
    site_class: str = "DEFAULT",
    title: str = "Project",
) -> str:
    """Build a USGS ASCE 7-22 Building Codes Web Service request URL."""
    sc_key = str(site_class).strip().upper()
    usgs_sc = USGS_VALID_SITE_CLASSES.get(sc_key, "Default")
    params = {
        "latitude": f"{float(lat):.6f}",
        "longitude": f"{float(lon):.6f}",
        "riskCategory": str(risk_category).strip().upper(),
        "siteClass": usgs_sc,
        "title": title or "Project",
    }
    return f"{USGS_ASCE7_22_URL}?{urlencode(params)}"


def parse_usgs_asce7_22_payload(
    payload: Dict[str, Any],
    request_url: str = "",
) -> Optional[Dict[str, Any]]:
    """Parse a USGS ASCE 7-22 JSON payload into normalized seismic design parameters."""
    if not isinstance(payload, dict):
        return None

    req_meta = payload.get("request") or {}
    if req_meta.get("status") not in (None, "success"):
        return None

    data = (payload.get("response") or {}).get("data")
    if not isinstance(data, dict):
        return None

    s_ds = _optional_float(data.get("sds"))
    s_d1 = _optional_float(data.get("sd1"))
    if s_ds is None or s_d1 is None:
        return None

    return {
        "s_s": _optional_float(data.get("ss")),
        "s_1": _optional_float(data.get("s1")),
        "s_ms": _optional_float(data.get("sms")),
        "s_m1": _optional_float(data.get("sm1")),
        "s_ds": s_ds,
        "s_d1": s_d1,
        "t_l_sec": _optional_float(data.get("tl")),
        "pga_m": _optional_float(data.get("pgam")),
        "t_s_sec": _optional_float(data.get("ts")),
        "t_0_sec": _optional_float(data.get("t0")),
        "usgs_sdc": data.get("sdc"),
        "request_url": req_meta.get("url") or request_url,
    }


def http_get_json(url: str, headers: Dict[str, str], timeout_s: float = 8.0) -> Optional[Any]:
    """
    Fetch and parse JSON from an HTTPS URL.

    Tries stdlib urllib first; if TLS fails due to legacy LibreSSL on macOS Python, falls back
    to system `curl` (which retains full OS-level TLS verification).
    """
    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=timeout_s, context=build_ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except URLError as exc:
        if not isinstance(getattr(exc, "reason", None), ssl.SSLError):
            return None
    except (TimeoutError, OSError, ValueError):
        return None

    curl_bin = shutil.which("curl")
    if not curl_bin:
        return None

    cmd = [curl_bin, "-fsSL", "--max-time", str(timeout_s)]
    for k, v in headers.items():
        cmd.extend(["-H", f"{k}: {v}"])
    cmd.append(url)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 2.0, check=False)
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        return json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def fetch_usgs_seismic_design(
    lat: float,
    lon: float,
    risk_category: str = "II",
    site_class: str = "DEFAULT",
    title: str = "Project",
    timeout_s: float = 8.0,
) -> Optional[Dict[str, Any]]:
    """
    Query the USGS ASCE 7-22 Building Codes Web Service for site seismic design parameters.

    Returns None gracefully if offline, disabled via AECKIT_DISABLE_USGS=1, unsupported site class,
    or if the remote service is unavailable.
    """
    if os.environ.get("AECKIT_DISABLE_USGS") == "1":
        return None

    sc_key = str(site_class).strip().upper()
    if sc_key not in USGS_VALID_SITE_CLASSES:
        return None

    url = build_usgs_asce7_22_url(
        lat=lat,
        lon=lon,
        risk_category=risk_category,
        site_class=sc_key,
        title=title,
    )
    headers = {
        "User-Agent": "aeckit-skill-modules/0.1.0",
        "Accept": "application/json",
    }

    payload = http_get_json(url, headers=headers, timeout_s=timeout_s)
    if not isinstance(payload, dict):
        return None
    return parse_usgs_asce7_22_payload(payload, request_url=url)
