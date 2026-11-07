"""0001 initial schema

의 스키마를 그대로 옮긴 것이다. DDL은 app/models.py 메타데이터에서
생성했으므로 ORM과 어긋나지 않는다. 검증: tests/test_models_ddl.py

HNSW 인덱스와 tsvector 생성 컬럼은 ORM 메타데이터로 표현되지 않으므로 여기서 직접 만든다.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')

    op.execute("""
    CREATE TABLE users (
    	id UUID NOT NULL, 
    	email TEXT NOT NULL, 
    	password_hash TEXT NOT NULL, 
    	display_name TEXT, 
    	is_active BOOLEAN NOT NULL, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	last_login_at TIMESTAMP WITH TIME ZONE, 
    	PRIMARY KEY (id)
    )
    """)
    op.execute("""
    CREATE TABLE entities (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	name TEXT NOT NULL, 
    	entity_type VARCHAR(32) NOT NULL, 
    	dense VECTOR(1024), 
    	PRIMARY KEY (id), 
    	CONSTRAINT uq_entity UNIQUE (user_id, name, entity_type), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE node_metrics (
    	node_id UUID NOT NULL, 
    	node_kind VARCHAR(16) NOT NULL, 
    	user_id UUID NOT NULL, 
    	pagerank FLOAT NOT NULL, 
    	community INTEGER NOT NULL, 
    	degree INTEGER NOT NULL, 
    	breakdown JSONB NOT NULL, 
    	computed_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (node_id), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE refresh_tokens (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	token_hash VARCHAR(64) NOT NULL, 
    	family_id UUID NOT NULL, 
    	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    	revoked_at TIMESTAMP WITH TIME ZONE, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	user_agent TEXT, 
    	PRIMARY KEY (id), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE source_documents (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	filename TEXT NOT NULL, 
    	file_type VARCHAR(16) NOT NULL, 
    	content_hash VARCHAR(64) NOT NULL, 
    	storage_path TEXT NOT NULL, 
    	status VARCHAR(16) NOT NULL, 
    	error TEXT, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (id), 
    	CONSTRAINT uq_source_user_hash UNIQUE (user_id, content_hash), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE tags (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	name TEXT NOT NULL, 
    	PRIMARY KEY (id), 
    	CONSTRAINT uq_tag_user_name UNIQUE (user_id, name), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE user_settings (
    	user_id UUID NOT NULL, 
    	desired_retention FLOAT NOT NULL, 
    	fsrs_parameters FLOAT[], 
    	optimized_at TIMESTAMP WITH TIME ZONE, 
    	PRIMARY KEY (user_id), 
    	CONSTRAINT ck_retention_range CHECK (desired_retention BETWEEN 0.70 AND 0.97), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE atomic_documents (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	source_id UUID NOT NULL, 
    	title TEXT NOT NULL, 
    	body_md TEXT NOT NULL, 
    	order_in_source INTEGER NOT NULL, 
    	token_count INTEGER, 
    	dense VECTOR(1024), 
    	sparse JSONB, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (id), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    	FOREIGN KEY(source_id) REFERENCES source_documents (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE merge_suggestions (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	entity_a UUID NOT NULL, 
    	entity_b UUID NOT NULL, 
    	similarity FLOAT NOT NULL, 
    	llm_verdict VARCHAR(16), 
    	status VARCHAR(16) NOT NULL, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (id), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    	FOREIGN KEY(entity_a) REFERENCES entities (id) ON DELETE CASCADE, 
    	FOREIGN KEY(entity_b) REFERENCES entities (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE atomic_document_tags (
    	atomic_id UUID NOT NULL, 
    	tag_id UUID NOT NULL, 
    	confidence FLOAT NOT NULL, 
    	approved BOOLEAN NOT NULL, 
    	PRIMARY KEY (atomic_id, tag_id), 
    	FOREIGN KEY(atomic_id) REFERENCES atomic_documents (id) ON DELETE CASCADE, 
    	FOREIGN KEY(tag_id) REFERENCES tags (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE cards (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	atomic_id UUID NOT NULL, 
    	card_type VARCHAR(16) NOT NULL, 
    	question TEXT NOT NULL, 
    	answer TEXT NOT NULL, 
    	distractors JSONB, 
    	source_ids UUID[] NOT NULL, 
    	due TIMESTAMP WITH TIME ZONE NOT NULL, 
    	stability FLOAT, 
    	difficulty FLOAT, 
    	step INTEGER, 
    	state VARCHAR(16) NOT NULL, 
    	last_review TIMESTAMP WITH TIME ZONE, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (id), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    	FOREIGN KEY(atomic_id) REFERENCES atomic_documents (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE link_suggestions (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	from_atomic UUID NOT NULL, 
    	to_entity UUID NOT NULL, 
    	span_start INTEGER NOT NULL, 
    	span_end INTEGER NOT NULL, 
    	status VARCHAR(16) NOT NULL, 
    	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (id), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    	FOREIGN KEY(from_atomic) REFERENCES atomic_documents (id) ON DELETE CASCADE, 
    	FOREIGN KEY(to_entity) REFERENCES entities (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE mentions (
    	atomic_id UUID NOT NULL, 
    	entity_id UUID NOT NULL, 
    	confidence FLOAT NOT NULL, 
    	PRIMARY KEY (atomic_id, entity_id), 
    	FOREIGN KEY(atomic_id) REFERENCES atomic_documents (id) ON DELETE CASCADE, 
    	FOREIGN KEY(entity_id) REFERENCES entities (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE TABLE relations (
    	id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	subject_id UUID NOT NULL, 
    	object_id UUID NOT NULL, 
    	predicate VARCHAR(32) NOT NULL, 
    	confidence FLOAT NOT NULL, 
    	evidence_atomic_id UUID, 
    	PRIMARY KEY (id), 
    	CONSTRAINT uq_relation UNIQUE (subject_id, object_id, predicate), 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    	FOREIGN KEY(subject_id) REFERENCES entities (id) ON DELETE CASCADE, 
    	FOREIGN KEY(object_id) REFERENCES entities (id) ON DELETE CASCADE, 
    	FOREIGN KEY(evidence_atomic_id) REFERENCES atomic_documents (id) ON DELETE SET NULL
    )
    """)
    op.execute("""
    CREATE TABLE review_logs (
    	id UUID NOT NULL, 
    	card_id UUID NOT NULL, 
    	user_id UUID NOT NULL, 
    	rating SMALLINT NOT NULL, 
    	latency_ms INTEGER, 
    	reviewed_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    	PRIMARY KEY (id), 
    	CONSTRAINT ck_rating_range CHECK (rating BETWEEN 1 AND 4), 
    	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE, 
    	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
    )
    """)
    op.execute("""
    CREATE UNIQUE INDEX ix_users_email ON users (email)
    """)
    op.execute("""
    CREATE INDEX ix_entities_user_id ON entities (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_node_metrics_user_id ON node_metrics (user_id)
    """)
    op.execute("""
    CREATE UNIQUE INDEX ix_refresh_tokens_token_hash ON refresh_tokens (token_hash)
    """)
    op.execute("""
    CREATE INDEX ix_refresh_tokens_user_id ON refresh_tokens (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_refresh_tokens_family_id ON refresh_tokens (family_id)
    """)
    op.execute("""
    CREATE INDEX ix_source_documents_user_id ON source_documents (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_tags_user_id ON tags (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_atomic_documents_user_id ON atomic_documents (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_atomic_user_source ON atomic_documents (user_id, source_id)
    """)
    op.execute("""
    CREATE INDEX ix_merge_suggestions_user_id ON merge_suggestions (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_cards_user_due ON cards (user_id, due)
    """)
    op.execute("""
    CREATE INDEX ix_cards_user_id ON cards (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_link_suggestions_user_id ON link_suggestions (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_relations_user_id ON relations (user_id)
    """)
    op.execute("""
    CREATE INDEX ix_rel_user_object ON relations (user_id, object_id)
    """)
    op.execute("""
    CREATE INDEX ix_rel_user_subject ON relations (user_id, subject_id)
    """)
    op.execute("""
    CREATE INDEX ix_review_user_time ON review_logs (user_id, reviewed_at)
    """)
    op.execute("""
    CREATE INDEX ix_review_logs_user_id ON review_logs (user_id)
    """)

    # --- ORM 메타데이터로 표현되지 않는 것들 ---

    # 전문검색용 생성 컬럼. MVP의 sparse 채널이 여기에 의존한다.
    # 'simple' 구성을 쓰는 이유: 한국어 형태소 분석기가 없는 환경에서도 동작해야 하기 때문이다.
    # 나중에 pg_bigm이나 형태소 분석기를 붙이면 이 컬럼만 교체하면 된다.
    op.execute("""
    ALTER TABLE atomic_documents
      ADD COLUMN tsv tsvector
      GENERATED ALWAYS AS (to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(body_md,''))) STORED
    """)
    op.execute("CREATE INDEX ix_atomic_tsv ON atomic_documents USING gin (tsv)")

    # HNSW: 삽입이 느리지만 조회가 빠르고 recall이 높다. 개인 지식베이스는 읽기가 훨씬 잦다.
    op.execute("""
    CREATE INDEX ix_atomic_dense_hnsw ON atomic_documents
      USING hnsw (dense vector_cosine_ops) WITH (m = 16, ef_construction = 64)
    """)
    op.execute("""
    CREATE INDEX ix_entities_dense_hnsw ON entities
      USING hnsw (dense vector_cosine_ops) WITH (m = 16, ef_construction = 64)
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS review_logs CASCADE")
    op.execute("DROP TABLE IF EXISTS relations CASCADE")
    op.execute("DROP TABLE IF EXISTS mentions CASCADE")
    op.execute("DROP TABLE IF EXISTS link_suggestions CASCADE")
    op.execute("DROP TABLE IF EXISTS cards CASCADE")
    op.execute("DROP TABLE IF EXISTS atomic_document_tags CASCADE")
    op.execute("DROP TABLE IF EXISTS merge_suggestions CASCADE")
    op.execute("DROP TABLE IF EXISTS atomic_documents CASCADE")
    op.execute("DROP TABLE IF EXISTS user_settings CASCADE")
    op.execute("DROP TABLE IF EXISTS tags CASCADE")
    op.execute("DROP TABLE IF EXISTS source_documents CASCADE")
    op.execute("DROP TABLE IF EXISTS refresh_tokens CASCADE")
    op.execute("DROP TABLE IF EXISTS node_metrics CASCADE")
    op.execute("DROP TABLE IF EXISTS entities CASCADE")
    op.execute("DROP TABLE IF EXISTS users CASCADE")
