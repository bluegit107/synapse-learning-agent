# 개발 컨테이너 이미지 — Python 3.12(backend/.python-version) + uv + 헤드리스 검증용 chromium. Node·docker·gh는 devcontainer feature가 넣는다.
FROM mcr.microsoft.com/devcontainers/python:3.12-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /usr/local/bin/
RUN apt-get update && apt-get install -y --no-install-recommends chromium postgresql-client \
    && rm -rf /var/lib/apt/lists/*
