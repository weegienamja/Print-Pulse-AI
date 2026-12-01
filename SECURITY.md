# Security and data handling

The Windows collector checks the printer identity before subscribing and requests status reports for telemetry. It stores allowlisted fields from those reports. Discovery credentials and camera stream tokens are excluded from the saved evidence.

A single owner creates the workspace account through the home PC’s loopback interface. Each device receives its own expiring, HTTP-only session cookie. The hosted service requires HTTPS, checks the request host and browser origin and marks cookies Secure and SameSite Strict. The database stores a salted scrypt verifier and hashes of session tokens.

The collector authenticates using a separate credential protected by Windows DPAPI. It connects outbound to one configured HTTPS origin. A paired collector can deliver the first owner’s salted verifier during setup. Public registration is disabled on the server. The collector credential permits telemetry delivery, claiming queued sliced files and supplying requested camera streams and must be kept private. Store it separately from database snapshots.

Hosted provider keys use authenticated encryption with a separate systemd credential. Local provider keys, LAN TLS keys and Android signing material use Windows DPAPI. Clients can see whether a provider key is configured. When automatic monitoring is enabled, Flash receives low-detail stills during verified active prints. PrintPulse processes frames in memory and stores incident observations and relevant readings. A second matching observation triggers V4 Pro text analysis. Both use the account’s spending limits. Android retrieves alerts over HTTPS using its signed-in workspace session. Manual diagnostics send the question and selected evidence to DeepSeek after spending limits have been checked.

History, filenames, journal text and account metadata are readable by an administrator with access to the database or backups. Restrict filesystem access and encrypt off-host backups. On the public endpoint the service reads filesystem capacity locally. The optional Windows-only server meter uses a restricted SSH command.

The public Android build uses Android’s system trust store and a fixed HTTPS workspace. Optional private-LAN builds trust the public certificate of the selected home hub and use its private address. Rebuild those APKs only for their intended household.

Camera viewers use the owner session. The collector opens an outbound authenticated WebSocket for each viewer and forwards the stock camera feed in memory. File uploads use bounded chunks, identity-pinned LAN destinations and a unique filename. The spool expires incomplete and queued files after 24 hours and removes file contents after delivery. Interrupted printer delivery is marked unconfirmed and is never automatically repeated.
