use laravel::console::{Console, command};
use laravel::db;
use laravel::workflow::{self, Started};

use super::approval::{self, Approval, decision_token};
use super::job::ControlJob;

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

    if approval::approval_status(id).await? != "approved" {
        return Err(laravel::Error::msg(format!("approval {id} is past its deadline")));
    }

    if persist_only {
        console.line(format!("approval {id}: approved, signal skipped"));
        return Ok(());
    }

    let resumed = workflow::resume(decision_token(id), true).await?;
    console.line(format!("approval {id}: approved, signal {resumed:?}"));
    Ok(())
}

/// Queue an independent control job on the same database queue.
#[command("gate:proof-control")]
async fn control(id: i64) -> laravel::Result<()> {
    ControlJob { id }.dispatch().await?;
    Ok(())
}
