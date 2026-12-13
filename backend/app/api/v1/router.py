from fastapi import APIRouter

from app.api.v1.approvals import router as approvals_router
from app.api.v1.audit_events import router as audit_events_router
from app.api.v1.auth import router as auth_router
from app.api.v1.cases import router as cases_router
from app.api.v1.customers import router as customers_router
from app.api.v1.decisions import router as decisions_router
from app.api.v1.disputes import router as disputes_router
from app.api.v1.execution_intents import router as execution_intents_router
from app.api.v1.executions import router as executions_router
from app.api.v1.health import router as health_router
from app.api.v1.intelligence import router as intelligence_router
from app.api.v1.investigations import router as investigations_router
from app.api.v1.invoices import router as invoices_router
from app.api.v1.payments import router as payments_router
from app.api.v1.users import router as users_router
from app.api.v1.validations import router as validations_router
from app.api.v1.zia import router as zia_router
from app.api.v1.zoho import router as zoho_router
from app.api.v1.zoho_books import router as zoho_books_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(customers_router)
api_router.include_router(invoices_router)
api_router.include_router(payments_router)
api_router.include_router(disputes_router)
api_router.include_router(cases_router)
api_router.include_router(intelligence_router)
api_router.include_router(investigations_router)
api_router.include_router(decisions_router)
api_router.include_router(approvals_router)
api_router.include_router(audit_events_router)
api_router.include_router(validations_router)
api_router.include_router(zia_router)
api_router.include_router(zoho_router)
api_router.include_router(zoho_books_router)
api_router.include_router(execution_intents_router)
api_router.include_router(executions_router)
