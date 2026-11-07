import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    assistant,
    auth,
    cards,
    collections,
    documents,
    graph,
    lecture,
    planning,
    qa,
    quizzes,
    suggestions,
    usage,
)
from app.config import get_settings

settings = get_settings()

# 개발 기본 시크릿이 운영에 새어나가는 것을 기동 시점에 막는다.
# "change-me"(배포 예시 파일의 자리표시자)도 공개된 값이라 같은 취급을 한다 — 토큰 위조가 가능해진다.
_PLACEHOLDER_SECRETS = ("dev-only", "change-me")
if settings.environment != "development" and (
    any(p in settings.jwt_secret for p in _PLACEHOLDER_SECRETS) or len(settings.jwt_secret) < 32
):
    raise RuntimeError("JWT_SECRET must be a real secret (>=32 chars) in non-development environments")

if settings.public_demo and (any(p in settings.jwt_secret for p in _PLACEHOLDER_SECRETS) or len(settings.jwt_secret) < 32):
    raise RuntimeError("PUBLIC_DEMO: JWT_SECRET must be a real secret (>=32 chars) before opening a public tunnel")

# MOCK_MODE는 규칙 기반 가짜 답변을 낸다 — 개발/테스트 밖에서 켜져 있으면 사용자에게 조용히 가짜를 보여준다.
if settings.environment != "development" and settings.mock_mode:
    raise RuntimeError("MOCK_MODE is for development/testing only (set ENVIRONMENT=development or MOCK_MODE=0)")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 이전 프로세스가 끝내지 못한 문서 처리를 이어서 한다(재시작 시 pending/indexing 고착 방지)
    if settings.resume_jobs_on_startup:
        from app.agents.pipeline import resume_unfinished

        try:
            n = resume_unfinished()
            if n:
                logging.getLogger(__name__).info("resumed %d unfinished document(s)", n)
        except Exception:  # DB가 아직 준비 안 됐어도 API 기동은 막지 않는다
            logging.getLogger(__name__).exception("resume_unfinished failed")
    yield


_docs = {} if not settings.public_demo else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="Synapse", version="0.1.0", lifespan=lifespan, **_docs)

MAX_REQUEST_BYTES = 21 * 1024 * 1024   # 업로드 상한 20MB + 여유. multipart는 본문 전체를 먼저 받으므로 Content-Length로 미리 거절


@app.middleware("http")
async def _limit_body(request, call_next):
    """큰 본문을 받기 전에 거절한다 — 예전엔 업로드 핸들러가 20MB를 넘는지 보기 전에 본문 전체(수 GB도)가 디스크에 스풀됐다."""
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > MAX_REQUEST_BYTES:
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "요청이 너무 큽니다(20MB 초과)"}, status_code=413)
    return await call_next(request)

# allow_credentials=True가 필요하다 — refresh 토큰을 httpOnly 쿠키로 주고받는다.
# 쿠키를 쓰는 크로스오리진 요청은 allow_origins에 "*"를 못 쓴다(브라우저가 거부한다), 명시 목록만 가능하다.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(documents.router, prefix="/documents", tags=["documents"])
app.include_router(documents.atomics_router, prefix="/atomics", tags=["documents"])
app.include_router(collections.router, prefix="/collections", tags=["collections"])
app.include_router(collections.documents_router, prefix="/documents", tags=["collections"])
app.include_router(cards.router, prefix="/cards", tags=["cards"])
app.include_router(qa.router, prefix="/qa", tags=["qa"])
app.include_router(assistant.router, prefix="/assistant", tags=["assistant"])
app.include_router(graph.router, prefix="/graph", tags=["graph"])
app.include_router(suggestions.router, prefix="/suggestions", tags=["suggestions"])
app.include_router(planning.tasks_router, prefix="/tasks", tags=["planning"])
app.include_router(planning.milestones_router, prefix="/milestones", tags=["planning"])
app.include_router(planning.planning_router, prefix="/planning", tags=["planning"])
app.include_router(usage.router, prefix="/usage", tags=["usage"])
app.include_router(lecture.recordings_router, prefix="/recordings", tags=["lecture"])
app.include_router(lecture.ink_router, prefix="/ink", tags=["lecture"])
app.include_router(lecture.notes_router, prefix="/notes", tags=["lecture"])
app.include_router(lecture.documents_router, prefix="/documents", tags=["lecture"])
app.include_router(quizzes.router, prefix="/quizzes", tags=["quizzes"])
app.include_router(lecture.course_router, prefix="/course-items", tags=["lecture"])


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/health/deps")
def health_deps() -> dict:
    """외부 런타임 도달 가능 여부. 환경 이관 후 첫 점검에 쓴다.

    OpenRouter가 LLM·임베딩·재랭킹의 단일 경로다 — `openrouter_key`가 실질적으로
    유일한 필수 항목이다. Ollama/llama.cpp는 embedding_provider=ollama / rerank_provider=llamacpp로
    되돌렸을 때만 의미가 있으므로, 그때만 점검 목록에 넣는다.
    """
    import httpx

    if settings.mock_mode:
        return {"mode": "mock", "openrouter_key": "disabled", "llm": "mock", "embedding": "mock", "rerank": "none"}
    out: dict[str, str] = {"openrouter_key": "set" if settings.openrouter_api_key else "missing"}
    checks: dict[str, str] = {}
    if settings.embedding_provider == "ollama":
        checks["ollama"] = f"{settings.ollama_base_url}/api/tags"
    if settings.rerank_provider == "llamacpp":
        checks["llamacpp"] = f"{settings.llamacpp_base_url}/health"
    # 온프레미스: 역할별 로컬 서버 — OpenAI 호환 서버는 /v1/models를 연다
    for role in ("judge", "bulk", "vision"):
        if base := getattr(settings, f"llm_base_url_{role}"):
            checks[f"local_llm_{role}"] = f"{base.rstrip('/')}/models"
    if settings.embedding_provider == "local":
        checks["local_embedding"] = f"{settings.embedding_base_url.rstrip('/')}/models"
    for name, url in checks.items():
        try:
            out[name] = "ok" if httpx.get(url, timeout=3).status_code < 400 else "error"
        except (httpx.HTTPError, httpx.InvalidURL):
            out[name] = "unreachable"
    return out
