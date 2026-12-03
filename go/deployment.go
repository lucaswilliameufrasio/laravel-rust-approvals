package main

import (
	"context"
	"errors"
	"fmt"
	"time"

	"go.laravel.com/cache"
	"go.laravel.com/db"
	"go.laravel.com/workflow"
)

const workflowName = "gate.deployment.v1"

type deployment struct {
	ApprovalID int64 `json:"approval_id"`
}

func (deployment) WorkflowName() string { return workflowName }

func (d deployment) Handle(run *workflow.Run) (string, error) {
	id := d.ApprovalID
	remaining, err := run.Step("load approval deadline", func(ctx context.Context) (int64, error) {
		return db.SelectOne[int64](ctx, `SELECT CASE WHEN status = 'pending' THEN max(0, deadline - unixepoch()) ELSE 0 END
			FROM approval_requests WHERE id = ?`, id)
	})
	if err != nil {
		return "", err
	}
	if remaining > 0 {
		if _, _, err := run.WaitWithin(decisionToken(id), time.Duration(remaining)*time.Second); err != nil {
			return "", err
		}
	}
	outcome, err := run.Step("read durable outcome", func(ctx context.Context) (string, error) {
		return db.TransactionValue(ctx, func(ctx context.Context) (string, error) {
			if err := expire(ctx, id); err != nil {
				return "", err
			}
			status, err := db.SelectOne[string](ctx, `SELECT status FROM approval_requests WHERE id = ?`, id)
			if status == "pending" {
				return "", errors.New("approval has no durable outcome yet")
			}
			return status, err
		})
	})
	if err != nil || outcome != "approved" {
		return outcome, err
	}
	err = run.Do("persist simulated deployment", func(ctx context.Context) error {
		_, err := db.Exec(ctx, `INSERT INTO simulated_deploys (approval_id, deployed_at)
			VALUES (?, unixepoch()) ON CONFLICT (approval_id) DO NOTHING`, id)
		return err
	})
	return outcome, err
}

func decisionToken(id int64) workflow.Token[struct{}] {
	return workflow.Token[struct{}](fmt.Sprintf("gate.deployment.%d.decision", id))
}

const undelivered = `workflow_id IS NULL OR signal_pending = TRUE`

func reconcile(ctx context.Context) (failure error) {
	pending, err := db.SelectOne[bool](ctx, `SELECT EXISTS (SELECT 1 FROM approval_requests WHERE `+undelivered+`)`)
	if err != nil || !pending {
		return err
	}
	lock := cache.Lock(ctx, "gate.approval.reconcile", 2*time.Minute)
	acquired, err := lock.Acquire(ctx)
	if err != nil || !acquired {
		return err
	}
	defer func() {
		release, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer cancel()
		_, err := lock.Release(release)
		failure = errors.Join(failure, err)
	}()

	rows, err := db.Select[approval](ctx, `SELECT `+approvalColumns+` FROM approval_requests WHERE `+undelivered+`
		ORDER BY id LIMIT 50`)
	if err != nil {
		return err
	}
	type delivery struct {
		id        int64
		runID     string
		delivered bool
	}
	changes := make([]delivery, 0, len(rows))
	for _, row := range rows {
		runID, err := resolveRun(ctx, row)
		if err != nil {
			failure = errors.Join(failure, err)
			continue
		}
		var delivered bool
		if row.SignalPending {
			delivered, err = deliverSignal(ctx, row.ID, runID)
			failure = errors.Join(failure, err)
		}
		if row.WorkflowID == nil || delivered {
			changes = append(changes, delivery{row.ID, runID, delivered})
		}
	}
	if len(changes) > 0 {
		saved := db.Transaction(ctx, func(ctx context.Context) error {
			for _, change := range changes {
				_, err := db.Exec(ctx, `UPDATE approval_requests SET workflow_id = ?,
					signal_pending = signal_pending AND NOT ?
					WHERE id = ? AND (workflow_id IS NULL OR workflow_id = ?)`,
					change.runID, change.delivered, change.id, change.runID)
				if err != nil {
					return err
				}
			}
			return nil
		})
		failure = errors.Join(failure, saved)
	}
	return failure
}

func deliverSignal(ctx context.Context, id int64, runID string) (bool, error) {
	result, err := workflow.Resume(ctx, decisionToken(id), struct{}{})
	if err != nil {
		return false, err
	}
	if result == workflow.ResumeNotFound {
		run, found, err := workflow.Find(ctx, workflow.RunID(runID))
		if err != nil || !found || !run.Status.Ended() {
			return false, err
		}
		return true, nil
	}
	return result == workflow.ResumeDelivered, nil
}

func resolveRun(ctx context.Context, row approval) (string, error) {
	if row.WorkflowID != nil {
		return *row.WorkflowID, nil
	}
	id := row.ID
	runID, err := db.SelectOne[string](ctx, `SELECT id FROM workflow_runs
		WHERE workflow = ? AND json_extract(input, '$.approval_id') = ? ORDER BY created_at LIMIT 1`, workflowName, id)
	if db.IsNotFound(err) {
		started, startErr := workflow.ClaimToken(decisionToken(id)).
			StartOnce(ctx, fmt.Sprintf("gate.deployment.%d", id), deployment{ApprovalID: id})
		runID, err = string(started.ID), startErr
	}
	return runID, err
}
