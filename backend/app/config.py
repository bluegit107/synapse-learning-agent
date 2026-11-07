"""설정. 비밀값은 코드에 두지 않는다.

추론(LLM·임베딩·재랭킹)은 OpenRouter 매니지드 단일 경로다.
`ollama_base_url`/`llamacpp_base_url`은 지우지 않고 남겨둔다 — 나중에 원가 절감이 필요해지면
`EMBEDDING_PROVIDER=ollama`/`RERANK_PROVIDER=llamacpp`로 설정만 바꿔 되돌릴 수 있게.
"""
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode

# 저장소 루트의 .env를 절대경로로 고정한다. cwd 상대경로("./.env")로 두면
# `cd backend && alembic/uvicorn ...`(Makefile 전체 규칙)처럼 backend/에서 실행할 때
# 루트 .env를 못 찾고 조용히 기본값(dev-only-insecure-secret 등)으로 기동한다.
_REPO_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # --- 저장소 ---
    database_url: str = "postgresql+psycopg://synapse:synapse@localhost:5432/synapse"
    storage_dir: str = "./storage"

    # --- 인증 ---
    # 개발 기본값. 운영에서 이 값이 그대로면 기동을 거부한다(main.py 참조).
    jwt_secret: str = "dev-only-insecure-secret-change-me"
    environment: str = "development"

    # --- CORS ---
    # httpOnly 쿠키를 크로스오리진으로 주고받으려면 명시적 origin 목록이 필요하다(와일드카드 불가).
    # 콤마구분 문자열로도 넣을 수 있다(다중 머신 개발 구성, "다중 머신 개발 구성" 절 참조):
    # CORS_ORIGINS=http://localhost:3001,http://192.168.0.5:3001
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3001"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, v):
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    # --- LLM: OpenRouter 매니지드 단일 경로 ---
    # BYOK는 노출하지 않는다 — 사용자는 자신의 키를 넣지 않는다.
    # mock/ollama_local은 여전히 존재하지만 개발자 전용 도구다: mock은 키 없이 파이프라인 배선만
    # 검증하고, ollama_local은 완전 로컬 실험용으로 남겨둔(비권장) 확장점이다(대체됨).
    llm_provider: str = "openrouter"   # openrouter(기본) | mock(배선 검증) | ollama_local(개발자 전용 실험)
    openrouter_api_key: str = ""
    openrouter_referer: str = ""
    openrouter_title: str = "Synapse"
    local_llm_model: str = "gemma4:e2b"                # llm_provider=ollama_local일 때만 사용
    # --- LLM 역할 — 코드는 모델 이름이 아니라 역할로 고른다(agents/_shared.default_llm_provider) ---
    #   judge   판단 단계: 도구 선택·답 작성·문서 프로필·개념 지도·관계 — 상위 모델
    #   bulk    대량 단계: 분해·카드처럼 양이 많고 판단이 단순한 작업 — 저가 모델
    #   vision  이미지 입력: 쪽 전사·그림 설명 — 멀티모달 모델
    # 옛 환경 변수 이름(LLM_MODEL·LLM_MODEL_CHEAP·LLM_BASE_URL_PRIMARY·LLM_BASE_URL_CHEAP)도 그대로 받는다.
    llm_model_judge: str = Field("anthropic/claude-sonnet-4.5", validation_alias=AliasChoices("llm_model_judge", "llm_model"))
    llm_model_bulk: str = Field("google/gemini-2.5-flash", validation_alias=AliasChoices("llm_model_bulk", "llm_model_cheap"))
    llm_model_vision: str = "google/gemini-2.5-flash"
    # 온프레미스: 값이 있으면 그 역할은 이 OpenAI 호환 로컬 서버(…/v1)로 간다. 모델 이름은 위 칸에 그 서버의 이름을.
    #   예) LLM_BASE_URL_BULK=http://192.168.0.20:11434/v1  LLM_MODEL_BULK=qwen3:30b-a3b   (Ollama)
    # 비우면 OpenRouter. 역할마다 섞을 수 있다(대량만 로컬, 판단은 OpenRouter 등).
    llm_base_url_judge: str = Field("", validation_alias=AliasChoices("llm_base_url_judge", "llm_base_url_primary"))
    llm_base_url_bulk: str = Field("", validation_alias=AliasChoices("llm_base_url_bulk", "llm_base_url_cheap"))
    llm_base_url_vision: str = ""
    # OpenRouter 경로의 역할별 사고 강도(none|low|medium|high, 비우면 공급자 기본값). 사고 토큰은 출력 단가로 과금된다.
    # 대량·이미지 역할은 명시적으로 끈다 — 공급자 기본값이 바뀌어도 비용이 갑자기 늘지 않게(0.7, 2026-10-25:
    # 기존 기록상 gemini-2.5-flash는 사고 없이 돌았다). 판단 역할은 공급자 기본값 — 켤지는 문서 처리 v2·답변 개편에서 실측 후.
    # 로컬 서버(LLM_BASE_URL_*)로 가는 역할은 local_reasoning_effort를 쓴다.
    llm_reasoning_judge: str = ""
    llm_reasoning_bulk: str = "none"
    llm_reasoning_vision: str = "none"
    # 쪽 비전 전사: 쪽 진단이 고른 쪽만 렌더링해 vision 역할로 다시 읽는다. 끄면 추출 글자 그대로
    vision_transcribe: bool = True
    local_api_key: str = "local"                       # 로컬 서버는 키를 보지 않지만 형식상 보낸다
    # 로컬 사고(thinking) 모델의 추론 강도 — 비우면 서버 기본값, "none"이면 사고를 끈다(Ollama /v1의 reasoning_effort).
    # 2026-10-09 실측: qwen3.5:9b 한 문장 정의가 사고 켬 37.9s(2,578토큰) → none 1.2s(53토큰)
    local_reasoning_effort: str = ""
    # 학습 골격을 처리 파이프라인에 넣는다 — 켜면 공출현 관계 판정을 건너뛰고 카드 뒤에 S1 추출·반영.
    # 골격 단계가 실패하면 R2로 되돌아간다. mock 모드·가짜 LLM에서는 쓰지 않는다
    skeleton_stage: bool = True

    # --- 임베딩·재랭킹: OpenRouter 매니지드 단일 경로 ---
    embedding_provider: str = "openrouter"         # openrouter(기본) | local(OpenAI 호환 로컬 서버) | ollama
    embedding_model: str = "bge-m3"
    embedding_base_url: str = ""                   # embedding_provider=local일 때 …/v1 (예: http://192.168.0.20:11434/v1)

    rerank_provider: str = "openrouter"            # openrouter(기본) | llamacpp(향후 원가 절감용) | none
    rerank_model: str = "cohere/rerank-v3.5"       # OpenRouter는 BGE 계열 리랭커를 서빙하지 않는다

    # --- 웹 검색·OCR 포트. 실제 공급자 구현은 각 단계에서 고른다(웹 검색: 4단계, OCR: 2단계) ---
    web_search_provider: str = "none"              # none(끔) | mock | openrouter(같은 키, Exa — 외부 전송)
    web_search_model: str = ""                     # openrouter 검색을 부르는 모델(비우면 bulk 모델) — 답 글은 버리고 출처만 쓴다
    ocr_provider: str = "none"                     # none(끔) | mock
    # 수업 녹음 전사(core/stt): none | mock | openrouter(같은 키로 Whisper — 외부 전송, 동의 필요)
    stt_provider: str = "none"
    # 실측(2026-10-31, 3분·4모델): whisper는 언어를 ko로 고정하면 영어 말을 번역·혼합하고 '감사합니다'를 지어냈다.
    # gpt-4o-mini-transcribe가 가장 깨끗하고 빠르고(p50 1.05s) 싸다($0.0045/시간). 언어는 고정하지 않는다(자동)
    stt_model: str = "openai/gpt-4o-mini-transcribe"
    # 개발용(실측): 녹음 조각 오디오를 storage/recordings/<녹음>/에 남긴다 — 같은 조각으로 STT 모델을 비교(devtools/stt_eval.py).
    # 실서비스에서는 끈다(수업 음성 원본 보관은 동의·보존 정책이 정해진 뒤)
    stt_keep_audio: bool = False

    # 아래 둘은 embedding_provider=ollama / rerank_provider=llamacpp로 되돌릴 때만 쓰인다.
    # 지금(기본 openrouter 경로)은 미사용 — 필드를 지우지 않는 이유는 원가 절감 재검토 시
    # 이 프롬프트를 다시 쓸 필요 없이 설정만 바꾸면 되게 하기 위함이다.
    ollama_base_url: str = "http://localhost:11434"
    llamacpp_base_url: str = "http://localhost:8081"

    # --- 테스트용 전면 mock 스위치 ---
    # MOCK_MODE=1이면 OpenRouter 키를 비우고 LLM·임베딩·재랭킹을 전부 네트워크 없는 mock으로 바꾼다.
    # .env에 실제 키가 있어도 무시된다 — 브라우저 E2E 테스트가 과금 호출을 하지 않는다는 보장.
    mock_mode: bool = False

    # 기동 시 pending/indexing 문서를 다시 처리 큐에 넣는다(단일 프로세스 배포 전제, agents/pipeline.resume_unfinished)
    resume_jobs_on_startup: bool = True

    # --- 외부 인증 — 비밀번호를 우리가 보관하지 않도록 Google OIDC에 신원 확인을 맡긴다 ---
    # Google Cloud 콘솔 → API 및 서비스 → 사용자 인증 정보 → OAuth 클라이언트 ID(웹 애플리케이션)에서 발급.
    # 승인된 리디렉션 URI에 google_redirect_uri를 그대로 등록해야 한다. 둘 다 비어 있으면 구글 로그인 버튼이 숨는다.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/auth/google/callback"
    # 로그인 뒤 돌아갈 프론트 주소(브라우저 기준). 구글 콜백은 백엔드가 받고, 끝나면 여기로 보낸다
    frontend_url: str = "http://localhost:3001"
    # 이메일+비밀번호 로그인: auto = 개발 환경(ENVIRONMENT=development)에서만 켠다(테스트 계정·스크립트용),
    # 운영에서는 꺼서 외부 인증만 받는다. on/off로 강제할 수 있다.
    password_auth: str = "auto"
    # 새 회원가입 허용. 공개 시연(임시 터널)에서는 끈다 — 이미 있는 계정만 로그인(사용자 피드백: "내 계정 하나만")
    registration_open: bool = True
    # 공개 시연(임시 터널, dev-up.sh PUBLIC=1): API 문서(/docs·/openapi.json)를 닫고, 자리표시자 JWT 시크릿이면 기동을 막는다.
    # 개발 모드(ENVIRONMENT=development)라도 바깥에 열리는 순간은 운영과 같은 최소 방어가 필요하다(코드 리뷰 2026-10-12)
    public_demo: bool = False

    def password_auth_enabled(self) -> bool:
        if self.password_auth in ("on", "off"):
            return self.password_auth == "on"
        return self.environment == "development"

    def google_auth_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    # --- 제3자 전송 동의 — 동의 문구가 바뀌면 이 버전을 올린다. 사용자는 새 버전에 다시 동의해야 한다 ---
    consent_version: str = "2026-09-27"

    # --- 구조 우선 + 승격 게이트 ---
    # 핵심 개념 승격 임계치: 이 수 이상의 원자문서에 나오는 후보(또는 제목·목차에 나오는 후보, 수동 지정)만 개념 노드가 된다.
    # 기본 5 = 2026-09-25 실측 코퍼스의 9%(192개) 기준. 문서별로 확인 단계에서 바꿀 수 있다.
    promotion_threshold: int = 5
    # 문서당 하드 비용 상한(USD, 추정 기준). 넘을 것 같으면 승격 임계치를 자동으로 올리고, 그래도 넘으면 재확인을 받는다.
    ingest_cost_cap_usd: float | None = 1.0
    # 구조 파싱 직후(과금 전) 추정 비용을 보여주고 사용자 확인을 받는다. 끄면 경고·상한 초과일 때만 멈춘다.
    ingest_require_confirmation: bool = True
    # 원자문서 만들기: spans = 원문 구간 그대로(LLM 없음), llm = 청크마다 LLM이 다시 씀(v1 방식).
    # 개념은 ④ 맵-리듀스가 원문 전문을 읽고 뽑으므로 분해 단계 LLM이 필요 없다(2026-10-28부터 기본 spans).
    ingest_atomize: Literal["llm", "spans"] = "spans"
    # 개념 지도: map = 절마다 원문 + 기존 개념 목록 → 리듀스 1회(judge), single = 예전 S1(원자문서 앞부분을 한 번에)
    ingest_concepts: Literal["single", "map"] = "map"
    # 문서 프로필: judge 역할 1회. 끄면 프롬프트에 프로필 블록이 없다(예전과 같다)
    ingest_doc_profile: bool = True
    # 카드 표시용 번역 언어. 원자문서 언어가 이것과 다를 때만 번역을 함께 받는다. 빈 값이면 번역 안 함.
    card_translation_lang: str = "ko"
    # 교차 언어 인용 검증: "check"(기본 — 교차 언어 문장에도 ENTAILMENT 적용) |
    # "grounding_only"(문장·인용 문서 언어가 확실히 다르면 ENTAILMENT 생략, GROUNDING만).
    # 2026-09-26 구현. 사람 판정(eval/review/citation_review_v1.md) 전에는 기본값을 바꾸지 않는다 —
    # 교차 언어 문장이 답변의 약 55%라 켜면 그만큼이 내용 검사 없이 나간다.
    cross_lingual_entailment: str = "check"
    # 학습 도우미 질문 1건 상한. deadline 비우면 클라우드 60초 · 로컬 서버(LLM_BASE_URL_JUDGE·ollama) 240초.
    # 수집(도구 걸음)은 그 65%까지, 나머지는 답 작성 1회 몫. 호출 수 상한은 걸음·작성·대체 호출을 센다(임베딩 제외)
    assistant_deadline_s: float | None = None
    assistant_max_llm_calls: int = 8
    # 도구를 고르는 걸음의 모델 역할(bulk|judge — 옛 값 cheap|primary도 받는다). 답 작성은 항상 judge. '작은 모델 라우팅'
    # 실측(2026-10-14): gemini-2.5-flash 걸음은 중앙값 2~3초지만 9번 중 3번 12~25초로 튀었다(OpenRouter 대기) → 기본 judge.
    assistant_step_role: str = "judge"
    # 녹음을 마치거나 전사를 가져오면 수업 정보(과제·시험·공지·팁)를 뒤에서 한 번 뽑는다(bulk, alembic 0026)
    course_info_auto: bool = True
    # 사용량 한도 — 5시간 창 + 주 한도(USD, llm_calls 비용 합). 창 ≈ 100쪽 문서 1개 + 퀴즈 30문항 × 3세트.
    # 2026-11-01 실측으로 다시 맞춤: 117쪽 처리 = $0.52(어림 $0.31의 1.7배) → 창 $0.5면 문서 2개로 바로 막혔다. 창 $1.0·주 $4.0
    usage_limits: bool = True
    usage_window_usd: float = 1.0
    usage_week_usd: float = 4.0
    # 모델 단가 덮어쓰기(JSON: {"model": [입력, 출력] USD/1M 토큰}). 비우면 core/cost.DEFAULT_PRICES
    llm_prices_json: str = ""

    def llm_prices(self) -> dict[str, tuple[float, float]]:
        import json

        from app.core.cost import DEFAULT_PRICES

        prices = dict(DEFAULT_PRICES)
        # 로컬 서버로 가는 역할의 모델은 호출 비용 0 — 단가표에 없으면 비싸게(FALLBACK) 잡혀 추정·상한이 틀어진다
        for model, base in ((self.llm_model_judge, self.llm_base_url_judge), (self.llm_model_bulk, self.llm_base_url_bulk),
                            (self.llm_model_vision, self.llm_base_url_vision)):
            if base:
                prices[model] = (0.0, 0.0)
        if self.embedding_provider == "local":
            prices[self.embedding_model] = (0.0, 0.0)
        if self.llm_prices_json:
            prices.update({k: (float(v[0]), float(v[1])) for k, v in json.loads(self.llm_prices_json).items()})
        return prices

    def vision_route(self) -> str | None:
        """쪽 비전 전사가 어디로 가는가 — mock | local | cloud, 못 하면 None(추출 글자 그대로 진행).
        온프레미스(판단·대량만 로컬 주소)인데 vision 주소가 없으면 None이다 — 몰래 외부로 보내지 않는다."""
        if not self.vision_transcribe:
            return None
        if self.mock_mode or self.llm_provider == "mock":
            return "mock"
        if self.llm_base_url_vision or self.llm_provider == "ollama_local":
            return "local"
        if self.llm_provider == "openrouter" and self.openrouter_api_key and not (self.llm_base_url_bulk or self.llm_base_url_judge):
            return "cloud"
        return None

    def ai_processing_local(self) -> bool:
        """모든 AI 역할(LLM 판단·대량, 임베딩, 재랭커, 웹 검색, OCR)이 이 서버가 지정한 로컬 구현으로만 가는가 — 외부 전송 0.
        동의 문구·버전이 이것으로 갈린다: 로컬에서 받은 동의는 외부 전송 설정으로 바뀌면 효력이 없다.
        vision 역할은 쪽 전사가 외부로 갈 때(vision_route() == "cloud")만 외부 전송으로 센다."""
        if self.mock_mode or self.llm_provider == "mock":
            return True
        llm_local = self.llm_provider == "ollama_local" or (bool(self.llm_base_url_bulk) and bool(self.llm_base_url_judge))
        return (llm_local and self.embedding_provider in ("local", "ollama", "mock") and self.rerank_provider in ("none", "llamacpp")
                and self.web_search_provider in ("none", "mock") and self.ocr_provider in ("none", "mock")
                and self.stt_provider in ("none", "mock")
                and self.vision_route() != "cloud")

    def effective_consent_version(self) -> str:
        return f"{self.consent_version}-local" if self.ai_processing_local() else self.consent_version

    @model_validator(mode="after")
    def _apply_mock_mode(self):
        if self.mock_mode:
            self.openrouter_api_key = ""
            self.llm_provider = "mock"
            self.embedding_provider = "mock"
            self.ingest_atomize = "spans"   # mock 분해도 원문 문단을 그대로 썼다 — 같은 결과를 LLM 없이
            self.ingest_concepts = "map"     # mock 규칙 응답이 있는 경로(core/mock_llm) — 골격 단계까지 키 없이 돈다
            self.rerank_provider = "none"
            self.web_search_provider = "mock"
            self.ocr_provider = "mock"
            self.stt_provider = "mock"
        return self

    class Config:
        env_file = _REPO_ROOT_ENV
        extra = "ignore"
        populate_by_name = True   # 별칭이 있는 칸도 Settings(llm_model_judge=…)처럼 이름으로 넣을 수 있게


@lru_cache
def get_settings() -> Settings:
    return Settings()
