# PrintPulse collector

Use this app on an amd64 or arm64 Home Assistant OS or Supervised machine on the printer's LAN. Add this GitHub repository URL to the Home Assistant app store repository list. Install **PrintPulse collector** and fill in its configuration before starting it.

Enter your printer's private IP, your HTTPS PrintPulse workspace URL and the workspace's collector credential. Set the local owner username and passphrase. A new, empty workspace receives this owner when the collector pairs. An existing hosted account keeps its own credentials. Add-on backups contain private data and configuration.

Start the app with LAN mode enabled. Open your hosted workspace on a phone or PC to see its readings. This add-on uses outbound connections and stores data under the add-on's private data directory. The generic Linux collector includes a local browser interface as another installation option.

Use one active collector per workspace. To replace a Windows collector, stop it and migrate its database using the procedure in the deployment guide. Keep your existing printer and report IDs when switching collectors.
