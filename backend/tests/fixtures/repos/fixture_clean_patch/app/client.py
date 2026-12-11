from __future__ import annotations

import requests


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "fixture-clean-patch/0.1"})
    return session
