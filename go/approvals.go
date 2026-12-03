package main

import (
	"context"
	"database/sql"
	"errors"
	"time"

	"go.laravel.com/config"
	"go.laravel.com/db"
	"go.laravel.com/hash"
)

var errDemoOnly = errors.New("the demo seeder requires APP_ENV=local")

type User struct {
	ID            int64     `json:"id"`
	Name          string    `json:"name"`
	Email         string    `json:"email"`
	Role          string    `json:"role"`
	Password      string    `json:"-"`
	RememberToken *string   `json:"-"`
	CreatedAt     time.Time `json:"-"`
	UpdatedAt     time.Time `json:"-"`
}

type approval struct {
	ID            int64   `json:"id"`
	Service       string  `json:"service"`
	Version       string  `json:"version"`
	Environment   string  `json:"environment"`
	Justification string  `json:"justification"`
	Status        string  `json:"status"`
	RequesterID   int64   `json:"requester_id"`
	ApproverID    int64   `json:"approver_id"`
	RequestedAt   int64   `json:"requested_at"`
	Deadline      int64   `json:"deadline"`
	WorkflowID    *string `json:"-"`
	SignalPending bool    `json:"-"`
}

type approvalEvent struct {
	ID          int64   `json:"id"`
	ActorID     *int64  `json:"actor_id"`
	Kind        string  `json:"kind"`
	OccurredAt  int64   `json:"occurred_at"`
	Reason      *string `json:"reason"`
	DecisionKey *string `json:"-"`
}

const approvalColumns = `id, service, version, environment, justification, status,
	requester_id, approver_id, requested_at, deadline, workflow_id, signal_pending`

func (a approval) canDecide(user *User) bool {
	return user.Role == "approver" && user.ID == a.ApproverID && user.ID != a.RequesterID
}

func migrate(ctx context.Context) error {
	_, err := db.Unprepared(ctx, `
		CREATE TABLE users (
			id INTEGER PRIMARY KEY AUTOINCREMENT,
			name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
			password TEXT NOT NULL, remember_token TEXT,
			created_at TIMESTAMP NOT NULL, updated_at TIMESTAMP NOT NULL
		);
		CREATE TABLE approval_requests (
			id INTEGER PRIMARY KEY AUTOINCREMENT,
			service TEXT NOT NULL, version TEXT NOT NULL, environment TEXT NOT NULL,
			justification TEXT NOT NULL, requester_id INTEGER NOT NULL REFERENCES users(id),
			approver_id INTEGER NOT NULL REFERENCES users(id), submission_key TEXT NOT NULL,
			status TEXT NOT NULL DEFAULT 'pending', requested_at INTEGER NOT NULL, deadline INTEGER NOT NULL,
			workflow_id TEXT, signal_pending BOOLEAN NOT NULL DEFAULT FALSE,
			UNIQUE (requester_id, submission_key)
		);
		CREATE INDEX approval_requester ON approval_requests(requester_id, id);
		CREATE INDEX approval_approver ON approval_requests(approver_id, id);
		CREATE INDEX approval_relay ON approval_requests(id) WHERE workflow_id IS NULL OR signal_pending = TRUE;
		CREATE TABLE approval_events (
			id INTEGER PRIMARY KEY AUTOINCREMENT,
			approval_id INTEGER NOT NULL REFERENCES approval_requests(id), actor_id INTEGER REFERENCES users(id),
			kind TEXT NOT NULL, phase TEXT NOT NULL, occurred_at INTEGER NOT NULL,
			reason TEXT, decision_key TEXT, UNIQUE (approval_id, phase)
		);
		CREATE TABLE simulated_deploys (
			approval_id INTEGER PRIMARY KEY REFERENCES approval_requests(id), deployed_at INTEGER NOT NULL
		);
		CREATE TABLE proof_checks (id INTEGER PRIMARY KEY);
	`)
	return err
}

func seedDemo(ctx context.Context) error {
	if config.From(ctx).App.Env != "local" {
		return errDemoOnly
	}
	password, err := hash.Make(ctx, "gate-demo-2026")
	if err != nil {
		return err
	}
	for _, user := range []User{
		{Name: "Alice Lima", Email: "alice@gate.test", Role: "requester"},
		{Name: "Bruno Alves", Email: "bruno@gate.test", Role: "approver"},
	} {
		_, err := db.Exec(ctx, `INSERT INTO users (name, email, role, password, created_at, updated_at)
			VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) ON CONFLICT(email) DO NOTHING`,
			user.Name, user.Email, user.Role, password)
		if err != nil {
			return err
		}
	}
	return nil
}

func submit(ctx context.Context, requester int64, f submission) (int64, error) {
	return db.TransactionValue(ctx, func(ctx context.Context) (int64, error) {
		id, err := db.SelectOne[int64](ctx, `INSERT INTO approval_requests
			(requester_id, approver_id, submission_key, service, version, environment, justification, requested_at, deadline)
			SELECT ?, id, ?, ?, ?, ?, ?, unixepoch(), unixepoch() + 86400
			FROM users WHERE role = 'approver' AND id <> ? ORDER BY id LIMIT 1
			ON CONFLICT (requester_id, submission_key) DO NOTHING RETURNING id`,
			requester, f.Key, f.Service, f.Version, f.Environment, f.Justification, requester)
		if db.IsNotFound(err) {
			return db.SelectOne[int64](ctx, `SELECT id FROM approval_requests WHERE requester_id = ? AND submission_key = ?`, requester, f.Key)
		}
		if err != nil {
			return 0, err
		}
		_, err = db.Exec(ctx, `INSERT INTO approval_events (approval_id, actor_id, kind, phase, occurred_at)
			SELECT id, requester_id, 'created', 'creation', requested_at FROM approval_requests WHERE id = ?`, id)
		return id, err
	})
}

func recordDecision(ctx context.Context, id, actor int64, f decision) (bool, error) {
	var reason *string
	if f.Reason != "" {
		reason = &f.Reason
	}
	return db.TransactionValue(ctx, func(ctx context.Context) (bool, error) {
		changed, err := affected(db.Exec(ctx, `UPDATE approval_requests SET status = ?, signal_pending = TRUE
			WHERE id = ? AND status = 'pending' AND deadline > unixepoch()
			AND approver_id = ? AND requester_id <> ?
			AND EXISTS (SELECT 1 FROM users WHERE id = ? AND role = 'approver')`, f.Outcome, id, actor, actor, actor))
		if err != nil {
			return false, err
		}
		if changed {
			return true, recordFinal(ctx, id, &actor, f.Outcome, reason, &f.Key)
		}
		if err := expire(ctx, id); err != nil {
			return false, err
		}
		event, err := db.SelectOne[approvalEvent](ctx, `SELECT id, actor_id, kind, occurred_at, reason, decision_key
			FROM approval_events WHERE approval_id = ? AND phase = 'final'`, id)
		if db.IsNotFound(err) {
			return false, nil
		}
		return event.ActorID != nil && *event.ActorID == actor && event.Kind == f.Outcome &&
			sameReason(event.Reason, reason) && event.DecisionKey != nil && *event.DecisionKey == f.Key, err
	})
}

func sameReason(a, b *string) bool {
	if a == nil || b == nil {
		return a == b
	}
	return *a == *b
}

func affected(result sql.Result, err error) (bool, error) {
	if err != nil {
		return false, err
	}
	count, err := result.RowsAffected()
	return count == 1, err
}

func expire(ctx context.Context, id int64) error {
	changed, err := affected(db.Exec(ctx, `UPDATE approval_requests SET status = 'expired', signal_pending = TRUE
		WHERE id = ? AND status = 'pending' AND deadline <= unixepoch()`, id))
	if err != nil || !changed {
		return err
	}
	return recordFinal(ctx, id, nil, "expired", nil, nil)
}

func recordFinal(ctx context.Context, id int64, actor *int64, outcome string, reason, key *string) error {
	_, err := db.Exec(ctx, `INSERT INTO approval_events (approval_id, actor_id, kind, phase, occurred_at, reason, decision_key)
		VALUES (?, ?, ?, 'final', unixepoch(), ?, ?)`, id, actor, outcome, reason, key)
	return err
}
