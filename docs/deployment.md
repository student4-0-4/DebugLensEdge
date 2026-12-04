# Running DebugLens Edge on a Linux server

This guide runs DebugLens Edge on one Linux server without containers: the API
listens on `127.0.0.1` only, and a reverse proxy in front of it terminates TLS,
serves the dashboard, and forwards `/api/` to the API. The
[Docker guide](docker.md) covers the same with Docker Compose.

> **Not tested here.** The configurations in this guide were written for a
> Linux server with systemd, such as Fedora, but where they were written there
> was no Linux, systemd, Caddy, or nginx: every configuration file and command
> marked _not tested here_ has not been run. Only the installation command
> (`uv sync --all-packages --frozen --no-dev`, with and without
> `--extra postgresql`) and the dashboard's build (`pnpm build`) were run, on
> Windows. Try each step on a test machine before production, and report what
> differs ([SUPPORT.md](../SUPPORT.md)).

## What runs where

| Part | Where | Reached by |
| ---- | ----- | ---------- |
| Reverse proxy (Caddy or nginx) | ports 443 and 80 | browsers, devices, the MQTT bridge or OpenTelemetry exporters on other machines |
| API (`debuglens-api`) | `127.0.0.1:8000`, data in `/var/lib/debuglens` | the proxy, and programs on this server |
| Dashboard | static files in `/opt/debuglens/app/apps/dashboard/dist` | served by the proxy, same origin as the API |
| MQTT bridge (`debuglens-mqtt-bridge`, optional) | no port of its own | connects to the broker and to the API |
| MQTT broker (optional, for example Mosquitto) | port 8883 with TLS for other machines | devices and the bridge |

The API speaks plain HTTP and has no TLS of its own, so it stays on
`127.0.0.1`: never set `DEBUGLENS_API_HOST=0.0.0.0` on a server that other
machines can reach. Because the dashboard and the API share one origin, no CORS
setting is needed.

## Install

Install Git, Python 3.11 or newer (`sudo dnf install git python3` on Fedora),
[uv](https://docs.astral.sh/uv/), and, for building the dashboard, Node.js and
pnpm ([README](../README.md#installation)). Then, as an administrator (not tested
here, except the `uv sync` command):

```bash
sudo git clone https://github.com/student4-0-4/DebugLensEdge.git /opt/debuglens/app
cd /opt/debuglens/app
sudo "$(command -v uv)" sync --all-packages --frozen --no-dev --python /usr/bin/python3
```

`--no-dev` leaves out the development tools; add `--extra postgresql` for a
PostgreSQL database, and `--extra anthropic` for AI analysis with Claude.
`--python /usr/bin/python3` builds the environment on the system's Python, so
the services' accounts can run it (an interpreter that uv installs goes into the
administrator's home directory).

Build the dashboard, on this server or on any machine with Node.js and pnpm,
and put `apps/dashboard/dist` into the checkout on the server:

```bash
pnpm install --frozen-lockfile
pnpm build
```

The build talks to the API on its own origin, which the proxy below provides.

## TLS with a reverse proxy

The proxy listens on port 443, forwards `/api/` to `127.0.0.1:8000`, and
serves the dashboard's files for every other path, with the same security
headers as the dashboard's container image
([`apps/dashboard/nginx.conf`](../apps/dashboard/nginx.conf)). It accepts
bodies up to 4 MiB, the largest an OpenTelemetry export may be (event batches
are limited to 1 MiB by the API itself), and does not buffer answers, because
capsules can be large. `debuglens.example.org` stands for your server's name.

The API needs no forwarded headers: it never logs client addresses, and it
limits requests per device token, not per address.

### Caddy

Caddy obtains and renews a certificate by itself when the name is public. For
a name inside your network, add `tls internal` (Caddy's own CA, which clients
must trust) or `tls <certificate> <key>` with your organization's certificate.

`/etc/caddy/Caddyfile` (not tested here):

```text
debuglens.example.org {
	request_body {
		max_size 4MiB
	}

	handle /api/* {
		reverse_proxy 127.0.0.1:8000 {
			flush_interval -1
		}
	}

	handle {
		root * /opt/debuglens/app/apps/dashboard/dist
		header {
			Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
			X-Content-Type-Options "nosniff"
			Referrer-Policy "no-referrer"
			X-Frame-Options "DENY"
			Permissions-Policy "camera=(), microphone=(), geolocation=()"
		}
		try_files {path} /index.html
		file_server
	}
}
```

Check and load it with `caddy validate --config /etc/caddy/Caddyfile` and
`sudo systemctl reload caddy` (not tested here).

### nginx

nginx needs a certificate, for example from Let's Encrypt with certbot or from
your organization. `http2 on;` needs nginx 1.25.1 or newer; on older versions,
write `listen 443 ssl http2;` instead.

`/etc/nginx/conf.d/debuglens.conf` (not tested here):

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name debuglens.example.org;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
    server_name debuglens.example.org;
    server_tokens off;

    ssl_certificate     /etc/letsencrypt/live/debuglens.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/debuglens.example.org/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    root /opt/debuglens/app/apps/dashboard/dist;
    index index.html;
    client_max_body_size 4m;

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header Connection "";
        proxy_read_timeout 120s;
        proxy_buffering off;
    }

    location /assets/ {
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        add_header X-Content-Type-Options "nosniff" always;
        try_files $uri =404;
    }

    location / {
        add_header Cache-Control "no-cache" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header Referrer-Policy "no-referrer" always;
        add_header X-Frame-Options "DENY" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        try_files $uri $uri/ /index.html;
    }
}
```

Check and load it with `sudo nginx -t` and `sudo systemctl reload nginx` (not
tested here). nginx applies `add_header` of a `location` instead of the
server's, which is why each location repeats its headers. Once every client
reaches the server over HTTPS, consider `Strict-Transport-Security` as well.

### Fedora: SELinux and the firewall

On Fedora, SELinux keeps web servers from connecting to other ports and from
reading files outside their usual directories, and firewalld closes ports 80
and 443. For nginx (not tested here):

```bash
sudo setsebool -P httpd_can_network_connect 1
sudo semanage fcontext -a -t httpd_sys_content_t '/opt/debuglens/app/apps/dashboard/dist(/.*)?'
sudo restorecon -Rv /opt/debuglens/app/apps/dashboard/dist
sudo firewall-cmd --permanent --add-service=http --add-service=https
sudo firewall-cmd --reload
```

`sudo ausearch -m avc -ts recent` lists what SELinux refused, if the proxy
answers `502` or `403`. Caddy needs the same firewall rules.

### Devices, exporters, and browsers behind the proxy

Everything outside the server uses `https://debuglens.example.org`:

- the dashboard: open `https://debuglens.example.org` and sign in;
- devices with the SDK and the simulator: that URL as the API's URL (plain HTTP
  is refused for other machines);
- an MQTT bridge on another machine: `DEBUGLENS_BRIDGE_API_URL`;
- OpenTelemetry exporters: `https://debuglens.example.org/api/v1/otlp/v1/logs`
  ([OpenTelemetry guide](opentelemetry.md)).

MQTT does not pass through this proxy: devices on other machines need the
broker's own TLS listener (port 8883). The
[troubleshooting guide](troubleshooting.md#mosquitto-on-fedora) covers
Mosquitto on Fedora.
