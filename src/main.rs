mod approvals;
mod deployment;
mod proof;
mod users;
mod web;

use std::process::ExitCode;

use laravel::inertia;
use laravel::model;
use laravel::prelude::Application;
use laravel::time::ToSpan;

fn main() -> ExitCode {
    Application::configure()
        .with_services(|app| {
            app.discover(env!("CARGO_CRATE_NAME"));
        })
        .with_config(|config, env| {
            config.discover(env!("CARGO_CRATE_NAME"), env);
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
        .with_ticks(|ticks, config| {
            if config.section::<deployment::Relay>().manual {
                return;
            }
            ticks
                .every(100.milliseconds(), deployment::reconcile)
                .name("reconcile-approvals")
                .when(|host| host.is_worker())
                .immediately();
        })
        .with_migrations(laravel::db::migrations!("database/migrations"))
        .run()
}
