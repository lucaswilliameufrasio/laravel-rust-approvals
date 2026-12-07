#[laravel::input]
#[validate(anyone)]
pub struct Submission {
    #[validate(required, max_length(32))]
    pub service: String,
    #[validate(required, max_length(64))]
    pub version: String,
    #[validate(required, max_length(16))]
    pub environment: String,
    #[validate(required, max_length(1000))]
    pub justification: String,
    #[validate(required, uuid)]
    pub submission_key: String,
}

#[laravel::input]
#[validate(anyone)]
pub struct Decision {
    #[validate(required, max_length(8))]
    pub outcome: String,
    #[serde(default)]
    #[validate(max_length(1000))]
    pub reason: Option<String>,
    #[validate(required, uuid)]
    pub decision_key: String,
}
