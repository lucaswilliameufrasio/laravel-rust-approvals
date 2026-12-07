use laravel::auth::Auth;
use laravel::hash::Password;
use laravel::http::middleware::Throttle;
use laravel::inertia::{self, Inertia, props};
use laravel::prelude::*;

use crate::approvals;
use crate::identity::User;

pub fn register_routes(router: &mut Router) {
    router.get("/login", login_page);
    router.post("/login", login).middleware(Throttle::per_minute(12));
}

pub fn register_authenticated_routes(router: &mut Router) {
    router.post("/logout", logout);
}

#[laravel::auth::page(login)]
async fn login_page(auth: Auth<User>) -> laravel::Result<Response> {
    if auth.check().await? {
        return Ok(Redirect::to("/approvals").into_response());
    }
    Ok(inertia::render("Login", props! { demo => laravel::config().app.env.is_local() }).into_response())
}

#[laravel::input]
#[validate(anyone)]
struct Login {
    #[transform(lowercase)]
    #[validate(required, email)]
    email: String,
    #[validate(required)]
    password: Password,
}

async fn login(auth: Auth<User>, Valid(input): Valid<Login>) -> laravel::Result<Redirect> {
    auth.attempt(&input.email, &input.password).await?;
    Ok(Redirect::intended(approvals::index, ()))
}

async fn logout(auth: Auth<User>, inertia: Inertia) -> laravel::Result<Redirect> {
    auth.logout().await?;
    inertia.clear_history();
    Ok(Redirect::to("/login"))
}
