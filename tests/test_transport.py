"""Fixture-only transport verification. No printer or internet connection is used."""
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from printpulse import adapters
from printpulse.adapters import DeviceInfo, StockLAN
from printpulse.backup import backup
from printpulse.normalize import normalise
from printpulse.storage import Store

@pytest.mark.asyncio
async def test_stock_subscription_report_and_cleanup(monkeypatch):
    host = "192.168.8.77"
    unit = {"host":host, "identity":"test-identity", "poll":5}
    doc = {"modelId":"20025", "ctrlType":"lan", "ctrlInfoUrl":f"http://{host}:18910/ctrl", "token":"f"*32}
    monkeypatch.setattr(adapters, "identify", AsyncMock(return_value=(
        DeviceInfo(host, "Kobra S1", "lan", unit["identity"], .2), doc)))
    monkeypatch.setattr(adapters, "read_json", AsyncMock(return_value={}))
    monkeypatch.setattr(adapters, "parse_control_response", lambda *_: SimpleNamespace(
        scheme="mqtts", host=host, port=9883, device_id="fixture", username="fixture", password="fixture"))
    async def messages():
        payload = json.dumps({"type":"tempature","data":{"curr_nozzle_temp":23.5}}).encode()
        yield SimpleNamespace(retain=True, payload=payload)
        yield SimpleNamespace(retain=False, payload=b"invalid JSON")
        yield SimpleNamespace(retain=False, payload=payload)
    transport = SimpleNamespace(subscribe=AsyncMock(), publish=AsyncMock(), messages=messages())
    closed = []
    @asynccontextmanager
    async def broker(*args, **kw):
        assert args==(host,9883)
        assert kw["tls_context"] and kw["max_queued_incoming_messages"]
        try:
            yield transport
        finally:
            closed.append(True)
    monkeypatch.setattr(adapters.aiomqtt,"Client",broker)
    stream = StockLAN().packets(unit)
    message = await anext(stream)
    await stream.aclose()
    assert closed
    transport.subscribe.assert_awaited_once_with("anycubic/anycubicCloud/v1/printer/public/20025/fixture/#")
    assert transport.publish.await_count==5
    assert normalise(message).values["nozzle"]==(23.5,"°C","observed")

def test_online_backup(tmp_path):
    path=tmp_path/"telemetry.sqlite3"
    store=Store(path)
    d=store.register("a","Fixture","demo",None,5,1)
    store.append(d["id"],normalise({"type":"tempature","data":{"curr_hotbed_temp":60}}),time.time())
    copy=backup(path,tmp_path/"backups")
    restored=Store(copy)
    assert restored.view(d,"receiving")["metrics"]["bed"]["value"]==60
    restored.engine.dispose()
    store.engine.dispose()
