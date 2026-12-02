use laravel::auth::{Authenticatable, RememberToken};
use laravel::db::{self, seeder};
use laravel::hash::{self, Password, PasswordHash};
use laravel::model::model;
use laravel::time::Timestamp;

#[model]
#[derive(Authenticatable)]
pub struct User {
    pub id: i64,
    pub name: String,
    pub email: String,
    pub role: String,
    #[serde(skip)]
    pub password: PasswordHash,
    #[serde(skip)]
    pub remember_token: Option<RememberToken>,
    pub created_at: Timestamp,
    pub updated_at: Timestamp,
}

#[seeder]
pub async fn demo() -> laravel::Result<()> {
    if !laravel::config().app.env.is_local() {
        return Err(laravel::Error::msg(
            "the demo seeder requires APP_ENV=local",
        ));
    }

    let password = hash::make(&Password::from("gate-demo-2026")).await?;
    for (name, email, role) in [
        ("Alice Lima", "alice@gate.test", "requester"),
        ("Bruno Alves", "bruno@gate.test", "approver"),
    ] {
        db::query!(
            "INSERT INTO users (name, email, role, password, created_at, updated_at)
             VALUES ({name}, {email}, {role}, {password}, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
             ON CONFLICT (email) DO NOTHING"
        )
        .insert()
        .await?;
    }
    Ok(())
}
