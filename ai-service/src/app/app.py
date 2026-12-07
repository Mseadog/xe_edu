import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.app.routers import admin, run
from src.agent.agent import create_ai_agent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def lifespan(app: FastAPI):
    app.state.agent = create_ai_agent()
    yield

app = FastAPI(title="Ecommerce AI Service", lifespan=lifespan) # type: ignore
app.include_router(run.router)
app.include_router(admin.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5184",
        "http://127.0.0.1:5184"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)
