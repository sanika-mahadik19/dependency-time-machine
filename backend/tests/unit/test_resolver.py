from __future__ import annotations

from app.analyzers.manifest_parser import ParsedRequirement
from app.analyzers.resolver import parse_pip_report_json, resolve_requirements


def test_parse_pip_report_json() -> None:
    direct = [
        ParsedRequirement(name="requests", specifier="==2.31.0"),
    ]
    report = {
        "install": [
            {
                "metadata": {
                    "name": "requests",
                    "version": "2.31.0",
                    "requires_dist": ["urllib3 (<3,>=1.21.1)", "certifi (>=2017.4.17)"],
                }
            },
            {
                "metadata": {
                    "name": "urllib3",
                    "version": "2.2.1",
                    "requires_dist": [],
                }
            },
            {
                "metadata": {
                    "name": "certifi",
                    "version": "2024.7.4",
                    "requires_dist": [],
                }
            },
        ]
    }
    res = parse_pip_report_json(report, direct)
    assert res.success is True
    assert res.packages["requests"].is_direct is True
    assert res.packages["urllib3"].is_direct is False
    assert ("requests", "urllib3", "<3,>=1.21.1") in res.edges
    assert (None, "requests", "==2.31.0") in res.edges


def test_offline_direct_fallback() -> None:
    reqs = [ParsedRequirement(name="pydantic", specifier="==1.10.15")]
    res = resolve_requirements(reqs, allow_network=False)
    assert res.success is False
    assert res.packages["pydantic"].version == "1.10.15"
    assert res.packages["pydantic"].source == "manifest_only"
