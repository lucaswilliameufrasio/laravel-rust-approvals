use laravel::db::AnyTransaction;

pub async fn migrate(tx: &mut AnyTransaction<'_>) -> laravel::Result<()> {
    tx.schema()
        .create("proof_approvals", |table| {
            table.big_integer("id").primary();
            table.string("status").default("pending");
            table.big_integer("deadline");
        })
        .await?;

    tx.schema()
        .create("proof_deploys", |table| {
            table.big_integer("approval_id").primary();
            table
                .foreign("approval_id")
                .references("proof_approvals", "id");
        })
        .await?;

    tx.schema()
        .create("proof_checks", |table| {
            table.big_integer("id").primary();
        })
        .await
}
