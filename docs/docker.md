# Running DebugLens Edge with Docker

The repository holds container images and a Docker Compose file that run the
API on PostgreSQL with the dashboard in front of it, and, optionally, an MQTT
broker with the MQTT bridge.

> **Verification status.** Docker was not available where these files were
> written, but the `CI (containers)` workflow checks them on GitHub on every
> push, and it has passed for every commit on `main` since 2026-11-29: it
> validates the Compose file (with the `mqtt` profile), builds the API,
> dashboard, and MQTT bridge images, starts the API, the dashboard, and
> PostgreSQL and waits for their health checks, checks the API's readiness,
> the dashboard's page, and the API through the dashboard's proxy, and runs
> `debuglens-api devices list` in the API's container. Not run anywhere: the
> `mqtt` profile's broker and bridge, events sent through the stack, TLS in
> front of it, backups, and upgrades. Check those with the steps in
> [Verifying a deployment](#verifying-a-deployment) before relying on them.

## What runs

| Service       | Image                                      | Listens on (host)        | Purpose                                     |
| ------------- | ------------------------------------------ | ------------------------ | ------------------------------------------- |
| `postgres`    | `postgres:17-alpine` (pinned by digest)    | not published            | Stores everything (volume `postgres-data`). |
| `api`         | built from `apps/api/Dockerfile`           | `127.0.0.1:8000`         | The API, its rules, and its background work. |
| `dashboard`   | built from `apps/dashboard/Dockerfile`     | `127.0.0.1:8080`         | The dashboard; forwards `/api/` to `api`.   |
| `mosquitto`   | `eclipse-mosquitto:2.0` (profile `mqtt`)   | `127.0.0.1:1883`         | An MQTT broker with users and an ACL.       |
| `mqtt-bridge` | built from `apps/mqtt-bridge/Dockerfile` (profile `mqtt`) | not published | Forwards MQTT events to the API. |

- Every port is published on the host's loopback interface only: nothing is
  reachable from other machines until you put a TLS-terminating reverse proxy
  in front (see [TLS](#tls-and-access-from-other-machines)).
- The images run as unprivileged users, with a read-only root file system, no
  Linux capabilities, and `no-new-privileges`. They hold no configuration and
  no secrets.
- The API image installs exactly the versions and hashes of `uv.lock` and runs
  in production mode: no interactive API docs, no CORS (the dashboard calls the
  API on its own origin through nginx).
- Inside the Compose networks, the API talks to PostgreSQL and the bridge to
  the broker and the API without TLS. The settings that allow this
  (`DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE`,
  `DEBUGLENS_BRIDGE_API_ALLOW_INSECURE_HTTP`, `DEBUGLENS_BRIDGE_MQTT_TLS=false`)
  are set explicitly in `docker-compose.yml`, for these private networks only.

## Requirements

Docker Engine with the Compose plugin (`docker compose version`), and a clone
of this repository. The images are built from the repository root.

## Starting the stack

1. Create the settings file and set a PostgreSQL password:

   ```powershell
   Copy-Item .env.docker.example .env
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   ```bash
   cp .env.docker.example .env
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   Put the printed value after `POSTGRES_PASSWORD=` in `.env`. Keep `.env`
   private (it is ignored by Git). PostgreSQL takes the password when its
   volume is created; changing it later needs `ALTER USER` in the database.

2. Build and start the services:

   ```powershell
   docker compose up --build --detach
   docker compose ps
   ```

   `docker compose ps` shows `api` and `dashboard` as `healthy` once the API
   has migrated the database and answers its readiness probe.

3. Register an operator (the token is printed once) and open
   <http://127.0.0.1:8080>:

   ```powershell
   docker compose exec api debuglens-api operators add alice --role admin
   ```

4. Register a device and send it the example events from this machine:

   ```powershell
   $env:DEBUGLENS_TOKEN = docker compose exec -T api debuglens-api devices add greenhouse-node-07
   uv run python examples/sdk/send_events.py
   ```

   ```bash
   export DEBUGLENS_TOKEN="$(docker compose exec -T api debuglens-api devices add greenhouse-node-07)"
   uv run python examples/sdk/send_events.py
   ```

   `-T` keeps the command's messages (on standard error) out of the captured
   token. Other `debuglens-api` commands run the same way, for example
   `docker compose exec api debuglens-api devices list` or
   `docker compose exec api debuglens-api audit list`.

The API loads the rule files of `examples/rules` (mounted read-only). Set
`DEBUGLENS_RULES_DIR` in `.env` to a directory of your own rules, then
`docker compose up --detach` again.

## More settings

`docker-compose.yml` passes a few API settings through `.env`. Any other
setting of [`.env.example`](../.env.example) goes into a
`docker-compose.override.yml` next to it, which Compose merges automatically:

```yaml
services:
  api:
    environment:
      DEBUGLENS_API_RETENTION_DAYS_TELEMETRY: "30"
      DEBUGLENS_API_RETENTION_DAYS_LOG: "90"
      DEBUGLENS_API_AUDIT_RETENTION_DAYS: "365"
```

For AI analysis with an Ollama server on the Docker host, set
`DEBUGLENS_API_AI_PROVIDER: ollama`, `DEBUGLENS_API_AI_MODEL`, and
`DEBUGLENS_API_AI_OLLAMA_URL: http://host.docker.internal:11434` (on Linux,
also `extra_hosts: ["host.docker.internal:host-gateway"]`), with
`DEBUGLENS_API_AI_ALLOW_INSECURE: "true"` because that address is not the
container's own loopback. AI analysis stays off unless configured.

## The MQTT broker and bridge

The `mqtt` profile adds Mosquitto and the bridge. Every client authenticates,
and the ACL in `deploy/mosquitto/acl` lets each device publish only to
`debuglens/v1/<its user name>/events`, so name each device's MQTT user after
its DebugLens device id.

1. Create the broker's password file with a user for the bridge and one per
   device (each command asks for the password):

   ```powershell
   docker run --rm -it -v "${PWD}/deploy/mosquitto:/work" eclipse-mosquitto:2.0 mosquitto_passwd -c /work/passwd debuglens-bridge
   docker run --rm -it -v "${PWD}/deploy/mosquitto:/work" eclipse-mosquitto:2.0 mosquitto_passwd /work/passwd greenhouse-node-07
   ```

2. Put the bridge's password in `.env` as `DEBUGLENS_BRIDGE_MQTT_PASSWORD`.

3. Write the bridge's token file `mqtt-bridge-tokens.toml` (ignored by Git) as
   described in the [bridge's README](../apps/mqtt-bridge/README.md), with the
   token of each device it serves.

4. Start the stack with the profile:

   ```powershell
   docker compose --profile mqtt up --build --detach
   ```

Create the password file and the token file before the first start: Docker
creates a missing bind-mounted file as an empty directory, which the broker and
the bridge cannot read.

## TLS and access from other machines

The API and the broker speak plain protocols, so their ports are published on
`127.0.0.1` only. Before devices or browsers on other machines connect, put a
reverse proxy that terminates TLS in front, and publish only the proxy. A
minimal [Caddy](https://caddyserver.com/) configuration, as an example that
has not been tested with this release (the
[deployment guide](deployment.md#tls-with-a-reverse-proxy) shows a fuller
Caddy and nginx configuration for a server without containers):

```text
debuglens.example.internal {
    reverse_proxy 127.0.0.1:8080
}
```

The dashboard's nginx forwards `/api/` to the API, so this one name serves both
the dashboard and the API (devices then send to
`https://debuglens.example.internal`). For names outside the public DNS, use
your organization's certificates or Caddy's internal CA. For MQTT devices on
other machines, add a TLS listener on port 8883 with a certificate to
`deploy/mosquitto/mosquitto.conf` instead of publishing port 1883.

## Backups and upgrades

Everything the API stores is in the `postgres-data` volume. Back it up with
`pg_dump`, and restore into an empty database with `psql`:

```powershell
docker compose exec postgres pg_dump --username=debuglens --dbname=debuglens --format=custom --file=/tmp/debuglens.dump
docker compose cp postgres:/tmp/debuglens.dump ./debuglens.dump
```

To upgrade, back up first, update the repository, and run
`docker compose up --build --detach`: the API migrates the database at startup
and refuses a database written by a newer version.

## Verifying a deployment

After `docker compose up --build --detach`:

1. `docker compose ps` lists `postgres`, `api`, and `dashboard` as `healthy`.
2. <http://127.0.0.1:8000/api/v1/health/ready> answers `200` with
   `"status": "ready"`.
3. <http://127.0.0.1:8080> shows the dashboard with the API connected, and
   signing in with the operator token from step 3 above lists the devices.
4. `uv run python examples/sdk/send_events.py` (with a device token) reports
   its events as delivered, and they appear on the dashboard's Events page.
5. `docker compose down` followed by `docker compose up --detach` keeps the
   devices and events (the volume survives).

## Troubleshooting

| Symptom                                          | Cause and fix |
| ------------------------------------------------ | ------------- |
| `set POSTGRES_PASSWORD in .env`                  | `.env` is missing or `POSTGRES_PASSWORD` is empty. |
| `api` stays `starting` or `unhealthy`             | `docker compose logs api`: a rule file is invalid, or PostgreSQL refused the password (it was set when the volume was first created). |
| The dashboard says the API is unreachable        | `docker compose ps api`; the dashboard reaches the API through its own `/api/` path, so check `docker compose logs dashboard`. |
| `port is already allocated`                      | Another program uses 8000, 8080, or 1883: set `DEBUGLENS_API_PORT`, `DEBUGLENS_DASHBOARD_PORT`, or `DEBUGLENS_MQTT_PORT` in `.env`. |
| The broker or bridge exits at once (`mqtt`)      | The password file or the token file did not exist before the first start (see above): remove the created directories, create the files, and start again. |
