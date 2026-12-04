from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from nagi.middleware.auth import AuthMiddleware
from nagi.middleware.db_session import DBSessionMiddleware
from nagi.middleware.observability import ObservabilityMiddleware


def include_middleware(app: FastAPI) -> None:
    # Middleware executes in REVERSE order (last added = first executed)
    app.add_middleware(ObservabilityMiddleware)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(DBSessionMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://qa.melius.com", "https://app.melius.com"],
        # Matches: all localhost ports, Vercel previews
        allow_origin_regex=r"http://localhost:\d+|https://.*\.preview\.melius\.com",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
