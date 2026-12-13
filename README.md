# CashFlow Sentinel

AI-assisted financial operations intelligence platform for **Apex Logistics Pvt. Ltd.**

> **Core Architectural Principle:**  
> *"Zia recommends. Catalyst validates. Finance authorizes. Zoho executes."*

## Stage 1: Project Foundation

This repository currently contains the Stage 1 foundation:
- **Backend**: Python, FastAPI, Pydantic, SQLAlchemy, SQLite, Pytest
- **Frontend**: React, TypeScript, Vite, Tailwind CSS, Vitest

> **Safety Notice**: Stage 1 does **not** connect to live Zoho services, execute financial write operations, or run AI/ML inference. All dashboard metrics and activity items are clearly labeled **Demo Data**.

## Project Structure

```text
CashFlow-Sentinel/
├── backend/
│   ├── app/
│   │   ├── api/v1/          # Versioned API endpoints (health check)
│   │   ├── core/            # Config, logging, structured error handling
│   │   ├── database/        # SQLAlchemy engine, session, DB initialization
│   │   ├── integrations/    # Placeholder for future Zoho/Catalyst adapters
│   │   ├── models/          # SQLAlchemy ORM base and models
│   │   ├── schemas/         # Pydantic response & error schemas
│   │   ├── services/        # Business logic layer (Stage 2+)
│   │   └── main.py          # FastAPI entry point
│   ├── tests/               # Pytest suite
│   ├── pytest.ini
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/      # Reusable UI components
│   │   ├── layouts/         # Dashboard shell and sidebar layout
│   │   ├── pages/           # Dashboard overview page
│   │   ├── services/        # Typed API client (health check)
│   │   └── types/           # TypeScript interfaces
│   ├── tests/               # Vitest suite
│   └── package.json
├── docs/
│   └── architecture.md      # Foundation architecture notes
├── .env.example
└── .gitignore
```

## Quick Start

### 1. Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check: `GET http://127.0.0.1:8000/api/v1/health`

### 2. Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.

### 3. Running Tests

Backend:
```powershell
cd backend
pytest
```

Frontend:
```powershell
cd frontend
npm test
npm run build
```
