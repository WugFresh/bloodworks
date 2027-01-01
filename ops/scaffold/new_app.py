"""Create a standalone, compiler-checked member: python3 ops/scaffold/new_app.py hello"""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.1.0"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    name = parser.parse_args().name
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
        parser.error("expected a lowercase Blood identifier, at most 64 characters")
    if name in {"std", "cli", "con", "prn", "aux", "nul"} or re.fullmatch(r"(com|lpt)[1-9]", name):
        parser.error("reserved name")
    dest = ROOT / "apps" / name
    if dest.exists() or dest.is_symlink() or (ROOT / "pkg" / name).exists():
        parser.error(f"{name} already exists")

    # Verify outside the workspace so a failed invocation cannot leave a broken member.
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp)
        (app / "src").mkdir()
        (app / "VERSION").write_text(VERSION + "\n", encoding="utf-8")
        (app / ".gitignore").write_text(f"/{name}\n", encoding="utf-8")
        (app / "package.blood").write_text(f'''Package {{
    name: "{name}"
    version: "{VERSION}"
    entry: "{name}.main"
    src: "src"
    caps: [.Env, .Stdio]
}}
''', encoding="utf-8")
        (app / "src/main.blood").write_text(f'''namespace {name}

pub fn main() -> u8 needs {{ std.sys.Env, std.sys.Stdio }} fails {{ std.sys.IoError }} {{
    let args = std.os.args()
    if args.len() == 1 && args[0] == "--version" {{
        std.sys.Stdio.write_out("{name} {VERSION}\\n")?
    }} else if args.len() == 0 || (args.len() == 1 && args[0] == "--help") {{
        std.sys.Stdio.write_out("Usage: {name} --version | --help\\n")?
    }} else {{
        std.sys.Stdio.eprintln("{name}: invalid arguments; see --help")
        return 2
    }}
    0
}}
''', encoding="utf-8")
        (app / "src/main_tests.blood").write_text(f'''namespace {name}

test "prints version" {{
    provide {{ std.sys.Env.Test, std.sys.Stdio.Capture }} {{
        std.sys.Env.Test.push_arg("--version")
        assert main()? == 0
        assert std.sys.Stdio.Capture.stdout_text()? == "{name} {VERSION}\\n"
    }}
}}
''', encoding="utf-8")
        try:
            subprocess.run(["blood", "check", "--all-errors"], cwd=app, check=True)
        except FileNotFoundError:
            parser.error("install Blood and add it to PATH first")
        except subprocess.CalledProcessError:
            parser.error("Blood rejected the generated package; nothing was created")
        shutil.copytree(app, dest)
    print(f"Created apps/{name}. Build with: blood build {name}.main --release")
    print("Register the new executable in the release catalog before publishing.")


if __name__ == "__main__":
    main()
