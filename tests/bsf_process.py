"""Executable assertions shared with the isolated, standard-library-only D-Bus probe."""

import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from bsf_fixture import ORG

BSF = Path(os.environ.get("BSF_BIN", "./bsf")).resolve()


def invoke(host, *args, stdin="", status=0):
    cwd, env = host
    run = subprocess.run([BSF, *args], cwd=cwd, env=env, input=stdin, text=True,
                         capture_output=True, timeout=45)
    assert "synthetic-" not in run.stdout + run.stderr
    assert not run.stderr and run.returncode == status, (args, run.returncode, run.stdout, run.stderr)
    assert len(run.stdout.splitlines()) == 1 or "--json" in args
    obj = json.loads(run.stdout)
    assert obj["ok"] == (status == 0) and obj["v"] == "bsf/1"
    return obj


if __name__ == "__main__":
    home = Path.cwd()
    assert os.environ["HOME"] == str(home) and os.environ["DBUS_SESSION_BUS_ADDRESS"]
    assert os.environ["XDG_RUNTIME_DIR"] == str(home / "runtime")
    local = (home, os.environ.copy())
    subprocess.run(["gnome-keyring-daemon", "--unlock", "--components=secrets"],
                   input=b"temporary", check=True, stdout=subprocess.DEVNULL)
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        futures = [pool.submit(invoke, local, "schema", "fields", "Account") for _ in range(32)]
        results = [f.result() for f in futures]
        assert all(result == results[0] for result in results)
        assert (home / "requests").read_text().splitlines().count("sf") == 1
        # All initial sessions now receive 401. Exactly one process may
        # refresh, even if others have already read the rejected generation.
        local[1]["FIXTURE"] = "renew"
        futures = [pool.submit(invoke, local, "ctx") for _ in range(32)]
        assert all(f.result()["org"]["id"] == ORG for f in futures)
        del local[1]["FIXTURE"]
    events = (home / "requests").read_text().splitlines()
    assert "expired" in events and events.count("sf") == 2
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-out", "key.pem"],
                   stderr=subprocess.DEVNULL, check=True)
    subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt", "-in", "key.pem",
                    "-outform", "DER", "-out", "key.der"], check=True)
    login = ["org", "login", "jwt", "--username", "demo@example.test", "--client-id", "example",
             "--instance-url", "https://test.salesforce.com", "--alias", "jwt", "--jwt-key-file", "key.der"]
    (home / "key.der").chmod(0o644)
    assert invoke(local, *login, status=3)["error"]["code"] == "E_JWT_KEY"
    (home / "key.der").chmod(0o600)
    invoke(local, *login)
    invoke(local, "ctx", "--target-org", "jwt")
    assert (home / "requests").read_text().splitlines().count("sf") == 2
