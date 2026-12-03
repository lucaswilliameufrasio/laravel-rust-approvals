package main

import (
	"context"

	"go.laravel.com/db"
)

func indexGateWorkflowsByApproval(ctx context.Context) error {
	_, err := db.Exec(ctx, `CREATE INDEX gate_workflow_approval ON workflow_runs
		(workflow, json_extract(input, '$.approval_id'), created_at)`)
	return err
}
