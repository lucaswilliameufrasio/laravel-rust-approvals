#!/usr/bin/env python3
"""Exercise the real HTTP, queue and SQLite process boundaries."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "target"
BINARY = TARGET / "debug/laravel-rust-approvals"
SCRATCH = None
DB = None
BACKEND = "rust"
ENV = {"PATH": os.environ["PATH"], "BCRYPT_ROUNDS": "4", "GATE_MANUAL_RELAY": "true"}
PASSWORD = "gate-demo-2026"


def run(*args):
    subprocess.run([BINARY, *args], cwd=SCRATCH, env=ENV, check=True, timeout=25)


def query(statement, parameters=()):
    with closing(sqlite3.connect(DB, timeout=5)) as connection, connection:
        return connection.execute(statement, parameters).fetchall()


def scalar(statement, parameters=()):
    return query(statement, parameters)[0][0]


def expect_eventually(description, check):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if check():
            print(description, flush=True)
            return
        time.sleep(0.15)
    raise AssertionError(description)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Browser:
    def __init__(self, origin):
        self.origin = origin
        self.cookies = CookieJar()
        self.client = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.cookies), NoRedirect())

    def request(self, path, data=None, csrf=True, validation_json=False):
        headers = {"Accept": "text/html"}
        if validation_json:
            headers["Accept"] = "application/json"
        if data is not None:
            headers["Content-Type"] = "application/json"
            if csrf:
                token = next(c.value for c in self.cookies if c.name == "XSRF-TOKEN")
                headers["X-XSRF-TOKEN"] = unquote(token)
        request = Request(
            self.origin + path,
            headers=headers,
            data=json.dumps(data).encode() if data is not None else None,
        )
        try:
            response = self.client.open(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            return response.code, response.headers, response.read().decode()

    def sign_in(self, email):
        assert self.request("/login")[0] == 200
        code, headers, body = self.request("/login", {"email": email, "password": PASSWORD})
        assert code in (302, 303), (code, body[:250])
        assert headers["Location"].endswith("/approvals"), headers["Location"]
        assert self.page("/approvals")["user"]["email"] == email

    def page(self, path, status=200):
        code, _, body = self.request(path)
        assert code == status, (path, code, body[:250])
        match = re.search(r'<script data-page="app" type="application/json">(.*?)</script>', body)
        assert match, path
        return json.loads(match.group(1))["props"]


def start_process(label, *args, manual_relay=True):
    env = dict(ENV, GATE_MANUAL_RELAY=str(manual_relay).lower())
    with (SCRATCH / f"{label}.log").open("w") as log:
        return subprocess.Popen([BINARY, *args], cwd=SCRATCH, env=env, stdout=log, stderr=log)


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def verify():
    examples = ROOT / "go" if BACKEND == "go" else ROOT
    shutil.copyfile(examples / ".env.example", SCRATCH / ".env")
    (SCRATCH / "database").mkdir()
    (SCRATCH / "resources").symlink_to(ROOT / "resources", target_is_directory=True)
    (SCRATCH / "public").symlink_to(ROOT / "public", target_is_directory=True)
    run("key:generate")
    run("migrate")
    run("db:seed", "demo")
    run("db:seed", "demo")
    assert scalar("SELECT count(*) FROM users") == 2
    query("""INSERT INTO users (name, email, password, role, created_at, updated_at)
             SELECT 'Carol Teste', 'carol@gate.test', password, 'approver', created_at, updated_at
             FROM users WHERE email = 'alice@gate.test'""")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    ENV["APP_URL"] = origin
    server = start_process("server", "serve", "--host", "127.0.0.1", "--port", str(port))
    worker = None
    try:
        guest = Browser(origin)

        def ready():
            try:
                return guest.request("/")[2] == "Gate — deployment approvals"
            except OSError:
                return False

        expect_eventually("HTTP inicial: 200", ready)
        code, headers, _ = guest.request("/approvals")
        assert code in (302, 303) and headers["Location"].endswith("/login")
        alice, bruno, carol = (Browser(origin) for _ in range(3))
        alice.sign_in("alice@gate.test")
        bruno.sign_in("bruno@gate.test")
        carol.sign_in("carol@gate.test")
        assert alice.page("/approvals")["approvals"] == []

        def payload(browser=alice):
            return {
                "submission_key": browser.page("/approvals/new")["submission_key"],
                "service": "checkout",
                "environment": "homologacao",
                "version": "v2.4.0",
                "justification": "Fixture de verificação de deploy.",
            }

        def create(browser, data):
            code, headers, body = browser.request("/approvals", data)
            assert code in (302, 303), (code, body[:250])
            return "/approvals/" + headers["Location"].rsplit("/", 1)[-1]

        data = payload()
        assert alice.request("/approvals", data, csrf=False)[0] == 419
        assert alice.request("/approvals", dict(data, version=" versão inválida "), validation_json=True)[0] == 422
        path = create(alice, data)
        assert create(alice, data) == path
        first_id = alice.page(path)["approval"]["id"]
        assert scalar("SELECT count(*) FROM approval_requests") == 1
        assert len(alice.page("/approvals?status=pending")["approvals"]) == 1
        assert alice.page("/approvals?status=expired")["approvals"] == []
        assert carol.request(path)[0] == 404

        def decision(outcome="approved", reason=""):
            return {"outcome": outcome, "reason": reason, "decision_key": str(uuid4())}

        action = path + "/decision"
        assert alice.request(action, decision())[0] == 403
        assert carol.request(action, decision())[0] == 404
        own = create(bruno, payload(bruno))
        assert bruno.request(own + "/decision", decision())[0] == 403
        assert carol.page(own)["can_decide"]
        print("Login isolado, 419, 422, replay de criação, filtros, 403, 404 e autoaprovação verificados.", flush=True)

        run("gate:reconcile")
        worker = start_process("worker-1", "queue:work", "database", "--sleep=1")
        first_pid = worker.pid

        def status_workflow(id):
            return scalar(
                """SELECT (SELECT status FROM workflow_runs WHERE id = approval_requests.workflow_id)
                   FROM approval_requests WHERE id = ?""", (id,),
            )

        expect_eventually("Workflow de aprovação em espera", lambda: status_workflow(first_id) == "waiting")
        run("gate:proof-control", "101")
        expect_eventually("Mesmo worker concluiu job independente", lambda: scalar(
            "SELECT count(*) FROM proof_checks WHERE id=101") == 1)
        assert status_workflow(first_id) == "waiting"
        stop(worker)
        assert status_workflow(first_id) == "waiting"
        assert scalar("SELECT count(*) FROM simulated_deploys") == 0

        competing = Browser(origin)
        competing.sign_in("bruno@gate.test")
        proposed = [decision(), decision("rejected", "Teste de concorrência")]
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda pair: pair[0].request(action, pair[1]),
                                      zip([bruno, competing], proposed)))
        codes = [response[0] for response in responses]
        assert sum(code in (302, 303) for code in codes) == 1 and codes.count(409) == 1, codes
        winner = next(item for item, code in zip(proposed, codes) if code in (302, 303))
        assert '"conflict":true' in responses[codes.index(409)][2]
        assert bruno.request(action, winner)[0] in (302, 303)
        assert bruno.request(action, dict(winner, reason="payload diferente"))[0] == 409

        # No relay has run since the web transaction committed and the worker was stopped.
        assert scalar("SELECT signal_pending FROM approval_requests WHERE id = ?", (first_id,)) == 1
        assert status_workflow(first_id) == "waiting"
        worker = start_process("worker-2", "queue:work", "database", "--sleep=1", manual_relay=False)
        assert worker.pid != first_pid
        expect_eventually(
            f"Decisão concorrente única ({winner['outcome']}), retomada nos PIDs {first_pid} → {worker.pid}",
            lambda: status_workflow(first_id) == "completed",
        )
        assert scalar("SELECT count(*) FROM approval_events WHERE approval_id=? AND phase='final'", (first_id,)) == 1
        assert scalar("SELECT count(*) FROM simulated_deploys WHERE approval_id=?", (first_id,)) == (
            1 if winner["outcome"] == "approved" else 0
        )
        stop(worker)
        worker = start_process("worker-faults", "queue:work", "database", "--sleep=1")

        early = create(alice, payload())
        early_id = alice.page(early)["approval"]["id"]
        assert bruno.request(early + "/decision", decision())[0] in (302, 303)
        assert status_workflow(early_id) is None
        run("gate:reconcile")
        # Emulate relay death after native start but before attaching its ID.
        query("UPDATE approval_requests SET workflow_id=NULL WHERE id=?", (early_id,))
        run("gate:reconcile")
        expect_eventually("Aprovação antecipada e recuperação da execução órfã", lambda: status_workflow(early_id) == "completed")
        assert scalar("SELECT count(*) FROM workflow_runs WHERE json_extract(input, '$.approval_id')=?", (early_id,)) == 1
        assert scalar("SELECT count(*) FROM simulated_deploys WHERE approval_id=?", (early_id,)) == 1

        replay = create(alice, payload())
        replay_id = alice.page(replay)["approval"]["id"]
        assert bruno.request(replay + "/decision", decision())[0] in (302, 303)
        # Save the effect, then reject the framework's checkpoint before ACK.
        # SQLite runs the insert trigger before handling the workflow's upsert.
        query("""CREATE TRIGGER reject_deploy_checkpoint BEFORE INSERT ON workflow_steps
                 WHEN NEW.name='persist simulated deployment' AND NEW.status='completed'
                 BEGIN SELECT RAISE(ABORT, 'injected checkpoint failure'); END""")
        run("gate:reconcile")
        expect_eventually("Deploy persistido antes da falha de checkpoint", lambda: (
            scalar("SELECT count(*) FROM simulated_deploys WHERE approval_id=?", (replay_id,)) == 1
            and status_workflow(replay_id) == "waiting"
        ))
        original_time = scalar("SELECT deployed_at FROM simulated_deploys WHERE approval_id=?", (replay_id,))
        query("DROP TRIGGER reject_deploy_checkpoint")
        expect_eventually("Retry do job concluiu após falha de checkpoint", lambda: status_workflow(replay_id) == "completed")
        assert query("SELECT deployed_at FROM simulated_deploys WHERE approval_id=?", (replay_id,)) == [(original_time,)]

        expires = create(alice, payload())
        expire_id = alice.page(expires)["approval"]["id"]
        # Set a short deadline before the run starts, then let Laravel drive the timeout.
        query("UPDATE approval_requests SET deadline=unixepoch()+4 WHERE id=?", (expire_id,))
        run("gate:reconcile")
        expect_eventually("Timeout nativo expirou uma aprovação do MVP", lambda: status_workflow(expire_id) == "completed")
        assert alice.page(expires)["approval"]["status"] == "expired"
        assert bruno.request(expires + "/decision", decision())[0] == 409
        assert scalar("SELECT count(*) FROM simulated_deploys WHERE approval_id=?", (expire_id,)) == 0

        rejected = create(alice, payload())
        rejected_id = alice.page(rejected)["approval"]["id"]
        assert bruno.request(rejected + "/decision", decision("rejected"), validation_json=True)[0] == 422
        assert bruno.request(rejected + "/decision", decision("rejected", "Sem evidência"))[0] in (302, 303)
        run("gate:reconcile")
        expect_eventually("Rejeição com motivo concluiu sem deploy", lambda: status_workflow(rejected_id) == "completed")
        assert scalar("SELECT count(*) FROM simulated_deploys WHERE approval_id=?", (rejected_id,)) == 0
        assert alice.page(rejected)["events"][-1]["reason"] == "Sem evidência"

        batch = [create(alice, payload()), create(alice, payload())]
        ids = tuple(alice.page(path)["approval"]["id"] for path in batch)
        query(f"""CREATE TRIGGER reject_relay_batch BEFORE UPDATE OF workflow_id ON approval_requests
                  WHEN NEW.id={ids[1]} AND NEW.workflow_id IS NOT NULL
                  BEGIN SELECT RAISE(ABORT, 'injected relay batch failure'); END""")
        failed_batch = subprocess.run([BINARY, "gate:reconcile"], cwd=SCRATCH, env=ENV,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
        assert failed_batch.returncode != 0
        assert scalar("SELECT count(*) FROM approval_requests WHERE id IN (?,?) AND workflow_id IS NULL", ids) == 2
        lookup = "SELECT count(*) FROM workflow_runs WHERE json_extract(input, '$.approval_id') IN (?,?)"
        assert scalar(lookup, ids) == 2
        query("DROP TRIGGER reject_relay_batch")
        run("gate:reconcile")
        expect_eventually("Lote recuperou os dois vínculos sem recriar execuções",
                          lambda: all(status_workflow(id) == "waiting" for id in ids))
        assert scalar(lookup, ids) == 2
        for batch_path in batch:
            assert bruno.request(batch_path + "/decision", decision())[0] in (302, 303)
        run("gate:reconcile")
        expect_eventually("Lote retomou as duas aprovações e gravou dois deploys",
                          lambda: all(status_workflow(id) == "completed" for id in ids))
        assert scalar("SELECT count(*) FROM simulated_deploys WHERE approval_id IN (?,?)", ids) == 2
        assert scalar("SELECT count(*) FROM approval_requests WHERE id IN (?,?) AND signal_pending", ids) == 0

        assert alice.request("/logout", {})[0] in (302, 303)
        assert alice.request(path)[0] in (302, 303)
        assert scalar("SELECT count(*) FROM failed_jobs") == 0
        assert "injected checkpoint failure" in (SCRATCH / "worker-faults.log").read_text()
    finally:
        stop(worker)
        stop(server)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("rust", "go"), default="rust")
    BACKEND = parser.parse_args().backend
    SCRATCH = Path(tempfile.mkdtemp(prefix=f"approvals.{BACKEND}.", dir=TARGET))
    DB = SCRATCH / "database" / ("gate-go.sqlite" if BACKEND == "go" else "gate.sqlite")
    if BACKEND == "go":
        BINARY = TARGET / "gate-go"
    try:
        verify()
    finally:
        print(f"Evidências: {SCRATCH}")
