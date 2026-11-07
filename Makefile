.PHONY: setup up down migrate dev test test-unit test-docker eval fmt lint check-env containerized mock release

# 백엔드 파이썬은 uv가 관리한다(backend/.python-version = 3.12, backend/uv.lock).
# PATH에 uv가 없으면 설치 스크립트의 기본 위치를 쓴다: curl -LsSf https://astral.sh/uv/install.sh | sh
UV ?= $(shell command -v uv 2>/dev/null || echo $(HOME)/.local/bin/uv)
RUN = cd backend && $(UV) run

setup:           ## 처음 1회·의존성 바뀐 뒤: 백엔드 venv(lock 그대로) + 프론트 의존성
	cd backend && $(UV) sync --frozen
	cd frontend && npm ci --no-audit --no-fund

up:              ## DB 기동 (포트 5433 — Dify 충돌 회피)
	docker compose up -d db && docker compose ps

containerized:   ## 호스트 파이썬이 말썽일 때: 백엔드까지 컨테이너로
	docker compose --profile containerized up -d --build

down:
	docker compose down

migrate:
	$(RUN) alembic upgrade head

dev:
	$(RUN) uvicorn app.main:app --reload --port 8000

test:            ## 백엔드 전체 테스트 — DB 테스트는 전용 DB(<이름>_test)에서 돈다. DB가 없으면 실패한다(make up 먼저)
	$(RUN) python -m pytest -q

test-unit:       ## DB 없이 순수 테스트만
	$(RUN) python -m pytest -q -m "not db"

test-docker:     ## 호스트 파이썬 없이 같은 테스트를 컨테이너에서
	docker compose --profile test run --rm --build backend-test

eval:
	$(RUN) python -m eval.run $(ARGS)

lint:
	$(RUN) ruff check .

check-env:       ## 환경 이관 후 첫 점검: 외부 런타임 도달 여부
	@curl -s localhost:8000/health/deps | python3 -m json.tool || echo "백엔드 미기동"

fmt:             ## 고칠 수 있는 lint만 자동 수정(ruff format은 쓰지 않는다 — 정렬 주석 등 손으로 맞춘 형식을 지킨다)
	$(RUN) ruff check --fix .

mock:            ## 원터치 로컬 테스트 스택(demo 묶음 · mock, 키 불필요). 처음엔 ARGS=--seed, 비우기 ARGS=--reset
	./scripts/dev-up.sh demo mock $(ARGS)

release:         ## Windows(Docker Desktop)용 배포 번들 → dist/synapse-windows/
	./scripts/export-images.sh
