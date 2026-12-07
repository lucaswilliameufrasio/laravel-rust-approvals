use laravel::db;
use laravel::queue::{Queueable, job};

#[derive(Queueable)]
pub struct ControlJob {
    pub(super) id: i64,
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
