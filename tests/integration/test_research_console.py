"""The research console is served by the API and only calls registered GET routes."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from apps.api.main import RESEARCH_CONSOLE_DIR, app
from libraries.config import get_settings

client = TestClient(app)


def _console_endpoints() -> dict[str, str]:
    source = (RESEARCH_CONSOLE_DIR / "console.js").read_text(encoding="utf-8")
    block = re.search(r"const CONSOLE_ENDPOINTS = \{(?P<body>.*?)\};", source, re.DOTALL)
    assert block is not None, "console.js must declare CONSOLE_ENDPOINTS"
    return dict(re.findall(r'(\w+):\s*"([^"]+)"', block.group("body")))


def test_console_is_served_with_assets() -> None:
    redirect = client.get("/console", follow_redirects=False)
    index = client.get("/console/")
    stylesheet = client.get("/console/console.css")
    script = client.get("/console/console.js")
    font = client.get("/console/fonts/IBMPlexMono-Regular.woff2")

    assert redirect.status_code in {307, 308}
    assert redirect.headers["location"] == "/console/"
    assert index.status_code == 200
    assert "Signal eligibility gate" in index.text
    assert stylesheet.status_code == 200
    assert "--nta-accent" in stylesheet.text
    assert script.status_code == 200
    assert font.status_code == 200
    assert (RESEARCH_CONSOLE_DIR / "fonts" / "OFL.txt").exists()


def test_console_only_calls_registered_get_routes() -> None:
    get_routes = {
        route.path
        for route in app.routes
        if isinstance(route, APIRoute) and "GET" in route.methods
    }
    endpoints = _console_endpoints()

    assert endpoints, "console.js declares no endpoints"
    assert set(endpoints.values()) <= get_routes
    assert "/portfolio/signal-eligibility" in endpoints.values()


def test_console_source_makes_no_write_calls() -> None:
    source = (RESEARCH_CONSOLE_DIR / "console.js").read_text(encoding="utf-8")

    assert not re.search(r"method:\s*\"(POST|PUT|PATCH|DELETE)\"", source)
    assert "XMLHttpRequest" not in source
    assert source.count("fetch(") == 1


def test_artifact_inventory_counts_stages_in_pipeline_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "artifacts"
    (root / "signal_generation" / "signals").mkdir(parents=True)
    (root / "signal_generation" / "signals" / "sig_a.json").write_text("{}", encoding="utf-8")
    (root / "signal_generation" / "signals" / "sig_b.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("ARTIFACT_ROOT", str(root))
    get_settings.cache_clear()
    try:
        response = client.get("/system/artifact-inventory")
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    stages = response.json()["data"]["stages"]
    assert [stage["stage"] for stage in stages] == [
        "sources",
        "evidence",
        "hypotheses",
        "features",
        "signals",
        "eligibility",
        "proposals",
        "reviews",
        "paper_trades",
    ]
    counts = {stage["stage"]: stage["artifact_count"] for stage in stages}
    assert counts["signals"] == 2
    assert counts["eligibility"] == 0
