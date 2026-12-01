# XODUS-AMP — Wealth Migration Workbench

XODUS-AMP supports wealth-management business migration after an acquisition. It helps a migration team understand the source firm's files, map them to a canonical model and then to the target system, review every mapping with a person, generate the pipeline that loads the data, and validate the result before and after it goes live. Agents recommend and explain; deterministic services check; people approve.

## What it does today

A migration runs through ten stages. The side rail shows progress; a later stage stays "Not started" until the earlier ones are complete.

| Stage | Name | What happens |
|---|---|---|
| 01 | Loader & Inspector | Connect the source (Azure Blob storage) and load files. |
| 02 | Discovery | Entity inferred per file, with evidence, cross-file analysis and knowledge assets. |
| 03 | Business rules | Rules suggested from the firm's knowledge, approved by a person. Code sets map source spellings to canonical codes. |
| 04 | Schema Mapper | Source-to-canonical mapping proposals with evidence, lineage and approval. |
| 05 | Mapping validation review | Validator checks the approved mappings and canonical models. |
| 06 | Target mapping | Canonical-to-target mapping, inferred from the confirmed platform-level target setup. |
| 07 | Transformation SQL | SQL and the pipeline package are generated from approved mappings only. |
| 08 | Publish artifacts | The package goes to the Data Factory repository as a pull request; a different person approves and merges it. |
| 09 | ADF execution | Setup pipeline, deployment check and the batch run in Azure Data Factory, in dependency waves with blocking checks. |
| 10 | Target validation | Part 1, staged target validation (wave board, rules, predefined checks, scenarios, sign-off). Part 2, live promotion and live validation. |

Other capabilities:

- **Canonical model:** 12 entities (Household, Client, Account, AccountRole, Advisor, Model, ModelWeight, AccountAllocation, AccountGainLoss, Strategy, AccountSleeve, AccountPerformance) with typed fields and code sets. Changes go through **canonical change requests**: an analyst or IMO Lead raises one, the Domain SME approves, rejects or defers it (a note is required to reject or defer), and an applied change is published as a numbered canonical release. Workspaces adopt a release when they choose.
- **Waves, restart and reruns:** entities build in dependency waves; each wave runs blocking SQL checks and must pass before the next. A failed wave can be restarted, a single entity rerun, and findings accepted only through an exception that a different approver decides. Failing row keys are traced back to the source file and row where the key is canonical.
- **Validation rules:** the Validation Specialist writes rules in plain English (matched against a fixed set of sentences) or as read-only SQL that passes a static check; a different Migration Analyst approves them.
- **Knowledge search:** firm and platform documents (files, approved web hosts, Confluence) are chunked and searched with citations; reviewer marks tune retrieval, and a decision model learns from approvals once enough decisions exist.
- **Azure connection:** Data Factory, source storage and the target database are configured on the Azure connection page and checked from there.
- **Roles** (one user can hold several; the server enforces the active persona on every state-changing route): Platform Admin, IMO Lead, Migration Analyst, Validation Specialist, Domain SME, Compliance Reviewer. The Platform Admin maintains the platform and users and cannot open migration data by design.

The pilot migration is CoreCap to Simplicity (SPARC and Orion target schemas). Reverse mapping beyond the confirmed target, and production cutover without the gates above, are out of scope. Azure endpoints must not be described as connected unless they were actually verified.

## Local setup

Two ways to run it. A longer version with troubleshooting is in [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md).

Never put passwords, tokens or connection strings in git, chat or documents. They live only in your own `.env`, which is git-ignored.

### Get the code

```powershell
git clone https://github.com/jeevamutharasiselvarasu/wealth-migration-platform.git
cd wealth-migration-platform
git checkout main
```

### Option A: Docker (recommended)

1. **If you do not have Docker:** install Docker Desktop (https://www.docker.com/products/docker-desktop/). On Windows it needs WSL 2; the installer offers to enable it. Start it and wait until it is running, then check `docker --version`, `docker compose version` and `docker ps`. If Docker Desktop is not allowed on your machine, use Option B.
2. Copy the settings file and edit it:
   ```powershell
   copy .env.example .env
   ```
   Set at least `POSTGRES_PASSWORD` (any password for the local database) and `XODUS_BOOTSTRAP_ADMIN_EMAIL` (the email that becomes the first Platform Admin). The Azure, GitHub and Confluence values are optional for a first run.
3. Build and start:
   ```powershell
   docker compose up --build
   ```
4. Open http://localhost:8080 (change the port with `XODUS_PORT`).

`docker-compose.override.yml` is picked up automatically and mounts `ui/`, `control_plane/`, `agents/`, `data_plane/` and `config/`, so templates and Python changes reload without a rebuild. For a production-like run use `docker compose -f docker-compose.yml up --build`. Set `XODUS_DATABASE_URL` in `.env` to run on the XODUS Azure SQL database instead of the local PostgreSQL.

### Option B: no Docker

Requires Python 3.11 or later.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:XODUS_BOOTSTRAP_ADMIN_EMAIL = "you@yourcompany.com"
python -m uvicorn ui.app:app --reload --port 8000
```

Or double-click `run_local.bat`. Open http://127.0.0.1:8000. Data is kept in `App_Data/` (SQLite). Set `DATABASE_URL` first to use PostgreSQL. Templates are cached by the running server, so restart it to see template edits.

Option B reads the repo-root `.env` at startup (copy `.env.example` to `.env`). Variables already set in your shell win; set `XODUS_LOAD_DOTENV=0` to turn this off. Restart the server after editing `.env`. Names only, never commit or share values:

| Variable | Needed for |
|---|---|
| `XODUS_BOOTSTRAP_ADMIN_EMAIL` | Account that becomes Platform Admin |
| `XODUS_SEED_DEMO` | Load demo data (`1`) |
| `POSTGRES_PASSWORD` | Docker/PostgreSQL only |
| `CONFLUENCE_EMAIL`, `CONFLUENCE_API_TOKEN`, `CONFLUENCE_ALLOWED_HOSTS` | Optional Confluence import |
| `AZURE_CLIENT_SECRET` | Data Factory service principal |
| `GITHUB_ADF_TOKEN` | Publishing the ADF package to GitHub (stage 08) |
| `SQL_TARGET_USERNAME`, `SQL_TARGET_PASSWORD` | Live SQL target |
| `AZURE_BLOB_CONNECTION_STRING` | Azure Blob data lake |

### First sign-in

1. Open `/register` and register with the bootstrap admin email; that account becomes the Platform Admin.
2. In **Users & access**, approve other people and assign roles. To work on a migration, sign in with a migration role (the Platform Admin cannot open migration data).
3. Setup, then Azure connection: enter the IDs. Put the secret values in `.env` (`AZURE_CLIENT_SECRET`, `GITHUB_ADF_TOKEN`, `SQL_TARGET_USERNAME`, `SQL_TARGET_PASSWORD`, `AZURE_BLOB_CONNECTION_STRING`). The Azure SQL firewall must allow your machine's public IP, which changes on a VPN.

### Tests

```powershell
python -m pytest
```

On Windows set `$env:PYTHONUTF8 = "1"` first. The full suite takes about 14 minutes.

### Simulated target system (optional, separate service)

`simulated_target_service/` is a standalone target with its own database, for rehearsal without Azure:

```powershell
python -m simulated_target_service      # http://127.0.0.1:8100 (override with SIMULATED_TARGET_PORT)
```

A Platform Admin then completes the one-time target setup. Its data is created under `simulated_target_service/data/` (git-ignored); delete that folder to recreate it.

## Sign-in and sample data

The platform ships no sample migration: a migration starts empty, and its knowledge and source files are added through the pages. Test fixtures in `tests/fixtures/` are used by tests only. People sign up at `/register`; accounts are stored in the database, scrypt-hashed, and a Platform Admin approves them. Built-in demo identities (`config/auth/demo_users.json`) are for local demonstration only: disable demo mode and configure a proper identity provider before any shared or production deployment. Never place real client data or secrets in fixtures.

## Repository map

- `ui/` — FastAPI routes, session and persona handling, role policy, Jinja templates.
- `control_plane/` — canonical kernel, inference, profiling, validation, workflow engine, database layer (SQLite, PostgreSQL, Azure SQL), ADF package and SQL generators, knowledge indexing.
- `data_plane/` — source-file storage and data-plane validation helpers.
- `agents/` — schema-mapping and discovery agents (agents recommend; deterministic services check).
- `knowledge/` — runtime assets: entity rules, dictionary, firm profiles. `platform_knowledge/` — platform-provided domain knowledge.
- `config/` — firm and auth configuration. `deploy/` — SQL setup scripts for the live and XODUS databases and an Azure deploy script.
- `simulated_target_service/` — standalone simulated target. `scripts/` — maintenance scripts.
- `tests/` — contract, UI-boundary, role-policy, mapping, wave, validation and workflow tests (about 700).
- `docs/` — handoffs, platform walks and findings, design notes (waves, restart, knowledge), Azure hosting, the project brief in `docs/project/`, and [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md).

## Safety and scope rules

- Do not treat unreviewed suggestions as approved mappings; every approval needs a person, and exceptions and merges need a different person from the proposer.
- Do not claim data was loaded, promoted or validated, or that cloud infrastructure is connected, from local state alone.
- Never promote the same batch to live twice: the live Client table has no key.
- Preserve source lineage and explainable evidence for classification and mapping decisions.
- Never display, copy or commit secret values; refer to them by variable name.
