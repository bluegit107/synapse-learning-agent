"""스키마 회귀 테스트 — DB 서버 없이 DDL을 컴파일해 검증한다.

로컬 환경이 준비되기 전에도 스키마 실수를 잡기 위해 존재한다.
와 이 파일이 어긋나면 둘 중 하나가 틀린 것이다.
"""
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.models import Base

DIALECT = postgresql.dialect()


def ddl(table_name: str) -> str:
    return str(CreateTable(Base.metadata.tables[table_name]).compile(dialect=DIALECT))


def test_all_tables_compile():
    """전 테이블이 PostgreSQL DDL로 컴파일되는지. 타입 오류를 마이그레이션 전에 잡는다."""
    for name in Base.metadata.tables:
        assert "CREATE TABLE" in ddl(name)


def test_cards_has_no_retrievability_column():
    """ 회귀 방지. 되살리려는 변경을 여기서 막는다."""
    assert "retrievability" not in Base.metadata.tables["cards"].columns


def test_cards_stores_dsr_state():
    cols = Base.metadata.tables["cards"].columns
    for expected in ("stability", "difficulty", "step", "state", "last_review", "due"):
        assert expected in cols


def test_every_user_table_has_user_id_fk():
    """C8 회귀 방지: 조인 없이 테넌트 격리가 가능해야 한다."""
    exempt = {"users", "refresh_tokens", "atomic_document_tags", "atomic_document_categories",
              "mentions", "ontology_edges",
              "access_codes"}   # 개발자가 발급하는 전역 표 — 사용자 데이터가 아니다
    for name, table in Base.metadata.tables.items():
        if name in exempt:
            continue
        assert "user_id" in table.columns, f"{name} has no user_id"
        fks = {fk.target_fullname for fk in table.columns["user_id"].foreign_keys}
        assert "users.id" in fks, f"{name}.user_id is not FK to users.id"


def test_source_document_hash_is_unique_per_user():
    """멱등 업로드 키."""
    cons = {c.name for c in Base.metadata.tables["source_documents"].constraints}
    assert "uq_source_user_hash" in cons


def test_refresh_token_hash_is_unique_and_indexed():
    col = Base.metadata.tables["refresh_tokens"].columns["token_hash"]
    assert col.unique and col.index


def test_embedding_dimension_matches_provider():
    """모델 차원(1024)이 providers.EMBED_DIM과 일치해야 한다."""
    from app.core.providers import EMBED_DIM
    from app.models import EMBED_DIM as MODEL_DIM
    assert EMBED_DIM == MODEL_DIM
    assert "vector(1024)" in ddl("atomic_documents").lower()


def test_vector_and_uuid_types_render():
    sql = ddl("atomic_documents").lower()
    assert "uuid" in sql and "jsonb" in sql


def test_rating_check_constraint_present():
    sql = ddl("review_logs").lower()
    assert "rating between 1 and 4" in sql


def test_retention_range_constraint_present():
    assert "desired_retention between" in ddl("user_settings").lower()
