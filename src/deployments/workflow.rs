use laravel::db;
use laravel::queue::Queueable;
use laravel::schedule::{self, Schedule};
use laravel::time::ToSpan;
use laravel::workflow::{self, Run, Token};

use crate::approvals;

pub(super) const WORKFLOW: &str = "gate.deployment.v1";

#[derive(Clone, laravel::config::Section)]
pub struct Relay {
    #[env("GATE_MANUAL_RELAY", default = false)]
    pub manual: bool,
}

#[derive(Queueable)]
pub struct Deployment {
    pub(super) approval_id: i64,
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
            run.wait_for(decision_token(id)).timeout(remaining.seconds()).await?;
        }

        let outcome = run
            .step("read durable outcome", async {
                db::transaction(async |tx| {
                    approvals::expire(tx, id).await?;
                    let approval = approvals::ApprovalRequest::find_or_fail(id).await?;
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

pub(super) fn decision_token(id: i64) -> Token<()> {
    Token::new(format!("gate.deployment.{id}.decision"))
}

#[schedule::tasks]
fn schedule(schedule: &mut Schedule) {
    schedule.command("workflow:recover").every_minute();
}
