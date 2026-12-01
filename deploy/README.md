# Hosted workspace

Use one collector per hosted workspace. The Windows PC needs LAN access to the printer. The server needs a public DNS name, a valid HTTPS certificate and persistent storage. Keep port 18787 bound to loopback. The Android client connects only to its compiled workspace hostname.

## Install the service

1. Create an unprivileged Linux user and group named `printpulse`. Create `/var/lib/printpulse/data` owned by that user with mode 0700. Create `/etc/printpulse` owned by root with mode 0700.
2. Check out the release under `/opt/printpulse/releases/<version>` and point `/opt/printpulse/current` to that directory. In it, use `UV_PROJECT_ENVIRONMENT=/opt/printpulse/venv uv sync --locked --no-dev --python 3.13`. For automatic camera monitoring, install FFmpeg (on Ubuntu, `apt install ffmpeg`) and make it available on the service PATH. Build the frontend with `npm ci` and `npm run build` in `frontend`, or copy a matching compiled `frontend/out` from the release build. If offering APK downloads from settings, place your signed hosted build at `downloads/PrintPulse-Android.apk`.
3. Set `PRINTPULSE_PUBLIC_HOST=your.workspace.example` in `/etc/printpulse/workspace.env`. Use the public hostname without a scheme or port. Generate the following credentials once in a root shell on the server. Preserve the provider encryption key when upgrading.

```sh
umask 077
/opt/printpulse/venv/bin/python - <<'PY'
from pathlib import Path
from secrets import token_urlsafe
from cryptography.fernet import Fernet

for name, value in [("collector", token_urlsafe(48).encode()), ("provider-key", Fernet.generate_key())]:
    with (Path("/etc/printpulse") / name).open("xb") as output:
        output.write(value)
PY
```

4. Install [printpulse.service](printpulse.service) into `/etc/systemd/system/`, then run `systemctl daemon-reload` and `systemctl enable --now printpulse`. The service receives credentials through systemd and writes private state to its data directory.
5. Terminate HTTPS at a reverse proxy. Forward the exact host, HTTPS scheme and WebSocket upgrades for both /ws/ and /relay/media/camera/ to `127.0.0.1:18787`. Overwrite incoming forwarded headers and limit uploads to 2 MB. For example, in Caddy with an appropriate DNS record:

```caddyfile
your.workspace.example {
    request_body {
        max_size 2MB
    }
    reverse_proxy 127.0.0.1:18787
}
```

6. On the home Windows PC, from the extracted portable release, run `runtime\python.exe -m printpulse.relay https://your.workspace.example`. Enter the collector credential at the hidden prompt. Restart the collector. Create the owner account through `http://127.0.0.1:8786` and sign in to the HTTPS workspace using those credentials. At `/#collector` on the local address you can manage printer connections. The stock Android release opens the project’s own workspace. Build an APK for your hostname when self-hosting.

## Migrate an existing workspace

Take an online backup with `python -m printpulse.backup` using the collector environment. For a first migration, seed the **empty** server data directory with that snapshot as `telemetry.sqlite3`, mode 0600, owned by the service account. Clear copied browser sessions. The owner verifier and historical readings transfer with the snapshot. If the snapshot already contains relay state, initialize its report and event cursors to the maximum copied IDs before pairing. A Windows DPAPI provider secret must be re-encrypted with the hosted provider key or re-entered once on the new server. Keep the original database and backup available until you have verified incoming reports and login.

For hosted backups, run the same online backup command with `PRINTPULSE_HOME=/var/lib/printpulse/data` and the release environment. Copy verified snapshots off-host. Back up the provider encryption key separately. A backup on the same disk is a recovery point for an application change and shares that disk’s failure risk.

## Build a release

Use JDK 17, Android SDK Platform 36 and Build Tools 36.0.0 on Windows. Run the commands below from the source checkout after **Start PrintPulse.cmd** has prepared the environment. Signing material stays in the Windows user’s application-data directory. Retain it for compatible updates.

```powershell
$python = Join-Path $env:LOCALAPPDATA 'PrintPulseAI\venv\Scripts\python.exe'
& $python android/build.py --public-host your.workspace.example
& $python deploy/package_windows.py downloads/PrintPulse-Windows-x64.zip
```

The Windows packaging script compiles the WPF desktop application with the 64-bit .NET Framework compiler and a SHA-256-pinned WebView2 SDK package. It embeds the SDK libraries, desktop theme and notices in `PrintPulse.exe` and includes the same EXE in the portable ZIP. The app uses the Evergreen WebView2 Runtime and keeps its browser profile under `%LOCALAPPDATA%\PrintPulseAI\desktop`. The window uses Desktop Acrylic where Windows supports it and a tinted fallback elsewhere.

For the optional home-only APK, use `android/build.py --host <private-PC-address>`. That build includes your home hub’s public CA. Keep it separate from public release assets. To run the test suite, use `uv run --locked --group dev python -m pytest -q` from the source checkout.
