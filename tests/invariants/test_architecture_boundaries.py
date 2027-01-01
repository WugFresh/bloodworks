"""Apps consume shared packages. No package consumes an app; no cycles."""

import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from . import REPO_ROOT, blood_text, sources


def dependency_graph(root: Path) -> dict[str, set[str]]:
    members = {}
    files = sorted(sources(root))
    for path in files:
        if path.name != "package.blood":
            continue
        area, name, *rest = path.relative_to(root).parts
        assert rest == ["package.blood"], f"Nested package: {path}"
        assert name not in members, f"Ambiguous workspace member: {name}"
        members[name] = area

    graph = {name: set() for name in members}
    for path in files:
        area, name, *_ = path.relative_to(root).parts
        assert members.get(name) == area, f"Missing package.blood for {path}"
        if path.name == "package.blood":
            # Include test_deps and .Path sources, regardless of field order.
            text = blood_text(path, manifest=True)
            fields = re.findall(r'\bname\s*:\s*"([^"]+)"', text)
            assert name in fields, f"{path}: package must be named {name}"
            fields.remove(name)
            deps = set(fields) & members.keys()
            for rel in re.findall(r'\.Path\s*\{\s*path\s*:\s*"([^"]+)"', text):
                dest = (path.parent / rel).resolve()
                assert dest in (root / kind / key for key, kind in members.items()), (
                    f"{path}: non-workspace source {rel}"
                )
                deps.add(dest.name)
        else:
            # Blood has no import keyword: callers write qualified names.
            text = blood_text(path)
            references = re.findall(r"(?<![\w.])(\w+)\s*\.", text)
            deps = (set(references) & members.keys()) - {name}
        for dep in deps:
            assert members[dep] != "apps", f"{path}: forbidden dependency on apps/{dep}"
        graph[name].update(deps)
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        raise AssertionError(
            "Dependency cycle: " + " -> ".join(error.args[1])
        ) from error
    return graph


def test_architecture_boundaries():
    dependency_graph(REPO_ROOT)


def test_cache_and_bridge_use_host_path_rules():
    # The Blood fixture exercises Windows paths on Linux. Also guard the
    # production call sites: a POSIX-only runner won't catch a reverted helper.
    for source, operation, argument in [
        ("apps/bsf/src/dispatch.blood", "parent_in", "cache"),
        ("pkg/sfdc_project/src/cache.blood", "parent_in", "path"),
        ("pkg/wug_vault/src/provider.blood", "is_abs_in", "lock_dir"),
    ]:
        text = re.sub(r"\s+", "", blood_text(REPO_ROOT / source))
        assert f"std.path.{operation}(std.path.host_flavor(),{argument})" in text, source
