use laravel::db::AnyConnection;

pub async fn migrate(db: &AnyConnection) -> laravel::Result<()> {
    let mode = db.query("PRAGMA journal_mode = WAL").scalar::<String>().await?;
    if mode.as_deref() != Some("wal") {
        return Err(laravel::Error::msg("Gate requires a file-backed SQLite database in WAL mode"));
    }
    Ok(())
}
