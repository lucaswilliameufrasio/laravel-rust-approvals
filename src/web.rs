use laravel::auth::Authenticate;
use laravel::inertia::{self, Props, props};
use laravel::prelude::*;

use crate::{approvals, identity};

pub struct InertiaRequests;

impl inertia::Middleware for InertiaRequests {
    async fn share(&self, request: &Request) -> laravel::Result<Props> {
        let user: Option<identity::User> = request.user().await?;
        Ok(props! { user })
    }

    fn error_page(&self) -> Option<&str> {
        Some("Error")
    }

    fn configure(&self, config: inertia::Config) -> inertia::Config {
        // Non-local HTTP origins do not provide the secure context Web Crypto needs.
        config.encrypt_history(laravel::config().app.url.starts_with("https://"))
    }
}

pub fn routes(router: &mut Router) {
    router.get("/", async || "Gate — deployment approvals");
    identity::register_routes(router);
    router.middleware(Authenticate).group(|router| {
        identity::register_authenticated_routes(router);
        approvals::register_routes(router);
    });
}
