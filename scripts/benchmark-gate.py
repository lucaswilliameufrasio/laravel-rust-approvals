#!/usr/bin/env python3
"""Run a k6 campaign against disposable release-mode Gate processes."""

import argparse
from contextlib import closing
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "target"
SCENARIO = ROOT / "scripts/performance/gate.js"
# Rates are counts per five-second interval.
PROFILES = {
    "smoke": {"read": (20, [25]), "workflow": (20, [2])},
    "baseline": {"read": (40, [100]), "workflow": (40, [4])},
    "ladder": {"read": (30, [25, 100, 400]), "workflow": (30, [2, 4, 8, 16])},
}
LATENCIES = {
    "journey": "Complete iteration",
    "list": "GET list",
    "detail": "GET detail",
    "form": "GET submission form",
    "create": "POST submission",
    "review": "GET reviewer detail (waiting probe)",
    "create_to_waiting": "Submission ACK → observed suspended",
    "decide": "POST decision",
    "poll": "GET deploy status",
    "decision_to_deploy": "Decision POST start → observed deploy",
    "ack_to_deploy": "Decision ACK → observed deploy",
}


def run(*command):
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def start(command, output, cwd, env):
    with output.open("w") as log:
        return subprocess.Popen(command, cwd=cwd, env=env, stdout=log, stderr=log, start_new_session=True)


def stop(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)


def wait_http(log, server):
    client = build_opener(ProxyHandler({}))
    for _ in range(140):
        if server.poll() is not None:
            break
        match = re.search(r"Server running at `(http://127\.0\.0\.1:\d+)`", log.read_text())
        if not match:
            time.sleep(0.1)
            continue
        origin = match[1]
        try:
            with client.open(origin, timeout=1) as response:
                if response.read().decode() == "Gate — deployment approvals":
                    return origin
        except URLError:
            time.sleep(0.1)
    raise RuntimeError("isolated HTTP server not ready; check server.log")


def queue_sample(db):
    waiting, ready, future, reserved, oldest = db.execute(
        """SELECT (SELECT count(*) FROM workflow_runs WHERE status='waiting'),
                  count(*) FILTER (WHERE reserved_at IS NULL AND julianday(available_at)<=julianday('now')),
                  count(*) FILTER (WHERE reserved_at IS NULL AND julianday(available_at)>julianday('now')),
                  count(*) FILTER (WHERE reserved_at IS NOT NULL),
                  coalesce(max((julianday('now')-julianday(available_at))*86400)
                      FILTER (WHERE reserved_at IS NULL AND julianday(available_at)<=julianday('now')),0)
           FROM jobs"""
    ).fetchone()
    outstanding = db.execute(
        "SELECT count(*) FROM approval_requests WHERE workflow_id IS NULL OR signal_pending"
    ).fetchone()[0]
    return {
        "waiting": waiting, "ready": ready, "future": future, "reserved": reserved,
        "oldest_ready_seconds": round(oldest, 3), "undelivered": outstanding,
    }


def process_sample(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        cpu = (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK")
        rss = int(stat[21]) * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
        return round(cpu, 3), round(rss, 2)
    except FileNotFoundError:
        return None, None


def outcomes(db):
    approvals, decided, events, deployed = db.execute(
        """SELECT count(*),
                  count(*) FILTER (WHERE status='approved'),
                  count(*) FILTER (WHERE EXISTS (
                      SELECT 1 FROM approval_events e WHERE e.approval_id=a.id AND e.phase='final' AND e.kind='approved'
                  )),
                  count(*) FILTER (WHERE EXISTS (
                      SELECT 1 FROM simulated_deploys d WHERE d.approval_id=a.id
                  ))
           FROM approval_requests a WHERE version='bench-run'"""
    ).fetchone()
    failed = db.execute("SELECT count(*) FROM failed_jobs").fetchone()[0]
    states = dict(db.execute("SELECT status, count(*) FROM workflow_runs GROUP BY status"))
    return {"approvals": approvals, "decided": decided, "events": events, "deployed": deployed,
            "failed_jobs": failed, "workflow_states": states}


def measure(load, processes, db, folder, seconds):
    deadline = time.monotonic() + seconds + 115
    rows = []
    start_time = time.monotonic()
    while load.poll() is None:
        if time.monotonic() >= deadline:
            raise RuntimeError("k6 exceeded campaign timeout")
        row = {"elapsed_seconds": round(time.monotonic() - start_time, 2), **queue_sample(db)}
        for role, process in processes.items():
            cpu, rss = process_sample(process.pid)
            row[f"{role}_cpu_seconds"] = cpu
            row[f"{role}_rss_mib"] = rss
        rows.append(row)
        time.sleep(1)
    if rows:
        with (folder / "resources.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    peaks = {}
    columns = sorted(rows[0].keys() - {"elapsed_seconds"}) if rows else []
    for key in columns:
        values = [row[key] for row in rows if row[key] is not None]
        if values:
            peaks[key] = max(values)
    return peaks


def drained_sample(db):
    for _ in range(25):
        sample = queue_sample(db)
        if not any(sample[key] for key in ("ready", "reserved", "undelivered")):
            return sample
        time.sleep(0.2)
    return queue_sample(db)


def phase(backend, program, scenario, rate, seconds, folder):
    folder.mkdir()
    env = {
        "PATH": os.environ["PATH"], "BCRYPT_ROUNDS": "4",
        "GATE_SCENARIO": scenario, "GATE_RATE": str(rate),
        "GATE_SECONDS": str(seconds), "GATE_VUS": "5", "GATE_K6_RESULT": str(folder / "k6.json"),
    }
    totals = {}
    peaks = {}
    after = {}
    database_info = {}
    load_status = None
    error = None
    with tempfile.TemporaryDirectory(prefix="gate-bench-", dir=TARGET) as directory:
        scratch = Path(directory)
        (scratch / "database").mkdir()
        examples = ROOT / "go" if backend == "go" else ROOT
        shutil.copyfile(examples / ".env.example", scratch / ".env")
        for asset in ("resources", "public"):
            (scratch / asset).symlink_to(ROOT / asset, target_is_directory=True)
        processes = {}
        try:
            with (folder / "setup.log").open("w") as log:
                for args in [["key:generate"], ["migrate"], ["db:seed", "demo"]]:
                    subprocess.run([program, *args], cwd=scratch, env=env, stdout=log, stderr=log,
                                   check=True, timeout=30)
            server_log = folder / "server.log"
            processes["server"] = start([program, "serve", "--host", "127.0.0.1", "--port", "0"],
                                        server_log, scratch, env)
            origin = wait_http(server_log, processes["server"])
            env.update(APP_URL=origin, GATE_ORIGIN=origin)
            for role, args in {
                "worker": ["queue:work", "database", "--concurrency=1", "--sleep=1"],
                "scheduler": ["schedule:work", "--quiet"],
            }.items():
                processes[role] = start([program, *args], folder / f"{role}.log", scratch, env)
            processes["k6"] = start(["k6", "run", "--quiet", str(SCENARIO)], folder / "k6.log", scratch, env)
            database = scratch / "database" / ("gate-go.sqlite" if backend == "go" else "gate.sqlite")
            with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=5)) as db:
                peaks = measure(processes["k6"], processes, db, folder, seconds)
                load_status = processes["k6"].returncode
                after = drained_sample(db)
                totals = outcomes(db)
                wal = database.with_name(database.name + "-wal")
                database_info = {
                    "journal": db.execute("PRAGMA journal_mode").fetchone()[0],
                    "database_bytes": database.stat().st_size,
                    "wal_bytes": wal.stat().st_size if wal.exists() else 0,
                }
                if any(after[key] for key in ("ready", "reserved", "undelivered")):
                    error = "ready, reserved or undelivered work remained after the campaign"
        except (OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
            # Public artifacts must not capture process arguments, paths or database errors.
            error = f"Benchmark process or observer failed ({type(exc).__name__}); check local logs"
        finally:
            for process in reversed(processes.values()):
                stop(process)

    raw = folder / "k6.json"
    metrics = json.loads(raw.read_text()).get("metrics", {}) if raw.is_file() else {}
    stats = {name: entry["values"] for name, entry in metrics.items() if name.startswith("gate_")}
    started = stats.get("gate_started", {}).get("count", 0)
    completed = stats.get("gate_completed", {}).get("count", 0)
    dropped = metrics.get("dropped_iterations", {}).get("values", {}).get("count", 0)
    planned = rate * seconds // 5
    measured_http = stats.get("gate_http_requests", {}).get("count", 0)
    expected_writes = completed if scenario == "workflow" else 0
    consistent = bool(totals) and totals["failed_jobs"] == 0 and all(
        totals[key] == expected_writes for key in ("approvals", "decided", "events", "deployed")
    ) and totals["workflow_states"].get("completed", 0) == expected_writes
    if not consistent:
        error = error or "SQLite outcomes did not match completed iterations"
    return {
        "scenario": scenario, "arrivals_per_second": rate / 5, "duration_seconds": seconds,
        "planned": planned, "offered": started + dropped, "started": started,
        "completed": completed, "dropped": dropped, "incomplete": started - completed,
        "completed_per_load_second": round(completed / seconds, 3),
        "http_requests_per_load_second": round(measured_http / seconds, 3),
        "metrics": stats, "sqlite": totals, "database": database_info, "queue_after_drain": after,
        "peaks": peaks, "k6_exit": load_status, "error": error,
        # k6 can dispatch once more at the exact end of the configured window.
        "passed": error is None and load_status == 0 and started == completed and started >= planned and dropped == 0,
    }


def write_report(folder, report):
    headline = "PASS" if report["passed"] else "FAIL"
    lines = [
        f"# Gate performance — {report['backend']} / {report['profile']} ({headline})", "",
        f"Commit `{report['commit']}` (dirty: {report['dirty']}) · {report['started_at']} "
        f"· {report['platform']} · {report['cpu_count']} available logical CPUs · release",
        "", f"Toolchain: `{report['backend_toolchain']}` · Node `{report['node']}` · k6 `{report['k6']}`.",
        f"Binary: {report.get('binary_mib', '—')} MiB (optimized build).",
        "", "| Scenario | Target/s | Offered | Started | OK | Incomplete | Dropped | OK/load s | p50 / p95 / p99 (ms) | Result |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    for item in report["phases"]:
        latencies = percentiles(item["metrics"].get("gate_journey_ms", {}))
        lines.append(
            f"| {item['scenario']} | {item['arrivals_per_second']:g} | {item['offered']} | {item['started']} | "
            f"{item['completed']} | {item['incomplete']} | {item['dropped']} | {item['completed_per_load_second']:g} | {latencies} | "
            f"{'PASS' if item['passed'] else 'FAIL'} |"
        )
    for item in report["phases"]:
        metrics = item["metrics"]
        lines.extend(["", f"### {item['scenario']} · {item['arrivals_per_second']:g}/s · {item['duration_seconds']} s", "",
                      "| Measurement | Samples | p50 / p95 / p99 (ms) | Max (ms) |", "| --- | ---: | --- | ---: |"])
        for key, label in LATENCIES.items():
            values = metrics.get(f"gate_{key}_ms", {})
            if values.get("count"):
                lines.append(f"| {label} | {values['count']} | {percentiles(values)} | {values['max']:.1f} |")

        codes = metric_counts(metrics, "gate_http_requests", "status")
        errors = metric_counts(metrics, "gate_journey_errors", "reason")
        polls = metrics.get("gate_workflow_polls", {})
        lines.extend(["", f"- HTTP requests (measured): **{metrics.get('gate_http_requests', {}).get('count', 0)}** "
                      f"({item['http_requests_per_load_second']:g}/load s); status counts: {codes or 'none'}. "
                      f"Journey errors: {errors or 'none'}."])
        if polls:
            lines.append(f"- Workflow polls per completion (median / p95 / max): "
                         f"{polls['med']:g} / {polls['p(95)']:.1f} / {polls['max']:g}.")
        queue = ("ready", "reserved", "future", "undelivered", "waiting", "oldest_ready_seconds")
        for label, data in (("Queue peaks", item["peaks"]), ("After drain", item["queue_after_drain"])):
            lines.append(f"- {label}: " + ", ".join(f"{key}={data.get(key, '—')}" for key in queue) + ".")
        totals = item["sqlite"]
        lines.append("- SQLite invariants: " + ", ".join(
            f"{key}={totals.get(key, '—')}" for key in ("approvals", "decided", "events", "deployed", "failed_jobs"))
            + f"; workflow states: {totals.get('workflow_states', {})}; storage: {item['database']}.")
        lines.extend(["", "| Process | Sampled cumulative CPU (s) | Peak sampled RSS (MiB) |",
                      "| --- | ---: | ---: |"])
        for role in ("server", "worker", "scheduler", "k6"):
            cpu = item["peaks"].get(f"{role}_cpu_seconds", "—")
            rss = item["peaks"].get(f"{role}_rss_mib", "—")
            lines.append(f"| {role} | {cpu} | {rss} |")
    lines.extend(["", "Throughput uses the configured load duration; resource samples include warmup and drain. "
                  "Workflow timings include polling. This is a loopback test with synthetic data."])
    failures = [item for item in report["phases"] if not item["passed"]]
    for item in failures:
        label = f"{item['scenario']} at {item['arrivals_per_second']:g}/s"
        error = item["error"] or f"threshold or arrival check failed (k6 exit: {item['k6_exit']})"
        lines.extend(["", f"- **{label}:** {error}."])
    (folder / "summary.md").write_text("\n".join(lines) + "\n")
    (folder / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print("\n".join(lines), flush=True)
    print(f"Evidence: {folder.relative_to(ROOT)}", flush=True)


def percentiles(values):
    return " / ".join(f"{values[key]:.1f}" if key in values else "—" for key in ("med", "p(95)", "p(99)"))


def metric_counts(metrics, name, tag):
    return ", ".join(
        f"{key.split(':', 1)[1][:-1]}={values['count']}"
        for key, values in sorted(metrics.items())
        if key.startswith(f"{name}{{{tag}:") and values.get("count")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="smoke")
    parser.add_argument("--backend", choices=("rust", "go"), default="rust")
    options = parser.parse_args()
    backend = options.backend
    started_at = datetime.now(timezone.utc)
    folder = TARGET / "performance" / started_at.strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    report = {
        "schema_version": 3, "backend": backend, "profile": options.profile, "started_at": started_at.isoformat(),
        "commit": run("git", "rev-parse", "HEAD"), "dirty": bool(run("git", "status", "--porcelain")),
        "platform": f"{platform.system()} {platform.machine()}", "cpu_count": len(os.sched_getaffinity(0)),
        "backend_toolchain": run("go", "version") if backend == "go" else run("rustc", "--version"),
        "node": run("node", "--version"),
        "python": platform.python_version(), "k6": run("k6", "version"), "build": "release",
        "phases": [], "passed": True,
    }
    try:
        for command in (["npm", "ci"], ["npm", "run", "build"]):
            subprocess.run(command, cwd=ROOT, check=True, timeout=600)
        if backend == "go":
            program = TARGET / "release/gate-go"
            program.parent.mkdir(exist_ok=True)
            subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-o", program, "."],
                           cwd=ROOT / "go", check=True, timeout=600)
        else:
            program = TARGET / "release/laravel-rust-approvals"
            subprocess.run(["cargo", "build", "--release", "--locked", "--target-dir", "target"],
                           cwd=ROOT, check=True, timeout=600)
        report["binary_mib"] = round(program.stat().st_size / 1048576, 2)
        for scenario, (seconds, rates) in PROFILES[options.profile].items():
            for rate in rates:
                print(f"{backend}/{scenario}: {rate / 5:g} arrivals/s for {seconds}s", flush=True)
                result = phase(backend, program, scenario, rate, seconds, folder / f"{scenario}-{rate}")
                report["phases"].append(result)
                if not result["passed"]:
                    report["passed"] = False
                    break
    except (OSError, subprocess.SubprocessError, KeyboardInterrupt):
        report["passed"] = False
        raise
    finally:
        write_report(folder, report)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    raise SystemExit(main())
