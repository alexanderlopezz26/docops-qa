# Local maintenance and recovery

Use the dedicated DocOps PostgreSQL cluster and synthetic documents. Source PDFs, extracted values, review history and approval snapshots all live in PostgreSQL. Keep the database backup in local private storage. Provision the destination database and application credentials separately from the backup.

## Back up and rehearse a restore

Run the following in PowerShell from the repository root after the [local setup](../README.md#run-locally-on-windows). The commands prompt for the password of the dedicated DocOps database role. Set `$pgBin` to your PostgreSQL 18 binary directory.

```powershell
. .\.runtime\local-env.ps1
$pgBin = 'C:\Program Files\PostgreSQL\18\bin'
$backup = Join-Path (Resolve-Path .runtime).Path ("docops-{0}.dump" -f [guid]::NewGuid())
$restoreDb = "docops_restore_{0}" -f [guid]::NewGuid().ToString('N')
$connect = @('-h', '127.0.0.1', '-p', $env:DOCOPS_DB_PORT, '-U', $env:DOCOPS_DB_USER)

& "$pgBin\pg_dump.exe" @connect -W --format=custom --file=$backup --dbname=$env:DOCOPS_DB_NAME
if ($LASTEXITCODE) { throw 'Backup failed' }
& "$pgBin\createdb.exe" @connect -W --template=template0 $restoreDb
if ($LASTEXITCODE) { throw 'Restore database could not be created' }
& "$pgBin\pg_restore.exe" @connect -W --single-transaction --exit-on-error --no-owner --no-privileges --dbname=$restoreDb $backup
if ($LASTEXITCODE) { throw 'Restore failed' }

$savedDatabase = $env:DOCOPS_DB_NAME
try {
    $env:DOCOPS_DB_NAME = $restoreDb
    & .\.venv\Scripts\python.exe manage.py migrate --check
    if ($LASTEXITCODE) { throw 'Run the restore with the matching application revision first' }
    & .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8001 --noreload
} finally {
    $env:DOCOPS_DB_NAME = $savedDatabase
}
```

Sign in to the restored copy on port 8001. Open an order you sampled before the backup. Compare the source PDF hash, field evidence, audit actions and downloaded approved CSV against the sample. Check access from a second account when the order had an independent review. Keep the source database until the drill passes. Stop the restored app with Ctrl+C.

For a recovery, use the matching Git revision first and validate the restored database in isolation. After validation, point the application shell at the restored database and restart. For an update, back up first, then run `manage.py migrate` with the new revision. An application rollback across a schema change can use the previous revision with its validated restored database. Keep backups and restore databases within the same private storage boundary as their source. This procedure uses PostgreSQL's [logical dump and restore](https://www.postgresql.org/docs/18/backup-dump.html).

Stop the application before applying `0004_confirm_stacked_evidence`. It flags unconfirmed OCR line associations on open orders and increments the review revision. Assigned orders stay with the reviewer, who can return a flagged order to the owner for confirmation. Approved snapshots keep their original values and history. Reversing the migration leaves the review flags in place. Use the matching pre-update backup to recover the previous review state.
