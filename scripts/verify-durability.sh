#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
binary="$root/target/debug/laravel-rust-approvals"
scratch=$(mktemp -d "$root/target/durability.XXXXXX")
cp "$root/.env.example" "$scratch/.env"
mkdir "$scratch/database"
cd "$scratch"
worker=

stop_worker() {
    if [[ -n $worker ]]; then
        kill -TERM "$worker"
        wait "$worker"
        worker=
    fi
}

start_worker() {
    env -i PATH="$PATH" "$binary" queue:work database --concurrency=1 --sleep=1 \
        > "$1.log" 2>&1 &
    worker=$!
    printf '%s: PID %s\n' "$1" "$worker"
}

trap 'stop_worker || true; printf "Evidence: %s\n" "$scratch"' EXIT

app() {
    env -i PATH="$PATH" "$binary" "$@"
}

sql() {
    sqlite3 -batch -bail -cmd '.timeout 2000' database/gate.sqlite "$1"
}

expect() {
    local expected=$1 query=$2 actual attempt
    for ((attempt = 0; attempt < 120; attempt++)); do
        actual=$(sql "$query")
        if [[ $actual == "$expected" ]]; then
            printf '%s -> %s\n' "$query" "$actual"
            return
        fi
        sleep 0.1
    done
    printf '%s -> expected [%s], got [%s]\n' "$query" "$expected" "$actual" >&2
    return 1
}

app key:generate
app migrate

app gate:proof-start 1
app gate:proof-start 1
expect 1 "SELECT count(*) FROM workflow_runs WHERE json_extract(input,'$.id')=1"
run=$(sql "SELECT id FROM workflow_runs WHERE json_extract(input,'$.id')=1")
start_worker worker-1
first_worker=$worker
expect waiting "SELECT status FROM workflow_runs WHERE id='$run'"
expect 1 "SELECT count(*) FROM workflow_waits WHERE run_id='$run' AND number IS NOT NULL"
expect 1 "SELECT count(*) FROM jobs WHERE reserved_at IS NULL AND julianday(available_at)>julianday('now')"
app gate:proof-control 1
expect 1 'SELECT count(*) FROM proof_checks WHERE id=1'
expect waiting "SELECT status FROM workflow_runs WHERE id='$run'"
expect 0 'SELECT count(*) FROM proof_deploys'
stop_worker
expect pending 'SELECT status FROM proof_approvals WHERE id=1'
expect waiting "SELECT status FROM workflow_runs WHERE id='$run'"

start_worker worker-2
[[ $worker != "$first_worker" ]]
app gate:proof-approve 1 --persist-only
expect approved 'SELECT status FROM proof_approvals WHERE id=1'
expect waiting "SELECT status FROM workflow_runs WHERE id='$run'"
expect 0 'SELECT count(*) FROM proof_deploys'
app gate:proof-approve 1 | grep 'signal Delivered'
expect completed "SELECT status FROM workflow_runs WHERE id='$run'"
app gate:proof-approve 1 | grep 'signal NotFound'
expect 1 'SELECT count(*) FROM proof_deploys WHERE approval_id=1'
stop_worker

# Compare delivery before ownership with delivery before the first wait.
app gate:proof-start 2 --persist-only
app gate:proof-approve 2 | grep 'signal NotFound'
expect 0 "SELECT count(*) FROM workflow_runs WHERE json_extract(input,'$.id')=2"
app gate:proof-start 2
expect 1 "SELECT count(*) FROM workflow_waits WHERE token='gate.proof.approval.2.decision' AND number IS NULL"
app gate:proof-approve 2 | grep 'signal Delivered'
app gate:proof-approve 2 | grep 'signal Delivered'
expect 2 "SELECT count(*) FROM workflow_resumes WHERE token='gate.proof.approval.2.decision'"
app queue:work database --stop-when-empty
expect 'completed|"approved"' "SELECT status,output FROM workflow_runs WHERE json_extract(input,'$.id')=2"
expect 'completed|true' "SELECT status,output FROM workflow_steps WHERE name='gate.proof.approval.2.decision' AND kind='wait'"
expect 1 'SELECT count(*) FROM proof_deploys WHERE approval_id=2'

# Fail only the initial queue insert, after the business commit and workflow save.
sql "CREATE TRIGGER proof_fail_enqueue BEFORE INSERT ON jobs
     BEGIN SELECT RAISE(ABORT, 'injected enqueue failure'); END"
if app gate:proof-start 3 > enqueue-error.log 2>&1; then
    printf 'Expected enqueue to fail\n' >&2
    exit 1
fi
grep 'injected enqueue failure' enqueue-error.log
sql 'DROP TRIGGER proof_fail_enqueue'
expect pending 'SELECT status FROM proof_approvals WHERE id=3'
expect pending "SELECT status FROM workflow_runs WHERE json_extract(input,'$.id')=3"
app workflow:recover
app queue:work database --stop-when-empty
expect waiting "SELECT status FROM workflow_runs WHERE json_extract(input,'$.id')=3"
app gate:proof-approve 3 | grep 'signal Delivered'
app queue:work database --stop-when-empty
expect 1 'SELECT count(*) FROM proof_deploys WHERE approval_id=3'

app gate:proof-start 4 --seconds 5
app queue:work database --max-jobs=1 --stop-when-empty
expect waiting "SELECT status FROM workflow_runs WHERE json_extract(input,'$.id')=4"
expect 1 'SELECT deadline<=unixepoch() FROM proof_approvals WHERE id=4'
if app gate:proof-approve 4 > late-approval.log 2>&1; then
    printf 'Expected late approval to be rejected\n' >&2
    exit 1
fi
grep 'past its deadline' late-approval.log
expect pending 'SELECT status FROM proof_approvals WHERE id=4'
start_worker worker-timeout
expect 'completed|"expired"' "SELECT status,output FROM workflow_runs WHERE json_extract(input,'$.id')=4"
expect 'completed|1' "SELECT status,output IS NULL FROM workflow_steps WHERE name='gate.proof.approval.4.decision' AND kind='wait'"
expect expired 'SELECT status FROM proof_approvals WHERE id=4'
expect 0 'SELECT count(*) FROM proof_deploys WHERE approval_id=4'
expect 0 'SELECT count(*) FROM failed_jobs'
stop_worker
