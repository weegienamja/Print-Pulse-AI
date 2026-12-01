import json
import subprocess
import sys
import time
import urllib.request
import webbrowser

URL = "http://127.0.0.1:8786"

def running():
    try:
        with urllib.request.urlopen(URL + "/api/health", timeout=1) as response:
            return json.load(response).get("service") == "PrintPulse AI"
    except (OSError,ValueError):
        return False

if __name__ == "__main__":
    if running():
        webbrowser.open(URL)
    else:
        collector = subprocess.Popen([sys.executable, "-m", "printpulse"])
        for _ in range(100):
            if running():
                webbrowser.open(URL)
                break
            if collector.poll() is not None:
                break
            time.sleep(.25)
        raise SystemExit(collector.wait())
