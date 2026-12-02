use laravel::console::{Console, command};
use laravel::db;
use laravel::queue::{Queueable, job};
use laravel::time::ToSpan;
use laravel::workflow::{self, Run, Started, Token};

#[derive(Queueable)]
struct Approval {
    id: i64,
}

#[workflow::workflow(name = "gate.proof.approval.v1")]
impl Approval {
    async fn handle(self, run: &Run) -> laravel::Result<String> {
        let id = self.id;
        let remaining = run
            .step("read deadline", async {
                let remaining = db::query!(
                    "SELECT max(0, deadline - unixepoch()) FROM proof_approvals WHERE id = {id}"
                )
                .scalar::<i64>()
                .await?
                .ok_or_else(|| laravel::Error::msg(format!("approval {id} does not exist")))?;
                Ok(remaining)
            })
            .await?;

        // The signal only wakes the run. The database decides the outcome.
        run.wait_for(decision_token(id))
            .timeout(remaining.seconds())
            .await?;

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
                return Err(laravel::Error::msg(format!(
                    "approval {id} is still pending"
                )));
            }
        }

        Ok(status)
    }
}

fn decision_token(id: i64) -> Token<bool> {
    Token::new(format!("gate.proof.approval.{id}.decision"))
}

async fn approval_status(id: i64) -> laravel::Result<String> {
    db::table("proof_approvals")
        .filter(db::col("id").eq(id))
        .value("status")
        .await?
        .ok_or_else(|| laravel::Error::msg(format!("approval {id} does not exist")))
}

/// Create a proof approval and queue its workflow.
#[command("gate:proof-start")]
async fn start(
    id: i64,
    /// Lifetime in seconds, counted from the first creation.
    #[arg(long, default_value_t = 120, value_parser = laravel::console::clap::value_parser!(i64).range(1..=86_400))]
    seconds: i64,
    /// Stop after writing the approval, to demonstrate recovery before start.
    #[arg(long)]
    persist_only: bool,
    console: &mut Console,
) -> laravel::Result<()> {
    let started = db::transaction(async |tx| {
        db::query!(
            tx,
            "INSERT INTO proof_approvals (id, deadline) VALUES ({id}, unixepoch() + {seconds})
             ON CONFLICT (id) DO NOTHING"
        )
        .insert()
        .await?;
        if persist_only {
            return Ok(None);
        }

        let started = Approval { id }
            .start()
            .unique(format!("gate.proof.approval.{id}"))
            .claim(decision_token(id))
            .await?;
        Ok(Some(started))
    })
    .await?;
    let message = match started {
        None => "persisted, start skipped",
        Some(Started::Pending(_)) => "persisted, start deferred until commit",
        Some(_) => "persisted, workflow started",
    };
    console.line(format!("approval {id}: {message}"));
    Ok(())
}

/// Persist the decision, then signal its workflow. Repeating approval can resend the signal.
#[command("gate:proof-approve")]
async fn approve(
    id: i64,
    /// Stop after committing the decision, to demonstrate recovery before signaling.
    #[arg(long)]
    persist_only: bool,
    console: &mut Console,
) -> laravel::Result<()> {
    db::query!(
        "UPDATE proof_approvals SET status = 'approved'
         WHERE id = {id} AND status = 'pending' AND deadline > unixepoch()"
    )
    .update()
    .await?;

    if approval_status(id).await? != "approved" {
        return Err(laravel::Error::msg(format!(
            "approval {id} is past its deadline"
        )));
    }

    if persist_only {
        console.line(format!("approval {id}: approved, signal skipped"));
        return Ok(());
    }

    let resumed = workflow::resume(decision_token(id), true).await?;
    console.line(format!("approval {id}: approved, signal {resumed:?}"));
    Ok(())
}

#[derive(Queueable)]
struct ControlJob {
    id: i64,
}

#[job(name = "gate.proof.control")]
impl ControlJob {
    async fn handle(self) -> laravel::Result<()> {
        db::table("proof_checks")
            .insert_or_ignore(db::values! { "id": self.id })
            .await?;
        Ok(())
    }
}

/// Queue an independent control job on the same database queue.
#[command("gate:proof-control")]
async fn control(id: i64) -> laravel::Result<()> {
    ControlJob { id }.dispatch().await?;
    Ok(())
}
