use laravel::cache;
use laravel::console::command;
use laravel::db;
use laravel::queue::Queueable;
use laravel::schedule::{self, Schedule};
use laravel::time::ToSpan;
use laravel::workflow::{self, Resumed, Run, Token};

use crate::approvals::{self, ApprovalRequest};

const WORKFLOW: &str = "gate.deployment.v1";

#[derive(Clone, laravel::config::Section)]
pub struct Relay {
    #[env("GATE_MANUAL_RELAY", default = false)]
    pub manual: bool,
}

#[derive(Queueable)]
pub struct Deployment {
    approval_id: i64,
}

#[workflow::workflow(name = "gate.deployment.v1")]
impl Deployment {
    async fn handle(self, run: &Run) -> laravel::Result<String> {
        let id = self.approval_id;
        let remaining = run
            .step("load approval deadline", async {
                db::query!(
                    "SELECT CASE WHEN status = 'pending' THEN max(0, deadline - unixepoch()) ELSE 0 END
                     FROM approval_requests WHERE id = {id}"
                )
                .scalar::<i64>()
                .await?
                .ok_or_else(|| laravel::Error::msg("approval disappeared"))
            })
            .await?;

        if remaining > 0 {
            run.wait_for(decision_token(id))
                .timeout(remaining.seconds())
                .await?;
        }

        let outcome = run
            .step("read durable outcome", async {
                db::transaction(async |tx| {
                    approvals::expire(tx, id).await?;
                    let approval = ApprovalRequest::find_or_fail(id).await?;
                    if approval.status == "pending" {
                        return Err(laravel::Error::msg("approval has no durable outcome yet"));
                    }
                    Ok(approval.status)
                })
                .await
            })
            .await?;

        if outcome == "approved" {
            run.step("persist simulated deployment", async {
                db::query!(
                    "INSERT INTO simulated_deploys (approval_id, deployed_at)
                     VALUES ({id}, unixepoch()) ON CONFLICT (approval_id) DO NOTHING"
                )
                .insert()
                .await?;
                Ok(())
            })
            .await?;
        }
        Ok(outcome)
    }
}

fn decision_token(id: i64) -> Token<()> {
    Token::new(format!("gate.deployment.{id}.decision"))
}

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
    for approval in pending {
        if let Err(error) = deliver(approval).await {
            first_error.get_or_insert(error);
        }
    }
    first_error.map_or(Ok(()), Err)
}

async fn deliver(approval: ApprovalRequest) -> laravel::Result<()> {
    let id = approval.id;
    let run_id = match approval.workflow_id {
        Some(run_id) => run_id,
        None => {
            // A previous process may have saved the framework run before
            // recording its ID here (even before saving its attributes).
            let existing = db::query!(
                "SELECT id FROM workflow_runs
                 WHERE workflow = {WORKFLOW} AND json_extract(input, '$.approval_id') = {id}
                 ORDER BY created_at LIMIT 1"
            )
            .scalar::<String>()
            .await?;
            let run_id = match existing {
                Some(existing) => existing,
                None => Deployment { approval_id: id }
                    .start()
                    .unique(format!("gate.deployment.{id}"))
                    .claim(decision_token(id))
                    .attribute("approval", id.to_string())
                    .await?
                    .id()
                    .to_string(),
            };
            db::query!(
                "UPDATE approval_requests SET workflow_id = {run_id}
                 WHERE id = {id} AND workflow_id IS NULL"
            )
            .update()
            .await?;
            run_id
        }
    };

    if approval.signal_pending {
        let result = workflow::resume(decision_token(id), ()).await?;
        let finished = if result == Resumed::NotFound {
            db::query!("SELECT finished_at IS NOT NULL FROM workflow_runs WHERE id = {run_id}")
                .scalar::<bool>()
                .await?
                .unwrap_or(false)
        } else {
            false
        };

        if result == Resumed::Delivered || finished {
            db::query!("UPDATE approval_requests SET signal_pending = false WHERE id = {id}")
                .update()
                .await?;
        }
    }
    Ok(())
}

#[schedule::tasks]
fn schedule(schedule: &mut Schedule) {
    schedule.command("workflow:recover").every_minute();
}
