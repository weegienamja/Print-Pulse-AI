"""Package the locked Windows runtime and compiled frontend into a portable ZIP."""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]

def build_launcher(destination):
    compiler = Path(os.environ["SystemRoot"])/"Microsoft.NET"/"Framework64"/"v4.0.30319"/"csc.exe"
    source = ROOT/"deploy"/"windows"
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        executable = Path(folder)/"PrintPulse.exe"
        subprocess.run([
            compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/debug-",
            "/reference:System.Windows.Forms.dll", "/reference:System.Runtime.Serialization.dll",
            "/win32icon:" + str(source/"PrintPulse.ico"), "/out:" + str(executable),
            source/"PrintPulse.cs",
        ], check=True)
        executable.replace(destination)


def build(output, frontend):
    if os.name != "nt" or sys.prefix == sys.base_prefix:
        raise SystemExit("Run using the project's Windows production virtual environment.")
    if not (frontend/"out"/"index.html").is_file():
        raise SystemExit("Build the dashboard first.")
    base = Path(sys.base_prefix)
    packages = Path(sys.prefix)/"Lib"/"site-packages"
    output.parent.mkdir(parents=True, exist_ok=True)
    launcher = output.parent/"PrintPulse.exe"
    build_launcher(launcher)
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=6) as z:
        def tree(source, target, skip=()):
            for file in sorted(source.rglob("*")):
                relative = file.relative_to(source)
                if (not file.is_file() or set(relative.parts).intersection(skip) or
                    "__pycache__" in relative.parts or file.suffix in (".pyo",".pyc")):
                    continue
                z.write(file, target+"/"+relative.as_posix())

        for name in ("LICENSE.txt","python.exe","pythonw.exe","python3.dll","python313.dll","vcruntime140.dll","vcruntime140_1.dll"):
            z.write(base/name, "runtime/"+name)
        tree(base/"DLLs","runtime/DLLs")
        tree(base/"Lib","runtime/Lib",{"site-packages","test","tests","idlelib","ensurepip","tkinter","turtledemo"})
        tree(packages,"runtime/Lib/site-packages",{"tests","test","demos","direct_url.json","_virtualenv.pth","_virtualenv.py"})
        for name in ("printpulse","migrations"):
            tree(ROOT/name,name)
        tree(frontend/"out","frontend/out")
        if (ROOT/"downloads"/"PrintPulse-Android.apk").is_file():
            z.write(ROOT/"downloads"/"PrintPulse-Android.apk","downloads/PrintPulse-Android.apk")
        for folder, _, files in os.walk(frontend/"node_modules"):
            for name in files:
                if name.lower().split(".")[0] in {"license","licence","notice","copyright","ofl"}:
                    file = Path(folder)/name
                    z.write(file, "licenses/web/"+file.relative_to(frontend/"node_modules").as_posix())
        z.write(ROOT/"THIRD_PARTY_NOTICES.md","THIRD_PARTY_NOTICES.md")
        z.write(launcher, "PrintPulse.exe")
        z.write(ROOT/"Stop PrintPulse.cmd","Stop PrintPulse.cmd")
        z.writestr("Open PrintPulse.cmd",'@echo off\r\nstart "" "https://printpulse.jamieblair.co.uk/"\r\n')
        z.writestr("Start Collector.cmd",r'''@echo off
setlocal
cd /d "%~dp0"
set "PRINTPULSE_FRONTEND=%~dp0frontend\out"
runtime\python.exe deploy\launch_collector.py
'''.replace("\n","\r\n"))
        z.write(ROOT/"deploy"/"launch_collector.py","deploy/launch_collector.py")
        z.writestr("Getting started.txt", """Double-click PrintPulse.exe to open your workspace. On a paired PC, it also opens first-time account setup.
Sign in with the account created on your paired home collector.

On the Windows PC connected to the printer, run Start Collector.cmd.
Keep its window open. First launch opens the local owner account setup page.
To manage printer connections on a paired PC, visit http://127.0.0.1:8786/#collector.
An unpaired collector records only to this Windows profile. An administrator
can pair it using runtime\\python.exe -m printpulse.relay https://YOUR-WORKSPACE
and the server's collector credential. See the project README for details.
""")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--frontend",type=Path,default=Path(os.environ["LOCALAPPDATA"])/"PrintPulseAI"/"frontend")
    args = parser.parse_args()
    build(args.output,args.frontend)
