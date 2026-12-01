"""Acquisition adapters. The only publisher accepts a fixed report query list."""
import asyncio
import hashlib
import ipaddress
import json
import math
import socket
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

import aiohttp
import aiomqtt
from anycubic_lan.client import build_query, command_topic, report_topic_filter
from anycubic_lan.handshake import control_url, parse_control_response, parse_discovery, random_did, random_nonce
from anycubic_lan.models import ReportKind
from .network import mac_identity

NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
QUERIES = (ReportKind.INFO, ReportKind.TEMPERATURE, ReportKind.FAN, ReportKind.MULTI_COLOR_BOX, ReportKind.PRINT)
MODEL_NAMES = {"20025": "Anycubic Kobra S1", "20030": "Anycubic Kobra X"}

class ConnectionIssue(Exception):
    """An operator-safe message with no raw device or transport strings."""


def private_host(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in NETWORKS):
        raise ValueError("Enter a private LAN IPv4 address.")
    return str(ip)


@dataclass
class DeviceInfo:
    host: str
    name: str
    mode: str
    identity: str
    latency_ms: float

    def public(self):
        return {k: getattr(self, k) for k in ("host", "name", "mode", "latency_ms")}


async def read_json(session, method, url):
    async with session.request(method, url, allow_redirects=False) as response:
        if response.status != 200:
            raise ConnectionIssue("The printer rejected the discovery or session request.")
        data = bytearray()
        async for chunk in response.content.iter_chunked(8192):
            data.extend(chunk)
            if len(data) > 65536:
                raise ConnectionIssue("The printer returned an oversized response.")
        doc = json.loads(data)
        if not isinstance(doc, dict):
            raise ConnectionIssue("The address returned an unrecognised printer response.")
        return doc


async def identify(session, host):
    host = private_host(host)
    start = time.monotonic()
    doc = await read_json(session, "GET", f"http://{host}:18910/info")
    model = str(doc.get("modelId"))
    mode = doc.get("ctrlType")
    if model not in MODEL_NAMES or mode not in ("lan", "cloud"):
        raise ConnectionIssue("The address did not identify a supported stock printer.")
    ident = doc.get("cn") or doc.get("usn")
    if not isinstance(ident, str) or not ident.strip():
        raise ConnectionIssue("The printer did not supply a stable identity.")
    digest = mac_identity(doc.get("usn")) or hashlib.sha256((model + "/" + ident.strip()).encode()).hexdigest()
    return DeviceInfo(host, MODEL_NAMES[model], mode, digest, round((time.monotonic()-start)*1000, 1)), doc


async def probe(host):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4), trust_env=False) as session:
            info, _ = await identify(session, host)
            return info
    except ConnectionIssue:
        raise
    except (ValueError, OSError, aiohttp.ClientError, TimeoutError) as exc:
        raise ConnectionIssue("No supported printer answered. Check its IP address and network mode.") from exc


def ssdp_candidates():
    """Only response sender addresses are candidates. Advertised URLs are ignored."""
    query = b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: ssdp:all\r\n\r\n'
    found = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.settimeout(.3)
        sock.sendto(query, ("239.255.255.250", 1900))
        end = time.monotonic() + 3
        while time.monotonic() < end and len(found) < 32:
            try:
                _, (ip, _) = sock.recvfrom(8192)
                found.add(private_host(ip))
            except (TimeoutError, ValueError):
                continue
    return sorted(found)


async def discover():
    try:
        candidates = await asyncio.to_thread(ssdp_candidates)
    except OSError:
        raise ConnectionIssue("Multicast discovery is unavailable on this interface. Enter the printer IP.")
    answers = await asyncio.gather(*(probe(ip) for ip in candidates), return_exceptions=True)
    return [x.public() for x in answers if isinstance(x, DeviceInfo)]


class Adapter(Protocol):
    def packets(self, device: dict) -> AsyncIterator[dict]: ...


async def request_reports(client, model, device_id):
    for kind in QUERIES:
        await client.publish(command_topic(model, device_id, kind), json.dumps(build_query(kind)), qos=0)


@asynccontextmanager
async def stock_session(device):
    host = private_host(device["host"])
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5), trust_env=False) as session:
        try:
            info, doc = await identify(session, host)
        except (OSError, TimeoutError, aiohttp.ClientError) as exc:
            raise ConnectionIssue("Stock LAN telemetry unavailable") from exc
        if info.identity != device["identity"]:
            raise ConnectionIssue("A different printer answered at the registered address.")
        if info.mode == "cloud":
            raise ConnectionIssue("Cloud mode · local MQTT is unavailable.")
        discovery = parse_discovery(doc)
        expected = f"http://{host}:18910/ctrl"
        if discovery.ctrl_info_url != expected:
            raise ConnectionIssue("The printer advertised an unexpected session endpoint.")
        url = control_url(discovery.token, expected, int(time.time()*1000), random_nonce(), random_did())
        credentials = parse_control_response(await read_json(session, "POST", url), discovery.token)
        if credentials.host != host or credentials.port != 9883 or credentials.scheme != "mqtts":
            raise ConnectionIssue("The printer advertised an unexpected broker.")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname = False
    tls.verify_mode = ssl.CERT_NONE  # Stock, locally bootstrapped, self-signed broker.
    async with aiomqtt.Client(host, 9883, username=credentials.username, password=credentials.password,
            tls_context=tls, tls_insecure=True, timeout=8, max_queued_incoming_messages=256) as client:
        yield client, discovery, credentials


class StockLAN:
    async def packets(self, device):
        async with stock_session(device) as (client, discovery, credentials):
            await client.subscribe(report_topic_filter(discovery.model_id, credentials.device_id))
            interval = device["poll"]
            next_query = 0
            last_report = time.monotonic()
            messages = aiter(client.messages)
            while True:
                now = time.monotonic()
                if now - last_report > max(30, interval * 3):
                    raise ConnectionIssue("The broker is connected but reports have stopped.")
                if now >= next_query:
                    await request_reports(client, discovery.model_id, credentials.device_id)
                    next_query = time.monotonic() + interval
                try:
                    message = await asyncio.wait_for(anext(messages), max(.01, next_query-time.monotonic()))
                except TimeoutError:
                    continue
                if message.retain or len(message.payload) > 262144:
                    continue
                try:
                    packet = json.loads(message.payload)
                except (UnicodeError, ValueError, RecursionError):
                    continue
                if isinstance(packet, dict) and packet.get("type") in QUERIES and isinstance(packet.get("data"), (dict, list)):
                    last_report = time.monotonic()
                    yield packet


class Demonstration:
    async def packets(self, device):
        i = 0
        while True:
            yield {"type": "info", "action": "query", "state": "done", "data": {
                "version": "demonstration", "state": "printing",
                "temp": {"curr_nozzle_temp": round(207 + 1.8*math.sin(i/4), 1), "target_nozzle_temp": 207,
                         "curr_hotbed_temp": round(60 + .4*math.cos(i/3), 1), "target_hotbed_temp": 60},
                "project": {"filename": "Demonstration cube.gcode", "task_id": 1, "print_status": 1,
                            "progress": min(99, 20+i/10), "curr_layer": min(199, 40+i//5), "total_layers": 200}}}
            yield {"type": "multiColorBox", "action": "getInfo", "state": "done", "data": {
                "multi_color_box": [{"id": 1, "temp": 26, "humidity": 34,
                    "slots": [{"index": 0, "type": "PLA", "color": [50, 143, 160], "status": 5}]}]}}
            i += 1
            await asyncio.sleep(device["poll"])
