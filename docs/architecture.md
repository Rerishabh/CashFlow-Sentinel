# CashFlow Sentinel — Architecture Overview (Stage 1)

## Core Principle

**"Zia recommends. Catalyst validates. Finance authorizes. Zoho executes."**

1. **Zia (Recommendation Layer - Future Stage)**: Surfaces candidate anomalies (duplicate payments, overpayments, invoice disputes, credit-note opportunities).
2. **Catalyst (Validation Layer - Future Stage)**: Applies deterministic business rules, tolerance checks, and policy validation.
3. **Finance (Human-in-the-Loop Authorization - Future Stage)**: Finance team reviews, approves, or rejects recommended actions with full auditability.
4. **Zoho (Execution Layer - Future Stage)**: Executes authorized actions against Zoho Books / Zoho Expense via controlled adapters.

## Stage 1 Scope

Stage 1 establishes only the project foundation:
- FastAPI backend with environment-driven configuration, structured logging, standardized error responses, SQLAlchemy + SQLite initialization, and `GET /api/v1/health`.
- React + TypeScript + Vite + Tailwind CSS enterprise dashboard shell displaying system health status and clearly labeled demo KPIs and activity data.
- Automated test suites via Pytest and Vitest.
