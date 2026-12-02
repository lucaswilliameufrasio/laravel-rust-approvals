use laravel::db::AnyTransaction;

pub async fn migrate(tx: &mut AnyTransaction<'_>) -> laravel::Result<()> {
    tx.schema()
        .create("approval_requests", |table| {
            table.id();
            table.string("service");
            table.string("version");
            table.string("environment");
            table.text("justification");
            table.foreign_id("requester_id").references("users");
            table.foreign_id("approver_id").references("users");
            table.string("submission_key");
            table.string("status").default("pending");
            table.big_integer("deadline");
            table.big_integer("requested_at");
            table.string("workflow_id").nullable();
            table.boolean("signal_pending").default(false);
            table.unique(["requester_id", "submission_key"]);
            table.index(["requester_id", "id"]);
            table.index(["approver_id", "id"]);
        })
        .await?;

    tx.schema()
        .create("approval_events", |table| {
            table.id();
            table.foreign_id("approval_id").references("approval_requests");
            table.foreign_id("actor_id").nullable().references("users");
            table.string("kind");
            table.string("phase");
            table.big_integer("occurred_at");
            table.text("reason").nullable();
            table.string("decision_key").nullable();
            table.unique(["approval_id", "phase"]);
        })
        .await?;

    tx.schema()
        .create("simulated_deploys", |table| {
            table.foreign_id("approval_id").references("approval_requests");
            table.primary("approval_id");
            table.big_integer("deployed_at");
        })
        .await
}
