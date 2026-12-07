use laravel::auth::Authenticated;
use laravel::db;
use laravel::inertia::{self, Page, props};
use laravel::prelude::*;
use laravel::str::uuid;
use laravel::validation::invalid;

use super::{ApprovalEvent, ApprovalRequest, Decision, ENVIRONMENTS, SERVICES, STATUSES, Submission, decide, submit};
use crate::identity::User;

pub fn register_routes(router: &mut Router) {
    router.get("/approvals", index);
    router.get("/approvals/new", new_approval);
    router.post("/approvals", create);
    router.get("/approvals/{id}", show);
    router.post("/approvals/{id}/decision", decide_handler);
}

#[laravel::auth::page(home)]
pub async fn index(user: Authenticated<User>, Query(filters): Query<Filters>) -> laravel::Result<Page> {
    let status = filters.status.filter(|status| STATUSES.contains(&status.as_str()));
    let mut query = ApprovalRequest::query()
        .filter(ApprovalRequest::requester_id.eq(user.id) | ApprovalRequest::approver_id.eq(user.id));
    if let Some(status) = &status {
        query = query.filter(ApprovalRequest::status.eq(status.as_str()));
    }
    if let Some(before) = filters.before {
        query = query.filter(ApprovalRequest::id.lt(before));
    }

    let mut approvals = query.order_by(ApprovalRequest::id.desc()).limit(21).get().await?;
    let mut next = None;
    if approvals.len() > 20 {
        approvals.truncate(20);
        next = approvals.last().map(|approval| approval.id);
    }
    Ok(inertia::render("Index", props! { approvals, status, next }))
}

#[laravel::query]
pub struct Filters {
    status: Option<String>,
    before: Option<i64>,
}

async fn new_approval(user: Authenticated<User>) -> laravel::Result<Page> {
    let has_approver = User::query()
        .filter(User::role.eq("approver") & User::id.ne(user.id))
        .exists()
        .await?;
    Ok(inertia::render(
        "New",
        props! {
            services => SERVICES,
            environments => ENVIRONMENTS,
            submission_key => uuid().to_string(),
            has_approver,
        },
    ))
}

async fn create(user: Authenticated<User>, Valid(input): Valid<Submission>) -> laravel::Result<Redirect> {
    if !SERVICES.contains(&input.service.as_str()) {
        invalid!(service => "Escolha um serviço do catálogo.");
    }
    if !ENVIRONMENTS.contains(&input.environment.as_str()) {
        invalid!(environment => "Escolha um ambiente da lista.");
    }
    if input.version.trim().is_empty()
        || !input
            .version
            .trim()
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || ".-_+".contains(c))
    {
        invalid!(version => "Use apenas letras, números, ponto, hífen, sublinhado ou +.");
    }
    if input.justification.trim().is_empty() {
        invalid!(justification => "Informe a justificativa da solicitação.");
    }
    let Some(id) = submit(user.id, &input).await? else {
        invalid!(service => "Não há outro aprovador elegível para receber a solicitação.");
    };
    Ok(Redirect::to(format!("/approvals/{id}")))
}

async fn show(user: Authenticated<User>, Params(id): Params<i64>) -> laravel::Result<Page> {
    detail(&user, visible(&user, id).await?, false).await
}

async fn visible(user: &User, id: i64) -> laravel::Result<ApprovalRequest> {
    let approval = ApprovalRequest::find_or_fail(id).await?;
    if !approval.visible_to(user) {
        return Err(laravel::abort(404));
    }
    Ok(approval)
}

#[derive(db::FromRow)]
struct DetailFacts {
    requester: String,
    approver: String,
    deployed_at: Option<i64>,
    workflow_status: Option<String>,
}

async fn detail(user: &User, approval: ApprovalRequest, conflict: bool) -> laravel::Result<Page> {
    let id = approval.id;
    let events = ApprovalEvent::query()
        .filter(ApprovalEvent::approval_id.eq(id))
        .order_by(ApprovalEvent::id.asc())
        .get()
        .await?;
    let DetailFacts {
        requester,
        approver,
        deployed_at,
        workflow_status,
    } = db::query!(
        "SELECT requester.name AS requester, approver.name AS approver,
                deploy.deployed_at, run.status AS workflow_status
         FROM approval_requests AS approval
         JOIN users AS requester ON requester.id = approval.requester_id
         JOIN users AS approver ON approver.id = approval.approver_id
         LEFT JOIN simulated_deploys AS deploy ON deploy.approval_id = approval.id
         LEFT JOIN workflow_runs AS run ON run.id = approval.workflow_id
         WHERE approval.id = {id}"
    )
    .select_one_as()
    .await?
    .ok_or_else(|| laravel::abort(404))?;
    let can_decide = approval.can_decide(user)
        && approval.status == "pending"
        && approval.deadline > laravel::now().timestamp().as_second();
    Ok(inertia::render(
        "Show",
        props! {
            approval, events, requester, approver, deployed_at, workflow_status, can_decide, conflict,
            decision_key => uuid().to_string(),
        },
    ))
}

async fn decide_handler(
    user: Authenticated<User>,
    Params(id): Params<i64>,
    input: laravel::http::Request,
) -> laravel::Result<Response> {
    let approval = visible(&user, id).await?;
    if !approval.can_decide(&user) {
        return Err(laravel::abort(403));
    }
    let input = input.validate::<Decision>().await?;
    match input.outcome.as_str() {
        "approved" => {}
        "rejected" if input.reason.as_deref().is_some_and(|reason| !reason.trim().is_empty()) => {}
        "rejected" => invalid!(reason => "Informe por que a solicitação foi rejeitada."),
        _ => invalid!(outcome => "Escolha aprovar ou rejeitar."),
    }
    if decide(id, user.id, &input).await? {
        return Ok(Redirect::to(format!("/approvals/{id}")).into_response());
    }
    let page = detail(&user, visible(&user, id).await?, true).await?;
    Ok((StatusCode::CONFLICT, page).into_response())
}
