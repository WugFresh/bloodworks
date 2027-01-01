"""Personal Developer Edition functional E2E only. NOT FOR BENCHMARKING.

Offline (default): python seed_personal_de.py --out personal-de-seed
Live opt-in: python seed_personal_de.py --apply --target-org USERNAME
             --confirm-personal-de ORG_ID_18

Use a fresh, disposable personal Developer Edition and a trusted stock sf CLI
already logged in as its admin. No aliases, employer orgs or production orgs.
Check the first 15 ID characters in Company Information. Applying creates
Bench__c, assigns a new BenchFunctionalAccess permission set to that user and
inserts 200 synthetic rows. These steps aren't atomic: inspect any partial
result manually. Don't run concurrent changes during preflight and deployment.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


NS = "http://soap.sforce.com/2006/04/metadata"
PERMISSIONS = "BenchFunctionalAccess"
FIELDS = [f"Field_{i:03}__c" for i in range(1, 221)] + [
    f"Deprecated_{i:03}__c" for i in range(1, 101)
]
LENS = """schema_version = 1

[limits]
default_query_limit = 25
max_rows = 200
max_output_bytes = 65536

[objects.Bench__c]
domain_notes = "Synthetic functional examples. Field_001__c is the cohort."
default_fields = ["Id", "Name", "Field_001__c", "Field_002__c"]
hidden_fields = ["Deprecated_*"]

[objects.Bench__c.presets]
alpha = "Field_001__c = 'alpha'"
"""


def generate(root: Path):
    """Create only a new project; never merge with an existing source tree."""
    root.mkdir(parents=True, exist_ok=False)
    base = root / "force-app/main/default"
    obj = base / "objects/Bench__c"
    (obj / "fields").mkdir(parents=True)
    (base / "permissionsets").mkdir()
    (root / "sfdx-project.json").write_text(json.dumps({
        "packageDirectories": [{"path": "force-app", "default": True}],
        "namespace": "", "sourceApiVersion": "63.0",
    }, indent=2) + "\n", encoding="utf-8")
    (root / "bloodforce.toml").write_text(LENS, encoding="utf-8")
    (obj / "Bench__c.object-meta.xml").write_text(f"""<CustomObject xmlns="{NS}">
    <deploymentStatus>Deployed</deploymentStatus>
    <label>Bench</label>
    <nameField><label>Bench Name</label><type>Text</type></nameField>
    <pluralLabel>Benches</pluralLabel>
    <sharingModel>Private</sharingModel>
</CustomObject>
""", encoding="utf-8")
    for name in FIELDS:
        (obj / "fields" / f"{name}.field-meta.xml").write_text(f"""<CustomField xmlns="{NS}">
    <fullName>{name}</fullName>
    <label>{name[:-3].replace('_', ' ')}</label>
    <length>40</length>
    <type>Text</type>
</CustomField>
""", encoding="utf-8")

    # Metadata deployment alone doesn't give the importing user field access.
    grants = "\n".join(f"""    <fieldPermissions>
        <editable>true</editable>
        <field>Bench__c.{name}</field>
        <readable>true</readable>
    </fieldPermissions>""" for name in FIELDS)
    perm = base / "permissionsets" / f"{PERMISSIONS}.permissionset-meta.xml"
    perm.write_text(f"""<PermissionSet xmlns="{NS}">
{grants}
    <label>Bench Functional Access</label>
    <objectPermissions>
        <allowCreate>true</allowCreate>
        <allowDelete>false</allowDelete>
        <allowEdit>true</allowEdit>
        <allowRead>true</allowRead>
        <modifyAllRecords>false</modifyAllRecords>
        <object>Bench__c</object>
        <viewAllRecords>false</viewAllRecords>
    </objectPermissions>
</PermissionSet>
""", encoding="utf-8")
    rows = [{
        "attributes": {"type": "Bench__c", "referenceId": f"Bench{i:03}"},
        "Name": f"Example {i:03}",
        "Field_001__c": "alpha" if i % 2 else "beta",
        "Field_002__c": f"value-{i:03}",
        "Deprecated_001__c": f"legacy-{i:03}",
    } for i in range(1, 201)]
    (root / "rows.json").write_text(json.dumps({"records": rows}, indent=2) + "\n",
                                   encoding="utf-8")


class Refused(Exception):
    """Safe diagnostics only; never include argv or stock CLI output."""


def valid_org_id(value):
    if not re.fullmatch(r"00D[A-Za-z0-9]{12}[A-Z0-5]{3}", value):
        return False
    # Each suffix character encodes the uppercase positions of five ID characters.
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
    return value[15:] == "".join(
        alphabet[sum(1 << j for j, c in enumerate(value[i:i + 5]) if c.isupper())]
        for i in (0, 5, 10)
    )


def apply(root, username, org_id):
    # Only a restricted username, never an alias, option, shell syntax or path.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*@[A-Za-z0-9.-]+\.[A-Za-z0-9-]+", username):
        raise Refused("Use the explicit personal Developer Edition username.")
    if not valid_org_id(org_id):
        raise Refused("Confirm a valid 18-character organization ID.")
    exe = shutil.which("sf")
    if not exe:
        raise Refused("Install the stock sf CLI first.")
    # Leave auth to sf's own login store. Don't forward ambient credentials,
    # target overrides or Node startup options to the child process.
    keys = (
        "PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT",
        "COMSPEC", "PATHEXT", "TMP", "TEMP", "TMPDIR", "XDG_CONFIG_HOME",
        "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "LANG",
    )
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(SF_DISABLE_TELEMETRY="true", SF_AUTOUPDATE_DISABLE="true",
               SF_DISABLE_AUTOUPDATE="true", SF_DISABLE_LOG_FILE="true")

    def sf(*args):
        try:
            proc = subprocess.run(
                [exe, *args, "--target-org", username, "--json"], cwd=root,
                env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=1000,
            )
            response = json.loads(proc.stdout)
            if (proc.returncode == 0 and isinstance(response, dict)
                    and type(response.get("status")) is int and response["status"] == 0
                    and response.get("result") is not None):
                return response["result"]
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        raise Refused(f"sf {' '.join(args[:2])} failed or returned invalid JSON.")

    def query(soql):
        result = sf("data", "query", "--query", soql)
        if (not isinstance(result, dict) or result.get("done") is not True
                or not isinstance(result.get("records"), list)
                or type(result.get("totalSize")) is not int
                or result["totalSize"] != len(result["records"])):
            raise Refused("Incomplete query result.")
        return result["records"]

    def confirm():
        orgs = query("SELECT Id, OrganizationType, IsSandbox FROM Organization")
        if (len(orgs) != 1 or not isinstance(orgs[0], dict)
                or orgs[0].get("Id") != org_id
                or orgs[0].get("OrganizationType") != "Developer Edition"
                or orgs[0].get("IsSandbox") is not False):
            raise Refused("Target is not the confirmed personal Developer Edition.")

    confirm()
    if query("SELECT QualifiedApiName FROM EntityDefinition WHERE QualifiedApiName = 'Bench__c'"):
        raise Refused("Bench__c already exists; use a fresh personal Developer Edition.")
    if query(f"SELECT Id FROM PermissionSet WHERE Name = '{PERMISSIONS}'"):
        raise Refused("Permission set already exists; refusing to change it.")
    confirm()
    deployment = sf("project", "deploy", "start", "--source-dir", "force-app", "--wait", "15")
    if not isinstance(deployment, dict) or deployment.get("status") != "Succeeded":
        raise Refused("Deployment not confirmed; inspect the org before proceeding.")
    confirm()
    sf("org", "assign", "permset", "--name", PERMISSIONS)
    confirm()
    sf("data", "import", "tree", "--files", "rows.json")
    if len(query("SELECT Id FROM Bench__c LIMIT 201")) != 200:
        raise Refused("Expected 200 records; inspect the org before proceeding.")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse otherwise reflects arbitrary unexpected input to stderr.
        super().error("invalid arguments; see --help")


def main(argv=None):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                    allow_abbrev=False)
    parser.add_argument("--out", type=Path, help="new offline project directory")
    parser.add_argument("--apply", action="store_true", help="opt in to live creation")
    parser.add_argument("--target-org", metavar="USERNAME")
    parser.add_argument("--confirm-personal-de", metavar="ORG_ID_18")
    args = parser.parse_args(argv)
    try:
        if args.apply:
            if args.out is not None or not args.target_org or not args.confirm_personal_de:
                parser.error("expected target and confirmation only")
            # Never deploy a user-supplied or previously generated project.
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "seed"
                generate(root)
                apply(root, args.target_org, args.confirm_personal_de)
        else:
            if args.target_org is not None or args.confirm_personal_de is not None:
                parser.error("live options require --apply")
            generate(args.out or Path("personal-de-seed"))
    except Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError:
        print("Cannot create fresh project; use a new writable output path.", file=sys.stderr)
        return 1
    print(json.dumps({"applied": args.apply, "fields": len(FIELDS), "rows": 200}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
