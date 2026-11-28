"""테스트 공통 설정 — DB 테스트는 전용 DB(`<설정 DB 이름>_test`)에서만 돈다.

- 앱이 import되기 전에 DATABASE_URL을 테스트 DB로 바꾼다. 개발·실사용 DB는 건드리지 않는다.
- 테스트 DB는 처음 쓸 때 만들고 alembic으로 최신까지 올린다.
- `db` 픽스처를 쓴 테스트가 끝나면 모든 표를 비운다 — 처리 큐·스트림이 다른 스레드의 세션으로 커밋한 것까지 지우려고
  롤백이 아니라 실제로 지운다.
- DB에 닿지 못하면 건너뛰지 않고 실패한다. DB 없이 순수 테스트만: `make test-unit` (= `pytest -m "not db"`).
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.config import Settings, get_settings


def _test_database_url() -> str:
    url = make_url(os.environ.get("TEST_DATABASE_URL") or Settings().database_url)
    if not url.database.endswith("_test"):
        url = url.set(database=f"{url.database}_test")
    return url.render_as_string(hide_password=False)


TEST_DATABASE_URL = _test_database_url()
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
# .env에 실제 키가 있어도 테스트가 쪽 그림을 유료 비전 모델로 보내지 않게 — 비전 테스트는 vision_route를 직접 바꾼다
os.environ["VISION_TRANSCRIBE"] = "false"
# 테스트는 절대 유료 모델을 부르지 않는다 — .env의 실제 키를 비운다(공급자 설정은 그대로라 동의 게이트 등 설정 테스트는 그대로).
# 기본 LLM을 쓰는 경로는 테스트에서 mock을 넘기거나 llm_provider를 바꾼다. 실수로 부르면 과금 대신 인증 실패로 드러난다.
# (2026-11-28: 모의고사 API 테스트가 기본 LLM을 그대로 써서 실행마다 OpenRouter를 불렀다 — 약 40회, 추정 $0.3)
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["COURSE_INFO_AUTO"] = "false"   # 녹음을 마치면 수업 정보를 뒤에서 뽑는 스레드 — 테스트는 직접 부른다
# 가입 상한(api/auth)은 테스트가 한 주소에서 계정을 수십 개 만들어도 걸리지 않게 끈다 — 상한 테스트는 직접 켠다
os.environ["REGISTRATION_PER_IP_HOUR"] = "0"
os.environ["REGISTRATION_DAILY_CAP"] = "0"
get_settings.cache_clear()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "db: 테스트 전용 Postgres가 필요하다(`db` 픽스처를 쓰면 자동으로 붙는다)")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "db" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
def _test_database() -> list[str]:
    """테스트 DB를 만들고 최신 스키마로 올린 뒤, 비울 표 목록을 돌려준다."""
    url = make_url(TEST_DATABASE_URL)
    assert url.database.endswith("_test"), f"테스트 DB 이름은 _test로 끝나야 한다: {url.database}"
    server = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with server.connect() as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    except OperationalError as e:
        pytest.fail(f"테스트 DB 서버에 닿지 못했다({url.host}:{url.port}) — `make up` 후 다시. "
                    f"DB 없이 순수 테스트만: make test-unit\n{e.orig}", pytrace=False)
    finally:
        server.dispose()

    done = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND,
                          env={**os.environ, "DATABASE_URL": TEST_DATABASE_URL}, capture_output=True, text=True, check=False)
    if done.returncode:
        pytest.fail(f"테스트 DB 마이그레이션 실패\n{done.stderr[-2000:]}", pytrace=False)

    from app.db import engine
    with engine.connect() as conn:
        tables = conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )).scalars().all()
    # 세션 시작에 한 번은 TRUNCATE — 테스트마다 DELETE만 하면 죽은 행이 벡터 색인(HNSW)에 쌓여, 실행이 거듭될수록
    # 근사 검색 순서가 흔들렸다(2026-11-01: 행 2개짜리 dense_search가 가끔 엉뚱한 쪽을 먼저 — 표를 갈아 끼우면 색인도 새로).
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE"))
    return tables


def _clear(tables: list[str]) -> None:
    """모든 표를 비운다. 테스트 한 번이 남기는 행은 몇 개뿐이라 TRUNCATE(표마다 파일 교체)보다
    외래 키 역순 DELETE가 몇 배 빠르다. 모델에 없는 표는 마지막에 TRUNCATE로."""
    from app.db import engine
    from app.models import Base
    ordered = [t.name for t in reversed(Base.metadata.sorted_tables) if t.name in tables]
    rest = [t for t in tables if t not in ordered]
    with engine.begin() as conn:
        for t in ordered:
            conn.execute(text(f'DELETE FROM "{t}"'))
        if rest:
            conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in rest) + " CASCADE"))


@pytest.fixture
def db(_test_database: list[str]):
    from app.db import SessionLocal
    session = SessionLocal()
    yield session
    session.rollback()
    session.close()
    _clear(_test_database)




@pytest.fixture
def canned_map(monkeypatch):
    """골격(개념 지도) 추출의 맵-리듀스를 '모델이 SkeletonOut 하나를 낸다'로 바꾼다 — 반영·검수·관계 테스트가 캔드 골격을
    그대로 쓰게. 예전 S1(한 번 호출) 경로를 지운 뒤(2026-11-16) 그 경로의 캔드 응답을 쓰던 테스트용."""
    from app.agents import skeleton
    from app.schemas import SkeletonOut

    monkeypatch.setattr(skeleton, "_map_reduce",
                        lambda db, src, llm, atoms, items: llm.structured(SkeletonOut, system="", user="", temperature=0.0).parsed)
