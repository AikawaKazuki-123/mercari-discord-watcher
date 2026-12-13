from __future__ import annotations

import requests

FX_ENDPOINT = "https://open.er-api.com/v6/latest/JPY"


def get_jpy_to_twd_rate(fallback_rate: float = 0.215, timeout: int = 8) -> tuple[float, bool]:
    """Fetch live JPY -> TWD rate, falling back safely to config value on error."""
    try:
        resp = requests.get(FX_ENDPOINT, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            rate = data.get("rates", {}).get("TWD")
            if isinstance(rate, (int, float)) and 0.05 < float(rate) < 1.0:
                return float(rate), True
    except (requests.RequestException, ValueError, TypeError):
        pass
    return float(fallback_rate), False
