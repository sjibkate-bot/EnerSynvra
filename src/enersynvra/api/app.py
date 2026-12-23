"""EnerVelo API application.

    uvicorn enersynvra.api.app:app --reload
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .. import __version__
from ..platform.config import production_problems, settings
from . import approvals, commercial, crm, engineering, execution, finance, records, routes, search, settings as settings_api, supply

_problems = production_problems(settings)
if _problems:  # refuse to start a public copy with development secrets
    raise RuntimeError("EnerVelo will not start in production: " + " ".join(_problems))

app = FastAPI(title="EnerVelo API", version=__version__,
              description="Everything Connected. Business Accelerated. - an Iniksa Technologies product")
app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
                   allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])
app.include_router(routes.router)
app.include_router(finance.router)
app.include_router(crm.router)
app.include_router(records.router)
app.include_router(settings_api.router)
app.include_router(engineering.router)
app.include_router(commercial.router)
app.include_router(approvals.router)
app.include_router(execution.router)
app.include_router(supply.router)
app.include_router(search.router)


@app.get("/api/health", tags=["platform"])
def health() -> dict[str, object]:
    # demo_logins tells the sign-in page whether it may show the demo password (never on a public copy).
    return {"status": "ok", "version": __version__, "demo_logins": not settings.production}
