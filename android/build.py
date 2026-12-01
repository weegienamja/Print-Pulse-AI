"""Build and sign this workspace's Android client with native Android SDK tools."""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent))
from printpulse.adapters import private_host
from printpulse.identity import protect, unprotect
from printpulse.mobile_tls import atomic, credentials
from printpulse.storage import data_root

def run(*args, env=None):
    subprocess.run([str(x) for x in args],env=env,check=True)

def signing(home, temp):
    filename=home/"android-signing.dpapi"
    ks=temp/"release.p12"
    if filename.exists():
        record=json.loads(unprotect(filename.read_bytes()))
        ks.write_bytes(base64.b64decode(record["store"]))
        password=record["password"]
    else:
        password=secrets.token_urlsafe(36)
        env=dict(os.environ,PP_BUILD_PASSWORD=password)
        run("keytool","-genkeypair","-alias","printpulse","-keystore",ks,"-storetype","PKCS12",
            "-storepass:env","PP_BUILD_PASSWORD","-keypass:env","PP_BUILD_PASSWORD",
            "-keyalg","RSA","-keysize","3072","-validity","10000","-dname","CN=PrintPulse Workspace",env=env)
        atomic(filename,protect(json.dumps({"store":base64.b64encode(ks.read_bytes()).decode(),"password":password}).encode()))
    return ks,dict(os.environ,PP_BUILD_PASSWORD=password)

def build(host, hosted=False):
    if hosted and not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?[.])+[a-z]{2,63}",host):
        raise ValueError("A public DNS hostname is required.")
    home=data_root()
    home.mkdir(parents=True,exist_ok=True)
    sdk=Path(os.getenv("ANDROID_HOME") or Path(os.environ["LOCALAPPDATA"])/"Android"/"Sdk")
    tools=sdk/"build-tools"/"36.0.0"
    android=sdk/"platforms"/"android-36"/"android.jar"
    if not android.is_file() or not (tools/"aapt2.exe").is_file():
        raise SystemExit("Install Android SDK Platform 36 and Build Tools 36.0.0.")
    if not hosted and not (home/"mobile-tls"/"authority.pem").exists():
        credentials(home,host)
    with tempfile.TemporaryDirectory(prefix="printpulse-apk-") as name:
        tmp=Path(name)
        res=tmp/"res"
        shutil.copytree(ROOT/"res",res)
        if hosted:
            policy=res/"xml"/"network_security.xml"
            policy.write_text(policy.read_text().replace("@raw/workspace_authority","system"))
        else:
            (res/"raw").mkdir()
            shutil.copyfile(home/"mobile-tls"/"authority.pem",res/"raw"/"workspace_authority.pem")
        (res/"values").mkdir()
        (res/"values"/"hub.xml").write_text('<resources><string name="hub_host">'+host+'</string><bool name="hosted">'+str(hosted).lower()+'</bool></resources>')
        gen,classes=tmp/"gen",tmp/"classes"
        gen.mkdir();classes.mkdir()
        apk=tmp/"unsigned.apk"
        run(tools/"aapt2.exe","compile","--dir",res,"-o",tmp/"resources.zip")
        run(tools/"aapt2.exe","link","-I",android,"--manifest",ROOT/"AndroidManifest.xml","--java",gen,"-o",apk,tmp/"resources.zip")
        run("javac","-encoding","UTF-8","-source","8","-target","8","-classpath",android,"-d",classes,
            *gen.rglob("*.java"),*(ROOT/"src").rglob("*.java"))
        jar=tmp/"classes.jar"
        with ZipFile(jar,"w") as archive:
            for cls in classes.rglob("*.class"):
                archive.write(cls,cls.relative_to(classes).as_posix())
        run("java","-cp",tools/"lib"/"d8.jar","com.android.tools.r8.D8","--min-api","26","--lib",android,"--output",tmp,jar)
        with ZipFile(apk,"a") as archive:
            archive.write(tmp/"classes.dex","classes.dex")
        aligned=tmp/"aligned.apk"
        run(tools/"zipalign.exe","-p","4",apk,aligned)
        ks,env=signing(home,tmp)
        out=tmp/"PrintPulse.apk"
        signer=tools/"lib"/"apksigner.jar"
        run("java","-jar",signer,"sign","--ks",ks,"--ks-key-alias","printpulse","--ks-pass","env:PP_BUILD_PASSWORD",
            "--key-pass","env:PP_BUILD_PASSWORD","--out",out,aligned,env=env)
        run("java","-jar",signer,"verify","--verbose","--print-certs",out)
        destination=ROOT.parent/"downloads"/("PrintPulse-Android.apk" if hosted else "PrintPulse.apk")
        destination.parent.mkdir(exist_ok=True)
        atomic(destination,out.read_bytes())
    if not hosted:
        atomic(home/"mobile-host.json",json.dumps({"host":host}).encode())
    print(destination)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--public-host")
    group.add_argument("--host",type=private_host,help="Windows PC home LAN IPv4 address")
    args=parser.parse_args()
    build(args.public_host or args.host, bool(args.public_host))
