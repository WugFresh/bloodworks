"""Build a disposable Linux client for the single ephemeral fixture origin."""

import os
from pathlib import Path
import shutil
import subprocess


def build(work, port):
    source = Path(__file__).resolve().parents[2]
    copy = work / "build"
    copy.mkdir()
    for name in ("apps", "pkg"):
        shutil.copytree(source / name, copy / name)
    for name in ("workspace.blood", "package.lock"):
        shutil.copyfile(source / name, copy / name)
    # Keep production validation, write policy, journal and native HTTP client.
    # Pin the final base URLs to literals (no runtime override).
    transport = copy / "pkg/sfdc_core/src/transport.blood"
    text = transport.read_text()
    for old, count in (("${session.instance_url}/services/", 2), ("${claims.aud}/services/", 1)):
        if text.count(old) != count or not isinstance(port, int) or not 0 < port < 65536:
            raise ValueError("Review the loopback adapter before benchmarking this revision")
        text = text.replace(old, f"http://127.0.0.1:{port}/services/")
    # Client.Live is the same reactor but defaults to rejecting local HTTP.
    # Enable it only in the disposable copy with the fixed loopback URLs.
    manifest = copy / "apps/bsf/package.blood"
    main = copy / "apps/bsf/src/main.blood"
    source_main, package = main.read_text(), manifest.read_text()
    if (text.count(", http.Client.Live") != 1 or source_main.count("sfdc_core.Native,") != 1
            or package.count("    deps: [") != 1):
        raise ValueError("Review the native client policy before benchmarking this revision")
    transport.write_text(text.replace(", http.Client.Live", ""))
    # Blood requires configured layers in a provide block, not a layer alias.
    main.write_text(source_main.replace("sfdc_core.Native,", "sfdc_core.Native, "
                    "http.Client.Reactor(http.ClientReactorConfig { allow_http: true, allow_private_ips: true }),"))
    manifest.write_text(package.replace("    deps: [", '    deps: [\n        Dep { name: "http", source: .Blood, '
                                        'caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }'))
    exe = work / "fixture-client"
    env = dict(os.environ, BLOOD_CPU="x86-64-v3", BLOOD_OBJ_CACHE="0")
    subprocess.run(["blood", "build", "--release", "--lto=thin", "bsf.main", "-o", exe],
                   cwd=copy, env=env, check=True)
    return exe
