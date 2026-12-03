# MindFlow

AI-powered personal knowledge workspace for capturing notes, organizing them with tags and links, and asking questions grounded in your own notes.

## Architecture Overview

MindFlow is a monorepo with a React web application and a FastAPI backend. Supabase Postgres stores application data and vector embeddings; Gemini creates embeddings and answers questions using retrieved notes.

```text
MindFlow/
├── Backend/                    # FastAPI REST API (Python 3.13)
│   ├── app/
│   │   ├── routers/            # Authentication, profile, notes, tags, Ask
│   │   ├── services/           # Business logic, Gemini, vector retrieval
│   │   ├── models/             # SQLAlchemy database models
│   │   ├── schemas/             # Request and response validation
│   │   ├── config/             # Supabase/Postgres and Redis configuration
│   │   └── core/               # JWT and password security
│   ├── scripts/                # Resumable embedding maintenance tools
│   └── tests/                  # Backend tests
├── Frontend/                   # React + TypeScript + Vite (Node.js 22)
│   └── src/
│       ├── pages/              # Login, notes, dashboard, Ask screens
│       ├── components/         # Shared interface components
│       ├── context/            # Authentication and UI state
│       ├── lib/                # API client and frontend utilities
│       └── routes/             # Public and protected route handling
└── render.yaml                 # Render Blueprint for frontend and backend
```

```mermaid
flowchart LR
    Browser -->|HTTPS| Frontend[Render Static Site<br/>React + Vite]
    Browser -->|JSON + JWT| API[Render Web Service<br/>FastAPI]
    API <-->|TLS / SQLAlchemy| DB[(Supabase Postgres<br/>JSONB + pgvector)]
    API -->|768-dimensional vectors| Embed[Gemini gemini-embedding-001]
    API -->|Grounded answers| Chat[Gemini chat model]
    API -.->|Configured; password-reset flows disabled| Redis[Upstash Redis<br/>TLS]
```

### Note indexing and AI question answering

1. A signed-in user saves a note. FastAPI stores its content and relationships in Supabase.
2. FastAPI creates normalized 768-dimensional `RETRIEVAL_DOCUMENT` embeddings for the note content and stores chunks in pgvector. Indexing runs as a background task in the API process.
3. When the user asks a question, FastAPI creates a `RETRIEVAL_QUERY` embedding, searches only that user's note chunks, and sends the retrieved context to Gemini to produce an answer with source notes.

If embedding generation fails after a note is saved, the note remains available. The backend includes a manual resumable reindex script; it is not run automatically during deployment.

## Key Features

- JWT-based signup, login, and session refresh.
- Rich-text notes, tags, note links, and recent-note views.
- Semantic search and AI answers grounded in the signed-in user's notes.
- 768-dimensional Gemini embeddings stored in Supabase pgvector.
- User-scoped vector retrieval with a configurable similarity threshold.
- Responsive React interface served independently from the API.

Password-reset endpoints are currently disabled and return `503 Service Unavailable`. Redis configuration remains available for that feature, but Redis is not used by current active user flows.

## Quick Start

### Requirements

- Python 3.13 and Node.js 22.
- A Supabase Postgres database with the MindFlow schema and pgvector enabled.
- A Gemini API key.

### Configure and run the backend

From the repository root, in PowerShell:

```powershell
cd Backend
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set the required values in `Backend/.env`, then start the API:

```powershell
python -m uvicorn app.Main_router:app --reload --host 127.0.0.1 --port 8000
```

The API runs at `http://127.0.0.1:8000`; Swagger UI is at `http://127.0.0.1:8000/docs`.

### Configure and run the frontend

In a second terminal:

```powershell
cd Frontend
npm ci
Copy-Item .env.example .env
npm run dev
```

Vite serves the frontend at `http://localhost:5173` and proxies `/api` requests to the local backend. Set `FRONTEND_ORIGINS=http://localhost:5173` for local browser requests.

### Environment variables

Copy the service templates (`Backend/.env.example` and `Frontend/.env.example`) and supply local values. Never commit populated `.env` files.

| Variable | Service | Purpose |
|---|---|---|
| `DATABASE_URL` | Backend | Supabase Session Pooler Postgres URL on port 5432, with TLS required. |
| `GEMINI_API_KEY` | Backend | Gemini embeddings and answer generation. |
| `SECRET_KEY` | Backend | Private signing key for JWTs. |
| `FRONTEND_ORIGINS` | Backend | Comma-separated browser origins allowed by CORS. |
| `REDIS_URL` | Backend | Upstash Redis TCP/TLS URL (`rediss://...:6379`); configured for password-reset functionality, which is disabled. |
| `RETRIEVAL_SIMILARITY_THRESHOLD` | Backend | Optional vector-search cutoff; defaults to `0.35`. |
| `VITE_API_BASE_URL` | Frontend build | `/api` locally or the backend HTTPS origin in production. |

## API Reference

Protected endpoints require `Authorization: Bearer <access_token>`. Signup and login are public; `/auth/refresh` accepts a refresh token as its Bearer token.

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/healthz` | Public health check. |
| `POST` | `/auth/signup` | Create an account and return tokens. |
| `POST` | `/auth/login` | Authenticate and return tokens. |
| `POST` | `/auth/refresh` | Refresh the session. |
| `GET` | `/profile` | Read the signed-in user's profile. |
| `GET` | `/profile/metadata` | Read note, tag, and link counts. |
| `GET` | `/profile/notes/recent` | List recent notes. |
| `GET` | `/profile/notes/search` | Search note titles for linking. |
| `GET`, `POST` | `/profile/notes`, `/profile/notes/{note_id}` | Create, update, and read notes. |
| `GET`, `POST`, `PATCH` | `/profile/tags` and `/profile/tags/{tag_id}` | List, create, and update tags. |
| `POST` | `/ask/ask` | Retrieve relevant personal notes and generate a cited answer. |
| `POST` | `/forgotPassword/...` | Password reset endpoints; currently disabled and return `503`. |

## Tests

From the repository root:

```powershell
cd Backend
python -m unittest discover -s tests -v
```

In another terminal:

```powershell
cd Frontend
npm test
```

## Deployment

The Render Blueprint defines a **Static Site** for `Frontend/` and a **Web Service** for `Backend/`. Supabase, Upstash, and Gemini remain external dependencies. Configure backend credentials as Render environment secrets and set the frontend's production `VITE_API_BASE_URL` to the backend origin; frontend environment values are applied at build time.

- **Live app:** [mindflow-frontend-25xp.onrender.com](https://mindflow-frontend-25xp.onrender.com)
- **Backend health:** [mindflow-backend-37ws.onrender.com/healthz](https://mindflow-backend-37ws.onrender.com/healthz)
- **API documentation:** [mindflow-backend-37ws.onrender.com/docs](https://mindflow-backend-37ws.onrender.com/docs)

The backend health endpoint reports liveness only; it does not check Supabase, Redis, or Gemini. Render's free web services can sleep when idle, so the first request after inactivity may be delayed while the backend wakes.

## License

Private and proprietary. All rights reserved.
