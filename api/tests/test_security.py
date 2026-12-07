from fastapi import APIRouter, Depends

from loansight_api.security import require_api_key


def _client_with_probe(client):
    router = APIRouter(dependencies=[Depends(require_api_key)])

    @router.get("/_probe")
    def probe():
        return {"ok": True}

    client.app.include_router(router)
    return client


def test_missing_key_is_rejected(client):
    assert _client_with_probe(client).get("/_probe").status_code == 401


def test_wrong_key_is_rejected(client):
    assert _client_with_probe(client).get("/_probe", headers={"X-API-Key": "nope"}).status_code == 401


def test_right_key_is_accepted(client, api_key):
    assert _client_with_probe(client).get("/_probe", headers={"X-API-Key": api_key}).status_code == 200
