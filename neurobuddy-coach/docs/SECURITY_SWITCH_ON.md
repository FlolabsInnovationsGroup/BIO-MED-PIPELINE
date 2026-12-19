# Switching the Atlas protections on (before real athlete data)

The code for all three is on `main`. Each one only takes effect once its Railway variables are set and the service
runs this code. Do them in this order on the preview first, then on live. Nothing here adds a login or a password.

## 1. Move the data key off the volume (`ATLAS_MASTER_KEY`)

1. Make a key once: `python -c "import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`.
   Store a copy in a password manager. **Never change it later**: it unlocks everything sealed so far.
2. Set `ATLAS_MASTER_KEY` on the service and redeploy. On start the existing `connector.key` on the volume is wrapped
   with the master key (the same data key, so connected apps, drop links and face templates keep working) and the plain
   file is deleted. Check: the Security panel shows "Data key: kept off the data volume".
3. Optional, afterwards: `ATLAS_DB_ENCRYPTION=1` encrypts the database file with SQLCipher (one-time copy on start).

Do NOT generate a new `ATLAS_CONNECTOR_KEY`: that would make everything sealed so far unreadable.

## 2. Backups (`ATLAS_BACKUP_*`)

Railway's own volume backups and schedules need the Pro plan; a Railway Storage Bucket works on Hobby (or use
Cloudflare R2 / AWS S3).

1. Create a bucket in the same Railway project. Point the service's variables at it with reference variables:
   `ATLAS_BACKUP_S3_ENDPOINT`, `ATLAS_BACKUP_S3_BUCKET`, `ATLAS_BACKUP_S3_ACCESS_KEY_ID`,
   `ATLAS_BACKUP_S3_SECRET_ACCESS_KEY`, `ATLAS_BACKUP_S3_REGION` (and `ATLAS_BACKUP_S3_URL_STYLE=path` if the provider
   needs path-style URLs).
2. Make a second key the same way as above for `ATLAS_BACKUP_KEY`. Keep a copy outside Railway: without it no backup
   can be restored, and if the project is lost, the copy in Railway is lost too.
3. Redeploy. The first snapshot runs 5 minutes after start, then every `ATLAS_BACKUP_HOURS` (24); the newest
   `ATLAS_BACKUP_KEEP` (14) are kept. "Back up now" in the Security panel runs one at once.
4. Test a restore: `python scripts/restore_backup.py list`, then `restore latest /tmp/restore-test`.

Limits: the bucket credentials the app holds can also delete backups. For protection against a compromised server, also
download a backup now and then to storage the server cannot reach.

## 3. Close the coach screens (`ATLAS_COACH_GATE=device`)

1. Set `ATLAS_COACH_SETUP_CODE` to a long random value (at least 16 characters) and redeploy.
2. Open `https://<atlas address>/coach/device/<setup code>` once on the owner's computer. That browser is now a coach
   device (an HttpOnly cookie, 400 days).
3. In the Security panel, make a device link for each other coach browser and send it privately (one use, 24 hours).
4. Set `ATLAS_COACH_GATE=device` and redeploy. From then on the coach API answers 401 to any other browser, which
   closes the open-API and face-lock takeover found in the 13 Dec audit. Athlete pages, team join, provider webhooks
   and the health check stay open.
5. Remove `ATLAS_COACH_SETUP_CODE` (or change it) once the devices are set up.

Lost every device? Set a new `ATLAS_COACH_SETUP_CODE`, redeploy, and open its link again.
