# Hosted workspace

Use one collector per hosted workspace. The Windows PC needs LAN access to the printer. The server needs a public DNS name, a valid HTTPS certificate and persistent storage. Keep port 18787 bound to loopback. The Android client lets each installation select its HTTPS workspace.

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
5. Terminate HTTPS at a reverse proxy. Forward the exact host, HTTPS scheme and WebSocket upgrades for both /ws/ and /relay/media/camera/ to `127.0.0.1:18787`. Overwrite incoming forwarded headers and allow request bodies up to 16 MiB for the authenticated STL import. For example, in Caddy with an appropriate DNS record:

```caddyfile
your.workspace.example {
    request_body {
        max_size 16MiB
    }
    reverse_proxy 127.0.0.1:18787
}
```

6. On the home Windows PC, from the extracted portable release, run `runtime\python.exe -m printpulse.relay https://your.workspace.example`. Enter the collector credential at the hidden prompt. Restart the collector. Create the owner account through `http://127.0.0.1:8786` and sign in to the HTTPS workspace using those credentials. At `/#collector` on the local address you can manage printer connections. The stock Android release opens the project’s own workspace. Tap **Server** in the public APK to set a self-hosted HTTPS hostname.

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


## Linux and Home Assistant collectors

A home Linux machine with Docker can run the collector on x86-64 or ARM64. Keep one active collector per hosted workspace. For a migration, stop the original collector and restore its verified SQLite backup in the new data volume before starting the replacement. Keep the original report cursors, device IDs and hosted account. Re-pair with the hosted credential. Re-enter locally stored secrets when moving between operating systems.

Build and run from this repository on the home machine. The token file must be readable by the container's UID 10001. Keep the published UI port on loopback. For a headless host, forward its loopback port over SSH and open the local setup page in your browser.

```sh
docker build -f deploy/collector.Dockerfile -t printpulse-collector .
docker run -d --restart unless-stopped --name printpulse-collector \
  -p 127.0.0.1:8786:8786 -v printpulse-data:/data \
  -v /etc/printpulse/collector:/run/secrets/collector:ro \
  -e PRINTPULSE_WORKSPACE_URL=https://your.workspace.example printpulse-collector
```

For Home Assistant OS or Supervised, add the public repository to the app store repositories and install **PrintPulse collector**. Configure the owner, printer address and HTTPS pairing under its Configuration tab. [Home Assistant setup](../homeassistant/DOCS.md)

## Workshop equipment

- **STL slicing.** Install OrcaSlicer on the machine running the collector. Put a JSON object in `slicer.json` in its data directory. Set `executable`, `machine`, `process` and `filament` to absolute paths. Use standalone, resolved JSON profiles for the printer, nozzle and material. The collector accepts STL geometry up to 16 MiB and stages its sliced output for review. A sliced upload works without OrcaSlicer. [OrcaSlicer CLI](https://github.com/OrcaSlicer/OrcaSlicer/wiki/cli_misc)
- **Local spaghetti detector.** Install the official ONNX model on the collector as `detector/spaghetti.onnx` inside its data directory. The supported model has SHA-256 `0a6ebd8e30dbf6a450c50f9c0a5406f04ba7eb1c99fd5996e888c78bb383b9aa`. PrintPulse checks the digest before loading, then uses CPU inference. Workshop shows the highest detection confidence and raises an alert after two consecutive scores of at least 0.75 within 150 seconds. The feature has no per-frame API charge. The weights are a separate download. [Obico model release and license](https://github.com/TheSpaghettiDetective/obico-server/tree/master/ml_api)
- **External detector service.** Alternatively, configure `PRINTPULSE_OBICO_URL` and optional `PRINTPULSE_OBICO_TOKEN` on the hosted workspace. The ML service must share the workspace's loopback network namespace to read each short-lived JPEG callback. Keep the inference service private.
- **First layer.** On the collector, set `PRINTPULSE_NOZZLE_DEVICE` to the registered printer ID and `PRINTPULSE_NOZZLE_CAMERA` to a dedicated local FFmpeg input such as `video=USB Camera` on Windows or `/dev/video0` on Linux. Install FFmpeg in PATH and grant the collector access to the camera. The run stores at most one close-up review when a fresh first-layer report arrives and the camera is available. Flash uses the workspace budget. A first layer already completed during a collector outage cannot be reconstructed.
- **Vibration.** Import a Klipper frequency/PSD export or a CSV with `time,accel_x,accel_y,accel_z` (seconds, monotonic time). The run shows measured frequency peaks in the 5–250 Hz band. A stock Kobra S1 LAN report supplies no accelerometer samples.
- **Images and replay.** Timelapse is an optional one-minute capture during an active job. Replay can also use retained camera-check frames. Routine workshop JPEGs share a 32 MiB, 30-day limit. The photo you attach to a run persists with that record. Automatic pause and monitoring switches default to off.

## Model library

The signed-in Library stores original project files, the catalog database and WebP previews together in the workspace data directory under `library/`. Set `PRINTPULSE_LIBRARY_DIR` on the workspace to use a private mounted volume. Grant the service user read/write access and include this directory in backups. The telemetry SQLite backup covers the telemetry database separately.

Allow PUT request bodies of 16 MiB for `/api/library/parts` and 8 MiB for `/api/library/models/<id>/cover` at the reverse proxy. In Library, use **Add model** for a new folder or design, **Add STL** to extend one, or **Add finished-print photo** to change its cover. Prepare plate sends a copy to the existing slicer queue. Models and images require a signed-in session even when opened directly.
