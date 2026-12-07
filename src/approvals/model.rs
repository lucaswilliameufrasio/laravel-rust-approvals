use laravel::model::model;

use crate::identity::User;

pub const SERVICES: [&str; 3] = ["checkout", "catalogo", "notificacoes"];
pub const ENVIRONMENTS: [&str; 2] = ["homologacao", "producao"];
pub const STATUSES: [&str; 4] = ["pending", "approved", "rejected", "expired"];

#[model]
pub struct ApprovalRequest {
    pub id: i64,
    pub service: String,
    pub version: String,
    pub environment: String,
    pub justification: String,
    pub status: String,
    pub requester_id: i64,
    pub approver_id: i64,
    pub requested_at: i64,
    pub deadline: i64,
    pub workflow_id: Option<String>,
    pub signal_pending: bool,
}

#[model]
pub struct ApprovalEvent {
    pub id: i64,
    pub approval_id: i64,
    pub actor_id: Option<i64>,
    pub kind: String,
    pub phase: String,
    pub occurred_at: i64,
    pub reason: Option<String>,
    #[serde(skip_serializing)]
    pub decision_key: Option<String>,
}

impl ApprovalRequest {
    pub fn visible_to(&self, user: &User) -> bool {
        self.requester_id == user.id || self.approver_id == user.id
    }

    pub fn can_decide(&self, user: &User) -> bool {
        user.role == "approver" && self.approver_id == user.id && self.requester_id != user.id
    }
}
