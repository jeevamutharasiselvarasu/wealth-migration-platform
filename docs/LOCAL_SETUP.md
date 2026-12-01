# Local setup for a new person

Two ways to run the platform on your own machine. Pick one.

- **Option A, Docker (recommended):** the app plus a local PostgreSQL database; edits to `ui/`, `control_plane/`, `agents/`, `data_plane/` and `config/` reload without a rebuild.
- **Option B, no Docker:** Python only, data kept in a local SQLite file (`App_Data/controlplane.db`).

Never put passwords, tokens or connection strings in chat, documents or git. Refer to them by variable name; real values live only in your own `.env`.

## 1. Get the code

1. Install Git (https://git-scm.com/downloads) if `git --version` fails.
2. Get access to the repository, then clone it and open the folder:
   ```powershell
   git clone https://github.com/jeevamutharasiselvarasu/wealth-migration-platform.git
   cd wealth-migration-platform
   git checkout main
   ```

## 2A. Option A: with Docker

1. **If you do not have Docker yet**
   1. Install **Docker Desktop** (https://www.docker.com/products/docker-desktop/). On Windows it needs WSL 2; the installer offers to enable it. Restart if it asks.
   2. Start Docker Desktop and wait until it says it is running.
   3. Check: `docker --version` and `docker compose version` both print a version, and `docker ps` runs without an error.
   4. If Docker Desktop is not allowed on your machine, use Option B below.
2. Create your settings file:
   ```powershell
   copy .env.example .env
   ```
   Open `.env` and set at least:
   - `POSTGRES_PASSWORD`: any password of your choice for the local database.
   - `XODUS_BOOTSTRAP_ADMIN_EMAIL`: the email that becomes the first Platform Admin.

   The Azure, GitHub and Confluence values are optional for a first run; leave them empty and fill them in only when you connect real services.
3. Build and start:
   ```powershell
   docker compose up --build
   ```
   The first build takes a few minutes. Docker reads `docker-compose.override.yml` automatically, which gives you live reload.
4. Open http://localhost:8080 (change the port with `XODUS_PORT` in `.env`).
5. Stop with `Ctrl+C`; later runs are `docker compose up`. `docker compose down` removes the containers but keeps the database volume.

## 2B. Option B: without Docker

1. Install **Python 3.11 or later** from https://www.python.org/downloads/ (tick "Add python.exe to PATH"). Check with `python --version`.
2. Either double-click `run_local.bat`, or do it by hand:
   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   python -m pip install -r requirements.txt
   $env:XODUS_BOOTSTRAP_ADMIN_EMAIL = "you@yourcompany.com"
   python -m uvicorn ui.app:app --reload --port 8000
   ```
3. Open http://127.0.0.1:8000. Data is kept in `App_Data/` (git-ignored).
4. To use PostgreSQL instead of SQLite, set `DATABASE_URL` before starting.

## 3. First sign-in

1. Open `/register` and register with the email you set as `XODUS_BOOTSTRAP_ADMIN_EMAIL`. That account becomes the Platform Admin.
2. As Platform Admin, open **Users & access** to approve other people and give them roles: IMO Lead, Migration Analyst, Domain SME, Validation Specialist, Compliance Reviewer.
3. The Platform Admin cannot open migration data by design. To work on a migration, sign in as a migration role, or give your own account those roles.

## 4. Connect Azure (only when you need the real data plane)

Without these the app still runs, but stages 07 to 10 (pipeline package, Data Factory, batch, promotion) cannot run for real.

1. Put the secret values in your `.env` (names only, never values, in anything you share): `AZURE_CLIENT_SECRET`, `GITHUB_ADF_TOKEN`, `SQL_TARGET_USERNAME`, `SQL_TARGET_PASSWORD`, `AZURE_BLOB_CONNECTION_STRING`. To run the app on the shared XODUS Azure SQL database instead of local PostgreSQL, set `XODUS_DATABASE_URL`.
   Option B reads the repo-root `.env` at startup (existing shell variables win; set `XODUS_LOAD_DOTENV=0` to turn it off). Restart the server after editing `.env`. Docker passes `.env` in through docker-compose.
2. Enter the IDs (tenant, subscription, factory, storage account, repository) in **Setup, Azure connection** in the app.
3. Add your machine's public IP to the Azure SQL firewall; the app cannot reach the database until you do, and a VPN changes the IP.

## 5. Check it works

```powershell
python -m pytest
```
Windows only: if tests fail reading templates, run `$env:PYTHONUTF8 = "1"` first. The full run takes about 14 minutes.

## Common problems

| Symptom | Fix |
|---|---|
| `docker ps` says it cannot connect | Docker Desktop is not running; start it and wait. |
| `POSTGRES_PASSWORD` error on `docker compose up` | `.env` is missing or the variable is empty. |
| Port 8080 or 8000 already in use | Set `XODUS_PORT` in `.env`, or pass another `--port`. |
| "This site can't be reached" mid-session | The container or Docker Desktop stopped; start it again. |
| Page changes do not show (no Docker) | Templates are cached by the running server; restart it. |
| Cannot sign in after changing roles | Changing roles ends that user's sessions; sign in again. |
