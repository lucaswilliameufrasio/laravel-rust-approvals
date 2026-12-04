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
BACKEND = "rust" if (ROOT / "Cargo.toml").is_file() else "go"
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
SERVER_LATENCIES = {
    "persisted_submission_to_waiting": "Submission written → workflow waiting",
    "persisted_decision_to_deploy": "Decision written → deploy written",
    "persisted_decision_to_completion": "Decision written → workflow completed",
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


def install_timing_triggers(database):
    # Instrument only this disposable benchmark database. Each timestamp is written
    # in the same transaction as the milestone, without a separate commit.
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""
            CREATE TABLE benchmark_approval_times (
                approval_id INTEGER PRIMARY KEY,
                submitted_ms REAL NOT NULL,
                decided_ms REAL,
                deployed_ms REAL
            );
            CREATE TABLE benchmark_workflow_times (
                run_id TEXT PRIMARY KEY NOT NULL,
                waiting_ms REAL,
                completed_ms REAL
            );
            CREATE TRIGGER benchmark_submission AFTER INSERT ON approval_requests
            WHEN NEW.version = 'bench-run' BEGIN
                INSERT INTO benchmark_approval_times (approval_id, submitted_ms)
                VALUES (NEW.id, unixepoch('subsec') * 1000);
            END;
            CREATE TRIGGER benchmark_decision AFTER UPDATE OF status ON approval_requests
            WHEN OLD.status = 'pending' AND NEW.status = 'approved' BEGIN
                UPDATE benchmark_approval_times SET decided_ms = unixepoch('subsec') * 1000
                WHERE approval_id = NEW.id;
            END;
            CREATE TRIGGER benchmark_deploy AFTER INSERT ON simulated_deploys BEGIN
                UPDATE benchmark_approval_times SET deployed_ms = unixepoch('subsec') * 1000
                WHERE approval_id = NEW.approval_id;
            END;
            CREATE TRIGGER benchmark_workflow AFTER UPDATE OF status ON workflow_runs
            WHEN NEW.workflow = 'gate.deployment.v1' AND NEW.status IN ('waiting', 'completed')
                 AND OLD.status <> NEW.status BEGIN
                INSERT INTO benchmark_workflow_times (run_id, waiting_ms, completed_ms) VALUES (
                    NEW.id,
                    CASE WHEN NEW.status = 'waiting' THEN unixepoch('subsec') * 1000 END,
                    CASE WHEN NEW.status = 'completed' THEN unixepoch('subsec') * 1000 END
                )
                ON CONFLICT (run_id) DO UPDATE SET
                    waiting_ms = coalesce(waiting_ms, excluded.waiting_ms),
                    completed_ms = coalesce(completed_ms, excluded.completed_ms);
            END;
        """)


def server_latencies(db):
    samples = {name: [] for name in SERVER_LATENCIES}
    for values in db.execute("""
        SELECT w.waiting_ms - t.submitted_ms, t.deployed_ms - t.decided_ms, w.completed_ms - t.decided_ms
        FROM benchmark_approval_times t JOIN approval_requests a ON a.id = t.approval_id
        JOIN benchmark_workflow_times w ON w.run_id = a.workflow_id
    """):
        for name, value in zip(samples, values):
            if value is not None and value >= 0:
                samples[name].append(value)

    metrics = {}
    for name, values in samples.items():
        if not values:
            metrics[name] = {"count": 0}
            continue
        values.sort()
        summary = {"count": len(values), "max": round(values[-1], 2)}
        for key, percentile in (("med", 0.50), ("p(95)", 0.95), ("p(99)", 0.99)):
            position = percentile * (len(values) - 1)
            lower = int(position)
            upper = min(lower + 1, len(values) - 1)
            summary[key] = round(values[lower] + (values[upper] - values[lower]) * (position - lower), 2)
        metrics[name] = summary
    return metrics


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


def phase(backend, program, scenario, rate, seconds, folder, *, server_timing=False, poll_ms=250,
          vus=5, app_cpus=None, k6_cpus=None):
    folder.mkdir()
    env = {
        "PATH": os.environ["PATH"], "BCRYPT_ROUNDS": "4",
        "GATE_SCENARIO": scenario, "GATE_RATE": str(rate),
        "GATE_SECONDS": str(seconds), "GATE_VUS": str(vus), "GATE_K6_RESULT": str(folder / "k6.json"),
        "GATE_POLL_MS": str(poll_ms),
    }
    totals = {}
    peaks = {}
    after = {}
    database_info = {}
    timings = {}
    load_status = None
    error = None
    app_prefix = ["taskset", "-c", app_cpus] if app_cpus else []
    k6_prefix = ["taskset", "-c", k6_cpus] if k6_cpus else []
    with tempfile.TemporaryDirectory(prefix="gate-bench-", dir=TARGET) as directory:
        scratch = Path(directory)
        (scratch / "database").mkdir()
        shutil.copyfile(ROOT / ".env.example", scratch / ".env")
        for asset in ("resources", "public"):
            (scratch / asset).symlink_to(ROOT / asset, target_is_directory=True)
        processes = {}
        instrumented = server_timing and scenario == "workflow"
        database = scratch / "database" / ("gate-go.sqlite" if backend == "go" else "gate.sqlite")
        try:
            with (folder / "setup.log").open("w") as log:
                for args in [["key:generate"], ["migrate"], ["db:seed", "demo"]]:
                    subprocess.run([program, *args], cwd=scratch, env=env, stdout=log, stderr=log,
                                   check=True, timeout=30)
            if instrumented:
                install_timing_triggers(database)
            server_log = folder / "server.log"
            processes["server"] = start([*app_prefix, program, "serve", "--host", "127.0.0.1", "--port", "0"],
                                        server_log, scratch, env)
            origin = wait_http(server_log, processes["server"])
            env.update(APP_URL=origin, GATE_ORIGIN=origin)
            for role, args in {
                "worker": ["queue:work", "database", "--concurrency=1", "--sleep=1"],
                "scheduler": ["schedule:work", "--quiet"],
            }.items():
                processes[role] = start([*app_prefix, program, *args], folder / f"{role}.log", scratch, env)
            processes["k6"] = start([*k6_prefix, "k6", "run", "--quiet", str(SCENARIO)],
                                    folder / "k6.log", scratch, env)
            with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=5)) as db:
                peaks = measure(processes["k6"], processes, db, folder, seconds)
                load_status = processes["k6"].returncode
                after = drained_sample(db)
                totals = outcomes(db)
                if instrumented:
                    timings = server_latencies(db)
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
    if instrumented and (not timings or any(stat["count"] != completed for stat in timings.values())):
        error = error or "SQLite timing sample counts did not match completed iterations"
    return {
        "scenario": scenario, "arrivals_per_second": rate / 5, "duration_seconds": seconds,
        "planned": planned, "offered": started + dropped, "started": started,
        "completed": completed, "dropped": dropped, "incomplete": started - completed,
        "completed_per_load_second": round(completed / seconds, 3),
        "http_requests_per_load_second": round(measured_http / seconds, 3),
        "k6_peak_sampled_vus": metrics.get("vus", {}).get("values", {}).get("max"),
        "metrics": stats, "sqlite": totals, "database": database_info, "queue_after_drain": after,
        "server_latencies_ms": timings,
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
        f"k6 preallocated VUs: {report['configured_vus']}."
        + (f" Client polling interval: {report['poll_ms']} ms." if report["profile"] != "custom-read" else ""),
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
        if item["server_latencies_ms"]:
            for key, label in SERVER_LATENCIES.items():
                values = item["server_latencies_ms"][key]
                maximum = f"{values['max']:.1f}" if values["count"] else "—"
                lines.append(f"| SQLite: {label} | {values['count']} | {percentiles(values)} | {maximum} |")

        codes = metric_counts(metrics, "gate_http_requests", "status")
        errors = metric_counts(metrics, "gate_journey_errors", "reason")
        polls = metrics.get("gate_workflow_polls", {})
        lines.extend(["", f"- HTTP requests (measured): **{metrics.get('gate_http_requests', {}).get('count', 0)}** "
                      f"({item['http_requests_per_load_second']:g}/load s); status counts: {codes or 'none'}. "
                      f"Journey errors: {errors or 'none'}."])
        sampled_vus = item["k6_peak_sampled_vus"]
        if sampled_vus is not None:
            lines.append(f"- Peak sampled active VUs: **{sampled_vus}**.")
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--profile", choices=PROFILES)
    mode.add_argument("--read-http-rps", type=int, metavar="RATE",
                      help="offer this many read requests/s (two requests per iteration; even rate)")
    parser.add_argument("--backend", choices=(BACKEND,), default=BACKEND)
    parser.add_argument("--server-timing", action="store_true", help="record workflow milestones inside SQLite")
    parser.add_argument("--poll-ms", type=int, default=250, metavar="MS", help="client polling interval (20–1000 ms)")
    parser.add_argument("--duration", type=int, metavar="SECONDS", help="read-only load duration (5–180 seconds)")
    parser.add_argument("--vus", type=int, metavar="COUNT", help="preallocated read-only virtual users (1–2048)")
    parser.add_argument("--app-cpus", metavar="LIST", help="optional taskset CPU list for the app processes")
    parser.add_argument("--k6-cpus", metavar="LIST", help="optional taskset CPU list for the load generator")
    options = parser.parse_args()
    if not 20 <= options.poll_ms <= 1000:
        parser.error("--poll-ms must be between 20 and 1000")
    profile = options.profile or "smoke"
    workload = PROFILES[profile]
    vus = 5
    if options.read_http_rps is not None:
        if not 2 <= options.read_http_rps <= 100_000 or options.read_http_rps % 2:
            parser.error("--read-http-rps must be even and between 2 and 100000")
        duration = 45 if options.duration is None else options.duration
        vus = 512 if options.vus is None else options.vus
        if not 5 <= duration <= 180 or not 1 <= vus <= 2048:
            parser.error("read-only duration must be 5–180 seconds and VUs must be 1–2048")
        profile = "custom-read"
        workload = {"read": (duration, [options.read_http_rps * 5 // 2])}
    elif options.duration is not None or options.vus is not None:
        parser.error("--duration and --vus require --read-http-rps")
    backend = options.backend
    started_at = datetime.now(timezone.utc)
    folder = TARGET / "performance" / started_at.strftime("%Y%m%dT%H%M%S.%fZ")
    folder.mkdir(parents=True)
    report = {
        "schema_version": 3, "backend": backend, "profile": profile, "started_at": started_at.isoformat(),
        "commit": subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=ROOT,
                                 capture_output=True, text=True, check=False).stdout.strip() or None,
        "dirty": bool(run("git", "status", "--porcelain")),
        "platform": f"{platform.system()} {platform.machine()}", "cpu_count": len(os.sched_getaffinity(0)),
        "backend_toolchain": run("go", "version") if backend == "go" else run("rustc", "--version"),
        "node": run("node", "--version"),
        "python": platform.python_version(), "k6": run("k6", "version"), "build": "release",
        "phases": [], "passed": True, "poll_ms": options.poll_ms, "server_timing": options.server_timing,
        "configured_vus": vus,
    }
    try:
        for command in (["npm", "ci"], ["npm", "run", "build"]):
            subprocess.run(command, cwd=ROOT, check=True, timeout=600)
        if backend == "go":
            program = TARGET / "release/gate-go"
            program.parent.mkdir(exist_ok=True)
            subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-o", program, "."],
                           cwd=ROOT, check=True, timeout=600)
        else:
            program = TARGET / "release/laravel-rust-approvals"
            subprocess.run(["cargo", "build", "--release", "--locked", "--target-dir", "target"],
                           cwd=ROOT, check=True, timeout=600)
        report["binary_mib"] = round(program.stat().st_size / 1048576, 2)
        for scenario, (seconds, rates) in workload.items():
            for rate in rates:
                print(f"{backend}/{scenario}: {rate / 5:g} arrivals/s for {seconds}s", flush=True)
                result = phase(backend, program, scenario, rate, seconds, folder / f"{scenario}-{rate}",
                               server_timing=options.server_timing, poll_ms=options.poll_ms,
                               vus=vus, app_cpus=options.app_cpus, k6_cpus=options.k6_cpus)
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
