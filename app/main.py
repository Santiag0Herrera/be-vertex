import os

from dotenv import load_dotenv

load_dotenv(dotenv_path="dev.env")

from app.logging_config import configure_logging

configure_logging()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.db.database import create_tables
from app.services.auth_service import get_auth_cookie_settings, get_secret_key
from app.middlewares.PermissionMiddleware import PermissionMiddleware
from app.middlewares.RequestLoggingMiddleware import RequestLoggingMiddleware
from app.router import (
    auth,
    transactions,
    users,
    entities,
    products,
    clients,
    payments,
    payment_orders,
    balance,
    currency,
    gemini_extractor,
    logs,
    dashboard,
    documents,
    adjustments,
    interbanking,
)

ENV = os.getenv("ENVIRONMENT", "dev")
# Fail at startup, not on the first login, when the JWT secret or cookie settings are wrong.
get_secret_key()
get_auth_cookie_settings()
app = FastAPI(
    docs_url="/docs" if ENV == "dev" else None,
    redoc_url="/redoc" if ENV == "dev" else None,
    openapi_url="/openapi.json" if ENV == "dev" else None,
)

ALLOWED_ORIGINS = [os.getenv("ALLOW_ORIGINS")]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Request-ID"],
)
app.add_middleware(RequestLoggingMiddleware)
# Added last so every request, including CORS preflight, is checked against
# the database endpoint registry before another middleware can short-circuit it.
# It sits outside CORSMiddleware, so it adds the CORS headers to its own
# 401/403/500 responses; otherwise the browser reports them as "CORS error".
app.add_middleware(PermissionMiddleware, allow_origins=ALLOWED_ORIGINS)

create_tables()
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(transactions.router)
app.include_router(entities.router)
app.include_router(products.router)
app.include_router(clients.router)
app.include_router(payments.router)
app.include_router(payment_orders.router)
app.include_router(balance.router)
app.include_router(currency.router)
app.include_router(gemini_extractor.router)
app.include_router(logs.router)
app.include_router(dashboard.router)
app.include_router(documents.router)
app.include_router(adjustments.router)
app.include_router(interbanking.router)
