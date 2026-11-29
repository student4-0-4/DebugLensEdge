# DebugLens Edge on Windows

DebugLens Edge runs on Windows 10 and 11 without WSL or Docker. This guide
covers what is specific to Windows: installing the tools, PowerShell's habits,
antivirus products that inspect HTTPS, ports, and files. The
[user guide](user-guide.md) then walks through using DebugLens Edge; its
commands are written for PowerShell.

## Install the tools

You need Git, [uv](https://docs.astral.sh/uv/) 0.13 or later (it installs
Python 3.11 or later by itself), Node.js 24 LTS (22.22.2 or later also works),
and pnpm 12.23. With the Windows Package Manager (`winget`), in PowerShell:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id OpenJS.NodeJS.LTS -e
```

Then open a **new** PowerShell window (so that it finds the new programs) and
install pnpm, the version that the repository names:

```powershell
npm install --global pnpm@12.23.0
```

(Corepack, which comes with some Node.js versions, also works:
`corepack enable` in a PowerShell window opened as administrator.) These
installation commands were not run while preparing this guide, because the
tools were already installed. Check what you have:

```powershell
git --version
uv --version
node --version
pnpm --version
```

Microsoft Edge, which comes with Windows, runs the end-to-end tests; Docker
Desktop is needed only for the [Compose setup](docker.md).

## Get DebugLens Edge

```powershell
git clone https://github.com/student4-0-4/DebugLensEdge.git debuglens-edge
cd debuglens-edge
uv sync --all-packages
pnpm install
```

Keep the repository, and above all the data directory, outside folders that
OneDrive or another sync tool watches: they can lock or copy the SQLite
database while the API writes it.

## PowerShell's habits

- **One command per line.** Windows PowerShell 5.1 does not know `&&`; run the
  commands of this documentation one after another, or join them with `;`.
- **Settings last for one window.** `$env:NAME = 'value'` sets a variable for
  the current PowerShell window and the programs it starts;
  `Remove-Item Env:NAME` removes it. A `.env` file in the repository root keeps
  settings for every window (see [`.env.example`](../.env.example)).
- **Stopping.** `Ctrl+C` stops the API, the dashboard's dev server, and the
  simulator; the simulator lets its last interval finish and sends what is
  buffered.
- **Downloads.** In Windows PowerShell 5.1, give `Invoke-WebRequest` the
  `-UseBasicParsing` switch, as this documentation does.
- **Files for other programs.** In Windows PowerShell 5.1, `>` writes UTF-16;
  use `| Out-File -Encoding utf8 <file>` for files that other programs read.
- **Scripts are disabled.** If PowerShell says that running scripts is
  disabled when you run `pnpm`, either call `pnpm.cmd` instead, or allow
  signed scripts for your account once (this changes a security setting of
  your account; it was not run while preparing this guide):

  ```powershell
  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  ```

## Antivirus products that inspect HTTPS

Some antivirus products (for example Avast and AVG) inspect HTTPS connections
with a root certificate of their own. uv then fails with
`invalid peer certificate: UnknownIssuer`. Let uv use the Windows certificate
store, for the current window:

```powershell
$env:UV_SYSTEM_CERTS = 'true'
uv sync --all-packages
```

or for every window of your account (not run while preparing this guide):

```powershell
[Environment]::SetEnvironmentVariable('UV_SYSTEM_CERTS', 'true', 'User')
```

Node.js and pnpm need the antivirus product's root certificate in a file named
by `NODE_EXTRA_CA_CERTS`; the product's documentation says how to export it.

## Ports and the firewall

The API listens on `127.0.0.1:8000` and the dashboard's dev server on
`localhost:5173`, on this computer only, so Windows Defender Firewall does not
ask about them. To find out which program already uses a port:

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess
Get-Process -Id (Get-NetTCPConnection -LocalPort 8000 -State Listen).OwningProcess
```

When nothing listens on the port, the first command reports that it found no
connection. To run the API elsewhere, set `$env:DEBUGLENS_API_PORT`; the
dashboard's dev server always uses 5173, because the API's development CORS
allowlist expects it.

## Files and folders

| Path | What it holds |
| ---- | ------------- |
| `data\debuglens.sqlite3` (with `-wal` and `-shm`) | The API's database: devices, operators (token hashes), events, findings, incidents, analyses, and the audit log. |
| `simulator-tokens.toml` | Tokens of the simulated devices, written by `debuglens-simulator register`. |
| `.env` | Your settings, if you create the file. |

Git ignores all three. Back up the `data` folder while the API is stopped. To
start over with an empty installation, stop the API and delete the `data`
folder; this deletes every device, operator, event, and audit entry for good.

## Running DebugLens Edge in the background

DebugLens Edge has no Windows service of its own. Keep the API's PowerShell
window open, start it with the Task Scheduler at logon, or use the
[Docker Compose setup](docker.md), whose containers restart on their own.

## End-to-end tests

`pnpm test:e2e` uses the installed Microsoft Edge, so no browser is downloaded;
see the [development guide](development.md#end-to-end-tests).

The [troubleshooting guide](troubleshooting.md) covers further problems.
