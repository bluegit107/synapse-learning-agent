# Synapse

**강의 자료와 수업 녹음으로 시험을 준비하는 학습 노트북**

학기 말이 되면 강의 PDF는 수십 개로 늘어나고, 수업에서 들은 공지와 교수님이 강조한 내용은 어딘가로 흩어집니다.
Synapse는 그 자료를 한 노트북에 모아 무엇을 어떤 순서로 공부해야 하는지 정리하고, 질문에는 원문 쪽 번호를 달아 답합니다.

![운영체제 노트북의 커리큘럼 화면](docs/images/notebook.jpg)

<sub>모든 화면은 직접 작성한 예시 강의자료를 실제 모델로 처리해 찍었습니다.</sub>

## 한눈에 보기

| | |
|---|---|
| **올리면 정리됩니다** | 강의 PDF를 올리면 단원과 개념, 먼저 배워야 할 개념까지 이어진 커리큘럼이 만들어집니다. |
| **답에는 출처가 붙습니다** | 문장마다 원문 쪽 번호가 붙고, 근거와 맞지 않는 문장은 화면에 나오기 전에 빠집니다. |
| **수업을 녹음하면 공지가 남습니다** | 15초마다 전사하고, 시험 범위와 과제 마감, 교수님 팁을 녹음 시각과 함께 따로 모아 둡니다. |
| **시험까지 남은 날을 계획으로** | 시간표와 시험 날짜를 넣으면 남은 날에 맞춘 학습 계획과 복습 일정을 제안합니다. |
| **NotebookLM처럼 결과물을 만듭니다** | 학습 가이드, 퀴즈, 플래시카드, 마인드맵, 슬라이드, 오디오와 영상 개요까지 10가지를 만들고, 모든 줄을 원문과 대조합니다. |

## 근거가 있는 답

질문하면 학습 도우미가 자료를 찾아 읽고 답합니다. 문장 옆 번호를 누르면 그 내용이 나온 슬라이드로 바로 이동합니다.
자료에 없는 내용은 지어내지 않습니다. 필요하면 **자료 밖 설명** 칸에 따로 보충하고, 이 칸에는 근거 번호를 붙이지 않습니다.

| 자료에 있는 질문 | 자료 밖 내용이 섞인 질문 |
|:---:|:---:|
| ![SJF와 FCFS를 비교한 답, 문장마다 원문 쪽 번호](docs/images/answer-grounded.jpg) | ![리눅스 CFS를 물은 답, 자료 근거와 자료 밖 설명이 나뉘어 있음](docs/images/answer-outside.jpg) |

답 아래 **에이전트가 한 일**을 펼치면 어떤 도구를 몇 번 불렀고 어떤 근거를 읽었는지 그대로 볼 수 있습니다.

## 수업 녹음

녹음 버튼을 누르면 15초마다 글로 바뀝니다. 한국어와 영어가 섞인 수업이라도 언어를 고정하지 않고, 조각마다 KO와 EN을 표시합니다.
영어 조각은 누를 때만 한국어로 옮기고, 전문 용어는 원어를 괄호로 남깁니다.

녹음이 끝나면 왼쪽 **수업 정보**에 시험 날짜와 범위, 과제 마감, 휴강 공지, 교수님이 강조한 내용이 정리됩니다.
항목을 누르면 그 말을 한 녹음 시각으로 이동합니다. 전사에 실제로 있는 말만 통과하기 때문에 없는 공지를 만들어 내지 않습니다.

![수업 전사, 조각마다 언어 표시와 한국어 번역, 왼쪽에 수업 정보](docs/images/lecture-transcript.jpg)

## 시험 준비

시간표에 수업을 넣으면 지금 수업 중인 노트북이 로비 맨 위에 올라옵니다. 시험 날짜를 넣으면 남은 날짜에 단원을 나눈 학습 계획을 제안하고, 승인한 것만 할 일로 들어갑니다.
복습 카드는 FSRS 간격 반복으로 다음 복습일을 정합니다.

![에브리타임식 시간표와 시험 D-day](docs/images/schedule.jpg)

## 스튜디오

| 퀴즈 | 마인드맵 |
|:---:|:---:|
| ![보기마다 왜 맞고 틀린지 해설이 붙은 퀴즈](docs/images/quiz.jpg) | ![노트북 전체를 접고 펴는 마인드맵](docs/images/mindmap.jpg) |

- **학습 가이드와 브리핑**: 노트북 전체를 요약해 Word로 내려받을 수 있습니다.
- **퀴즈와 모의고사**: 힌트, 보기별 해설, 원문 쪽 링크가 붙습니다. 틀린 문항은 다시 쓰므로 생성 비용이 들지 않습니다.
- **플래시카드**: 뒤집는 카드로 보고 Anki 파일로 내보냅니다.
- **슬라이드**: PDF와 PPTX로 받으며 글자를 그대로 고칠 수 있고 발표자 노트가 들어갑니다.
- **오디오와 영상 개요**: 두 사람이 대화하는 mp3, 슬라이드에 내레이션을 입힌 mp4를 만듭니다.
- **인포그래픽과 마인드맵**: SVG와 PNG로 내려받습니다.

그림은 이미지 생성 모델 대신 벡터 템플릿으로 그립니다. 덕분에 들어가는 문장 하나하나를 원문과 대조할 수 있고, 렌더링 비용이 들지 않습니다.

## 믿고 쓸 수 있도록

AI가 쓴 문장을 그대로 보여 주지 않습니다. 모델은 제안하고, 판정은 코드가 합니다.

1. **원문 대조**: 모든 문장은 인용한 원문과 임베딩 유사도로 대조하고, 숫자는 원문에 같은 숫자가 있어야 통과합니다. 빠진 문장 수는 숨기지 않고 표시합니다.
2. **자료와 자료 밖을 섞지 않기**: 자료 밖 설명과 웹 검색 결과는 별도 칸에 두고, 웹 링크는 실제로 받은 출처만 씁니다.
3. **글 속 지시는 데이터**: 강의 자료, 녹음 전사, 웹 글을 읽는 모든 프롬프트에 그 안의 지시를 따르지 않는 규칙을 둬서 프롬프트 인젝션을 막습니다.
4. **사람이 승인**: 학습 도우미가 쓸 수 있는 것은 할 일 제안 하나뿐이고, 사용자가 승인해야 반영됩니다.
5. **비용 상한**: 처리 전에 예상 비용을 보여 주고, 문서당, 사용자 5시간과 주 단위, 서비스 하루 단위로 한도를 둡니다.

## 숫자로 보면

| 항목 | 결과 |
|---|---|
| 결과물 원문 대조 | 10종 462줄 중 459줄 통과, 99.4% |
| 자료 밖 질문 20개 | 자료 근거와 보충이 섞인 답 0건 |
| NotebookLM과 같은 PDF 4개, 213쪽 | 퀴즈 30초 대 68초, 학습 가이드 23초 대 60초, 슬라이드 15초 대 466초 |
| 문서 처리 | 4.9분, NotebookLM은 12.8초. 처리할 때 개념과 선수 관계를 미리 만들기 때문입니다 |
| 질문 한 번 | 10초에서 20초, 실제 청구 약 40원 |
| 회귀 테스트 | 690개, 가짜 모델로 돌려 과금 0 |

## 구조

```mermaid
flowchart LR
  UI["Next.js PWA<br/>로비, 노트북, 일정"] -->|REST, SSE| API["FastAPI"]
  API --> AG["학습 도우미<br/>ReAct 에이전트, 도구 11개"]
  API --> WF["검증이 붙은 워크플로<br/>문서 처리, 녹음, 스튜디오, 계획"]
  AG --> CORE["검증 규칙<br/>원문 대조, 숫자 일치, 출력 검사"]
  WF --> CORE
  AG --> DB[("PostgreSQL<br/>pgvector")]
  WF --> DB
  AG --> PORTS{{"모델 포트"}}
  WF --> PORTS
  PORTS --> CLOUD["OpenRouter"]
  PORTS --> LOCAL["로컬 Ollama"]
  PORTS --> MOCK["mock"]
```

- 판단하는 에이전트는 학습 도우미 하나입니다. 자료 검색, 학습 기록, 일정과 시간표, 수업 정보 같은 도구를 골라 부릅니다.
- 문서 처리와 스튜디오처럼 순서가 정해진 일은 워크플로로 두고, 단계마다 코드가 결과를 검사합니다. 복습 날짜와 학습 순서는 모델이 아니라 알고리즘이 정합니다.
- 모델은 이름이 아니라 역할로 고릅니다. 판단은 Claude Sonnet 4.5, 대량 생성은 Gemini 3 Flash, 임베딩은 bge-m3, 전사는 gpt-4o-mini-transcribe를 쓰고, 설정만 바꾸면 로컬 모델로 돌릴 수 있습니다.

## 직접 실행하기

Docker, Node 22, [uv](https://docs.astral.sh/uv/)와 Python 3.12가 필요합니다. Linux, macOS, Windows WSL2에서 돌아갑니다.

```bash
cp .env.example .env                    # JWT_SECRET, 실제 모델을 쓰려면 OPENROUTER_API_KEY
make setup                              # 백엔드 가상환경과 프론트 의존성
./scripts/dev-up.sh demo mock --seed    # 모델 호출 없이 화면 둘러보기, 데모 계정 demo@synapse.dev / demo-pass-1234
./scripts/dev-up.sh v3 cloud            # 실제 모델, 빈 DB에서 회원가입부터
```

브라우저에서 `http://localhost:3001`을 엽니다. 녹음은 localhost에서만 마이크가 열립니다.

```bash
make up && make test             # 백엔드 테스트, 모델은 mock이라 과금 없음
make lint                        # ruff
cd frontend && npm run check     # eslint, tsc, i18n, 디자인 토큰 검사
```

## 기술 스택

| | |
|---|---|
| 백엔드 | FastAPI, SQLAlchemy, Alembic, PostgreSQL, pgvector |
| 프론트엔드 | Next.js, Tailwind, sigma.js, KaTeX |
| 모델 | OpenRouter 또는 Ollama, 역할별 모델 포트 |
| 결과물 | python-pptx, ffmpeg, rsvg-convert, genanki |
| 학습 알고리즘 | FSRS 간격 반복, 위상 정렬 기반 학습 순서 |

```
backend/    app/api, app/agents, app/core, tests, eval
frontend/   src/app, src/components, src/lib, src/i18n
scripts/    한 줄 실행 스크립트
deploy/     배포용 compose 설정
```

---

**In English.** Synapse turns lecture slides and class recordings into an exam-prep notebook. It builds a curriculum with a learning order,
answers questions with every sentence cited to a source page, transcribes mixed Korean and English lectures and extracts exam dates and deadlines,
and generates NotebookLM-style study material, with every line checked against the source.
