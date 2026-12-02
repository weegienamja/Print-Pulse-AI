"""Bootstrap a persistent Linux collector; pair using a mounted secret file."""

import asyncio
import json
import os
import re
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet

from printpulse.relay import configure
from printpulse.storage import data_root
from printpulse.web import make_app


def configure_addon(home, options):
    from printpulse import identity
    from printpulse.adapters import probe, private_host
    from printpulse.storage import Store

    store = Store(home / "telemetry.sqlite3")
    try:
        if not identity.username(home):
            username = options["username"]
            password = options["password"]
            if (
                not re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", username)
                or not 12 <= len(password) <= 256
            ):
                raise ValueError(
                    "Set the owner username and a passphrase of 12 to 256 characters."
                )
            identity.sign_in(home, username, password, True)
        host = private_host(options["printer_ip"])
        if not any(d["host"] == host and d["lan_ready"] for d in store.devices()):
            info = asyncio.run(probe(host))
            if info.mode != "lan":
                raise ValueError("Enable LAN mode on the selected printer.")
            store.register(info.identity, info.name, "anycubic-lan", host, 10, 30, True)
        configure(home, options["workspace_url"], options["collector_token"])
    finally:
        store.engine.dispose()


def main():
    home = data_root()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    options_file = os.getenv("PRINTPULSE_HA_OPTIONS")
    options = None
    if options_file:
        options = json.loads(Path(options_file).read_text())
        if os.getuid() == 0:
            os.chown(home, 10001, 10001)
            os.setgroups([])
            os.setgid(10001)
            os.setuid(10001)
    private = home / "credentials"
    private.mkdir(mode=0o700, exist_ok=True)
    key = private / "provider-key"
    if not key.exists():
        with open(
            key, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)
        ) as stream:
            stream.write(Fernet.generate_key())
    os.environ["CREDENTIALS_DIRECTORY"] = str(private)
    url = os.getenv("PRINTPULSE_WORKSPACE_URL")
    if options is not None:
        configure_addon(home, options)
    elif url:
        token = (
            Path(os.getenv("PRINTPULSE_COLLECTOR_TOKEN_FILE", "/run/secrets/collector"))
            .read_text()
            .strip()
        )
        configure(home, url, token)
    uvicorn.run(
        make_app(home),
        host="127.0.0.1" if options is not None else "0.0.0.0",
        port=8786,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
