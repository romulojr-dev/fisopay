from fastapi import FastAPI

from fisopay.api import accounts, health, money
from fisopay.errors import install_error_handlers


def create_app() -> FastAPI:
    app = FastAPI(
        title="FisoPay",
        version="0.1.0",
        description="A double-entry ledger that proves it stays correct under concurrency.",
    )
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(accounts.router)
    app.include_router(money.router)
    return app


app = create_app()
