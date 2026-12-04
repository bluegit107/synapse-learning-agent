"""API/LLM 입출력 계약. LLM 구조화 출력 스키마도 여기서 관리한다.

이 파일의 스키마를 느슨하게 만드는 것(예: source_ids를 Optional로)은
인용 무결성을 우회하는 가장 흔한 방법이다. 하지 않는다.
"""
from __future__ import annotations

import datetime as _dt
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

CardType = Literal["recall", "cloze", "mcq"]
#: 4종 → 7종. IS_A(분류) / SEQUENCE(과정·시간 순서) / USED_FOR(용도) 추가
Predicate = Literal["REQUIRES", "RELATED_TO", "PART_OF", "CONTRADICTS", "IS_A", "SEQUENCE", "USED_FOR"]
EntityType = Literal["concept", "person", "event", "organization"]
# 원자문서의 기능 태그 — 분해 단계에서 함께 받아 카드 유형을 정한다(새 분류기 없음)
FunctionTag = Literal["definition", "mechanism", "taxonomy", "contrast", "principle", "procedure", "example", "fact"]
DocumentStatus = Literal["pending", "awaiting_confirmation", "indexing", "ready", "failed", "cancelled"]


# --- 인증 계약 ---------------------------------------------------
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=100)
    access_code: str | None = Field(default=None, max_length=64)   # 있으면 가입과 함께 등록(틀리면 가입도 안 한다)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)   # Argon2에 수 MB를 넣지 못하게(코드 리뷰 2026-10-12)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class AccessOut(BaseModel):
    """이용 권한(alembic 0030). required=False면 게이트가 꺼진 환경(개발) — active는 언제나 True."""
    required: bool
    active: bool
    plan: str | None = None
    expires_at: datetime | None = None


class AccessRedeemIn(BaseModel):
    code: str = Field(min_length=1, max_length=64)


class UserOut(BaseModel):
    id: UUID
    email: str
    display_name: str | None = None
    locale: Literal["ko", "en"] = "ko"   # 화면 언어 — 프로필에서 바꾼다
    access: AccessOut
    requested_plan: Literal["beta", "plus", "pro"] | None = None   # 고른 요금제(결제 전 관심 표시)
    is_admin: bool = False   # 관리 화면 링크를 보일지(ADMIN_EMAILS)


class AccountDeleteIn(BaseModel):
    """계정 삭제 확인 — 실수로 지우지 않게 자기 이메일을 그대로 다시 쓴다."""
    confirm_email: str = Field(min_length=3, max_length=320)


class SettingsPatch(BaseModel):
    locale: Literal["ko", "en"] | None = None
    requested_plan: Literal["beta", "plus", "pro"] | None = None


class AuthProvidersOut(BaseModel):
    """로그인 화면에 보여줄 방법. 운영은 google만, 개발은 password도."""
    google: bool
    password: bool
    registration: bool = True   # False면 회원가입 링크를 숨긴다(공개 시연 — 이미 있는 계정만)
    access_codes: bool = False  # True면 가입 뒤 이용 코드를 등록해야 기능을 쓴다 — 로그인 화면이 미리 알린다


class ConsentIn(BaseModel):
    kind: Literal["llm_third_party"]
    granted: bool
    version: str = Field(min_length=1, max_length=32)


class ConsentOut(BaseModel):
    kind: str
    granted: bool                     # 현재 문구 버전 기준으로 유효한 동의인가
    version: str | None = None        # 마지막으로 응답한 문구 버전
    required_version: str             # 지금 동의받아야 하는 문구 버전
    local: bool = False               # 이 서버의 AI 처리가 전부 로컬 모델인가(외부 전송 0) — 화면 문구가 갈린다
    created_at: datetime | None = None


# --- LLM 구조화 출력 계약 --------------------------------------------------
class AtomicOut(BaseModel):
    """원자 분해 1건. order_in_source는 여기 없다 — 배열 순서 자체가 순서이므로 LLM에게
    별도 정수를 맞춰 채우게 하면 배열 순서와 어긋날 여지만 생긴다. 순서는 코드가 매긴다."""
    title: str
    body_md: str
    tag_candidates: list[str] = []
    function_tag: FunctionTag = "fact"


class MergeVerdictOut(BaseModel):
    """엔티티 병합 이진 판정. status는 여기서 바뀌지 않는다 — llm_verdict에만 쓴다."""
    same_entity: bool
    reason: str


# --- 학습 골격(S1) — 문서 전체를 한 번 읽고 "가르치는 구조"를 세운다 ----------------------
# 골격 관계는 RELATED_TO를 쓰지 않는다(공출현 이름표 금지). CAUSES·LOCATED_IN은 역사·경제·기전 자료용
SkeletonPredicate = Literal["REQUIRES", "PART_OF", "IS_A", "SEQUENCE", "USED_FOR", "CONTRADICTS", "CAUSES", "LOCATED_IN"]
SkeletonKind = Literal["concept", "law", "equation", "model", "method", "theorem", "mechanism", "tool", "policy", "indicator",
                       "event", "period", "person", "place", "institution", "expression", "pattern", "other"]


class SkeletonConceptOut(BaseModel):
    """골격 개념 하나. evidence는 입력 목록의 원자문서 번호(→ 3) — 이름이 그 원자문서에 실제로 나와야 S2를 통과한다."""
    name: str                                   # 문서 언어의 정식 이름
    definition: str                             # 한 문장 정의(문서 언어). 인용 검증을 통과해야 화면에 보인다
    aliases: list[str] = []                     # 약어·기호·표기 변형(같은 노드)
    kind: SkeletonKind = "concept"
    importance: Literal["core", "support"] = "core"
    evidence: list[int] = []


class SkeletonTopicOut(BaseModel):
    title: str
    concepts: list[SkeletonConceptOut]
    author_heading: str | None = None           # 대응하는 저자 목차 제목(있으면 그대로)


class SkeletonOut(BaseModel):
    """S1 1단계: 개념까지. 관계는 S2 검증을 통과한 개념에 번호를 붙여 따로 묻는다(SkeletonEdgesOut) —
    한 번에 받으면 끝점의 90%가 목록에 없는 이름이었다(2026-10-09 실측, 양자 문서 10개 중 9개)."""
    summary: str
    topics: list[SkeletonTopicOut]
    background: list[str] = []                  # 문서가 가정하고 가르치지 않는 배경 지식 — 노드가 아니다


class SkeletonEdgeOut(BaseModel):
    """번호로만 잇는다(PairJudgementOut과 같은 이유 — 코드가 준 목록 밖의 개념을 지어낼 수 없다)."""
    source: int                                 # C번호
    predicate: SkeletonPredicate
    target: int
    reason: str = ""


class SkeletonEdgesOut(BaseModel):
    relations: list[SkeletonEdgeOut] = []


class CardTranslationOut(BaseModel):
    """표시용 번역. 검증 대상이 아니다 — 원문 answer만 citation 검증을 거친다."""
    question: str
    answer: str
    distractors: list[str] | None = None


class GeneratedCardDraft(BaseModel):
    """LLM 구조화 출력. source_ids가 없다 — 카드는 원자문서 1개에서만 생성되므로
    그 id는 호출자(agents/cards.py)가 결정적으로 채운다(decompose의 order_in_source와 같은 이유)."""
    type: CardType
    question: str
    answer: str
    distractors: list[str] | None = None
    translation: CardTranslationOut | None = None   # 요청했을 때만(원문 언어 ≠ 표시 언어)


class GeneratedCardOut(BaseModel):
    """검증 통과 후 최종 카드 표현. source_ids가 채워진 완성형."""
    type: CardType
    question: str
    answer: str
    source_ids: list[UUID] = Field(min_length=1)
    distractors: list[str] | None = None


# --- API 계약 --------------------------------------------------------------
class UploadResponse(BaseModel):
    source_id: UUID
    deduplicated: bool  # content_hash가 이미 존재했는가 (C8 멱등성)
    status: str


class SourceProgressOut(BaseModel):
    """단계별 진행. stage: structure(구조 확인됨) → concepts(원문 나누는 중) → relations(개념 지도·카드 만드는 중) → done."""
    stage: str | None = None
    chunks_total: int = 0
    chunks_done: int = 0
    concepts: int = 0
    map_done: bool = False          # 개념 지도(학습 구조)를 반영했다 — 그 뒤로 카드 수(cards_total)가 정해진다
    cards_total: int = 0
    cards_done: int = 0
    sections_total: int = 0         # 개념 지도 절 수 — 절이 끝날 때마다 sections_done·concepts_found·recent_concepts가 는다
    sections_done: int = 0
    concepts_found: int = 0
    recent_concepts: list[str] = []
    enrich: str | None = None       # 'ready' 뒤 카드·설명 채우기(DECISIONS 0054): running | done | stopped
    explain_total: int = 0
    explain_done: int = 0
    spent_usd: float = 0.0          # 처리 중 실제 누적 비용(llm_calls 토큰 × 단가) — 런타임 상한 기준
    pages_total: int = 0            # 쪽 비전 전사 대상 쪽 수(쪽 진단, 못 읽는 설정이면 0) — 2단계 ①
    pages_done: int = 0
    # --- 추가: 과거 처리 속도 기반 추정(core/eta). indexing일 때만 채운다 ---
    fraction: float | None = None   # 0~1, 시간 가중 진행률
    eta_seconds: int | None = None  # 남은 시간(초) 추정


class SourceDocumentOut(BaseModel):
    id: UUID
    filename: str
    status: str
    lang: str | None = None
    created_at: datetime
    atomic_count: int
    error: str | None = None
    # --- 추가 필드(삭제 아님 — 절차) ---
    progress: SourceProgressOut = SourceProgressOut()
    estimate: dict | None = None          # 과금 전 비용 추정 — 추정치이지 청구 금액이 아니다
    warning: str | None = None            # scanned_suspect 등. awaiting_confirmation과 함께 온다
    section_count: int = 0
    # --- 2026-10-03 추가(삭제 아님) — 원문 뷰어 ---
    file_type: str | None = None          # pdf면 PDF 뷰어, 그 외는 텍스트 뷰어
    page_count: int | None = None
    # --- 2026-10-08 추가 — 자료 유형(학습 도메인 프로필) ---
    profile: str | None = None            # 공부 방식 concept|procedure|memorize|language(core/profiles v2)
    profile_confidence: float | None = None
    profile_source: str | None = None     # auto|user
    doc_profile: dict | None = None       # 문서 프로필: field·level·audience·persona·goals·glossary
    # --- 2026-10-25 추가(alembic 0021) — 자료 묶음 ---
    collection_id: UUID | None = None
    # --- 노트북: 주차·끌어 정한 순서 — 목록에 없어서 주차를 바꿔도 화면에 안 보였다(2026-11-01) ---
    week: int | None = None
    position: int | None = None


class DocumentOrderIn(BaseModel):
    source_ids: list[UUID] = Field(min_length=1, max_length=500)


class CollectionOut(BaseModel):
    id: UUID
    name: str
    position: int
    doc_count: int = 0
    icon: str | None = None        # 라인 아이콘(0040) — None이면 화면이 이름 키워드로 고른다


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    position: int | None = None
    icon: str | None = Field(default=None, pattern=r"^[a-z0-9-]{0,32}$")   # ""면 자동으로 되돌린다


class DocumentCollectionIn(BaseModel):
    collection_id: UUID | None = None     # None = 미분류로


class SectionNodeOut(BaseModel):
    id: UUID
    title: str
    level: int
    order: int
    atomic_count: int = 0
    concept_count: int = 0
    page: int | None = None               # 원문 쪽(1-기준, PDF만)
    children: list[SectionNodeOut] = []


class DocumentStructureOut(BaseModel):
    """업로드 직후(LLM 전) 보여주는 구조 스켈레톤. 원자문서·개념 수는 처리되는 대로 채워진다."""
    source_id: UUID
    filename: str
    status: str
    progress: SourceProgressOut
    sections: list[SectionNodeOut] = []


class RelationReviewOut(BaseModel):
    """PART_OF 방향 검증 큐 — 제목 계층이 반대 방향을 시사한 관계."""
    id: UUID
    subject_id: UUID
    subject: str
    object_id: UUID
    object: str
    predicate: str
    direction_check: str
    evidence_atomic_id: UUID | None = None


class RelationResolveRequest(BaseModel):
    action: Literal["keep", "flip", "delete"]


class AtomicLocationOut(BaseModel):
    """원자문서가 원문 어디인지(DECISIONS 0054 — 원자문서는 화면에 보이지 않는 내부 색인). 옛 주소 /open?atom=을 노트북 원문 쪽으로 옮길 때만 쓴다."""
    id: UUID
    title: str
    source_id: UUID
    source_filename: str | None = None
    page: int | None = None               # 원문 쪽(1-기준)
    anchor_text: str | None = None


class IngestionSummary(BaseModel):
    """ingestion 에이전트의 반환값. 원문을 담지 않는다(토큰 예산)."""
    source_id: UUID
    atomic_count: int
    tag_count: int
    entity_candidate_count: int
    pending_merge_count: int
    failed: bool = False
    error: str | None = None


class QASourceOut(BaseModel):
    """인용된 원자문서 — 번호는 sources 배열 순서(첫 인용 순) + 1."""
    id: UUID
    title: str
    source_id: UUID
    source_filename: str
    section_path: list[str] = []
    entity_id: UUID | None = None    # 이 근거에서 가장 중요한 개념(PageRank) — "그래프에서 보기"
    page: int | None = None          # 원문 쪽(1-기준) — "p.12" → 원문 뷰어
    anchor_text: str | None = None
    page_end: int | None = None      # 원문에서 찾을 쪽 범위의 끝(1-기준). 뷰어가 page에서 못 찾으면 여기까지 찾는다


# --- 학습 도우미 에이전트 — 도구를 골라 부르고, 작성·검증을 거쳐 답한다 --------------------------
class AssistantRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    # 질문 세션(질문칸의 대화). 없으면 새 세션 — 남의 세션이면 404. 앞 질문을 맥락으로 넣지는 않는다(한 턴씩)
    session_id: UUID | None = None
    # 노트북(묶음) 맥락 — 주면 자료 검색을 그 노트북 문서로만. 남의 노트북이면 404
    collection_id: UUID | None = None
    # 로비 도우미 — 원문 대신 수업 정보·일정·복습·퀴즈만 보고, 개념 질문은 노트북으로 넘긴다(옛 서재 질문칸은 false = 모든 자료)
    lobby: bool = False


class AssistantComposeClaim(BaseModel):
    """작성 단계(LLM 구조화 출력)의 문장 하나. refs는 근거 목록의 번호(S3 = 원자문서, T2 = 도구 관찰)만."""
    text: str
    refs: list[str] = []


class AssistantComposeOut(BaseModel):
    """작성 단계 출력. claims = 근거(S·T) 문장. 그다음 자료 밖 보충을 고른다:
    outside = none(근거로 충분) | general(모델 일반 지식 — 도구 없음, general에 문장) | web(확인이 필요한 사실 — web_query로 1회 검색)."""
    claims: list[AssistantComposeClaim] = []
    outside: Literal["none", "general", "web"] = "none"
    general: list[str] = []
    web_query: str = ""


class WebComposeOut(BaseModel):
    """웹 보충 작성 — refs는 W번호(웹 검색 결과)만."""
    claims: list[AssistantComposeClaim] = []


class SupplementOut(BaseModel):
    """자료 밖 보충 문장(답의 두 번째 블록). kind = general(일반 설명, 근거로 세지 않음) | web(W번호 발췌와 대조해 통과)."""
    text: str
    kind: Literal["general", "web"]
    refs: list[str] = []
    support: float | None = None


class WebSourceOut(BaseModel):
    ref: str                          # W1, W2 …
    title: str
    url: str
    snippet: str


class AssistantClaimOut(BaseModel):
    """검증을 통과한 문장. source_ids = 근거 원자문서(QA와 같은 번호 체계), tool_refs = 근거가 된 도구 관찰(학습 기록)."""
    text: str
    source_ids: list[UUID] = []
    tool_refs: list[str] = []
    support: float | None = None      # 인용 검증의 최대 유사도(내용 검사를 안 했으면 None) — 실행 기록·평가용
    confidence: str | None = None     # "high" | "medium" — 화면의 확신도 점(core/citation.confidence_level). 학습 기록만 근거면 None


class AssistantStepOut(BaseModel):
    """실행 기록 한 줄 — 화면의 "에이전트가 한 일"."""
    step: int
    ref: str                          # T1, T2 … (답의 학습 기록 근거 번호와 같다)
    tool: str
    arguments: dict = {}
    ok: bool
    summary: str
    latency_ms: int = 0


class AssistantResponse(BaseModel):
    answer: str
    grounded: bool
    rejected_count: int = 0
    claims: list[AssistantClaimOut] = []
    sources: list[QASourceOut] = []
    trace: list[AssistantStepOut] = []
    steps: int = 0                    # 도구를 고른 걸음 수
    proposals: list[PlanSuggestionOut] = []   # 이번 실행에서 에이전트가 낸 제안(승인 대기) — 답 아래 승인·무시 버튼
    stop_reason: str = "done"         # done(모델이 도구를 그만 부름) | max_steps | error | fallback(도구 호출 불가 → 질문으로 검색 1회)
    # | cancelled(사용자 중단) | deadline(수집 시간 상한) | budget(LLM 호출 수 상한) — 셋 다 모은 근거로 부분 답
    run_id: UUID | None = None        # 이 실행의 id = tool_calls.session_id(실행 기록 묶음) · 중단 요청 대상
    llm_calls: int = 0                # 이 실행에서 부른 LLM 호출 수(걸음·작성·대체 호출 — 임베딩 제외)
    session_id: UUID | None = None    # 이 실행이 속한 질문 세션(assistant_sessions) — 다음 질문에 그대로 보내면 같은 대화로 묶인다
    # --- 자료 밖 보충 — 문서 근거(claims)와 섞지 않는 두 번째 블록 ---
    outside: str = "none"             # none | general | web — 작성 단계가 고른 보충 경로(실행 기록으로 분기 증명)
    supplement: list[SupplementOut] = []
    web_sources: list[WebSourceOut] = []
    # 로비 도우미가 개념·자료 내용 질문을 노트북으로 넘길 때(로비는 원문을 보지 않는다) — 화면이 '그 노트북에서 묻기' 버튼으로
    notebook_suggestion: NotebookSuggestionOut | None = None
    # 이번 창의 판단 모델 질문을 다 써서 가벼운 모델로 답했다 — 화면이 답 위에 한 줄로 알리고 초기화 시각을 보인다
    light_model: bool = False
    light_resets_at: datetime | None = None


class NotebookSuggestionOut(BaseModel):
    collection_id: UUID
    name: str
    question: str


class UsageBucketOut(BaseModel):
    key: str                          # purpose(decompose·answer…) 또는 agent
    calls: int
    cost_usd: float
    prompt_tokens: int
    completion_tokens: int


class UsageDayOut(BaseModel):
    day: _dt.date                     # UTC 날짜
    calls: int
    cost_usd: float


class UsageSourceOut(BaseModel):
    source_id: UUID
    filename: str | None = None       # 문서를 지웠으면 비고, 비용 기록은 남는다
    calls: int
    cost_usd: float


class UsageOut(BaseModel):
    """사용자별 호출·비용 집계(0.6) — 예산·속도 제한(6단계)과 설정 화면의 사용량이 이것을 쓴다.
    cost_usd는 기록 시점 단가로 계산한 추정치다(청구서가 아니다). 토큰을 모르는 호출(실패·재랭커·웹 검색)과
    0019 이전 기록은 비용에 들어가지 않고 unpriced_calls로 따로 센다."""
    days: int
    calls: int
    cost_usd: float
    unpriced_calls: int
    assistant_runs: int               # 이 기간에 호출을 남긴 학습 도우미 실행 수
    by_purpose: list[UsageBucketOut]
    by_day: list[UsageDayOut]
    by_source: list[UsageSourceOut]   # 비용 큰 문서 순, 최대 10개


class AssistantRunSummaryOut(BaseModel):
    """실행 기록 목록 한 줄 — 질문·결과·비용·지연을 한눈에."""
    id: UUID
    session_id: UUID | None = None
    question: str
    grounded: bool
    stop_reason: str
    claims: int = 0                   # 검증을 통과해 화면에 나간 문장 수
    rejected: int = 0                 # 검증에서 탈락한 문장 수
    tools: int = 0                    # 도구 호출 수
    llm_calls: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    created_at: datetime


class AssistantRunPage(BaseModel):
    items: list[AssistantRunSummaryOut] = []
    next_before: datetime | None = None   # 다음 쪽: ?before=이 값(더 오래된 것). 없으면 끝


class AssistantToolCallOut(BaseModel):
    """실행 기록의 도구 호출 한 건(tool_calls 행)."""
    step: int
    tool: str
    arguments: dict = {}
    ok: bool
    error: str | None = None
    summary: str | None = None
    latency_ms: int = 0


class AssistantEvidenceOut(BaseModel):
    """이번 실행이 본 근거 — S#(원자문서) 또는 T#(학습 기록 도구 관찰). 원문 발췌는 싣지 않는다(쪽 링크로 원문에서 본다)."""
    ref: str
    kind: str                         # atom | tool | web(자료 밖 보충의 웹 결과 W#)
    step: int | None = None
    tool: str | None = None
    atom_id: UUID | None = None
    title: str | None = None
    source_id: UUID | None = None
    source_filename: str | None = None
    page: int | None = None           # 1-기준
    summary: str | None = None        # T#: 관찰 요약
    cited: bool = False               # 검증을 통과한 문장이 이 근거를 인용했는가


class AssistantRejectedOut(BaseModel):
    text: str
    refs: list[str] = []
    reason: str                       # unknown_ref | no_ref | numbers_mismatch | weak_support | unknown_source | no_citation
    support: float | None = None


class AssistantRunDetailOut(AssistantRunSummaryOut):
    """실행 기록 상세 — 입력 → 도구 호출 → 근거 → 검증 → 출력 순서로 화면이 그린다. response = 그때 화면에 보낸 응답 그대로
    (다시 열 때 LLM을 부르지 않는다. 제안 상태만 지금 값으로 바꿔 싣는다)."""
    answer: str | None = None
    steps: int = 0
    models: list[str] = []
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None
    tool_calls: list[AssistantToolCallOut] = []
    evidence: list[AssistantEvidenceOut] = []
    rejected_claims: list[AssistantRejectedOut] = []
    response: AssistantResponse | None = None


class AssistantSessionOut(BaseModel):
    id: UUID
    title: str
    runs: int = 0
    created_at: datetime
    updated_at: datetime


class BulkApproveRequest(BaseModel):
    ids: list[UUID] = Field(max_length=200)


class CardBatchRequest(BaseModel):
    ids: list[UUID] = Field(max_length=500)


class ReviewRequest(BaseModel):
    rating: int = Field(ge=1, le=4)
    latency_ms: int | None = Field(default=None, ge=0, le=3_600_000)   # Integer 열 — 넘치면 500이었다

    @field_validator("rating")
    @classmethod
    def _check(cls, v: int) -> int:
        if v not in (1, 2, 3, 4):
            raise ValueError("rating must be 1..4")
        return v


class CardDue(BaseModel):
    id: UUID
    question: str
    answer: str  # 원안에 없었지만 없으면 복습 UI가 채점을 할 수 없다 — 추가 필드(삭제 아님)
    card_type: CardType
    distractors: list[str] | None = None
    due: datetime
    retrievability: float | None = None  # 조회 시 계산값. DB 컬럼이 아니다.
    # 평가 버튼별 다음 간격(초). fsrs 라이브러리로 미리 계산한 값 — 저장하지 않는다
    intervals: dict[int, int] = {}
    context: str | None = None           # 원자문서 제목 — 카드 하단 맥락 표시
    # "근거 보기" — 노트북(collection_id)에서 원본 문서(source_id)의 그 쪽(page, 1-기준)을 연다. 노트북 밖 자료면 collection_id 없음
    source_id: UUID | None = None
    page: int | None = None
    collection_id: UUID | None = None
    # 표시용 기계번역(미검증). UI는 "기계번역, 미검증"을 함께 표시해야 한다
    display_translation: dict | None = None
    feedback: Literal["up", "down"] | None = None   # 이 카드에 남긴 👍/👎


# --- 노드군 진단 (킬러 기능) -----------------------------------
class CohortOut(BaseModel):
    community: int
    kind: Literal["weak", "isolated", "healthy"]
    label: str
    size: int
    card_count: int
    avg_fragility: float = Field(ge=0.0, le=1.0)   # 1 - 평균 회상확률
    weak_card_count: int
    isolated_count: int
    priority: float
    computed_at: datetime          # node_metrics는 배치 캐시라 stale할 수 있다
    # --- 2026-09-30 추가(주제별 학습 진척): 카드 단위 새 / 학습 중 / 익숙함(성숙) ---
    new_card_count: int = 0
    learning_card_count: int = 0
    mature_card_count: int = 0


class IsolatedNodeOut(BaseModel):
    entity_id: UUID
    name: str
    pagerank: float
    atomic_ids: list[UUID] = []    # "이 개념이 나온 문서" 바로가기


class ReviewSessionOut(BaseModel):
    session_id: UUID
    source: Literal["cohort", "due", "isolated", "scoped"]
    card_ids: list[UUID]


class ScopedSessionIn(BaseModel):
    """범위를 골라 여는 퀴즈·복습(복습 허브) — 개념·문서(단원)·묶음. 범위는 겹쳐 좁힌다(문서 ∧ 개념 = 그 문서의 그 단원).
    due_only=True면 지금 복습할 카드만 FSRS due 순서로, 아니면 그 범위 카드 전부를 취약한 것부터(코호트 세션과 같은 순서)."""
    source_id: UUID | None = None
    collection_id: UUID | None = None
    entity_ids: list[UUID] | None = Field(default=None, max_length=500)
    due_only: bool = False
    limit: int = Field(default=50, ge=1, le=500)


class DailyReviewsOut(BaseModel):
    date: _dt.date
    total: int
    correct: int


class DueDayOut(BaseModel):
    date: _dt.date
    count: int


class CardBucketsOut(BaseModel):
    """카드 상태 분포 — 그래프와 같은 기준(core.planning.card_bucket): 새 카드·취약·학습 중·익숙함. due_now = 지금 복습할 카드."""
    total: int = 0
    new: int = 0
    weak: int = 0
    learning: int = 0
    mature: int = 0
    due_now: int = 0


class DocumentReviewStatsOut(CardBucketsOut):
    source_id: UUID
    filename: str
    collection_id: UUID | None = None
    reviews: int = 0
    correct: int = 0
    # 카드 품질 측정값 — 처음 푼 판단의 정답(평가 3·4) 수, 👍/👎 수, 👎 이유별 수
    first_tries: int = 0
    first_correct: int = 0
    thumbs_up: int = 0
    thumbs_down: int = 0
    down_reasons: dict[str, int] = {}


FeedbackReason = Literal["too_easy", "too_hard", "ambiguous", "off_material"]


class CardFeedbackIn(BaseModel):
    """카드 👍/👎 — vote 없음(null)이면 지운다. reason은 👎일 때만."""
    vote: Literal["up", "down"] | None = None
    reason: FeedbackReason | None = None


class MissedConceptOut(BaseModel):
    entity_id: UUID
    name: str
    misses: int     # 기간 안 '다시'(rating 1) 횟수
    total: int      # 기간 안 복습 횟수


class ReviewHubStatsOut(BaseModel):
    """복습 허브의 측정값 — 실제 복습 기록과 FSRS 예정일만. 예측 점수·확률은 넣지 않는다."""
    days: int
    total_reviews: int
    total_correct: int          # rating ≥ 3(좋음·쉬움) — stats_by_tag와 같은 기준
    period_reviews: int
    period_correct: int
    reviewed_today: int
    streak: int                 # 오늘(또는 어제)까지 하루도 빠지지 않고 복습한 날 수
    daily: list[DailyReviewsOut]
    cards: CardBucketsOut
    forecast: list[DueDayOut]   # 앞으로 14일 날짜별 복습 도래(지난 것은 오늘에)
    documents: list[DocumentReviewStatsOut]
    missed: list[MissedConceptOut]


# learning(학습 중) = 복습했지만 아직 성숙(FSRS 안정도 ≥ 21일) 전 — (2026-09-30 추가)
NodeStateLiteral = Literal["weak", "due", "learning", "mastered", "unlearned", "isolated"]


class ConceptLearningOut(BaseModel):
    """복습 세션이 건드린 개념의 현재 학습 상태 — 세션 전후로 받아 변화를 보여준다.
    그래프 노드 색과 같은 계산(node_learning)이다."""
    id: UUID
    name: str
    state: NodeStateLiteral
    fragility: float | None = None   # None = 카드 없음
    card_count: int = 0


class GraphNode(BaseModel):
    id: UUID
    label: str
    kind: Literal["entity", "atomic"]
    pagerank: float
    community: int
    fragility: float | None = None  # 1 - 평균 R. None = 카드 없음(미학습)
    # --- 추가 필드 (삭제 아님 — 절차) ---
    degree: int = 0
    state: NodeStateLiteral = "unlearned"   # 노드 색 = 학습 상태
    card_count: int = 0
    prereq_depth: int | None = None          # 선행관계 깊이. 위→아래 배치용, 사이클이면 None
    category: str | None = None              # 대분류 = 원본 문서/최상위 목차 제목. None = 미분류
    source_ids: list[UUID] = []              # 이 개념이 나온 원본 문서들 — 문서 필터용
    # --- 2026-10-07 추가(그래프 품질 디버깅, 삭제 아님) — 측정값만, 판정은 화면의 임계값 ---
    mention_count: int = 0                   # 이 개념을 언급한 원자문서 수
    doc_count: int = 0                       # 이 개념이 나온 원본 문서 수
    code_like: bool = False                  # 코드 식별자처럼 생긴 이름(core/node_quality)


class GraphEdge(BaseModel):
    source: UUID
    target: UUID
    predicate: str
    cross_cluster: bool = False   # 다른 노드군을 잇는 연결 — 연하게 점선으로 그린다
    confidence: float = 1.0       # LLM 관계 확신도(2026-10-07 추가)
    support: int = 0              # 양 끝 개념이 같은 원자문서에 함께 나온 횟수(원문 근거 강도)
    tier: str | None = None       # strict(골격 관계) | relaxed(넓게 보기 보조) | None(이전 파이프라인)


class GraphClusterOut(BaseModel):
    community: int
    label: str      # 배경 워터마크 라벨. 원문 목차 제목(LLM 없음 — 환각 불가)
    size: int


class GraphSourceOut(BaseModel):
    id: UUID
    filename: str


class GraphResponse(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    categories: list[str] = []            # 대분류 필터 목록(노드 수 내림차순)
    sources: list[GraphSourceOut] = []    # 문서 필터 목록
    # --- 추가 필드 (샘플링 없이는 2,000노드 임계를 못 지킨다) ---
    clusters: list[GraphClusterOut] = []
    total_nodes: int = 0          # 샘플링 전 전체 엔티티 수
    sampled: bool = False         # True면 PageRank 상위 budget개만 내려왔다(고립 노드는 항상 포함)
    budget: int = 0
    computed_at: datetime | None = None   # node_metrics 배치 캐시 시각 — UI가 "N분 전 기준" 표시


class GraphNeighborOut(BaseModel):
    id: UUID
    name: str
    state: NodeStateLiteral
    fragility: float | None = None
    cross_cluster: bool = False
    weaker_than_self: bool = False   # 선행 개념이 이 노드보다 더 취약하다 — 인스펙터 경고


class GraphAtomicRef(BaseModel):
    id: UUID
    title: str
    source_id: UUID
    page: int | None = None               # 원문 쪽(1-기준)
    anchor_text: str | None = None


class GraphNodeDetailOut(BaseModel):
    id: UUID
    name: str
    community: int
    cluster_label: str
    state: NodeStateLiteral
    fragility: float | None = None
    card_count: int
    due_card_count: int
    # 측정값(2026-10-25) — 이 개념 카드의 실제 복습 기록: 푼 횟수와 맞힌 횟수(평가 '좋음'·'쉬움'). 예측(회상 확률) 대신 화면에 보인다
    reviews_total: int = 0
    reviews_correct: int = 0
    pagerank: float
    degree: int
    prerequisites: list[GraphNeighborOut] = []   # 이 개념이 REQUIRES하는 것 (먼저 알아야 함)
    dependents: list[GraphNeighborOut] = []      # 이 개념을 REQUIRES하는 것
    parents: list[GraphNeighborOut] = []         # PART_OF 상위
    children: list[GraphNeighborOut] = []        # PART_OF 하위
    related: list[GraphNeighborOut] = []
    contradicts: list[GraphNeighborOut] = []
    # --- 관계 종류 확장 ---
    kinds: list[GraphNeighborOut] = []           # IS_A 상위 분류(이 개념은 ~의 일종)
    instances: list[GraphNeighborOut] = []       # IS_A 하위(~의 종류들)
    next_steps: list[GraphNeighborOut] = []      # SEQUENCE 다음 단계
    prev_steps: list[GraphNeighborOut] = []      # SEQUENCE 이전 단계
    used_for: list[GraphNeighborOut] = []        # USED_FOR 용도(이 개념은 ~에 쓰인다)
    uses: list[GraphNeighborOut] = []            # USED_FOR 역방향(~가 이 개념에 쓰인다)
    atomics: list[GraphAtomicRef] = []
    # --- 2026-10-03 추가 — 핵심 설명: 이 개념을 직접 설명하는 원자문서의 첫 1~2문장(LLM 생성 아님) ---
    explanation: str | None = None
    explanation_kind: str | None = None
    explanation_atomic_id: UUID | None = None
    computed_at: datetime | None = None


# --- 할 일·마일스톤·학습 보조 --------------------------------------------

TaskStatusLiteral = Literal["backlog", "todo", "doing", "done"]
RecurrenceLiteral = Literal["daily", "weekdays", "weekly", "monthly"]
MilestoneKindLiteral = Literal["exam", "deadline", "event", "goal"]


class ChecklistItem(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    done: bool = False


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    notes: str | None = Field(default=None, max_length=20000)
    status: TaskStatusLiteral = "todo"
    priority: int = Field(default=0, ge=0, le=4)
    start_date: _dt.date | None = None
    due_date: _dt.date | None = None
    due_time: _dt.time | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    checklist: list[ChecklistItem] = Field(default_factory=list, max_length=100)
    recurrence: RecurrenceLiteral | None = None
    milestone_id: UUID | None = None
    source_id: UUID | None = None
    entity_id: UUID | None = None
    collection_id: UUID | None = None     # 과목(노트북, 0039) — 비우고 마일스톤을 걸면 그 마일스톤의 과목


class TaskPatch(BaseModel):
    """보낸 필드만 바꾼다(None을 보내면 비운다 — model_fields_set으로 구분). position은 칸반 끌어 옮기기."""
    title: str | None = Field(default=None, min_length=1, max_length=500)
    notes: str | None = Field(default=None, max_length=20000)
    status: TaskStatusLiteral | None = None
    priority: int | None = Field(default=None, ge=0, le=4)
    start_date: _dt.date | None = None
    due_date: _dt.date | None = None
    due_time: _dt.time | None = None
    position: float | None = Field(default=None, allow_inf_nan=False)   # NaN·Infinity는 칸반 순서를 깨뜨린다(코드 리뷰 2026-10-12)
    tags: list[str] | None = Field(default=None, max_length=20)
    checklist: list[ChecklistItem] | None = Field(default=None, max_length=100)
    recurrence: RecurrenceLiteral | None = None
    milestone_id: UUID | None = None
    source_id: UUID | None = None
    collection_id: UUID | None = None
    entity_id: UUID | None = None


class TaskLinkOut(BaseModel):
    id: UUID
    name: str
    state: NodeStateLiteral | None = None   # 개념이면 지금 학습 상태(그래프와 같은 규칙)


class TaskOut(BaseModel):
    id: UUID
    title: str
    notes: str | None = None
    status: TaskStatusLiteral
    priority: int
    start_date: _dt.date | None = None
    due_date: _dt.date | None = None
    due_time: _dt.time | None = None
    position: float
    tags: list[str] = []
    checklist: list[ChecklistItem] = []
    recurrence: RecurrenceLiteral | None = None
    milestone_id: UUID | None = None
    collection_id: UUID | None = None
    source: TaskLinkOut | None = None
    entity: TaskLinkOut | None = None
    completed_at: datetime | None = None
    created_at: datetime
    spawned_id: UUID | None = None   # 반복 할 일을 끝냈을 때 새로 만든 다음 회차(그 응답에서만)
    origin: str = "user"             # user | agent(에이전트 제안을 승인해서 생김)


class PlanOpOut(BaseModel):
    """제안 안의 변경 하나(지금은 할 일 만들기만) — 이름은 화면 표시용으로 풀어서."""
    op: str
    target: str
    title: str
    due_date: _dt.date | None = None
    notes: str | None = None
    source: TaskLinkOut | None = None
    entity: TaskLinkOut | None = None
    milestone: TaskLinkOut | None = None


class PlanSuggestionOut(BaseModel):
    """제안 큐 한 건(0040). status는 사용자 승인·무시로만 바뀐다."""
    id: UUID
    kind: str
    status: str
    ops: list[PlanOpOut]
    reason: dict = {}
    created_at: datetime
    decided_at: datetime | None = None
    task_ids: list[UUID] = []        # 승인으로 만들어진 할 일(applied일 때)


class MilestoneIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    kind: MilestoneKindLiteral = "event"
    date: _dt.date
    notes: str | None = Field(default=None, max_length=20000)
    source_ids: list[UUID] = Field(default_factory=list, max_length=50)
    collection_id: UUID | None = None     # 과목(노트북, 0039)
    start_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")   # 시각이 있는 일정(스터디·동아리)


class MilestonePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    kind: MilestoneKindLiteral | None = None
    date: _dt.date | None = None
    notes: str | None = Field(default=None, max_length=20000)
    source_ids: list[UUID] | None = Field(default=None, max_length=50)
    collection_id: UUID | None = None     # 과목(노트북, 0039)
    start_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")   # 시각이 있는 일정(스터디·동아리)


class MilestoneOut(BaseModel):
    id: UUID
    title: str
    kind: MilestoneKindLiteral
    date: _dt.date
    start_time: str | None = None
    notes: str | None = None
    source_ids: list[UUID] = []
    collection_id: UUID | None = None
    task_total: int = 0
    task_done: int = 0


class ReadinessOut(BaseModel):
    """시험 범위 문서의 카드 준비도 — FSRS 상태를 그대로 센 값(규칙)."""
    milestone_id: UUID
    title: str
    kind: MilestoneKindLiteral
    date: _dt.date
    days_left: int
    total: int
    mature: int
    learning: int
    new: int
    weak: int
    per_day: int | None = None       # 남은 날 동안 하루에 다룰 익숙하지 않은 카드 수(안내용)


class ForecastDayOut(BaseModel):
    date: _dt.date
    count: int


class WeakTopicOut(BaseModel):
    community: int
    label: str
    weak_card_count: int


class LearningAssistOut(BaseModel):
    """할 일 페이지의 학습 보조 — 사용자의 할 일과 섞지 않고 따로 보여준다(복습 일정은 FSRS가 정한다)."""
    today: _dt.date
    due_today: int                   # 지난 것 포함 오늘 복습할 카드
    forecast: list[ForecastDayOut]   # 앞으로 N일 날짜별 복습 카드
    milestones: list[ReadinessOut]   # 다가오는 마일스톤 중 문서가 걸린 것
    weak_topics: list[WeakTopicOut]


# --- 원문 뷰어·문서별 학습 지도 ---------------------------------------------

class ProfileRequest(BaseModel):
    profile: Literal["concept", "procedure", "memorize", "language"]


class DocumentTextOut(BaseModel):
    """PDF가 아닌 문서(docx·txt·md)의 원문 보기 — 파싱한 마크다운 그대로(사용자 본인 문서)."""
    source_id: UUID
    filename: str
    file_type: str
    text: str


class MapConceptOut(BaseModel):
    id: UUID
    name: str
    state: str | None = None              # 학습 상태(그래프 노드와 같은 계산, FSRS 결과 그대로)
    explanation: str | None = None        # 원자문서 첫 1~2문장(LLM 생성 아님)
    explanation_kind: str | None = None   # 그 원자문서의 function_tag(definition 등)
    atomic_id: UUID | None = None         # 설명의 출처 원자문서
    page: int | None = None               # 출처 원문 쪽(1-기준)
    anchor_text: str | None = None
    requires: list[UUID] = []             # 이 문서 안 선수 개념
    children: list[MapConceptOut] = []  # PART_OF
    importance: str | None = None         # 학습 골격: core|support. 골격이 없으면 None
    kind: str | None = None               # 골격 개념 종류(law·method·event…)


class MapGroupOut(BaseModel):
    key: int
    label: str                            # prior=True면 빈 문자열 — 화면이 "먼저 알아둘 개념"으로 번역한다
    prior: bool = False
    concepts: list[MapConceptOut]


class MapTopConceptOut(BaseModel):
    id: UUID
    name: str


class MapExpressionOut(BaseModel):
    """언어 습득형 학습 지도의 표현 하나. text·example은 원문 대조 검증 통과, gloss는 모델이 쓴 뜻(미검증 표시)."""
    text: str
    gloss: str
    kind: str                             # expression | pattern | vocab
    importance: str = "core"
    example: str | None = None
    atomic_id: UUID | None = None
    page: int | None = None
    anchor_text: str | None = None


class MapExpressionUnitOut(BaseModel):
    title: str
    items: list[MapExpressionOut]


class DocumentMapOut(BaseModel):
    source_id: UUID
    filename: str
    file_type: str
    status: str
    page_count: int | None = None
    warning: str | None = None
    concept_count: int
    profile: str | None = None            # 자료 유형
    profile_source: str | None = None
    top_concepts: list[MapTopConceptOut] = []
    groups: list[MapGroupOut] = []
    # 학습 골격 — 반영된 골격이 있을 때만. groups는 골격 주제(가르치는 순서)가 된다
    skeleton: bool = False
    summary: str | None = None            # 이 문서가 가르치는 것 한 문장(문서 언어)
    background: list[str] = []            # 배경 지식 — 노드가 아니다(칩으로만)
    # 라우터가 고른 워크플로: concepts(개념 지도) | expressions(언어 습득형 — 단원별 표현 목록, 그래프 노드 없음)
    mode: str = "concepts"
    workflow: str | None = None           # 자료 유형으로 라우터가 고를 워크플로(아직 처리 전이어도 표시)
    expressions: list[MapExpressionUnitOut] = []


class CurriculumChapterOut(BaseModel):
    """노트북 커리큘럼의 장 하나 = 자료 하나(주차·끌어 정한 순서대로). map은 그 자료의 학습 지도 그대로(단원 → 개념)."""
    week: int | None = None
    map: DocumentMapOut


class NotebookCurriculumOut(BaseModel):
    """노트북 전체 커리큘럼(11-28, 최종 개선 P0-1) — 그래프 대신 처음 보는 화면. 같은 개념이 앞 장에 나왔으면 화면이 '앞에서' 표시."""
    collection_id: UUID
    chapters: list[CurriculumChapterOut] = []


class ConceptReviewEditRequest(BaseModel):
    """개념 검수 한 건. action별로 쓰는 값: rename→name, define→definition(빈 문자열 = 되돌리기), move→topic."""
    action: Literal["rename", "define", "remove", "restore", "move", "confirm", "unconfirm"]
    name: str | None = Field(default=None, max_length=200)
    definition: str | None = Field(default=None, max_length=1000)
    topic: int | None = Field(default=None, ge=0)


class ConceptSuggestionOut(BaseModel):
    """개념 추가 후보(GET /documents/{id}/review/suggestions) — 추가는 POST …/review/concepts로 사람이 누를 때만."""
    name: str
    reason: str                       # "제목에 나옴 · 원자문서 25개에 등장 · 정의 문장 2곳"
    score: float
    atom_count: int
    in_heading: bool
    topic: int                        # 넣을 만한 주제(근거 원자문서가 가장 많이 겹치는 주제)
    topic_title: str
    atomic_id: UUID                   # 대표 근거 원자문서(정의 문장 먼저)
    page: int | None = None           # 1부터


class ConceptReviewAddRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    definition: str | None = Field(default=None, max_length=1000)
    topic: int = Field(ge=0)


class ReviewConceptOut(BaseModel):
    cid: str
    name: str
    original_name: str | None = None      # 이름을 고쳤으면 원래 이름
    definition: str | None = None         # 지도에 보이는 설명(사용자 > 검증된 모델 정의 > 근거 원자문서 첫 문장)
    definition_source: str = "none"       # user | model | atom | none
    kind: str | None = None
    importance: str | None = None
    origin: str = "auto"                  # auto | user
    removed: bool = False
    confirmed: bool = False
    changes: list[str] = []               # added | removed | renamed | edited | moved — 비면 그대로 둔 것
    entity_id: UUID | None = None
    page: int | None = None


class ReviewTopicOut(BaseModel):
    index: int
    title: str
    concepts: list[ReviewConceptOut]


class ReviewStatsOut(BaseModel):
    total_auto: int
    kept: int
    renamed: int
    edited: int
    moved: int
    removed: int
    added: int
    confirmed: int
    reviewed: int
    adoption: float | None = None         # 자동 추출 채택률 = kept / total_auto(성공 기준)


class ConceptReviewOut(BaseModel):
    source_id: UUID
    reviewed_at: datetime | None = None
    topics: list[ReviewTopicOut]
    stats: ReviewStatsOut


class ConceptReviewLogOut(BaseModel):
    id: UUID
    cid: str
    action: str
    before: dict
    after: dict
    created_at: datetime


AssistantResponse.model_rebuild()  # proposals → PlanSuggestionOut(아래에 정의)
AssistantRunDetailOut.model_rebuild()


# --- 노트북 수업 화면(alembic 0024) — 녹음·전사·원문 위 필기·쪽 메모 ---------------------------------------
class RecordingIn(BaseModel):
    collection_id: UUID
    source_id: UUID | None = None
    title: str = Field(default="", max_length=200)


class SegmentOut(BaseModel):
    id: UUID
    seq: int
    t_start_ms: int
    t_end_ms: int
    text: str
    page: int | None = None
    source_id: UUID | None = None      # 이 조각이 가리키는 자료(0031)
    page_by: str | None = None         # speech(말로 찾은 쪽) · view(보던 쪽)
    lang: str | None = None            # ko · en · mixed — 글자 비율(core/stt.segment_lang, 12-03)


class SegmentTranslateOut(BaseModel):
    seq: int
    text: str                          # 한국어 번역(누를 때만, 저장하지 않음)


class TranslateGen(BaseModel):
    """LLM 구조화 출력 — 강의 전사 조각의 한국어 번역."""
    ko: str


class RecordingOut(BaseModel):
    id: UUID
    collection_id: UUID | None
    source_id: UUID | None
    title: str
    status: str
    duration_ms: int
    started_at: datetime
    ended_at: datetime | None = None
    segment_count: int = 0
    segments: list[SegmentOut] = []
    course_info_at: datetime | None = None   # 수업 정보를 뽑은 때(비면 아직 — 다시 뽑기)


class RecordingStopIn(BaseModel):
    duration_ms: int = Field(ge=0)


class InkIn(BaseModel):
    # 획 = {"tool": "pen"|"highlighter", "color": "#…", "size": n, "points": [[x, y, pressure], …]} — 좌표는 쪽 크기 기준 0~1
    strokes: list[dict] = Field(default_factory=list, max_length=4000)


class InkOut(BaseModel):
    page: int
    strokes: list[dict] = []


class PageNoteIn(BaseModel):
    source_id: UUID
    page: int = Field(ge=1)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    text: str = Field(min_length=1, max_length=2000)


class PageNotePatch(BaseModel):
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    text: str | None = Field(default=None, min_length=1, max_length=2000)


class PageNoteOut(BaseModel):
    id: UUID
    source_id: UUID
    page: int
    x: float
    y: float
    text: str
    kind: str                         # user | agent
    recording_id: UUID | None = None
    t_ms: int | None = None
    quote: str | None = None          # 도우미 메모가 근거로 삼은 녹음 말(저장하지 않음) — 화면이 이 말과 겹치는 슬라이드 줄 옆에 붙인다
    anchor: str | None = None         # 도우미 메모가 가리킨 슬라이드 줄(저장하지 않음, 슬라이드에 있는 것만) — quote보다 먼저 쓴다


class NoteSuggestIn(BaseModel):
    source_id: UUID
    page: int = Field(ge=1)
    upto_seq: int | None = None       # 이 조각까지만 본다(가져온 전사를 실시간처럼 재생할 때 — 그 순간까지 들린 말)
    cue_seq: int | None = None        # 자동 메모: 강조 단서가 들린 조각(그 말을 짚어 메모한다)


class TranscriptImportIn(BaseModel):
    """강의 전사 가져오기(재생용) — [mm:ss]·SRT·VTT·문단 글. '(p.12)'·'[p12]'가 나오면 그 뒤 조각의 쪽."""
    collection_id: UUID
    source_id: UUID | None = None
    title: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=400_000)


class LectureNoteOut(BaseModel):
    """녹음 최근 내용 → 지금 보는 쪽에 붙일 메모(LLM 구조화 출력). quote = 녹음에서 그대로 가져온 말."""
    note: str
    quote: str = ""
    anchor: str = ""                  # 메모가 가리키는 지금 쪽 슬라이드 줄(그대로) — 화면이 그 줄 옆에 붙인다. 없으면 빈칸


class DocumentWeekIn(BaseModel):
    week: int | None = Field(default=None, ge=1, le=52)


# --- 스튜디오 퀴즈(alembic 0025) — 누르면 만든다, FSRS 카드와 따로 -------------------------------------------------


class ExplainSentenceGen(BaseModel):
    """LLM 구조화 출력 — 쉬운 설명 한 문장. kind를 먼저 정한다(자료가 말하는 것 doc = [S#] 필수 / 자료 밖 일반 설명 general = 번호 없음)."""
    kind: Literal["doc", "general"]
    refs: list[int] = []
    text: str


class ConceptExplainGen(BaseModel):
    sentences: list[ExplainSentenceGen]


class ConceptCardGen(BaseModel):
    """LLM 구조화 출력 — 개념 하나를 묻는 카드 한 장(DECISIONS 0054). ref = 답의 근거 E번호(먼저 고른다)."""
    type: CardType
    ref: int
    question: str
    answer: str
    distractors: list[str] | None = None
    translation: CardTranslationOut | None = None   # 요청했을 때만(원문 언어 ≠ 표시 언어)


class ConceptCardsGen(BaseModel):
    cards: list[ConceptCardGen]


class ExplainSentenceOut(BaseModel):
    kind: str                                  # doc | general
    text: str
    atomic_id: UUID | None = None              # doc 문장의 첫 근거(원문 쪽으로)
    source_id: UUID | None = None
    page: int | None = None


class ConceptExplainOut(BaseModel):
    entity_id: UUID
    lang: str
    sentences: list[ExplainSentenceOut]
    created_at: datetime


class QuizGenItem(BaseModel):
    """LLM 구조화 출력 — 풀이(explanation)를 먼저 써서 정답을 확정한 뒤 문제·보기를 쓴다.
    rationales = 보기마다 왜 맞고 왜 틀린지(choices와 같은 순서, 0041) · hint = 풀기 전에 볼 실마리(정답을 말하지 않는다)."""
    explanation: str
    question: str
    choices: list[str]
    answer_index: int
    rationales: list[str] = []
    hint: str = ""
    ref: str


class QuizGenOut(BaseModel):
    items: list[QuizGenItem]


class ExamStyleGen(BaseModel):
    """LLM 구조화 출력 — 족보·출제 경향 메모에서 읽은 시험 스타일(P0-3). 비율은 %(합 100), 없는 유형은 0."""
    mcq: int = Field(ge=0, le=100)
    short: int = Field(ge=0, le=100)
    essay: int = Field(ge=0, le=100)
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    tips: list[str] = []          # 출제 스타일 특징(문장, 최대 4) — 문제를 만들 때 그대로 지시로 쓴다
    emphasis: list[str] = []      # 자주 나온 주제 낱말(최대 6) — 그 내용의 원문 조각을 먼저 고른다


class MockItemGen(BaseModel):
    """LLM 구조화 출력 — 모의고사 문항 하나. 풀이(explanation)를 먼저 써서 정답을 확정한다."""
    explanation: str
    kind: Literal["mcq", "short", "essay"]
    question: str
    choices: list[str] = []       # mcq만 4개
    answer_index: int = -1        # mcq만
    answer: str = ""              # short = 정답 낱말·짧은 구, essay = 모범답안
    accept: list[str] = []        # short — 함께 인정할 표기(영문·약어 등)
    rubric: list[str] = []        # essay — 채점 기준 2~5개
    ref: str


class MockGenOut(BaseModel):
    items: list[MockItemGen]


class MockExamItemOut(BaseModel):
    id: UUID
    kind: str
    question: str
    choices: list[str] = []
    answer_index: int | None = None
    answer: str = ""
    accept: list[str] = []
    rubric: list[str] = []
    explanation: str = ""
    source_id: UUID | None = None
    page: int | None = None
    entity_ids: list[UUID] = []   # 이 문항의 근거 원자문서가 다루는 개념 — 틀리면 그 개념 카드로 복습


class MockExamOut(BaseModel):
    id: UUID
    collection_id: UUID | None
    title: str
    style: dict
    hint: str | None = None
    from_past: bool = False
    time_limit_min: int | None = None
    created_at: datetime
    n: int
    attempts: int = 0
    last_score: float | None = None
    items: list[MockExamItemOut] | None = None


class MockAnswerIn(BaseModel):
    item_id: UUID
    choice: int | None = None                       # mcq — -1 = 모르겠음
    text: str | None = Field(default=None, max_length=4000)   # short·essay
    self_score: float | None = Field(default=None, ge=0, le=1)   # 스스로 채점(서술형 기준 충족 비율, 단답 '맞게 봄')


class MockAttemptIn(BaseModel):
    answers: list[MockAnswerIn] = Field(min_length=1, max_length=60)


class MockAnswerResult(BaseModel):
    item_id: UUID
    score: float                  # 0~1
    auto: bool                    # 코드가 채점했나(객관식·단답 일치) — 아니면 스스로 채점


class MockAttemptOut(BaseModel):
    score: float
    total: int
    results: list[MockAnswerResult]


class ClassSlotIn(BaseModel):
    collection_id: UUID
    weekday: int = Field(ge=0, le=6)          # 0 = 월요일
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    location: str | None = Field(default=None, max_length=100)
    professor: str | None = Field(default=None, max_length=100)


class ClassSlotOut(BaseModel):
    id: UUID
    collection_id: UUID
    weekday: int
    start: str
    end: str
    location: str | None = None
    professor: str | None = None


class ClassTimeIn(BaseModel):
    weekday: int = Field(ge=0, le=6)
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    location: str | None = Field(default=None, max_length=100)


class CourseIn(BaseModel):
    """에브리타임식 수업 하나(0039) — 노트북 하나 + 요일·시각 여러 칸. collection_id가 없으면 name으로 노트북을 새로 만든다."""
    collection_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=80)    # 노트북 이름과 같은 상한
    professor: str | None = Field(default=None, max_length=100)
    times: list[ClassTimeIn] = Field(min_length=1, max_length=14)


StudioDocKind = Literal["guide", "briefing", "infographic", "audio", "video", "slides"]


class StudioLineGen(BaseModel):
    """LLM 구조화 출력 — 한 줄. refs = 근거 조각 번호(S1…). label = 용어·질문 같은 머리말, speaker = 오디오 진행자(A|B)."""
    text: str
    refs: list[str] = []
    label: str | None = None
    speaker: str | None = None


class StudioSectionGen(BaseModel):
    heading: str
    lines: list[StudioLineGen]


class StudioGen(BaseModel):
    title: str
    sections: list[StudioSectionGen]


class SlidePointGen(BaseModel):
    """슬라이드 글머리 하나(11-30). label = 비교 대상 이름(compare)·큰 숫자/핵심어(stat)."""
    text: str
    refs: list[str] = []
    label: str | None = None


class SlideGen(BaseModel):
    layout: str                   # bullets | flow | compare | stat
    heading: str
    icon: str = ""
    points: list[SlidePointGen]
    narration: str = ""           # 영상 내레이션(구어체 2~4문장)
    narration_refs: list[str] = []


class DeckGen(BaseModel):
    title: str
    slides: list[SlideGen]


class StudioDocIn(BaseModel):
    collection_id: UUID
    kind: StudioDocKind


class StudioLineOut(BaseModel):
    text: str
    label: str | None = None
    speaker: str | None = None
    source_id: UUID | None = None
    page: int | None = None


class StudioSectionOut(BaseModel):
    heading: str
    lines: list[StudioLineOut]


class StudioDocOut(BaseModel):
    id: UUID
    collection_id: UUID
    kind: str
    title: str
    created_at: datetime
    dropped: int = 0              # 인용 검증에서 빠진 문장 수(측정, 숨기지 않는다)
    sections: list[StudioSectionOut] | None = None
    audio_seconds: float | None = None     # 합성한 mp3 길이(오디오 개요, 11-30) — 없으면 화면이 브라우저 음성으로
    audio_starts: list[float] | None = None   # 대사 줄마다(영상은 장마다) 시작 초
    slide_count: int | None = None         # 슬라이드·영상 — 장 수(그림은 GET /studio/{id}/slides/{n})
    slides: list[dict] | None = None       # 장 구성(배치·제목·글머리·내레이션)
    assets: list[str] = []                 # 내려받기 파일: deck.pdf · deck.pptx · video.mp4


class AdminUsersOut(BaseModel):
    total: int
    new_7d: int
    active_7d: int
    with_access: int


class AdminCodesOut(BaseModel):
    issued: int
    used: int
    revoked: int


class AdminCostRow(BaseModel):
    key: str
    usd: float
    calls: int


class AdminDayOut(BaseModel):
    day: date
    usd: float


class AdminFailureOut(BaseModel):
    at: datetime
    agent: str
    purpose: str
    error: str


class AdminOverviewOut(BaseModel):
    """관리 화면(-8, 읽기 전용). 이메일은 가린다(앞 2자 + 도메인). 문서 이름·질문 글은 보이지 않는다."""
    generated_at: datetime
    environment: str
    llm_provider: str
    models: dict[str, str]
    users: AdminUsersOut
    codes: AdminCodesOut
    cost_today: float
    cost_7d: float
    cost_30d: float
    daily_cap: float
    by_agent_today: list[AdminCostRow]
    days: list[AdminDayOut]
    top_users_7d: list[AdminCostRow]
    llm_failed_24h: int
    runs_failed_24h: int
    docs_failed_7d: int
    recent_failures: list[AdminFailureOut]


class QuizIn(BaseModel):
    collection_id: UUID
    n: int = Field(10, ge=3, le=30)
    focus: Literal["all", "weak"] = "all"


class QuizItemOut(BaseModel):
    id: UUID
    question: str
    choices: list[str]
    answer_index: int
    explanation: str
    rationales: list[str] = []       # 보기마다 맞고 틀린 이유(0041) — 예전 문항은 빈 목록
    hint: str | None = None
    source_id: UUID
    page: int | None = None          # 1-기준 원문 쪽(PDF만)
    reused: bool = False


class QuizOut(BaseModel):
    id: UUID
    collection_id: UUID | None
    title: str
    focus: str
    created_at: datetime
    n: int
    reused: int = 0                  # 지난 퀴즈에서 다시 쓴 문항 수(생성 비용 0)
    last_correct: int | None = None
    last_total: int | None = None
    attempts: int = 0
    items: list[QuizItemOut] = Field(default_factory=list)


class QuizAnswerIn(BaseModel):
    item_id: UUID
    choice: int = Field(ge=-1)       # -1 = 모르겠음


class QuizAttemptIn(BaseModel):
    answers: list[QuizAnswerIn] = Field(min_length=1)


class QuizAttemptOut(BaseModel):
    correct: int
    total: int


class UsageLimitsOut(BaseModel):
    """사용량 한도 — 5시간 창 + 주 한도. 화면에는 %와 초기화 시각만."""
    enabled: bool
    window_pct: float
    window_resets_at: datetime | None
    week_pct: float
    week_resets_at: datetime | None
    blocked: bool
    unit_pct: dict[str, float] = Field(default_factory=dict)   # 작업 1단위가 5시간 창의 몇 %인지(예: quiz_item)
    window_usd: float = 0.0          # 창 한도(문서 처리 확인 창이 '이 자료 ≈ 5시간 사용량의 n%'를 셈)
    judge_questions_used: int = 0    # 이번 5시간 창에서 판단 모델로 답한 질문 수
    judge_questions_cap: int = 0     # 그 상한(0 = 상한 없음) — 넘으면 가벼운 모델로 답한다


# --- 수업 정보(alembic 0026) — 과제·시험·공지·팁·일정 변경, 개념 설명과 따로 -----------------------------------


class CourseItemDraft(BaseModel):
    """LLM 구조화 출력 — 전사 조각에서 뽑은 수업 운영 정보 하나."""
    kind: Literal["assignment", "exam", "notice", "tip", "schedule"]
    title: str
    detail: str
    quote: str
    seg: int
    due: str = ""
    same_as: str = ""


class CourseItemsOut(BaseModel):
    items: list[CourseItemDraft]


class CourseMentionOut(BaseModel):
    """수업 정보가 언급된 한 번 — 녹음의 그 시각·그때 보던 쪽. 2026-11-17 전에 고쳐진 항목의 옛 언급은 녹음 위치가 없다"""
    recording_id: UUID | None = None
    t_ms: int | None = None
    page: int | None = None
    said_on: _dt.date | None = None
    quote: str = ""


class CourseItemOut(BaseModel):
    id: UUID
    collection_id: UUID
    kind: str
    title: str
    detail: str
    due_text: str | None = None
    due_date: _dt.date | None = None
    quote: str
    origin: str
    recording_id: UUID | None = None
    t_ms: int | None = None
    page: int | None = None
    said_on: _dt.date | None = None
    updates: int = 0                 # 같은 항목이 다시 언급돼 고쳐진 횟수(history 길이)
    mentions: list[CourseMentionOut] = []   # 언급된 때마다(오래된 것부터, 마지막 = 지금 내용의 근거)
