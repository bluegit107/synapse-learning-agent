"""SQLAlchemy 모델 — 와 동기화 유지.

변경 순서: → alembic 마이그레이션 → 이 파일. 역순 금지.
불일치가 의심되면 .claude/agents/schema-guardian에 검증을 위임한다.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Milestone.date 컬럼 이름이 date 타입을 가리므로 타입은 별칭으로 쓴다
_Date = date

EMBED_DIM = 1024  # BGE-M3 dense


class Base(DeclarativeBase):
    pass


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class User(Base):
    """인증 주체. 모든 사용자 데이터 테이블의 user_id가 이것을 가리킨다."""
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(Text, unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)  # Argon2id. NULL = 외부 인증 전용
    google_sub: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True, index=True)  # Google OIDC sub
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Consent(Base):
    """제3자 전송 동의 이력. 수정하지 않고 쌓는다 — kind별 최신 행이 현재 상태다."""
    __tablename__ = "consents"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))          # llm_third_party
    granted: Mapped[bool] = mapped_column(Boolean)
    version: Mapped[str] = mapped_column(String(32))       # 동의 문구 버전 — 문구가 바뀌면 다시 받는다
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_consents_user_kind_created", "user_id", "kind", "created_at"),)


class RefreshToken(Base):
    """refresh 토큰 원본은 저장하지 않는다(해시만). 폐기와 회전을 위해 DB에 둔다.

    family_id: 회전 체인의 식별자. 이미 폐기된 토큰이 다시 제출되면 탈취로 보고
    같은 family를 통째로 폐기한다 — 이것이 회전 방식의 탐지 메커니즘이다.
    """
    __tablename__ = "refresh_tokens"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)  # 기기 목록 표시용


class Collection(Base):
    """자료 묶음(alembic 0021) — 과목·프로젝트 단위의 폴더. 자료 하나는 묶음 하나에만 든다."""
    __tablename__ = "collections"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_collections_user_position", "user_id", "position"),)


class SourceDocument(Base):
    __tablename__ = "source_documents"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(Text)
    file_type: Mapped[str] = mapped_column(String(16))
    content_hash: Mapped[str] = mapped_column(String(64))  # 멱등 업로드 키 (C8)
    storage_path: Mapped[str] = mapped_column(Text)
    # pending|awaiting_confirmation|indexing|ready|failed|cancelled
    status: Mapped[str] = mapped_column(String(32), default="pending")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    lang: Mapped[str | None] = mapped_column(CHAR(2), nullable=True)  # ISO 639-1
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # --- 구조 우선 파이프라인 ---
    stage: Mapped[str | None] = mapped_column(String(16), nullable=True)   # structure|concepts|relations|done
    progress: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    estimate: Mapped[dict | None] = mapped_column(JSONB, nullable=True)   # 과금 전 비용 추정(확정 금액 아님)
    warning: Mapped[str | None] = mapped_column(Text, nullable=True)      # scanned_suspect 등
    promotion_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # PDF 쪽 수
    # 자료 유형(학습 도메인 프로필, alembic 0010)
    profile: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    profile_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_signals: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 문서 프로필(alembic 0023): 분야·수준·대상·가르치는 방식·용어집·학습 목표 — 이후 프롬프트에 brief로 들어간다
    doc_profile: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 자료 묶음(alembic 0021) — 묶음을 지우면 미분류(NULL)로 남는다
    week: Mapped[int | None] = mapped_column(Integer, nullable=True)   # 노트북 안 주차(alembic 0024) — 없으면 '주차 없음'
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)   # 노트북 안에서 끌어 정한 순서(0027), 없으면 올린 순서
    collection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), nullable=True
    )

    atomics: Mapped[list[AtomicDocument]] = relationship(back_populates="source", cascade="all, delete-orphan")
    __table_args__ = (
        UniqueConstraint("user_id", "content_hash", name="uq_source_user_hash"),
        Index("ix_source_documents_collection", "collection_id"),
    )


class AtomicDocument(Base):
    """SSOT. 다른 모든 지식 객체가 이것을 참조한다."""
    __tablename__ = "atomic_documents"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text)
    body_md: Mapped[str] = mapped_column(Text)
    order_in_source: Mapped[int] = mapped_column(Integer)
    token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dense: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM), nullable=True)
    sparse: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # BGE-M3 lexical weights
    lang: Mapped[str | None] = mapped_column(CHAR(2), nullable=True)  # ISO 639-1
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    section_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_sections.id", ondelete="SET NULL"), nullable=True
    )
    # definition|mechanism|taxonomy|contrast|principle|procedure|example|fact — 카드 유형 결정
    function_tag: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 원문 쪽 앵커 — 원자문서가 나온 청크의 0-기준 원본 쪽과 하이라이트용 원문 조각. PDF만
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchor_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    source: Mapped[SourceDocument] = relationship(back_populates="atomics")
    __table_args__ = (Index("ix_atomic_user_source", "user_id", "source_id"), Index("ix_atomic_documents_source", "source_id"))


class Recording(Base):
    """수업 녹음(alembic 0024, 노트북 수업 화면) — 노트북(묶음)마다. 오디오는 조각마다 전사하고 글만 남긴다(원본 오디오 저장은 아직 안 함).
    source_id = 녹음을 시작할 때 보던 자료(필기 중인 강의자료). 조각마다 그때 보던 쪽은 transcript_segments.page에."""
    __tablename__ = "recordings"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    collection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("collections.id", ondelete="SET NULL"), nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="recording", server_default="recording")   # recording | stopped
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    course_info_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # 수업 정보를 뽑은 때(0026)
    __table_args__ = (Index("ix_recordings_user_collection", "user_id", "collection_id"),)


class CourseItem(Base):
    """수업 정보(alembic 0026) — 과제·시험·공지·교수님 팁·일정 변경. 원문 개념 설명과 따로 둔다(로비 도우미가 보는 것).
    kind = assignment | exam | notice | tip | schedule. 같은 것이 다시 언급되면 이 행을 고치고 history에 이전 내용을 남긴다.
    quote = 녹음(또는 공지)에 있는 근거 말 그대로, said_on = 그 말을 한 날(녹음 날)."""
    __tablename__ = "course_items"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    collection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text, default="", server_default="")
    due_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quote: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text, default="recording", server_default="recording")
    recording_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("recordings.id", ondelete="SET NULL"), nullable=True)
    t_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    said_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    history: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_course_items_user_collection", "user_id", "collection_id"),)


class Quiz(Base):
    """스튜디오 퀴즈(alembic 0025) — 누르면 만드는 객관식 한 벌. FSRS 카드(cards)와 따로 둔다(NotebookLM의 퀴즈·플래시카드 분리).
    focus = all(노트북 전체) | weak(지난 퀴즈에서 틀린 것과 그 주변)."""
    __tablename__ = "quizzes"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    collection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), nullable=True)
    title: Mapped[str] = mapped_column(Text)
    focus: Mapped[str] = mapped_column(Text, default="all", server_default="all")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_quizzes_user_collection", "user_id", "collection_id"),)


class ConceptExplanation(Base):
    """개념의 쉬운 설명(alembic 0029, 지연 생성) — 개념을 처음 열 때 화면 언어로 한 번 만들고 다시 쓴다.
    sentences = [{kind: doc|general, text, atomic_id?}] — doc은 인용 검증을 통과한 것만, general은 자료 밖 일반 설명(번호 없음)."""
    __tablename__ = "concept_explanations"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    entity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    lang: Mapped[str] = mapped_column(String(8))
    sentences: Mapped[list] = mapped_column(JSONB, default=list)
    model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("user_id", "entity_id", "lang", name="uq_concept_explanations_user_entity_lang"),)


class QuizItem(Base):
    """퀴즈 문항 — 근거 원자문서 하나. reused_from = 지난 퀴즈에서 틀린 문항을 다시 쓴 것(생성 비용 0)."""
    __tablename__ = "quiz_items"
    id: Mapped[uuid.UUID] = _pk()
    quiz_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    atomic_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("atomic_documents.id", ondelete="CASCADE"))
    question: Mapped[str] = mapped_column(Text)
    choices: Mapped[list] = mapped_column(JSONB)
    answer_index: Mapped[int] = mapped_column(Integer)
    explanation: Mapped[str] = mapped_column(Text)
    reused_from: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("quiz_items.id", ondelete="SET NULL"), nullable=True)
    __table_args__ = (Index("ix_quiz_items_quiz", "quiz_id", "position"),)


class QuizAttempt(Base):
    """퀴즈 풀이 기록 — answers = [{item_id, choice}], choice -1 = 모르겠음."""
    __tablename__ = "quiz_attempts"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    quiz_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"))
    answers: Mapped[list] = mapped_column(JSONB)
    correct: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_quiz_attempts_quiz", "quiz_id"),)


class TranscriptSegment(Base):
    """녹음 조각 하나의 전사. t_*_ms = 녹음 시작부터. page = 그때 보던 자료 쪽(1-기준, 없으면 NULL)."""
    __tablename__ = "transcript_segments"
    id: Mapped[uuid.UUID] = _pk()
    recording_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recordings.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    t_start_ms: Mapped[int] = mapped_column(Integer)
    t_end_ms: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (UniqueConstraint("recording_id", "seq", name="uq_segment_recording_seq"),)


class InkPage(Base):
    """원문 위 필기(쪽마다 획 목록, 쪽 크기 기준 0~1 좌표) — 원본 PDF는 바꾸지 않는다."""
    __tablename__ = "ink_pages"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"), primary_key=True)
    page: Mapped[int] = mapped_column(Integer, primary_key=True)          # 1-기준
    strokes: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PageNote(Base):
    """원문 쪽 위 메모(쪽 크기 기준 0~1 위치). kind = agent(녹음을 보고 도우미가 붙인 것) | user. 녹음에서 왔으면 그 시각."""
    __tablename__ = "page_notes"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(Integer)
    x: Mapped[float] = mapped_column(Float)
    y: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, default="user", server_default="user")
    recording_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("recordings.id", ondelete="SET NULL"), nullable=True)
    t_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_page_notes_user_source_page", "user_id", "source_id", "page"),)


class DocumentPage(Base):
    """쪽 비전 전사 캐시(alembic 0022) — 쪽 진단이 고른 쪽만 있다. 다시 처리해도 다시 읽지 않는다.
    text_md는 그 쪽 원문을 마크다운으로 옮긴 것(요약·재작성 아님) — 파서가 추출 글자 대신 이것을 쓴다."""
    __tablename__ = "document_pages"
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"), primary_key=True)
    page: Mapped[int] = mapped_column(Integer, primary_key=True)          # 0-기준
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(Text)                              # scanned | garbled | math | figure
    text_md: Mapped[str] = mapped_column(Text)
    figures: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")   # [{caption, description}]
    model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentSection(Base):
    """원문 목차 노드 = 계층 L1/L2(L0 = 원본 문서). 제목 텍스트만 담는다(본문 복제 아님)."""
    __tablename__ = "document_sections"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_sections.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(Text)
    level: Mapped[int] = mapped_column(SmallInteger)
    order_in_source: Mapped[int] = mapped_column(Integer)
    path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 제목이 처음 나온 원본 쪽(0-기준)
    __table_args__ = (
        UniqueConstraint("source_id", "order_in_source", name="uq_section_source_order"),
        Index("ix_sections_user_source", "user_id", "source_id"),
    )


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_tag_user_name"),)


class AtomicDocumentTag(Base):
    __tablename__ = "atomic_document_tags"
    atomic_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("atomic_documents.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)  # 자동 제안은 False


class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(String(32))
    dense: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM), nullable=True)
    lang: Mapped[str | None] = mapped_column(CHAR(2), nullable=True)  # ISO 639-1
    canonical_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entities.id"), nullable=True
    )  # 교차언어 병합용
    norm_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # 표기 정규화 키
    __table_args__ = (
        UniqueConstraint("user_id", "name", "entity_type", name="uq_entity"),
        Index("ix_entities_user_norm", "user_id", "norm_key"),
    )


class ConceptCandidate(Base):
    """후보 개념 집계 — 승격 게이트의 입력과 결과. 승격 안 된 후보는 entities 행이 없다(P8)."""
    __tablename__ = "concept_candidates"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    norm_key: Mapped[str] = mapped_column(Text)
    display: Mapped[str] = mapped_column(Text)
    atomic_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)), default=list, server_default="{}")
    in_heading: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True)
    promoted_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)   # frequency|heading|user
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("user_id", "norm_key", name="uq_candidate_user_key"),)


class Mention(Base):
    __tablename__ = "mentions"
    atomic_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("atomic_documents.id", ondelete="CASCADE"), primary_key=True)
    # index=True: PK(atomic_id, entity_id)는 entity_id 단독 조회(엔티티→원자문서 역방향)에 못
    # 쓴다. cohort_card_snapshot 뷰·graph_search 2-hop 순회가 이 방향으로 매번 조회한다(alembic 0004).
    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=1.0)


class Relation(Base):
    __tablename__ = "relations"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    object_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    predicate: Mapped[str] = mapped_column(String(32))  # REQUIRES|RELATED_TO|PART_OF|CONTRADICTS|IS_A|SEQUENCE|USED_FOR
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    evidence_atomic_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("atomic_documents.id", ondelete="SET NULL"), nullable=True
    )
    # PART_OF 방향 검증 결과: consistent|flipped|conflict|unverified. conflict = 검증 큐(core/relations.check_part_of)
    direction_check: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # strict(골격 관계) | relaxed(넓게 보기 보조 — 지표·선수 관계에서 뺀다) | NULL(이전 파이프라인). alembic 0012
    tier: Mapped[str | None] = mapped_column(String(8), nullable=True)
    __table_args__ = (
        UniqueConstraint("subject_id", "object_id", "predicate", name="uq_relation"),
        Index("ix_rel_user_subject", "user_id", "subject_id"),
        Index("ix_rel_user_object", "user_id", "object_id"),
        Index("ix_relations_evidence_atomic", "evidence_atomic_id"),
    )


class DocumentSkeleton(Base):
    """학습 골격(alembic 0011) — 검증(S2)을 통과한 것만. 문서당 한 행."""
    __tablename__ = "document_skeletons"
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    model: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16), default="concepts", server_default="concepts")  # concepts | expressions
    summary: Mapped[str] = mapped_column(Text)
    background: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    topics: Mapped[list] = mapped_column(JSONB)            # concepts: [{title, author_heading, concepts:[…]}] · expressions: [{title, items:[…]}]
    relations: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    dropped: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 사람이 처음 고친 시각(alembic 0017) — 설정되면 파이프라인이 골격을 다시 뽑지 않는다
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConceptReview(Base):
    """개념 검수 기록(alembic 0017) — 사람이 골격 개념을 고친 한 건. 감사 추적·채택률 근거."""
    __tablename__ = "concept_reviews"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"))
    cid: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(16))   # rename|define|remove|restore|move|confirm|unconfirm|add
    before: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    after: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_concept_reviews_source", "source_id", "created_at"),)


class ToolCallLog(Base):
    """에이전트 도구 호출 한 건(alembic 0013) — 관찰 가능성·도구 호출 벤치."""
    __tablename__ = "tool_calls"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True))
    step: Mapped[int] = mapped_column(SmallInteger)
    tool: Mapped[str] = mapped_column(Text)
    arguments: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    ok: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_tool_calls_user_session", "user_id", "session_id"),)


class NodeMetric(Base):
    """igraph 배치 계산 결과 캐시. 실시간 계산하지 않는다."""
    __tablename__ = "node_metrics"
    node_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    node_kind: Mapped[str] = mapped_column(String(16))  # entity|atomic
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    pagerank: Mapped[float] = mapped_column(Float)
    community: Mapped[int] = mapped_column(Integer)
    degree: Mapped[int] = mapped_column(Integer)
    breakdown: Mapped[dict] = mapped_column(JSONB, default=dict)  # 가중치 변경 시 재조합용
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Card(Base):
    """FSRS 카드. retrievability 컬럼은 의도적으로 없다."""
    __tablename__ = "cards"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    atomic_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("atomic_documents.id", ondelete="CASCADE"))
    card_type: Mapped[str] = mapped_column(String(16))  # recall|cloze|mcq
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    distractors: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    source_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)))  # 비면 저장 금지
    # --- FSRS 저장 상태 ---
    due: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stability: Mapped[float | None] = mapped_column(Float, nullable=True)
    difficulty: Mapped[float | None] = mapped_column(Float, nullable=True)
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="learning")
    last_review: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # {lang, question, answer, distractors} — 기계번역, 미검증. 표시 전용이고 검증 파이프라인은 읽지 않는다
    display_translation: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    __table_args__ = (Index("ix_cards_user_due", "user_id", "due"), Index("ix_cards_atomic", "atomic_id"))


class ReviewLog(Base):
    __tablename__ = "review_logs"
    id: Mapped[uuid.UUID] = _pk()
    card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    rating: Mapped[int] = mapped_column(SmallInteger)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Phase2용, MVP는 적재만
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 4", name="ck_rating_range"),
        Index("ix_review_user_time", "user_id", "reviewed_at"),
        Index("ix_review_logs_card", "card_id"),
    )


class UserSettings(Base):
    __tablename__ = "user_settings"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    desired_retention: Mapped[float] = mapped_column(Float, default=0.90)
    fsrs_parameters: Mapped[list[float] | None] = mapped_column(ARRAY(Float), nullable=True)
    optimized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ui_locale: Mapped[str] = mapped_column(String(8), server_default="ko", default="ko")   # 화면 언어 ko|en
    __table_args__ = (
        CheckConstraint("desired_retention BETWEEN 0.70 AND 0.97", name="ck_retention_range"),
    )


class MergeSuggestion(Base):
    """엔티티 병합 승인 큐. status는 사용자 액션으로만 바뀐다."""
    __tablename__ = "merge_suggestions"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    entity_a: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    entity_b: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    similarity: Mapped[float] = mapped_column(Float)
    llm_verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)  # 참고용, 확정 아님
    status: Mapped[str] = mapped_column(String(16), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LinkSuggestion(Base):
    __tablename__ = "link_suggestions"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    from_atomic: Mapped[uuid.UUID] = mapped_column(ForeignKey("atomic_documents.id", ondelete="CASCADE"))
    to_entity: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    span_start: Mapped[int] = mapped_column(Integer)
    span_end: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LLMCall(Base):
    """LLM 호출 관측성. (core/llm.py만 통과)의 호출부에서 매 호출마다 기록한다.

    로 당겨 만드는 이유: 나중에 넣으면 그 이전 구간의 비교 데이터가 없다.
    """
    __tablename__ = "llm_calls"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    agent: Mapped[str] = mapped_column(Text)  # ingestion|qa (실제 사용값. 원안의 tagger|carder|diagnosis는 미사용)
    purpose: Mapped[str] = mapped_column(Text)  # vision_page|decompose|relate|generate_card|answer|embed|rerank|web_search (extract는 이전)
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # completion_tokens 중 사고(reasoning) 몫 — 공급자가 알려 줄 때만(alembic 0020, 0.7)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=1)  # 구조화 출력 자가수정 횟수
    ok: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 비용 계량(alembic 0019, 0.6) — 기록 시점 단가로 계산(agents/_shared.llm_call_row). 토큰을 모르면 비움
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True
    )
    # 학습 도우미 실행(assistant_runs.id). 외래 키 없음 — 실행 행은 끝날 때 쓰이고 저장 실패도 허용한다(0019 참조)
    run_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        Index("ix_llm_calls_user_created", "user_id", "created_at"),
        Index("ix_llm_calls_agent_purpose_created", "agent", "purpose", "created_at"),
        Index("ix_llm_calls_source", "source_id"),
        Index("ix_llm_calls_run", "run_id"),
    )


class AssistantSession(Base):
    """질문칸의 대화 하나(alembic 0018) — 실행 기록을 묶어 다시 여는 용도. 앞 질문을 맥락으로 넣지 않는다."""
    __tablename__ = "assistant_sessions"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 대화가 열린 자리(0028) — library(옛 서재 질문칸) | lobby | notebook(collection_id)
    scope: Mapped[str] = mapped_column(Text, default="library", server_default="library")
    collection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("collections.id", ondelete="SET NULL"), nullable=True)
    __table_args__ = (Index("ix_assistant_sessions_user_updated", "user_id", "updated_at"),
                      Index("ix_assistant_sessions_user_scope", "user_id", "scope", "collection_id"))


class AssistantRun(Base):
    """학습 도우미 실행 1건 = 질문 1건(alembic 0018) — 입력·근거·검증·출력·비용 요약. 걸음은 tool_calls.
    id = run_id = tool_calls.session_id = plan_suggestions.run_id. (쓰이지 않던 agent_traces를 대체했다.)"""
    __tablename__ = "assistant_runs"
    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("assistant_sessions.id", ondelete="CASCADE"), nullable=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    grounded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    stop_reason: Mapped[str] = mapped_column(String(16))
    steps: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    llm_calls: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    models: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    evidence: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    rejected: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    response: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        Index("ix_assistant_runs_user_created", "user_id", "created_at"),
        Index("ix_assistant_runs_session", "session_id", "created_at"),
    )


# --- 할 일·마일스톤 (alembic 0007) ---------------------------------------------

class Milestone(Base):
    """특정 날의 사건(시험·마감·발표·목표). 시험 범위 문서를 걸면 학습 준비도가 계산된다(조회 시, 저장하지 않음)."""
    __tablename__ = "milestones"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), server_default="event")   # exam|deadline|event|goal
    date: Mapped[_Date] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)), server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    __table_args__ = (Index("ix_milestones_user_date", "user_id", "date"),)


class PlanSuggestion(Base):
    """제안 큐(0040, alembic 0014). 에이전트는 적재만 — status는 사용자 액션으로만 바뀐다(HITL)."""
    __tablename__ = "plan_suggestions"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    run_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(16))
    ops: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    reason: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    citations: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (Index("ix_plan_suggestions_user_status", "user_id", "status"),)


class Task(Base):
    """사용자의 할 일. 칸반 상태·우선순위·날짜·체크리스트·반복, 그리고 마일스톤·문서·개념 연결."""
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), server_default="todo")  # backlog|todo|doing|done
    priority: Mapped[int] = mapped_column(SmallInteger, server_default="0")  # 0 없음 ~ 4 긴급
    start_date: Mapped[_Date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[_Date | None] = mapped_column(Date, nullable=True)
    due_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    position: Mapped[float] = mapped_column(Float)                           # 칸 안 순서(분수 인덱스)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    checklist: Mapped[list] = mapped_column(JSONB, server_default="[]")      # [{text, done}]
    recurrence: Mapped[str | None] = mapped_column(String(16), nullable=True)  # daily|weekdays|weekly|monthly
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("milestones.id", ondelete="SET NULL"), nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source_documents.id", ondelete="SET NULL"), nullable=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    origin: Mapped[str] = mapped_column(String(8), server_default="user")   # user | agent(제안 승인)
    suggestion_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("plan_suggestions.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    __table_args__ = (
        Index("ix_tasks_user_status_pos", "user_id", "status", "position"),
        Index("ix_tasks_user_due", "user_id", "due_date"),
    )
