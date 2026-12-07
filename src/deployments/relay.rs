use laravel::cache;
use laravel::console::command;
use laravel::db;
use laravel::time::ToSpan;
use laravel::workflow::{self, Resumed};

use super::workflow::{Deployment, WORKFLOW, decision_token};
use crate::approvals::ApprovalRequest;

/// Deliver pending starts and decisions from the approval table.
#[command("gate:reconcile")]
pub async fn reconcile() -> laravel::Result<()> {
    if !pending().exists().await? {
        return Ok(());
    }
    cache::lock("gate.approval.reconcile", 2.minutes())?
        .get(deliver_pending)
        .await?;
    Ok(())
}

fn pending() -> laravel::db::Builder {
    db::table("approval_requests").filter(db::raw!("workflow_id IS NULL OR signal_pending = TRUE"))
}

async fn deliver_pending() -> laravel::Result<()> {
    let pending = pending()
        .order_by(db::col("id").asc())
        .limit(50)
        .get::<ApprovalRequest>()
        .await?;
    let mut first_error = None;
    let mut changes = Vec::with_capacity(pending.len());
    for approval in pending {
        let run_id = match resolve_run(&approval).await {
            Ok(run_id) => run_id,
            Err(error) => {
                first_error.get_or_insert(error);
                continue;
            }
        };
        let mut delivered = false;
        if approval.signal_pending {
            match deliver_signal(approval.id, &run_id).await {
                Ok(confirmed) => delivered = confirmed,
                Err(error) => {
                    first_error.get_or_insert(error);
                }
            }
        }
        if approval.workflow_id.is_none() || delivered {
            changes.push((approval.id, run_id, delivered));
        }
    }
    if !changes.is_empty() {
        let saved = db::transaction(async |tx| {
            for (id, run_id, delivered) in changes {
                let run_id = run_id.as_str();
                db::query!(
                    tx,
                    "UPDATE approval_requests SET workflow_id = {run_id},
                        signal_pending = signal_pending AND NOT {delivered}
                     WHERE id = {id} AND (workflow_id IS NULL OR workflow_id = {run_id})"
                )
                .update()
                .await?;
            }
            Ok(())
        })
        .await;
        if let Err(error) = saved {
            first_error.get_or_insert(error);
        }
    }
    first_error.map_or(Ok(()), Err)
}

async fn resolve_run(approval: &ApprovalRequest) -> laravel::Result<String> {
    let id = approval.id;
    if let Some(run_id) = &approval.workflow_id {
        return Ok(run_id.clone());
    }
    // A previous process may have saved the run before the batch linked its ID.
    let existing = db::query!(
        "SELECT id FROM workflow_runs
         WHERE workflow = {WORKFLOW} AND json_extract(input, '$.approval_id') = {id}
         ORDER BY created_at LIMIT 1"
    )
    .scalar::<String>()
    .await?;
    if let Some(run_id) = existing {
        return Ok(run_id);
    }
    Ok(Deployment { approval_id: id }
        .start()
        .unique(format!("gate.deployment.{id}"))
        .claim(decision_token(id))
        .attribute("approval", id.to_string())
        .await?
        .id()
        .to_string())
}

async fn deliver_signal(id: i64, run_id: &str) -> laravel::Result<bool> {
    match workflow::resume(decision_token(id), ()).await? {
        Resumed::Delivered => Ok(true),
        Resumed::NotFound => Ok(
            db::query!("SELECT finished_at IS NOT NULL FROM workflow_runs WHERE id = {run_id}")
                .scalar::<bool>()
                .await?
                .unwrap_or(false),
        ),
        _ => Ok(false),
    }
}
