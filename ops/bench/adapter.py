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
    # Only the final base URLs change, to literals (no runtime override).
    transport = copy / "pkg/sfdc_core/src/transport.blood"
    text = transport.read_text()
    for old, count in (("${session.instance_url}/services/", 2), ("${claims.aud}/services/", 1)):
        if text.count(old) != count or not isinstance(port, int) or not 0 < port < 65536:
            raise ValueError("Review the loopback adapter before benchmarking this revision")
        text = text.replace(old, f"http://127.0.0.1:{port}/services/")
    transport.write_text(text)
    exe = work / "fixture-client"
    env = dict(os.environ, BLOOD_CPU="x86-64-v3", BLOOD_OBJ_CACHE="0")
    subprocess.run(["blood", "build", "--release", "--lto=thin", "bsf.main", "-o", exe],
                   cwd=copy, env=env, check=True)
    return exe
