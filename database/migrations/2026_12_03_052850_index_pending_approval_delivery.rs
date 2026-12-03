use laravel::db::AnyTransaction;

pub async fn migrate(tx: &mut AnyTransaction<'_>) -> laravel::Result<()> {
    laravel::db::query!(
        tx,
        "CREATE INDEX approval_relay ON approval_requests(id)
         WHERE workflow_id IS NULL OR signal_pending = TRUE"
    )
    .statement()
    .await?;
    Ok(())
}
