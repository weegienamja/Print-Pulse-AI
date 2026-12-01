# Protocol notes

Stock Wi-Fi can carry either cloud traffic or direct LAN traffic. An Ethernet desktop can use the LAN path when routing and client isolation permit. The stock discovery document at port 18910 identifies the model and the active mode. The monitor accepts private IPv4 addresses. An SSDP search can supply candidate addresses but silence does not establish that the printer is off. Use the address shown on the panel for a targeted test.

Direct collection uses the printer's LAN-mode handshake and a TLS MQTT session on port 9883. The stock broker uses a self-signed certificate and the initial bootstrap is cleartext. Use a trusted private network. Permit the specified printer host only. Read-only report queries are needed because idle printers may send no unsolicited temperatures. No arbitrary MQTT publisher is part of the application API.

The temperature report kind is spelled **tempature** in the firmware. An info report can also contain thermal and job fields. Print times reported by the supported parser are minutes. Camera availability can be recorded as advertised, while the stream address can include an access token and is discarded. A job command rejection does not establish print failure. Missing fields remain unknown. An ACE reporting zero humidity may lack a humidity sensor, so the monitor marks that value ambiguous. Box and slot identifiers are scoped to their printer. Remaining filament is unknown unless a supported measurement is available.

Manual log export, local broker reports and cloud job records have distinct provenance. Consult the pinned [protocol evidence](REFERENCE_ANALYSIS.md).

The physical S1 answered targeted Windows ICMP checks even while its stock broker was unavailable. Network RTT is the desktop-to-printer round trip in milliseconds. It does not measure Wi-Fi signal strength. Windows times shown as less than 1 ms are stored as an upper bound. No remote cloud-mode command or device setting was issued.
