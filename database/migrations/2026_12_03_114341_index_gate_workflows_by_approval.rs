use laravel::db::AnyTransaction;

pub async fn migrate(tx: &mut AnyTransaction<'_>) -> laravel::Result<()> {
    tx.query(
        "CREATE INDEX gate_workflow_approval ON workflow_runs
         (workflow, json_extract(input, '$.approval_id'), created_at)",
    )
    .statement()
    .await?;
    Ok(())
}
