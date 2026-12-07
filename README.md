# acp-agy-hermes

Project untuk menghubungkan **Google Antigravity** ke **Hermes Agent** (`NousResearch/hermes-agent`) menggunakan **ACP resmi dari Google** (`agy acp` — Agent Client Protocol v1 JSON-RPC over stdio), dirancang untuk deployment server **Ubuntu + Docker**.

---

## Mengapa Pendekatan Ini? (Kepatuhan Resmi Google Antigravity)

Berbeda dengan wrapper tidak resmi yang mengekstrak token OAuth (`cloudcode-pa`) atau mengubah Antigravity menjadi raw LLM proxy, project ini mengikuti batas resmi [Antigravity Terms of Service](https://antigravity.google/terms):

1. **Unmodified Official Runtime:** Menjalankan binary resmi Google (`agy acp`) tanpa modifikasi, tanpa membaca/menyalin credential file `.gemini` atau OAuth token.
2. **Subagent / Tool & MCP Delegation (Bukan Raw Model Proxy):** Hermes bertindak sebagai orkestrator dan memanggil Antigravity (`agy acp`) sebagai **subagent / tool** penuh melalui JSON-RPC ACP v1 (`initialize`, `session/new`, `session/resume`, `session/load`, `session/set_config_option`, `session/prompt`, `session/close`).
3. **Hermes & Antigravity Tetap Terpisah Aman:**
   - Environment subprocess `agy acp` disaring (secret Hermes seperti token bot tidak bocor ke `agy`).
   - Callback filesystem (`fs/read_text_file`, `fs/write_text_file`) dibatasi ketat ke `cwd` / `AGY_ACP_ALLOWED_ROOTS` dan memblokir file sensitif (`.env`, `.ssh`, `.gemini`, `.hermes`, `.git/config`).
   - `session/request_permission` dievaluasi oleh `PermissionPolicy` (`reject`, `allow_read_only`, `allow_workspace_edits`, `allow_all`).

---

## Arsitektur

```text
Hermes Agent (CLI / Gateway / Telegram / Discord / API)
  ├── Jalur A (Recommended): Native Plugin `antigravity-acp-subagent`
  │     └── tools: `antigravity_delegate`, `antigravity_status`, `antigravity_sessions`
  │     └── slash command: `/agy` · CLI: `hermes antigravity` · skill: `antigravity-acp`
  │
  └── Jalur B (Alternatif / Client MCP lain): MCP Server (`acp-agy-hermes mcp`)
        └── JSON-RPC 2.0 MCP stdio (`tools/list`, `tools/call`)
        │
        ▼
  SessionBroker + ACPClient (pure Python stdlib, ACP v1 JSON-RPC over stdio)
        │  [stdin / stdout JSON-RPC + warm session resume + workspace confinement]
        ▼
  Google Official Binary: `agy acp` (atau `agy_acp_server`)
```

---

## Struktur Project

```text
acp-agy-hermes/
├── src/acp_agy_hermes/
│   ├── config.py                # Discovery binary `agy`, clean env allowlist, policy config
│   ├── safety.py                # Workspace confinement, secret blocklist, permission evaluator
│   ├── acp_client.py            # Client ACP v1 JSON-RPC stdio resmi untuk `agy acp`
│   ├── session_store.py         # Persistent session registry & bounded warm process broker
│   ├── service.py               # Shared orchestration layer (dipakai plugin & MCP server)
│   ├── mcp_server.py            # Pure-stdlib MCP stdio server (`acp-agy-hermes mcp`)
│   ├── hermes_plugin_entry.py   # Registrasi native plugin Hermes (`ctx.register_tool`, hooks, CLI, slash)
│   └── cli.py                   # CLI admin (`doctor`, `login`, `models`, `run`, `sessions`, `mcp`)
├── hermes-plugin/antigravity-acp-subagent/
│   ├── plugin.yaml              # Manifest v2 Hermes plugin
│   ├── __init__.py              # Shim plugin Hermes
│   └── skills/antigravity-acp/SKILL.md
├── docker/
│   ├── Dockerfile               # Extends `nousresearch/hermes-agent:latest` + install `agy` resmi
│   └── cont-init-agy.sh         # s6 init hook untuk link plugin & izin folder `.gemini`
├── config/
│   └── hermes.config.example.yaml
├── scripts/
│   ├── setup-ubuntu-server.sh   # Bootstrap 1-langkah di server Ubuntu
│   └── install-hermes-plugin.sh # Installer plugin standalone non-Docker
├── tests/                       # Unit test + fake ACP server test + optional live `agy acp` test
├── docker-compose.yml
├── .env.example
└── pyproject.toml
```

---

## Deployment Cepat di Server Ubuntu (Docker)

### 1. Clone & Siapkan Environment

```bash
git clone https://github.com/pramudyawibowo/agy-acp-hermes.git
cd agy-acp-hermes
chmod +x scripts/setup-ubuntu-server.sh
./scripts/setup-ubuntu-server.sh
```

Script ini akan:
- Membuat `.env` dari `.env.example` dengan `HERMES_UID` & `HERMES_GID` sesuai user server Anda.
- Membuat direktori persistent `./data/hermes` (berisi config Hermes, database sesi, plugin, dan `~/.gemini` untuk sesi auth `agy`) serta `./workspace`.
- Mengambil image prebuilt dari GitHub Container Registry (`ghcr.io/pramudyawibowo/agy-acp-hermes:latest`) yang sudah berisi `nousresearch/hermes-agent:latest`, CLI resmi Google `agy` (`https://antigravity.google/cli/install.sh`), dan package `acp-agy-hermes` (atau fallback otomatis ke `docker compose build` jika ingin build lokal dengan `BUILD_LOCAL=1 ./scripts/setup-ubuntu-server.sh`).

### 2. Login Antigravity di Server Headless (SSH)

Pilih salah satu metode autentikasi resmi `agy acp`:

#### Cara A: Google Sign-In Interaktif via Terminal (`agy acp --login`)
Cocok untuk server Ubuntu tanpa browser lokal (SSH):

```bash
docker compose run --rm hermes agy acp --login
```

`agy` akan mencetak URL login Google -> buka URL tersebut di browser laptop Anda -> salin kode otorisasi -> tempel kembali ke terminal server. Kredensial disimpan oleh runtime resmi `agy` ke volume `./data/hermes/.gemini`.

#### Cara B: Gemini API Key (Headless / CI)
1. Isi `GEMINI_API_KEY=...` di `.env`.
2. Tambahkan di `./data/hermes/.gemini/antigravity-cli/settings.json`:
   ```json
   {
     "modelProvider": "gemini"
   }
   ```

#### Cara C: Gemini Enterprise / Vertex AI (ADC)
Set `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, dan `AGY_ADC_AUTH=true` di `.env`, lalu mount file ADC Google Cloud Anda.

### 3. Verifikasi Koneksi ACP Resmi

```bash
docker compose run --rm hermes acp-agy-hermes doctor
```

Jika sukses, Anda akan melihat `"authenticated": true`, `agent_info` (`Antigravity ACP Server`), `models`, `modes`, dan `config_options`.

Untuk tes satu prompt langsung via ACP:

```bash
docker compose run --rm hermes acp-agy-hermes run \
  --cwd /workspace \
  --mode plan \
  --prompt "Ringkas struktur folder workspace ini."
```

### 4. Aktifkan di Hermes Agent

#### Opsi A: Native Hermes Plugin (Recommended)
```bash
docker compose run --rm hermes hermes plugins enable antigravity-acp-subagent
docker compose run --rm hermes hermes plugins doctor antigravity-acp-subagent --ci
```

Atau cek konfigurasi di [`config/hermes.config.example.yaml`](config/hermes.config.example.yaml).

#### Opsi B: MCP Server di `~/.hermes/config.yaml` (`./data/hermes/config.yaml`)
```yaml
mcp_servers:
  antigravity_acp:
    command: "acp-agy-hermes"
    args: ["mcp"]
    timeout: 600
    env:
      AGY_ACP_DEFAULT_CWD: "/workspace"
      AGY_ACP_ALLOWED_ROOTS: "/workspace"
      AGY_ACP_PERMISSION_POLICY: "allow_workspace_edits"
```

### 5. Jalankan Hermes Gateway

```bash
docker compose up -d hermes
docker compose logs -f hermes
```

(Opsional) Jalankan juga dashboard web lokal Hermes (terikat ke `127.0.0.1:9119`, akses via SSH tunnel `ssh -L 9119:localhost:9119 user@server`):

```bash
docker compose --profile dashboard up -d
```

---

## Tool & Command yang Tersedia di Hermes

| Surface | Nama | Fungsi |
|---|---|---|
| Tool / MCP | `antigravity_delegate` | Delegasikan tugas coding/riset/review ke `agy acp` dengan dukungan `mode`, `model`, `thought_level`, dan auto-resume sesi |
| Tool / MCP | `antigravity_status` | Cek status `agy`, auth, tier, model & mode live |
| Tool / MCP | `antigravity_sessions` | List atau tutup sesi Antigravity (`list`, `close`, `close_all`) |
| Slash Command | `/agy status \| sessions \| close \| <prompt>` | Akses cepat dari chat CLI, TUI, atau gateway (Telegram/Discord) |
| CLI | `hermes antigravity status \| login \| sessions` | Manajemen langsung dari CLI Hermes |
| Skill | `antigravity-acp` | Panduan delegasi resmi untuk agent Hermes |

---

## Kebijakan Permission & Keamanan

Atur `AGY_ACP_PERMISSION_POLICY` di `.env` atau setting plugin:

- `reject`: Menolak semua `session/request_permission` dari ACP server (paling ketat; hanya mengizinkan aksi yang sudah lolos aturan internal `agy` / mode `plan`).
- `allow_read_only`: Mengizinkan permission `read` / `search` / `think` di dalam workspace saja.
- `allow_workspace_edits` *(default)*: Mengizinkan `read` & `edit` di dalam `cwd` / `AGY_ACP_ALLOWED_ROOTS`, tetap menolak eksekusi perintah shell jika server meminta approval.
- `allow_all`: Mengizinkan semua permission prompt ACP (gunakan hanya jika workspace & container sudah terisolasi penuh).

---

## Menjalankan Unit Test (Lokal / CI)

```bash
python -m unittest discover -s tests -v
```

Untuk test integrasi langsung melawan binary `agy acp` yang sudah terinstal dan terautentikasi:

```bash
AGY_LIVE_ACP_TEST=1 python -m unittest tests.test_live_agy -v
```
