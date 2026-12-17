# Build, Deploy to VM Server & Run as a Service (`v0.11.0`)

Complete guide for packaging `otcs-form-gen`, deploying it onto a **Linux VM** (`systemd`), **Windows Server VM** (`NSSM` / Task Scheduler), or **Docker**, and running the FastAPI service reliably in production.

---

## Prerequisites

- **Python**: `>= 3.11` (with `venv` and `pip`)
- **Network Access from VM**: VM must reach OTDS (`http(s)://<otds_domain>/otdsws/rest/authentication/credentials`) and OTCS (`http(s)://<otcs_domain>/otcs/cs.exe`).
- **Inbound API Port**: TCP port `8000` (or `443` / `80` behind Nginx / IIS reverse proxy).

---

## 1. Building the Project (Local / CI Machine)

### Option A: Build a Portable Python Wheel (Recommended)

From the repository root (`Form_Template Generation V2`):

```powershell
# Clean previous build artifacts
if (Test-Path dist) { Remove-Item -Recurse -Force dist }

# Build wheel (.whl) without needing extra build downloads
python -m pip wheel --no-deps --no-build-isolation . -w dist
```

This creates `dist/otcs_form_gen-0.11.0-py3-none-any.whl` containing only the runtime package under `src/otcs_form_gen` and the `otcs-form-gen` CLI entrypoint.

### Option B: Build an Offline Wheelhouse (Air-Gapped / Restricted Enterprise VMs)

If your target VM does not have outbound internet/PyPI access, bundle both the app wheel and all runtime dependencies into a single folder (`wheelhouse/`):

```powershell
# Create wheelhouse directory with app wheel + all transitive dependencies
New-Item -ItemType Directory -Force -Path wheelhouse | Out-Null
python -m pip wheel --no-deps --no-build-isolation . -w wheelhouse
python -m pip download -r <(python -c "import tomllib, pathlib; d=tomllib.loads(pathlib.Path('pyproject.toml').read_text()); print('\n'.join(d['project']['dependencies']))") -d wheelhouse
```

Or on Linux/macOS/Git Bash (or PowerShell using a temporary `requirements-runtime.txt`):

```powershell
python -c "import tomllib, pathlib; d=tomllib.loads(pathlib.Path('pyproject.toml').read_text()); pathlib.Path('dist/requirements.txt').write_text('\n'.join(d['project']['dependencies']))"
python -m pip download -r dist/requirements.txt -d wheelhouse
python -m pip wheel --no-deps --no-build-isolation . -w wheelhouse
```

Copy `wheelhouse/`, `.env.example`, `configs/`, and `deploy/` to the VM (SCP / WinSCP / RDP).

---

## 2. Deploying on a Linux VM (`systemd` Service)

Tested pattern for Ubuntu 22.04/24.04, RHEL 8/9, Rocky Linux, and Debian VMs.

### Step 2.1 — Create Service User & Directory

```bash
sudo useradd --system --create-home --home-dir /opt/otcs-form-gen --shell /usr/sbin/nologin otcsgen || true
sudo mkdir -p /opt/otcs-form-gen/logs
sudo chown -R otcsgen:otcsgen /opt/otcs-form-gen
```

### Step 2.2 — Deploy Code or Wheel into a Virtual Environment

```bash
# Option 1: From Git repository
sudo -u otcsgen git clone https://github.com/Siddarth0064/Creation-Of-Form-and-template.git /opt/otcs-form-gen/app
python3.11 -m venv /opt/otcs-form-gen/venv
/opt/otcs-form-gen/venv/bin/pip install --upgrade pip
/opt/otcs-form-gen/venv/bin/pip install --no-build-isolation /opt/otcs-form-gen/app

# Option 2: From built wheel (online)
/opt/otcs-form-gen/venv/bin/pip install /tmp/otcs_form_gen-0.11.0-py3-none-any.whl

# Option 3: Offline wheelhouse (no internet on VM)
/opt/otcs-form-gen/venv/bin/pip install --no-index --find-links=/tmp/wheelhouse otcs-form-gen
```

Verify installation:

```bash
/opt/otcs-form-gen/venv/bin/otcs-form-gen --version
# Expected: otcs-form-gen, version 0.11.0
```

### Step 2.3 — Configure Secrets (`.env`)

```bash
sudo cp /opt/otcs-form-gen/app/.env.example /opt/otcs-form-gen/.env
sudo nano /opt/otcs-form-gen/.env
```

Set your real values inside `/opt/otcs-form-gen/.env`:

```ini
OTCS_USERNAME=Admin
OTCS_PASSWORD=YourRealPassword
OTDS_DOMAIN=192.168.1.89:8080
OTCS_DOMAIN=192.168.1.89
```

Lock down file permissions:

```bash
sudo chown otcsgen:otcsgen /opt/otcs-form-gen/.env
sudo chmod 600 /opt/otcs-form-gen/.env
```

### Step 2.4 — Install & Start the `systemd` Service

Copy [`deploy/systemd/otcs-form-gen.service`](../deploy/systemd/otcs-form-gen.service) into `/etc/systemd/system/`:

```bash
sudo cp /opt/otcs-form-gen/app/deploy/systemd/otcs-form-gen.service /etc/systemd/system/otcs-form-gen.service
sudo systemctl daemon-reload
sudo systemctl enable --now otcs-form-gen
sudo systemctl status otcs-form-gen
```

> **Note on `--workers`:** `TemplateOrchestrator` creates an isolated `OtcsSession` per request, so running multiple Uvicorn workers (`--workers 2`) in `otcs-form-gen.service` is stateless and safe across concurrent requests.

### Step 2.5 — Open Firewall & Inspect Logs

```bash
# Ubuntu (ufw)
sudo ufw allow 8000/tcp

# RHEL / Rocky (firewalld)
sudo firewall-cmd --permanent --add-port=8000/tcp
sudo firewall-cmd --reload

# Tail live service logs
sudo journalctl -u otcs-form-gen -f
```

### Step 2.6 — Optional Nginx Reverse Proxy (Port 80 / HTTPS 443)

If exposing behind Nginx on standard HTTP/HTTPS:

```nginx
server {
    listen 80;
    server_name otcs-form-api.internal.local;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

---

## 3. Deploying on a Windows Server VM (Windows Service)

### Step 3.1 — Prepare Directory & Virtual Environment

Run an **Administrator** PowerShell prompt on the Windows Server VM:

```powershell
$AppRoot = "C:\opt\otcs-form-gen"
New-Item -ItemType Directory -Force -Path $AppRoot, "$AppRoot\logs" | Out-Null

# Clone repo or copy project/wheelhouse to C:\opt\otcs-form-gen\app
git clone https://github.com/Siddarth0064/Creation-Of-Form-and-template.git "$AppRoot\app"

# Create Python 3.11+ venv and install package
python -m venv "$AppRoot\venv"
& "$AppRoot\venv\Scripts\python.exe" -m pip install --upgrade pip
& "$AppRoot\venv\Scripts\pip.exe" install "$AppRoot\app"
# (Or offline: & "$AppRoot\venv\Scripts\pip.exe" install --no-index --find-links="$AppRoot\wheelhouse" otcs-form-gen)

& "$AppRoot\venv\Scripts\otcs-form-gen.exe" --version
# Expected: otcs-form-gen, version 0.11.0
```

### Step 3.2 — Create `.env`

```powershell
Copy-Item "$AppRoot\app\.env.example" "$AppRoot\.env"
notepad "$AppRoot\.env"
```

### Step 3.3 — Register & Start as a Windows Service via NSSM (Recommended)

1. Download [NSSM](https://nssm.cc/download) (`nssm.exe` 64-bit) and place it in `C:\Program Files\nssm\nssm.exe` (or on `PATH`).
2. Run [`deploy/windows/install-service.ps1`](../deploy/windows/install-service.ps1) as Administrator:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\deploy\windows\install-service.ps1 -Action install -InstallDir "C:\opt\otcs-form-gen" -Port 8000
```

Service management commands:

```powershell
Get-Service OtcsFormGenApi
Restart-Service OtcsFormGenApi
Get-Content "C:\opt\otcs-form-gen\logs\service-stdout.log" -Tail 50 -Wait
```

Open Windows Firewall inbound port `8000`:

```powershell
New-NetFirewallRule -DisplayName "OTCS Form Gen API (8000)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow
```

### Step 3.4 — Alternative Without NSSM (Windows Task Scheduler Startup Job)

```powershell
$Action = New-ScheduledTaskAction `
    -Execute "C:\opt\otcs-form-gen\venv\Scripts\uvicorn.exe" `
    -Argument "otcs_form_gen.api.app:app --host 0.0.0.0 --port 8000 --workers 2" `
    -WorkingDirectory "C:\opt\otcs-form-gen"

$Trigger = New-ScheduledTaskTrigger -AtStartup
$Principal = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$Settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName "OtcsFormGenApi" -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Force
Start-ScheduledTask -TaskName "OtcsFormGenApi"
```

---

## 4. Deploying via Docker (Optional)

A production [`Dockerfile`](../Dockerfile) and [`.dockerignore`](../.dockerignore) are included at the project root:

```bash
# Build image
docker build -t otcs-form-gen:0.11.0 .

# Run container as a restartable background service
docker run -d \
  --name otcs-form-gen \
  --restart unless-stopped \
  -p 8000:8000 \
  --env-file .env \
  -v $(pwd)/logs:/app/logs \
  otcs-form-gen:0.11.0
```

---

## 5. Post-Deployment Verification & Safe Upgrades

### Verify Service Endpoints from Workstation or Postman

```powershell
Invoke-RestMethod -Method Get -Uri "http://<VM_IP>:8000/health"
```

Expected response:
- `status`: `"ok"`
- `version`: `"0.11.0"`
- `active_endpoints`: `POST /api/v1/templates/create`, `POST /api/v1/templates/publish`, `POST /api/v1/templates/verify`
- `planned_endpoints`: `POST /api/v1/templates/views/create`

Open Swagger UI in a browser: `http://<VM_IP>:8000/docs`

### Zero-Regressions Upgrade Workflow

1. **Linux**:
   ```bash
   cd /opt/otcs-form-gen/app && sudo -u otcsgen git pull
   /opt/otcs-form-gen/venv/bin/pip install --upgrade /opt/otcs-form-gen/app
   sudo systemctl restart otcs-form-gen
   curl -fsS http://127.0.0.1:8000/health
   ```
2. **Windows**:
   ```powershell
   git -C C:\opt\otcs-form-gen\app pull
   & C:\opt\otcs-form-gen\venv\Scripts\pip.exe install --upgrade C:\opt\otcs-form-gen\app
   Restart-Service OtcsFormGenApi
   Invoke-RestMethod http://127.0.0.1:8000/health
   ```
