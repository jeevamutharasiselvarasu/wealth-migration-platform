import asyncio

import httpx

import ui.app as app_module


def _get(path, sid="s10-validator", role="Validation Specialist"):
    app_module.session_mgr.active_sessions[sid] = {"email": "v@example.invalid", "name": "Val", "role": role}

    async def go():
        transport = httpx.ASGITransport(app=app_module.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", cookies={"session_id": sid}) as client:
            return await client.get(path)
    return asyncio.run(go())


def test_stage_10_is_two_parts_staged_validation_first_and_live_promotion_second():
    staged = _get("/validation-rules").text  # the default part
    assert 'data-testid="stage10-tabs"' in staged and 'aria-current="page"' in staged.split('data-testid="tab-staged"')[0].rsplit("<a", 1)[1] + "aria-current=\"page\""
    for present in ('id="validation-rules"', 'data-testid="target-validation"', 'id="validation-scenarios"'):
        assert present in staged
    assert 'id="promotion"' not in staged and 'data-testid="live-validation"' not in staged  # nothing of the live part on the staged page
    live = _get("/validation-rules?part=live").text
    assert 'id="promotion"' in live and "Live promotion and validation" in live
    for absent in ('id="validation-rules"', 'data-testid="target-validation"', 'id="validation-scenarios"'):
        assert absent not in live  # and nothing of the staged part on the live page
    assert 'href="/validation-rules?part=staged"' in live and 'href="/validation-rules?part=live"' in staged
    assert 'id="promotion"' not in _get("/validation-rules?part=anything").text  # an unknown part is the staged one


def test_promotion_and_live_validation_redirects_land_on_the_live_part():
    r = app_module._dp_redirect("/validation-rules", "notice", "Promotion started")
    assert r.headers["location"] == "/validation-rules?notice=Promotion+started&part=live#promotion"
    assert "part=" not in app_module._dp_redirect("/execution", "notice", "x").headers["location"]
