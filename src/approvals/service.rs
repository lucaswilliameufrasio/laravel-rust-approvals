use laravel::db::{self, AnyTransaction};

use super::{ApprovalEvent, Decision, Submission};

pub async fn submit(requester_id: i64, input: &Submission) -> laravel::Result<Option<i64>> {
    let key = &input.submission_key;
    let (service, version) = (&input.service, input.version.trim());
    let (environment, justification) = (&input.environment, input.justification.trim());
    db::transaction(async |tx| {
        // Keep approver selection and creation in the same write statement.
        let created = db::query!(
            tx,
            "INSERT INTO approval_requests
               (requester_id, approver_id, submission_key, service, version,
                environment, justification, requested_at, deadline)
             SELECT {requester_id}, id, {key}, {service}, {version}, {environment},
                    {justification}, unixepoch(), unixepoch() + 86400
             FROM users WHERE role = 'approver' AND id <> {requester_id}
             ORDER BY id LIMIT 1
             ON CONFLICT (requester_id, submission_key) DO NOTHING RETURNING id"
        )
        .insert_returning_id()
        .await?;

        if let Some(id) = created {
            db::query!(
                tx,
                "INSERT INTO approval_events (approval_id, actor_id, kind, phase, occurred_at)
                 SELECT id, requester_id, 'created', 'creation', requested_at
                 FROM approval_requests WHERE id = {id}"
            )
            .insert()
            .await?;
            return Ok(Some(id));
        }

        db::query!(
            tx,
            "SELECT id FROM approval_requests WHERE requester_id = {requester_id} AND submission_key = {key}"
        )
        .scalar()
        .await
    })
    .await
}

pub async fn decide(id: i64, actor: i64, input: &Decision) -> laravel::Result<bool> {
    let status = &input.outcome;
    let reason = input
        .reason
        .as_deref()
        .map(str::trim)
        .filter(|reason| !reason.is_empty());
    let key = &input.decision_key;
    db::transaction(async |tx| {
        let changed = db::query!(
            tx,
            "UPDATE approval_requests SET status = {status}, signal_pending = true
             WHERE id = {id} AND status = 'pending' AND deadline > unixepoch()
               AND approver_id = {actor} AND requester_id <> {actor}
               AND EXISTS (SELECT 1 FROM users WHERE id = {actor} AND role = 'approver')"
        )
        .update()
        .await?;

        if changed == 1 {
            record_final(tx, id, Some(actor), status, reason, Some(key)).await?;
            return Ok(true);
        }

        expire(tx, id).await?;
        let final_event = ApprovalEvent::query()
            .filter(ApprovalEvent::approval_id.eq(id) & ApprovalEvent::phase.eq("final"))
            .first()
            .await?;
        Ok(final_event.is_some_and(|event| {
            event.actor_id == Some(actor)
                && event.kind == *status
                && event.reason.as_deref() == reason
                && event.decision_key.as_deref() == Some(key)
        }))
    })
    .await
}

pub async fn expire(tx: &mut AnyTransaction<'_>, id: i64) -> laravel::Result<()> {
    let changed = db::query!(
        tx,
        "UPDATE approval_requests SET status = 'expired', signal_pending = true
         WHERE id = {id} AND status = 'pending' AND deadline <= unixepoch()"
    )
    .update()
    .await?;
    if changed == 1 {
        record_final(tx, id, None, "expired", None, None).await?;
    }
    Ok(())
}

async fn record_final(
    tx: &mut AnyTransaction<'_>,
    id: i64,
    actor: Option<i64>,
    status: &str,
    reason: Option<&str>,
    key: Option<&str>,
) -> laravel::Result<()> {
    db::query!(
        tx,
        "INSERT INTO approval_events (approval_id, actor_id, kind, phase, occurred_at, reason, decision_key)
         VALUES ({id}, {actor}, {status}, 'final', unixepoch(), {reason}, {key})"
    )
    .insert()
    .await?;
    Ok(())
}
