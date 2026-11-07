# 백엔드를 컨테이너에 가두는 이유:
# Arch 계열은 롤링 릴리스라 시스템 Python이 자주 올라가고, PEP 668 때문에 시스템 pip가 막혀 있다.
# 앱을 이미지 안에 넣으면 호스트 OS 갱신이 개발을 깨뜨리지 않는다.
# 의존성은 uv.lock 그대로 설치한다(호스트·devcontainer·CI와 같은 버전).
FROM python:3.12-slim AS runtime

# venv는 /app 밖(/opt/venv)에 둔다 — compose가 ./backend를 /app에 마운트해도 가려지지 않게.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_NO_CACHE=1 \
    PATH=/opt/venv/bin:$PATH
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /bin/uv

# libpq: psycopg 런타임, curl: 헬스체크. igraph/leidenalg는 cp312 manylinux 휠이 있어 컴파일러가 필요 없다.
RUN apt-get update && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# 의존성만 먼저 설치해 레이어 캐시를 살린다(소스가 바뀌어도 이 레이어는 재사용).
# 앱 자체는 설치하지 않는다 — /app 소스를 그대로 import한다.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=10 \
  CMD curl -sf http://localhost:8000/health || exit 1
# 기동 시 마이그레이션을 먼저 적용한다 — 배포 대상(Windows 등)에서 별도 명령 없이 뜨게.
# exec: uvicorn이 PID 1이 되어 SIGTERM을 직접 받는다(docker compose down이 10초 기다리지 않게).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]

# 테스트용 — 개발 도구(pytest·ruff)를 더한다. `make test-docker`가 쓴다.
FROM runtime AS dev
RUN uv sync --frozen --no-install-project
