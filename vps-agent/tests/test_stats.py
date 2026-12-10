from __future__ import annotations

from app.stats import parse_xray_stats_json


def test_parse_xray_stats_json() -> None:
    raw = """
    {
      "stat": [
        {"name": "user>>>igor-test@vpspanel.local>>>traffic>>>uplink", "value": 24032164},
        {"name": "user>>>igor-test@vpspanel.local>>>traffic>>>downlink", "value": 521858684},
        {"name": "inbound>>>vless-vision-in>>>traffic>>>downlink", "value": 999}
      ]
    }
    """
    parsed = parse_xray_stats_json(raw)
    assert parsed == {"igor-test": (24032164, 521858684)}
