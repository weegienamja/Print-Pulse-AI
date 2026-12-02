![PrintPulse AI — printer observability for Windows and Android](docs/printpulse-cover.png)

# PrintPulse AI

See what your Anycubic Kobra S1 reported while a print was running. PrintPulse brings temperatures, job progress, ACE filament reports and the notes you took at the workbench into one timeline. Open the same account on Windows or Android to pick up an investigation where you left it.

**[Open the workspace](https://printpulse.jamieblair.co.uk/)** · **[Download for Windows x64](https://github.com/weegienamja/Print-Pulse-AI/releases/latest/download/PrintPulse-Windows-x64.zip)** · **[Download the Android APK](https://github.com/weegienamja/Print-Pulse-AI/releases/latest/download/PrintPulse-Android.apk)**

![Demonstration printer in the PrintPulse workbench, showing the nozzle, bed, job progress and thermal history](docs/workbench.jpg)

*The workbench above uses the built-in demonstration printer. Its readings are simulated.*

## From the printer to your phone

| At home | On your server | On your phone or PC |
| --- | --- | --- |
| A home collector reads the printer in LAN mode and records the reports locally. | The collector sends new reports over an authenticated outbound HTTPS connection. The workspace stores the history, journal and AI settings. | Sign in to look at live readings, export a time window, add field notes or ask a diagnostic question. |

The printer stays on your home network. Keep the collector PC awake for fresh readings. During an internet outage the PC keeps recording. When connectivity returns, it resumes from the server’s last accepted report within the configured retention window. The hosted workspace keeps earlier readings available while the collector is offline.

## Get started

1. **Using an existing workspace?** Double-click [PrintPulse.exe](https://github.com/weegienamja/Print-Pulse-AI/releases/latest/download/PrintPulse.exe) to open the Windows app. Its frosted title bar includes minimise, maximise, restore and close controls. Sign in with your existing PrintPulse account. The same launcher is at the top of the extracted Windows ZIP. On Android 8 or newer, install **PrintPulse-Android.apk** from the release. The published client opens the workspace linked above. Tap **Server** to connect to your own HTTPS workspace.
2. **Setting up the home collector?** Extract the Windows ZIP and run **Start Collector.cmd** on the PC connected to the printer’s Wi-Fi network. The portable build includes Python and the dashboard. Create the owner account on the [local setup page](http://127.0.0.1:8786). Under **Printers**, test the printer’s address and register it. You can also select the demonstration printer to explore the workbench.
3. **Using a paired collector?** Once the collector delivers the owner account, sign in on both devices with the same username and passphrase. The [collector settings](http://127.0.0.1:8786/#collector) stay available from the home PC. An unpaired installation has its own local workspace.
4. **Want AI diagnostics?** Open **Account → Account & AI**, validate a DeepSeek key once, set spending limits and enable DeepSeek. In the hosted workspace, open **Camera & files → Automatic print monitoring** to choose the inspection interval. **Account → AI knowledge** shows the retrieval index. **Cloud storage** shows disk capacity and lets you set warning thresholds.

## Inside the workbench

| View | What you can investigate |
| --- | --- |
| **Workbench / Signals** | Compare actual and target temperatures, inspect changes across a print, and see the age, unit and source of each reading. |
| **Evidence** | Review timestamped reports and events. Export the selected window as CSV or JSON. |
| **Camera & files** | Watch the stock Kobra S1 camera at native resolution with an adaptive playback buffer. The PC, phone and camera checks share one outbound stream. You can also send a sliced .gcode or .3mf from your phone. The home collector must be awake for playback and delivery. Workshop adds a reviewed plate queue and explicit printer controls. |
| **Library** | Browse your private model folders by assembly image. Open a model for individual STL previews, dimensions, original files and build guides. Add a finished-print photo or prepare a part with the paired slicer. |
| **Workshop → Prints** | Open a run or compare two attempts side by side. Review temperature traces, event times, Flash frames, estimated AI costs, material usage and timelapse. Attach a finished-surface photo, notes or accelerometer measurements. |
| **Workshop → Plate queue** | Slice an STL with the home collector’s configured OrcaSlicer, or upload a sliced file. Preview layers and check loaded ACE materials before delivery. Start a delivered plate, or pause, resume or stop an active print. |
| **Workshop → Spools** | Label individual spools with QR codes, move them between slots and track grams and material cost per print. Completed runs can use the slicer estimate. Enter a weighed amount to correct it. |
| **Workshop → Monitoring** | Enable printer events, timed camera captures, local spaghetti detection, close-up first-layer checks or automatic pausing. Each switch is independent. First-layer reviews require a configured nozzle camera and enabled Flash budget. |
| **Ask DeepSeek** | Send a diagnostic question with the selected printer evidence. Manual questions use your chosen model and relevant text evidence. |
| **Print alerts** | During an active print, the optional monitor sends a small camera still to DeepSeek Flash every 2, 5, 10 or 15 minutes. Two matching observations trigger a shared alert and a V4 Pro review of the recorded readings. On Android, sign in and tap **Alerts → Start live alerts** for background notification checks every 15 seconds. Standard alerts follow Android’s schedule. Both modes use the same account spending limits. |
| **Camera check history** | In Camera & files, browse the exact still sent to Flash, its observation and the estimated USD cost of each routine or follow-up check. Expand a thumbnail for a closer look. Historical entries begin when the feature is installed. |
| **Journal** | Keep observations alongside diagnostic conversations. Inspect the evidence saved with an AI answer. |
| **AI knowledge** | Retrieve reference guides and relevant notes using SQLite full-text search and optional local MiniLM embeddings. The [diagnostic prompt](printpulse/knowledge/diagnostic-prompt.md) tells the assistant how to use evidence, cite sources and express uncertainty. |
| **Cloud storage** | See available space on the workspace filesystem, database size, measurement time and warning thresholds. |

Print history is reconstructed from retained, observed job reports. Missing endpoints are labelled in the run record. Import a Klipper resonance CSV or timestamped X/Y/Z accelerometer samples under **Vibration measurements** to see frequency peaks for each axis. Stock LAN telemetry alone cannot measure vibration. Printer controls require a connected, identity-checked S1 and recent matching readings. A sent receipt records command publication. Use subsequent printer readings to verify its effect.

## Build or host your own

For a Windows source checkout, install uv and Node.js 22.13+ with npm, then run **Start PrintPulse.cmd**. The launcher builds the dashboard and keeps application data under `%LOCALAPPDATA%\PrintPulseAI`. Use **Stop PrintPulse.cmd** to shut the collector down.

| Resource | Contents |
| --- | --- |
| [Hosted deployment](deploy/README.md) | Linux service setup, credentials, collector pairing, Android builds and backups |
| [Protocol notes](PROTOCOL_NOTES.md) | Supported stock LAN reports, evidence handling and firmware limitations |
| [Security](SECURITY.md) | Owner creation, HTTPS sessions, key storage and scope of printer access |
| [Third-party notices](THIRD_PARTY_NOTICES.md) | Runtime, model and interface dependencies |
| [Releases and checksums](https://github.com/weegienamja/Print-Pulse-AI/releases) | Versioned Android and Windows packages and SHA-256 checksums |

PrintPulse is an independent project by [Jamie Blair](https://jamieblair.co.uk/).
