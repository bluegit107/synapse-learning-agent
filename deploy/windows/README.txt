Synapse 1차 배포판 — Windows 실행 안내
=====================================

준비물
  - Windows 10(21H2 이상) 또는 11, x64 PC
  - Docker Desktop (WSL2 백엔드) 설치 후 실행 중일 것
  - 디스크 여유 약 8GB (이미지 압축 해제 포함)

이 폴더의 파일
  synapse-images.tar     백엔드·프론트엔드·DB 도커 이미지 (오프라인 설치 가능)
  docker-compose.yml     3개 컨테이너(db, backend, frontend) 구성
  deploy.env.example     설정 예시. 첫 실행 때 deploy.env로 복사되고 JWT 비밀키가 자동 생성됨
  release.txt            릴리스 식별자. 바뀌면 start.bat이 이미지를 다시 불러온다
  start.bat              실행 (더블클릭)
  seed.bat               실행 + 예시 문서 4개 업로드 (처음 한 번 추천)
  stop.bat               종료 (데이터는 보존)

실행
  1. Docker Desktop을 켠다 (트레이 아이콘이 "running"이 될 때까지 기다림)
  2. 처음이면 seed.bat, 그다음부터는 start.bat 더블클릭
     - 첫 실행은 이미지 불러오기로 수 분 걸린다
  3. 브라우저가 http://localhost:3001/graph 로 열린다
     - seed.bat로 시작했다면 로그인: demo@synapse.dev / demo-pass-1234
     - 아니면 "회원가입"으로 계정을 만든다
  ※ 주소는 반드시 localhost 로 연다(127.0.0.1 로 열면 로그인 유지가 안 된다)

모드
  기본은 MOCK_MODE=1 — OpenRouter 키 없이 모든 AI 기능이 규칙 기반 mock으로 동작한다(과금 0).
  실제 AI로 돌리려면 deploy.env에서
      MOCK_MODE=0
      OPENROUTER_API_KEY=sk-or-...
  로 바꾸고 stop.bat → start.bat.
  ※ mock으로 만든 데이터(임베딩)는 실제 모드와 섞이면 안 된다. 모드를 바꿀 때는 데이터를 지운다:
      docker compose -f docker-compose.yml --env-file deploy.env down -v

문제 해결
  로그 보기:   docker compose -f docker-compose.yml --env-file deploy.env logs -f backend
  상태 보기:   docker compose -f docker-compose.yml --env-file deploy.env ps
  포트 충돌:   8000, 3001 을 다른 프로그램이 쓰고 있으면 기동에 실패한다
  데이터 삭제: docker compose -f docker-compose.yml --env-file deploy.env down -v
