import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    admin,
    assistant,
    auth,
    cards,
    collections,
    documents,
    graph,
    lecture,
    mock_exams,
    planning,
    quizzes,
    studio,
    suggestions,
    timetable,
    usage,
)
from app.api.deps import require_access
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


# API 문서(/docs·/openapi.json)는 개발 환경에서만 — 운영·공개 시연에서는 모든 경로 목록을 바깥에 보이지 않는다(11-16 배포 점검)
_docs = {} if settings.environment == "development" and not settings.public_demo else {"docs_url": None, "redoc_url": None, "openapi_url": None}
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

# 인증(/auth)만 열어 두고 나머지는 전부 이용 코드 게이트 뒤에 둔다(alembic 0030, deps.require_access) — 코드 없는 계정은
# 로그인·코드 등록·동의 조회 말고는 아무것도 부르지 못한다. 새 라우터를 더할 때도 dependencies=GATED를 붙인다
# (tests/test_access_gate.py가 빠뜨린 라우터를 잡는다).
GATED = [Depends(require_access)]
app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(documents.router, prefix="/documents", tags=["documents"], dependencies=GATED)
app.include_router(documents.atomics_router, prefix="/atomics", tags=["documents"], dependencies=GATED)
app.include_router(collections.router, prefix="/collections", tags=["collections"], dependencies=GATED)
app.include_router(collections.documents_router, prefix="/documents", tags=["collections"], dependencies=GATED)
app.include_router(cards.router, prefix="/cards", tags=["cards"], dependencies=GATED)
app.include_router(assistant.router, prefix="/assistant", tags=["assistant"], dependencies=GATED)
app.include_router(graph.router, prefix="/graph", tags=["graph"], dependencies=GATED)
app.include_router(suggestions.router, prefix="/suggestions", tags=["suggestions"], dependencies=GATED)
app.include_router(planning.tasks_router, prefix="/tasks", tags=["planning"], dependencies=GATED)
app.include_router(planning.milestones_router, prefix="/milestones", tags=["planning"], dependencies=GATED)
app.include_router(planning.planning_router, prefix="/planning", tags=["planning"], dependencies=GATED)
app.include_router(usage.router, prefix="/usage", tags=["usage"], dependencies=GATED)
app.include_router(lecture.recordings_router, prefix="/recordings", tags=["lecture"], dependencies=GATED)
app.include_router(lecture.ink_router, prefix="/ink", tags=["lecture"], dependencies=GATED)
app.include_router(lecture.notes_router, prefix="/notes", tags=["lecture"], dependencies=GATED)
app.include_router(lecture.documents_router, prefix="/documents", tags=["lecture"], dependencies=GATED)
app.include_router(quizzes.router, prefix="/quizzes", tags=["quizzes"], dependencies=GATED)
app.include_router(mock_exams.router, prefix="/mock-exams", tags=["mock-exams"], dependencies=GATED)
app.include_router(timetable.router, prefix="/timetable", tags=["timetable"], dependencies=GATED)
app.include_router(studio.router, prefix="/studio", tags=["studio"], dependencies=GATED)
app.include_router(admin.router, prefix="/admin", tags=["admin"], dependencies=GATED)
app.include_router(lecture.course_router, prefix="/course-items", tags=["lecture"], dependencies=GATED)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/health/deps")
def health_deps() -> dict:
    """외부 런타임 도달 가능 여부. 환경 이관 후 첫 점검에 쓴다.

    OpenRouter가 LLM·임베딩의 단일 경로다 — `openrouter_key`가 실질적으로
    유일한 필수 항목이다. Ollama는 embedding_provider=ollama로
    되돌렸을 때만 의미가 있으므로, 그때만 점검 목록에 넣는다.
    """
    import httpx

    # 운영에서는 닫는다 — 로그인 없이 열려 있어 API 키 설정 여부가 바깥에 보이고, 부를 때마다 외부로 요청이 나간다(11-25 배포 강의 점검).
    # 개발 도구(e2e_real·seed_sample)는 개발 서버에서 로그인 전에 이것으로 mock 여부를 본다
    if settings.environment != "development":
        raise HTTPException(status_code=404)
    if settings.mock_mode:
        return {"mode": "mock", "openrouter_key": "disabled", "llm": "mock", "embedding": "mock"}
    out: dict[str, str] = {"openrouter_key": "set" if settings.openrouter_api_key else "missing"}
    checks: dict[str, str] = {}
    if settings.embedding_provider == "ollama":
        checks["ollama"] = f"{settings.ollama_base_url}/api/tags"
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
