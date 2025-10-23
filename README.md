# mgwi

mgwi is a lightweight, user-friendly Retrieval-Augmented Generation (RAG) workspace and agent studio.

It provides an end-to-end pipeline to ingest documents (PDFs, CSVs), index them into a vector based storage solution, create and manage agents (AI models + training materials), and run conversational sessions with persistent chats. The project is designed as a local-first dev environment that can be productionized with Redis/RQ workers, MinIO (S3-compatible object storage), and Qdrant for vector search.

## Why mgwi exists

- Quickly prototype RAG agents that answer questions using your own documents (research papers, reports, datasets).
- Provide a simple UI to upload, approve, and index training documents.
- Allow CSV ingestion as a first-class artifact: compute statistics, generate plots, and surface artifacts to agents.

## Key features

- Agent studio UI (Next.js + React) for creating, editing, and managing agents.
- File intake pipeline that accepts PDFs and CSVs, with an (WIP) approval stage before indexing.
- CSV processor (WIP): computes column statistics and generates plots (pandas + matplotlib) and stores artifacts in object storage.
- Persistent chats with multiple threads per agent.
- Vector indexing (Qdrant) using sentence-transformer embeddings.
- Background job processing via Redis + RQ for long-running work (WIP).
- MinIO-compatible storage for uploaded files and generated artifacts.

## Where mgwi is useful

- Teams, researchers or organisations who want private RAG agents over internal documentation and datasets.
- Rapid prototyping of domain-specific assistants that rely on both unstructured (PDF) and structured (CSV) sources.
- Developers learning how to build ingestion pipelines, background workers, and vector search integrations.

## Quick start (development)
1. Backend: create and activate a Python environment, then install requirements. Ensure PostgreSQL, Redis and MinIO are available and configured in `.env`.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r apps/api/requirements.txt
# if you added CSV/ingest requirements
pip install -r services/ingest/requirements.txt
```

2. Run migrations (this will create intake tables and csv_intake):

```bash
python migrations/run.py
```

3. Start backend (example):

```bash
DEV_ALLOW_ALL_ORIGINS=1 PYTHONPATH="$(pwd)" uvicorn apps.api.main:app --reload --port 8000 --env-file .env
```

4. Start Redis and worker (in a separate shell):

```bash
# start redis (platform-specific)
redis-server &
# run the RQ worker that processes long jobs
python scripts/rq_worker.py
```

5. Frontend: from `apps/web/agent-studio`

```bash
cd apps/web/agent-studio
npm install
npm run dev
```

## Important notes

- CSV processing requires pandas and matplotlib (ensure `services/ingest/requirements.txt` is installed into your worker env).
- The project stores files and generated artifacts in an S3-compatible store (MinIO by default). Configure S3 env vars to point to your MinIO instance.
- Background jobs are processed by RQ workers; make sure Redis is up and `REDIS_URL` is set in your environment.
- Some long-running operations (embedding, indexing) may be CPU- and memory-intensive; run them on appropriate infrastructure for production.

## Contributing & development
- Follow the code style in the repository; most server code lives under `apps/api` and ingestion under `services/ingest`.
- Add migrations in `migrations/` and use `migrations/run.py` to apply them.
- When adding new long-running tasks, enqueue them with `common.queue.enqueue(...)` so they run in workers rather than in the request process.

## License
- This repo does not include a license file by default. Add one appropriate for your project (MIT/Apache/etc.).

## Contact
- For questions, see the repository owner or open an issue in the repo.

