"""Package the locked Windows runtime and compiled frontend into a portable ZIP."""
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]

WEBVIEW_VERSION = "1.0.4314.35"
WEBVIEW_SHA256 = "90778deb1b77e36292828b4b5833c9255c27533f40e0ddd55891ae718944edc4"


def build_caption_art(svg, output):
    """Build the native vector layer from the gradients and paths in Toolpath.svg."""
    art = ET.parse(svg).getroot()
    ns = {"s": "http://www.w3.org/2000/svg"}
    canvas = ET.Element("Canvas", xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation",
                        Width=art.attrib["width"], Height=art.attrib["height"], ClipToBounds="True")
    gradients = {g.attrib["id"]: g for g in art.findall("s:defs/s:radialGradient", ns)}
    for item in art:
        kind = item.tag.rsplit("}", 1)[-1]
        if kind in {"title", "defs"}:
            continue
        if kind == "rect":
            gradient = gradients[item.attrib["fill"].removeprefix("url(#").removesuffix(")")]
            rect = ET.SubElement(canvas, "Rectangle", Width=item.attrib["width"], Height=item.attrib["height"])
            center = gradient.attrib["cx"] + "," + gradient.attrib["cy"]
            brush = ET.SubElement(ET.SubElement(rect, "Rectangle.Fill"), "RadialGradientBrush",
                                  Center=center, GradientOrigin=center, RadiusX=gradient.attrib["r"],
                                  RadiusY=gradient.attrib["r"], ColorInterpolationMode="SRgbLinearInterpolation")
            for stop in gradient:
                alpha = round(float(stop.attrib["stop-opacity"]) * 255)
                color = f"#{alpha:02X}" + stop.attrib["stop-color"][1:]
                ET.SubElement(brush, "GradientStop", Offset=stop.attrib["offset"], Color=color)
        elif kind == "path":
            path = ET.SubElement(canvas, "Path", Data=item.attrib["d"], Opacity=item.attrib["opacity"])
            if item.attrib["fill"] != "none":
                path.set("Fill", item.attrib["fill"])
            if "stroke" in item.attrib:
                path.set("Stroke", item.attrib["stroke"])
                path.set("StrokeThickness", item.attrib["stroke-width"])
        else:
            raise ValueError(f"Unsupported element in desktop toolpath artwork: {kind}")
    ET.ElementTree(canvas).write(output, encoding="utf-8", xml_declaration=True)


def build_launcher(destination):
    framework = Path(os.environ["SystemRoot"])/"Microsoft.NET"/"Framework64"/"v4.0.30319"
    source = ROOT/"deploy"/"windows"
    filename = f"microsoft.web.webview2.{WEBVIEW_VERSION}.nupkg"
    cache = Path(os.environ.get("NUGET_PACKAGES") or Path.home()/".nuget"/"packages")
    package = cache/"microsoft.web.webview2"/WEBVIEW_VERSION/filename
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        temp = Path(folder)
        if not package.is_file():
            package = temp/filename
            url = f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{WEBVIEW_VERSION}/{filename}"
            with urllib.request.urlopen(url, timeout=60) as fetch:
                package.write_bytes(fetch.read())
        with package.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != WEBVIEW_SHA256:
                raise ValueError("WebView2 SDK checksum mismatch")
        libraries = {
            "Microsoft.Web.WebView2.Core.dll": "lib/net462/Microsoft.Web.WebView2.Core.dll",
            "Microsoft.Web.WebView2.Wpf.dll": "lib/net462/Microsoft.Web.WebView2.Wpf.dll",
            "WebView2Loader.dll": "runtimes/win-x64/native/WebView2Loader.dll",
            "WebView2-LICENSE.txt": "LICENSE.txt",
            "WebView2-NOTICE.txt": "NOTICE.txt",
        }
        with ZipFile(package) as sdk:
            for name, member in libraries.items():
                (temp/name).write_bytes(sdk.read(member))
        executable = temp/"PrintPulse.exe"
        art = source/"Toolpath.svg"
        caption = temp/"Toolpath.xaml"
        build_caption_art(art, caption)
        resources = [temp/name for name in libraries] + [source/"Desktop.xaml", source/"Desktop.css", art, caption]
        references = ["PresentationCore", "PresentationFramework", "WindowsBase", "System.Xaml",
                      "System.Runtime.Serialization", "System.Web.Extensions", "System.Drawing",
                      "Microsoft.Web.WebView2.Core", "Microsoft.Web.WebView2.Wpf"]
        subprocess.run([
            framework/"csc.exe", "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/debug-",
            "/lib:" + str(framework/"WPF"), "/lib:" + str(temp),
            *["/reference:" + name + ".dll" for name in references],
            *["/resource:" + str(file) + "," + file.name for file in resources],
            "/win32manifest:" + str(source/"Desktop.manifest"),
            "/win32icon:" + str(source/"PrintPulse.ico"), "/out:" + str(executable),
            source/"PrintPulse.cs", source/"WorkspaceWindow.cs",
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
        z.writestr("Open PrintPulse.cmd", '@echo off\r\nstart "" "%~dp0PrintPulse.exe"\r\n')
        z.writestr("Start Collector.cmd",r'''@echo off
setlocal
cd /d "%~dp0"
set "PRINTPULSE_FRONTEND=%~dp0frontend\out"
runtime\python.exe deploy\launch_collector.py
'''.replace("\n","\r\n"))
        z.write(ROOT/"deploy"/"launch_collector.py","deploy/launch_collector.py")
        z.writestr("Getting started.txt", """Double-click PrintPulse.exe to open the Windows desktop app. On a paired PC, it also opens first-time account setup.
Use your existing account to sign in the first time you open the desktop app.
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
