#!/usr/bin/env python3
"""External Linux workflow measurements. No target, instance or credentials accepted."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import json
import math
from pathlib import Path
import random
import select
import statistics
import subprocess
import tempfile
import threading
import time

import adapter
from fixtures import serve, tokens
from workloads import COMMANDS, EXPECTED, SF, SF_VERSION, answer, cli, setup, tool

ARMS = ("sf", "jq", "cli", "mcp")
MIX = dict(ctx=1, schema=4, query=15, code=15, apex=10, data=5)


def compact(obj):
    return json.dumps(obj, separators=(",", ":"))


@contextmanager
def spawn(command, cwd, env, stdin):
    with subprocess.Popen(command, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE) as child:
        try:
            yield child
        finally:
            # Don't let the context manager wait indefinitely on a timed-out pipeline.
            if child.poll() is None:
                child.kill()


def pipeline(command, cwd, env, expression=None):
    with spawn(command, cwd, env, subprocess.DEVNULL) as process:
        if expression:
            with spawn(["jq", "-ce", expression], cwd, env, process.stdout) as jq:
                process.stdout.close()
                output = jq.communicate(timeout=60)[0]
                if jq.returncode:
                    raise ValueError("Failed jq projection")
            process.wait(timeout=60)
        else:
            output = process.communicate(timeout=60)[0]
        if process.returncode:
            raise ValueError(f"{Path(command[0]).name} exited {process.returncode}")
        return output.decode()


class Client:
    def __init__(self, exe, root, env):
        self.process = subprocess.Popen([exe, "mcp"], cwd=root, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE)
        self.index = 0

    def send(self, method, params):
        self.index += 1
        frame = dict(jsonrpc="2.0", method=method, params=params)
        if not method.startswith("notifications/"):
            frame["id"] = self.index
        self.process.stdin.write((compact(frame) + "\n").encode())
        self.process.stdin.flush()
        if "id" not in frame:
            return
        if not select.select([self.process.stdout], [], [], 60)[0]:
            raise TimeoutError("MCP response")
        reply = json.loads(self.process.stdout.readline())
        if reply["id"] != self.index or "error" in reply:
            raise ValueError("Invalid MCP response")
        return reply["result"]

    def initialize(self):
        self.send("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                     clientInfo=dict(name="bench", version="1")))
        self.send("notifications/initialized", {})
        tools = self.send("tools/list", {})["tools"]
        expected = {"bsf_" + cmd[0] for cmd in COMMANDS.values()} | {"bsf_limits"}
        if len(tools) != 7 or {x["name"] for x in tools} != expected:
            raise ValueError("Missing or unexpected tools")
        return compact(tools)

    def call(self, task):
        result = self.send("tools/call", tool(task))
        if result.get("isError"):
            raise ValueError("MCP call failed")
        return result["content"][0]["text"]

    def close(self):
        self.process.stdin.close()
        self.process.stdout.close()
        try:
            if self.process.wait(timeout=10):
                raise ValueError("MCP shutdown failed")
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise


@contextmanager
def rss(peak):
    """Sample all client descendants, never the Python parent/server. Separate from timing."""
    import psutil

    stop = threading.Event()
    parent = psutil.Process()

    def sample():
        while not stop.is_set():
            total = 0
            for child in parent.children(recursive=True):
                try:
                    total += child.memory_info().rss
                except psutil.NoSuchProcess:
                    pass
            peak.append(total)
            stop.wait(.0005)

    worker = threading.Thread(target=sample)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()


class Bench:
    def __init__(self, host, root, port, exe, sf):
        self.host, self.root, self.exe, self.sf = host, root, exe, sf
        self.sf_env, self.bsf_env = setup(root, port)
        self.client = None

    def invoke(self, task, arm, cold=False):
        if cold and arm == "cli" and task == "ctx":
            # Charge one cold identity check in every modeled CLI session.
            for path in (self.root / "cache/bloodforce/verified").glob("*"):
                if path.is_file():
                    path.unlink()
        if cold and task == "schema":
            cache = self.root / "cache/bloodforce"
            for path in cache.glob("cache.db*"):
                path.unlink()
        events = self.host.events
        events.clear()
        connections = self.host.connections
        started = time.perf_counter_ns()
        if arm in ("sf", "jq"):
            outputs = [pipeline([self.sf, *args, "--json"], self.root, self.sf_env,
                                expression if arm == "jq" else None) for args, expression in SF[task]]
        elif arm == "cli":
            outputs = [pipeline([self.exe, *cli(task)], self.root, self.bsf_env)]
        else:
            if cold and task == "ctx":
                self.client = Client(self.exe, self.root, self.bsf_env)
                self.schema = self.client.initialize()
            outputs = [self.client.call(task)]
        elapsed = (time.perf_counter_ns() - started) / 1e6
        warm_schema = task == "schema" and arm in ("cli", "mcp") and not cold
        if (not events and not warm_schema) or any(method == "error" for method, _ in events):
            raise ValueError(f"{task}/{arm}: missing or invalid fixture request: {events}")
        if warm_schema and events:
            raise ValueError(f"{arm}: warm schema unexpectedly contacted the fixture")
        if arm in ("cli", "mcp") and task == "ctx" and cold != (("GET", "identity") in events):
            raise ValueError(f"{arm}: unexpected identity cache behavior")
        if task == "schema" and arm in ("cli", "mcp"):
            if cold != any(path.endswith("/describe") for _, path in events):
                raise ValueError("Unexpected schema cache behavior")
        if answer(task, arm, outputs) != EXPECTED[task]:
            raise ValueError(f"{task}/{arm}: answer mismatch")
        if any(self.sf_env["SF_ACCESS_TOKEN"] in out for out in outputs):
            raise ValueError("Fixture session echoed")
        prompt = sum(tokens(f) for _, f in SF[task]) if arm == "jq" else 0
        return dict(ms=elapsed, output=sum(tokens(out) for out in outputs), filter=prompt,
                    requests=len(events), connections=self.host.connections - connections)

    def sweep(self, arms, rng, record, profile=False):
        # Contiguous MCP block keeps measurements of other process trees isolated.
        for arm in arms:
            tasks = list(COMMANDS)
            rng.shuffle(tasks)
            if arm in ("mcp", "cli"):
                # First orientation + first describe charge identity and
                # principal discovery once; shuffle the remaining warm work.
                tasks[:0] = ["first", "miss"]
            try:
                for label in tasks:
                    task = {"first": "ctx", "miss": "schema"}.get(label, label)
                    cold = task != label
                    if profile:
                        samples = []
                        with rss(samples):
                            self.invoke(task, arm, cold)
                        # A short-lived client can exit before the first poll.
                        record[f"{arm}.{label}"].append(max(samples, default=0))
                    else:
                        record[f"{arm}.{label}"].append(self.invoke(task, arm, cold))
            finally:
                if arm == "mcp" and self.client:
                    self.client.close()
                    self.client = None


def summarize(samples, peaks, schema):
    rows = {}
    for name, values in samples.items():
        times = sorted(x["ms"] for x in values)
        if not max(peaks[name], default=0):
            raise ValueError(f"No RSS observation for {name}; repeat profiling")
        rows[name] = dict(p50=statistics.median(times), p95=times[math.ceil(len(times) * .95) - 1],
                          rss=max(peaks[name]), **{key: statistics.median(x[key] for x in values)
                                                  for key in ("output", "filter", "requests", "connections")})
    model = {}
    for arm in ARMS:
        if arm + ".ctx" not in rows:
            continue
        counts = MIX.copy()
        if arm in ("cli", "mcp"):
            counts.update(first=1, ctx=0, miss=1, schema=3)
        model[arm] = {key: sum(rows[f"{arm}.{task}"][key] * count for task, count in counts.items())
                      for key in ("p50", "output", "filter", "requests", "connections")}
        model[arm]["tokens"] = model[arm]["output"] + model[arm]["filter"] + (schema if arm == "mcp" else 0)
    return dict(rows=rows, session=model, schema=schema, samples=samples, peak_bytes=peaks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf-prefix", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=50)
    parser.add_argument("--native-only", action="store_true", help="repeat changed arms only")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    modules = args.sf_prefix.resolve() / "node_modules"
    if json.loads((modules / "@salesforce/cli/package.json").read_text())["version"] != SF_VERSION:
        parser.error("unexpected Salesforce CLI version")
    rng = random.Random(42)
    arms = list(ARMS[2:] if args.native_only else ARMS)
    with tempfile.TemporaryDirectory() as temp, serve() as (host, port):
        work = Path(temp)
        exe = adapter.build(work, port)
        project = work / "project"
        bench = Bench(host, project, port, exe, modules / ".bin/sf")
        # Discard a full differential sweep before timing. Repeat all checks on every sample.
        bench.sweep(arms, rng, defaultdict(list))
        print("Parity passed", flush=True)
        peaks = defaultdict(list)
        samples = defaultdict(list)
        for _ in range(3):
            bench.sweep(arms, rng, peaks, profile=True)
        for i in range(args.runs):
            rng.shuffle(arms)
            bench.sweep(arms, rng, samples)
            if i % 5 == 0:
                print(i + 1, "paired runs", flush=True)
        result = summarize(samples, peaks, tokens(bench.schema))
        args.out.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result["session"], indent=2))


if __name__ == "__main__":
    main()
