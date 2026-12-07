use laravel::db;
use laravel::time::ToSpan;
use laravel::workflow::{self, Run, Token};

#[derive(laravel::queue::Queueable)]
pub struct Approval {
    pub(super) id: i64,
}

#[workflow::workflow(name = "gate.proof.approval.v1")]
impl Approval {
    async fn handle(self, run: &Run) -> laravel::Result<String> {
        let id = self.id;
        let remaining = run
            .step("read deadline", async {
                let remaining =
                    db::query!("SELECT max(0, deadline - unixepoch()) FROM proof_approvals WHERE id = {id}")
                        .scalar::<i64>()
                        .await?
                        .ok_or_else(|| laravel::Error::msg(format!("approval {id} does not exist")))?;
                Ok(remaining)
            })
            .await?;

        // The signal only wakes the run. The database decides the outcome.
        run.wait_for(decision_token(id)).timeout(remaining.seconds()).await?;

        let status = run
            .step("resolve decision", async {
                db::query!(
                    "UPDATE proof_approvals SET status = 'expired'
                     WHERE id = {id} AND status = 'pending' AND deadline <= unixepoch()"
                )
                .update()
                .await?;
                approval_status(id).await
            })
            .await?;

        match status.as_str() {
            "approved" => {
                run.step("record simulated deploy", async {
                    db::query!(
                        "INSERT INTO proof_deploys (approval_id) VALUES ({id})
                         ON CONFLICT (approval_id) DO NOTHING"
                    )
                    .insert()
                    .await?;
                    Ok(())
                })
                .await?;
            }
            "expired" => {}
            _ => {
                return Err(laravel::Error::msg(format!("approval {id} is still pending")));
            }
        }

        Ok(status)
    }
}

pub(super) fn decision_token(id: i64) -> Token<bool> {
    Token::new(format!("gate.proof.approval.{id}.decision"))
}

pub(super) async fn approval_status(id: i64) -> laravel::Result<String> {
    db::table("proof_approvals")
        .filter(db::col("id").eq(id))
        .value("status")
        .await?
        .ok_or_else(|| laravel::Error::msg(format!("approval {id} does not exist")))
}
