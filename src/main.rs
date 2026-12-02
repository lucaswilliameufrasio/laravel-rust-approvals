mod approvals;
mod deployment;
mod proof;
mod users;
mod web;

use std::process::ExitCode;

use laravel::inertia;
use laravel::model;
use laravel::prelude::Application;

fn main() -> ExitCode {
    Application::configure()
        .with_services(|app| {
            app.discover(env!("CARGO_CRATE_NAME"));
        })
        .with_routing(|routing, _| {
            routing.web(web::routes);
        })
        .with_auth(|auth, _| {
            auth.session::<model::Users<users::User>>();
            auth.discover(env!("CARGO_CRATE_NAME"));
        })
        .with_middleware(|middleware, _| {
            middleware.web(|web| {
                web.append(inertia::middleware(web::InertiaRequests));
            });
        })
        .with_seeders(|seeders, _| {
            seeders.discover(env!("CARGO_CRATE_NAME"));
        })
        .with_migrations(laravel::db::migrations!("database/migrations"))
        .run()
}
