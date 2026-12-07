use laravel::foundation::ApplicationBuilder;
use laravel::inertia;
use laravel::model;
use laravel::prelude::Application;
use laravel::time::ToSpan;

use crate::{deployments, identity, web};

laravel::db::migrations!(fn migrations = "database/migrations");

pub fn configure() -> ApplicationBuilder {
    Application::configure()
        .with_services(|app| {
            app.discover(env!("CARGO_CRATE_NAME"));
        })
        .with_config(|config, env| {
            config.discover(env!("CARGO_CRATE_NAME"), env);
        })
        .with_routing(|routing, _| {
            routing.web(web::routes).health("/up");
        })
        .with_auth(|auth, _| {
            auth.session::<model::Users<identity::User>>();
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
            if config.section::<deployments::Relay>().manual {
                return;
            }
            ticks
                .every(100.milliseconds(), deployments::reconcile)
                .name("reconcile-approvals")
                .when(|host| host.is_worker())
                .immediately();
        })
        .with_migrations(migrations())
}
