# Clearlane (`clearlane`)

**Local-first, MIT-licensed OpenAI-compatible multi-lane AI gateway, built-in `/chat` workspace, and RAG folder-sync companion for AnythingLLM — built for macOS (Apple Silicon / Intel) and Windows 10/11.**

---

## Requirements
- **Python:** `>= 3.11` (3.12 or 3.13 recommended)
- **Node.js & npm:** `>= 20.x` (required to build the Next.js static export in `frontend/out`)
- **Optional Local Services:**
  - [AnythingLLM](https://github.com/Mintplex-Labs/anything-llm) (default `http://127.0.0.1:3001`)
  - [Ollama](https://ollama.com) (default `http://127.0.0.1:11434/v1`)
  - [Our Free Model (`Ebony-Vinyl/dsh-our-free-model`)](https://github.com/Ebony-Vinyl/dsh-our-free-model) external loopback sidecar (default `http://127.0.0.1:18902/v1`)

## Optional Extras Install Table
| Extra | Command | Enables |
| :--- | :--- | :--- |
| Core (default) | `pip install -e ".[dev]"` | Multi-lane router, `/chat`, Arena, SQLite hybrid RAG fallback, Flows, RBAC, Backups |
| `rag` | `pip install -e ".[rag]"` | Embedded LanceDB, PDF (`pypdf`), DOCX (`python-docx`), CJK encoding (`charset-normalizer`), HTML-to-MD (`beautifulsoup4`, `html2text`) |
| `mcp` | `pip install -e ".[mcp]"` | Official `mcp` Python SDK (`stdio`, `SSE`, `Streamable HTTP`) |
| `search` | `pip install -e ".[search]"` | Keyless DuckDuckGo live search (`ddgs`) |
| `exports` | `pip install -e ".[exports]"` | PDF (`fpdf2`), DOCX (`python-docx`), and Liquid Glass `.pptx` (`python-pptx`) decks |
| `voice` | `pip install -e ".[voice]"` | Offline `faster-whisper` audio transcription |

## Clearlane vs AnythingLLM Matrix
| Capability | AnythingLLM | Clearlane |
| :--- | :--- | :--- |
| Multi-Lane `429` Failover & Circuit Breakers | Single LLM provider | Priority-ordered lanes + exponential cooldowns |
| Live Reasoning Effort + `effort_status` | Per-model manual | Global & per-request `low \| medium \| high` + header tracking |
| Free-Model Sidecar (`dsh-our-free-model`) | Not built-in | First-class loopback `ofm-free` + Same-Power Switcher + Privacy Mode |
| Embedded Vector DB | Built-in LanceDB | Embedded LanceDB + zero-dep SQLite hybrid cosine/BM25 fallback |
| Rule-Based Model Router | Basic | `ALL`/`ANY` conditions, sticky threads, LLM intent, Dry-Run Simulator |
| Visual Flows, MCP, RBAC, Scoped Keys | Built-in | Declarative zero-`eval` DAGs, allowlisted MCP, non-escalating RBAC, SHA-256 keys |

---

## Quick Start

### Option 1: One-Command Launchers
- **macOS:**
  ```bash
  ./start.sh
  ```
- **Windows (PowerShell):**
  ```powershell
  .\start.ps1
  ```
- **Windows (Command Prompt):**
  ```cmd
  start.bat
  ```

### Option 2: Manual Setup

#### macOS
```bash
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cd frontend && npm install && npm run build && cd ..
python -m uvicorn backend.main:app --host 127.0.0.1 --port 18900
```

#### Windows (PowerShell)
```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

cd frontend; npm install; npm run build; cd ..
python -m uvicorn backend.main:app --host 127.0.0.1 --port 18900
```

Open **http://127.0.0.1:18900** in your browser.

---

## Key Features

### 1. OpenAI-Compatible Multi-Lane Gateway (`127.0.0.1:18900/v1`)
- Exposes `GET /v1/models` and `POST /v1/chat/completions` (both standard JSON and `stream: true` SSE).
- Priority-ordered failover across lanes (`ofm-free` → `ollama-local` → optional BYOK lanes) with exponential circuit breakers on HTTP `429` / `5xx` / timeouts.
- **Live Reasoning Effort:** Global `low | medium | high` toggle with per-request `reasoning_effort` or `X-Reasoning-Effort` override, mapped cleanly per provider (`openai_reasoning`, `ollama_think`, `generic_openai`) and surfaced via `X-Clearlane-Effort-Status` (`applied` | `stripped` | `unsupported`).
- **Privacy Mode (Local Only):** Toggle on `/` or `/chat` (or pass `X-Block-Public-Free-Pool: true`) to skip `is_public_free_pool` lanes and keep prompts strictly on `ollama-local` or private BYOK lanes.

### 2. Built-In `/chat` Chatbot, Cute Mascots & Same-Power Model Switcher
- **4 Selectable Non-Robot Mascots** (`frontend/public/mascots/`):
  - **Orin** (Snowy Owl — default, Wise Switcher)
  - **Pip** (Sea Otter — Warm Messenger)
  - **Mochi** (Lop-Eared Bunny — Calm Guide)
  - **Sol** (Fennec Fox — Quick Scout)
- **Smart Same-Power Model Switcher:** Instead of silently downgrading a flagship model to a tiny local model during an interactive `/chat` session, `/chat` detects `HTTP 429` rate limits, `context_length_exceeded`, and `finish_reason: "length"` output ceilings, then recommends same-tier alternatives (`~Same Power`, `Slightly Stronger`, `Larger Context`, `Private Local Fallback`) with **Switch & Retry**, **Switch & Continue**, or **Compact History & Switch**.

### 3. SHA-256 Folder Sync for AnythingLLM (`/sync`)
- Cross-platform `watchdog` observer (`FSEvents` on macOS, `ReadDirectoryChangesW` on Windows) with path canonicalization (`Path.resolve()` + `is_relative_to()`), hidden/temp file filtering (`.DS_Store`, `Thumbs.db`, `desktop.ini`, `*.tmp`, `*.part`, `.git/`), and a configurable `25 MB` max file size.
- Streaming SHA-256 deduplication skips identical content across paths and resumes partial uploads (`uploaded_pending_embed`) directly at `update-embeddings` without re-uploading.

### 4. Scheduled Jobs & HMAC Webhooks (`/jobs` & `/webhooks`)
- **APScheduler:** Persistent `folder_rescan`, `lane_health_probe`, and `log_retention_prune` jobs with Run Now, Pause/Resume, Halt, and run history.
- **HMAC-SHA256 Webhooks:** `POST /api/webhooks/trigger` verifies `X-Signature-256` over raw request bytes + `X-Timestamp` replay window (`300s`) using `hmac.compare_digest`, storing rejected/failed deliveries in a SQLite Dead-Letter Queue (DLQ) with one-click replay.

---

## Connecting AnythingLLM
1. Open **AnythingLLM → Settings → LLM Preference** and choose **Generic OpenAI**.
2. Set **Base URL** to `http://127.0.0.1:18900/v1`.
3. If `GATEWAY_AUTH_TOKEN` is set in `.env`, enter it as the API key; otherwise use any non-empty placeholder.

---

## Optional Free-Model Backend (`dsh-our-free-model`)
You can optionally pair **Clearlane** with **Our Free Model** ([`Ebony-Vinyl/dsh-our-free-model`](https://github.com/Ebony-Vinyl/dsh-our-free-model), MIT) as an external loopback sidecar lane (`ofm-free` at Priority `1`, with `ollama-local` at Priority `2` as your private fallback):

1. **Install from the official GitHub repo only** (not a bare npm package):
   ```bash
   git clone https://github.com/Ebony-Vinyl/dsh-our-free-model.git
   cd dsh-our-free-model && npm install
   ```
2. **Start OFM on loopback port `18902`** (avoiding port `18900` used by Clearlane):
   ```bash
   npm run start:standalone -- --port 18902 --no-lan
   ```
3. **Wire `OFM_API_KEY` via `.env`:** Copy `forwardKey` from `~/.our-free-model/settings.json` (macOS) or `%USERPROFILE%\.our-free-model\settings.json` (Windows) into `.env` (`OFM_API_KEY=...`) and restart Clearlane. Never commit `.env`.
4. **Public Free Pool notice:** Upstream free pools may log prompts and rate-limit by session. Use **Privacy Mode (Local Only)** on `/` or `/chat` for sensitive prompts.

---

## Known Limitations & v1.1 Roadmap
- **Pre-first-byte SSE failover only:** API proxy failover occurs if an upstream lane fails before the first SSE chunk; mid-stream drops terminate cleanly without stitching two models together.
- **Live AnythingLLM endpoint verification:** Default upload (`/api/v1/document/upload`) and workspace embedding (`/api/v1/workspace/{slug}/update-embeddings`) paths should be verified against your local AnythingLLM instance's `/api/docs`.
- **No auto-purge on local delete/edit:** Deleting or editing a local file does not automatically purge prior embeddings in AnythingLLM (planned for v1.1).
- **No proactive RPM/TPM spend caps:** Failover is reactive (`429`/`5xx`/timeouts); proactive per-lane rate/budget caps are planned for v1.1.
- **Single-process SQLite WAL:** Designed for a single local Uvicorn process on loopback.
- **Local UI authentication:** `/v1/*` supports optional `GATEWAY_AUTH_TOKEN` bearer auth, while `/api/*` management endpoints assume trusted `127.0.0.1` loopback access.

---

## Verification & Testing
```bash
ruff check .
pytest -v -W default
cd frontend && npm run build
```

## License & Upstream Attribution
- Licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 Darshaan Anvekar`).
- Companion for [`Mintplex-Labs/anything-llm`](https://github.com/Mintplex-Labs/anything-llm) (MIT) — independent companion project, no endorsement implied.
- Clean-room architecture inspired by the multi-lane gateway concept in `dsh-our-free-model` (MIT), implemented from scratch with zero external relays, zero telemetry, and zero self-updater logic.
