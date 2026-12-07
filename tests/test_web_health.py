from __future__ import annotations

import pytest
from web.app import health


@pytest.mark.asyncio
async def test_web_health_endpoint():
    res = await health()
    assert res["status"] == "ok"
    assert res["active_phase"] == 2
    assert res["dragons_loaded"] == 84
    assert res["elements_loaded"] == 12
