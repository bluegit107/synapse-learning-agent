# Synapse — 근거 기반 학습 에이전트

> **English summary** — Synapse turns lecture slides and class recordings into a study notebook.
> It builds a concept map with a learning order, answers questions with **every sentence cited to a source page**
> (outside knowledge and web results are shown in a separate, clearly marked block), schedules spaced repetition with FSRS,
> transcribes lectures live and pins short notes next to the matching slide line, and lets you write on PDFs with a pen.
> Backend: FastAPI · PostgreSQL + pgvector · SQLAlchemy/Alembic. Frontend: Next.js · Tailwind · sigma.js.
> v4.0 adds an exam-centred flow: a notebook curriculum, a day-by-day exam study plan, mock exams (optionally styled after past exams),
> and a studio that generates study guides, briefings, infographics and audio/video overviews — every line checked against its source.
> Models are reached through ports (OpenRouter, local Ollama, or a mock), and every model call is metered against usage limits.

강의자료를 올리면 **학습 지도(개념·학습 순서)**, **문장마다 원문 출처가 붙는 답**, **오늘 복습할 카드**를 한 노트북에서 준다.
수업을 녹음하면 실시간으로 글이 되고, 지금 보는 슬라이드 옆에 짧은 메모가 붙는다.

![노트북 — 원문 위 필기, 녹음 중 실시간 전사(방금 말씀)와 슬라이드 옆 도우미 메모]

| | |
|---|---|
| ![로비] | ![학습 지도와 개념 패널] |
| 로비 — 노트북 · 이어서 하기 · 오늘 복습 · 일정 | 학습 지도 — 개념과 선수 관계, 개념 패널(설명·학습 상태·선행 개념) |
| ![관계망] | ![학습 현황] |
| 관계망 — 노트북 전체 개념의 관계 | 학습 현황 — 커리큘럼(단원·순서·먼저 배울 것) · 복습 기록 |

<sub>화면은 v3(mock 모드, 모델 호출 없음)에서 직접 쓴 예시 자료로 찍었다.</sub>

## 주요 기능
| | |
|---|---|
| **로비** | 시간표로 지금·곧 수업인 노트북을 맨 위에, 시험 D-day와 오늘 할 공부, 노트북 카드, 노트북마다 학습 상태를 그린 작은 거리 애니메이션 |
| **노트북** | 자료(PDF·문서)·녹음·수업 정보를 과목별로 묶는다. 첫 탭은 자료를 주차 순으로 이은 **커리큘럼**, 그 밖에 원문 · 학습 지도 · 학습 현황, 오른쪽은 채팅 · 스튜디오 |
| **시험 대비** | 시험일을 넣으면 남은 날에 단원을 나눈 날짜별 학습 계획(승인하면 할 일) · 모의고사(문항 수·시간 제한·출제 경향 메모·족보 파일은 선택 → 채점 → 틀린 개념 복습) |
| **스튜디오** | 학습 가이드 · 브리핑 · 인포그래픽 · 오디오 개요(두 목소리) · 영상 개요(슬라이드 + 내레이션). 줄마다 원문과 대조해 통과한 것만, 소리는 브라우저 음성 합성 |
| **원문 위 필기** | PDF 위에 펜·형광펜·지우개·쪽 메모(압력 반영 획). 원본 파일은 바꾸지 않고 쪽마다 저장 |
| **수업 녹음** | 떠 있는 녹음 창 · 화면을 옮겨도 계속 녹음 · 15초 조각마다 전사 · 녹음 내용과 가장 가까운 슬라이드 줄 옆에 도우미 메모 · 과제·시험 공지는 '수업 정보'로 따로 뽑음 · 전사를 수업처럼 다시 재생 |
| **근거 있는 답** | 자료 검색·학습 기록·녹음 전사를 도구로 쓰는 에이전트. 답의 문장마다 원문 쪽 번호, 근거와 맞지 않는 문장은 보이기 전에 뺀다 |
| **자료 밖 보충** | 자료에 없는 내용은 지어내지 않고 "자료에는 없습니다" + 따로 표시한 `일반 설명` 또는 `웹`(출처 링크) 칸 |
| **학습 지도** | 개념과 선수 관계를 왼쪽→오른쪽 학습 순서로. 관계망(힘 배치 그래프)으로 바꿔 볼 수 있다 |
| **쉬운 설명** | 개념을 처음 열 때 화면 언어로 풀어 쓴 설명(자료 근거 문장 + 일반 설명), 한 번 만들고 다시 쓴다 |
| **복습** | FSRS 간격 반복 카드 · 누르면 만드는 퀴즈(틀린 문항은 다시 써서 생성 비용 0) · 실제 정답률만 보이는 학습 현황 |
| **일정** | 로비의 주·보드·타임라인·달력 · 시간표 |
| **공부 방식** | 자료를 이해형 · 풀이·절차형 · 암기형 · 언어형으로 판별해 카드 문항과 모의고사 구성을 맞춘다 |
| **운영** | 이용 코드 게이트 · 비용 상한(문서·사용자 5시간/주·서비스 하루) · 읽기 전용 관리 화면 · 계정 직접 삭제 · 이용약관·처리 안내 |

## 설계에서 신경 쓴 것
- **검증 없이는 보이지 않는다.** 모델이 쓴 문장은 인용한 원문과 대조(임베딩 유사도)해 통과한 것만 화면에 나온다. 개념 정의·답·쉬운 설명 모두 같은 규칙.
- **자료와 자료 밖을 섞지 않는다.** 자료 밖 설명은 별도 칸에 두고 근거 번호·지어낸 수치를 금지한다. 웹 검색은 확인이 필요한 사실일 때만 한 번.
- **순서는 코드가, 판단은 모델이.** 문서 처리: 쪽 진단(그림·수식 많은 쪽만 비전 모델로) → 문서 프로필 → 원문 그대로의 구간 나누기 → 절마다 개념 추출(맵-리듀스) → 선수 관계(순서 검증·전이 축약·위상 정렬). 모델 출력의 형식·번호 오류는 코드가 짚어 다시 쓰게 한다.
- **비용을 숨기지 않는다.** 모든 모델 호출은 토큰·비용과 함께 기록되고, 처리 전에 예상 비용을 보이며, 5시간·주 단위 사용량 한도가 있다. 질문마다 도구 호출·근거·검증 결과를 다시 볼 수 있는 실행 기록.
- **외부 전송은 동의 후에만.** 동의 전에는 외부 모델로 보내는 기능이 모두 막히고, 로컬 모델(Ollama) 경로로 바꾸면 외부 전송이 0이다.
- **측정값만 보인다.** 예측 점수 대신 실제 정답률·복습 수·FSRS 예정일.

### 실측 (OpenRouter, 2026-11, v4.0)
| | |
|---|---|
| 117쪽 강의 PDF 처리 | $0.52 |
| 질문 1번(자료 근거) | $0.04~0.09 · 10~20초 |
| 웹 검색이 붙는 질문 | $0.11 · 약 35초 |
| 수업 녹음 전사 | 시간당 약 $0.005 |
| 선수 관계 프롬프트·검증 개선 | 선수 관계가 있는 개념 9% → 77%, 연결 없는 개념 28% → 11% |
| 50쪽 슬라이드 → 첫 화면(커리큘럼·개념 지도) | 약 3분 54초 · 처리 전체 $0.56 |
| 퀴즈 10문항 / 모의고사 10문항 | 13초 / 22초 · $0.012 |
| 스튜디오 다섯 가지 | 각 4~48초 · 합 약 $0.03 · 원문 대조 탈락 3/122줄 |
| 개념 지도 모델 A/B(싼 모델로 바꾸면 비용 −63%) | 정의 원문 대조 50 → 46/55, 선수 관계 33 → 14 → 바꾸지 않음 |

## 구조
```mermaid
flowchart LR
  UI["Next.js 프론트<br/>로비 · 노트북 · 복습"] -->|REST · SSE| API["FastAPI<br/>app/api"]
  API --> AG["에이전트·흐름<br/>app/agents"]
  AG --> CORE["순수 규칙<br/>app/core"]
  AG --> DB[("PostgreSQL<br/>+ pgvector")]
  AG --> PORTS{{"외부 런타임 포트"}}
  PORTS --> LLM["LLM 역할: judge · bulk · vision"]
  PORTS --> EMB["임베딩 · 재랭커"]
  PORTS --> STT["음성 전사"]
  PORTS --> WEB["웹 검색"]
```
- `app/api` HTTP 경계(인증·소유권), `app/agents` DB와 모델을 엮는 흐름, `app/core` DB·네트워크 없는 순수 함수(프롬프트·검증·스케줄 계산).
- 모델은 이름이 아니라 **역할**(판단·대량·비전)로 고르고, 공급자는 OpenRouter · 로컬 OpenAI 호환 서버(Ollama) · mock 중 설정으로 바꾼다.

## 실행
Docker · Node 22 · [uv](https://docs.astral.sh/uv/)(Python 3.12)가 필요하다. Linux·macOS·Windows(WSL2).
```bash
cp .env.example .env          # JWT_SECRET, (실제 모델이면) OPENROUTER_API_KEY
make setup                    # 백엔드 venv + 프론트 의존성
./scripts/dev-up.sh demo mock --seed   # 모델 호출 없이 화면만 — 예시 문서 + 데모 계정 demo@synapse.dev / demo-pass-1234
./scripts/dev-up.sh v3 cloud           # 실제 모델(OpenRouter, 과금) — 빈 DB, 회원가입부터
```
브라우저는 `http://localhost:3001`(녹음은 localhost에서만 마이크가 열린다). 로컬 모델만 쓰려면 모델 경로를 `onprem`(Ollama)으로.

## 테스트
```bash
make up && make test          # 백엔드 pytest(모델은 mock — 과금 0, 전용 테스트 DB)
make lint                     # ruff
cd frontend && npm run check  # eslint · tsc · node --test · i18n · 디자인 토큰 검사
```
GitHub Actions가 푸시마다 같은 검사와 `next build`를 돈다.

## 폴더
```
backend/   FastAPI · SQLAlchemy · Alembic   app/{api,agents,core} · tests · eval(평가 세트) · devtools(측정·시드 도구)
frontend/  Next.js · Tailwind · sigma.js    src/{app,components,lib,i18n,styles} · tests
scripts/   dev-up.sh(한 줄 실행) · 배포 이미지
deploy/    배포용 compose 설정 · Windows 번들
```
