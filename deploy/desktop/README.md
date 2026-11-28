# 데스크탑 운영 (WSL, Docker 없이)

집 데스크탑에서 Synapse를 켜고, 태블릿은 터널 주소(https)로 접속한다. 시연·수업 날에만 켠다.

```
태블릿 ──https──▶ 터널 ──▶ 프론트(next, 127.0.0.1:3001) ──/api/*──▶ 백엔드(uvicorn, 127.0.0.1:8000) ──▶ Postgres(WSL :5432, synapse_prod)
```

- 화면과 API가 주소 하나(같은 출처)라 로그인 쿠키·CORS 문제가 없다. 백엔드·DB는 바깥에 직접 열리지 않는다.
- 개발 DB·파일과 따로: DB `synapse_prod`, 파일 `storage/prod`.
- 백엔드는 프로세스 하나(`--workers 1`). 문서 처리 스레드·취소·사용량 집계가 한 프로세스에 있다고 가정한다.

## 처음 한 번

1. 설정 만들기 — `deploy\desktop\start.bat` 더블클릭(또는 WSL에서 `bash deploy/desktop/start.sh`).
   `desktop.env`가 생기고 JWT 비밀키가 채워진 뒤 멈춘다.
2. `deploy/desktop/desktop.env`에 `OPENROUTER_API_KEY`를 넣는다. 다른 값은 기본이 운영값이다(아래 표).
3. 터널 설치(아래 '터널') 후 `TUNNEL=`을 고른다.
4. 다시 `start.bat`. 처음엔 프론트 빌드로 몇 분 걸린다.
5. 내 이용 코드 발급(원문은 이때 한 번만 보인다):
   ```
   cd ~/Projects/synapse/backend && set -a && source ../deploy/desktop/desktop.env && set +a \
     && .venv/bin/python devtools/access_codes.py create --note "사용자 피드백" --uses 1
   ```
   태블릿에서 터널 주소 → 가입(이메일·비밀번호·코드) → AI 처리 동의.

## 매번

- 켜기: `start.bat` — 창에 `태블릿: https://…` 주소가 나온다. **창을 열어 두는 동안만 켜져 있다**(Ctrl+C·창 닫기 = 끄기).
- 끄기: 창 닫기, 또는 `stop.bat`. DB·파일은 남는다. 처리 중이던 문서는 다음에 켤 때 이어서 한다.
- 코드를 고친 뒤 켜면 프론트를 자동으로 다시 빌드한다.
- 백업: 끌 때마다, 그리고 스키마가 바뀌는 켜기 직전에 `backups/prod/`(git 밖)에 DB(`.dump`)·파일(`.tgz`) — 최근 7개. 직접: `bash deploy/desktop/backup.sh`. 되돌리기 방법은 스크립트 머리말.
- 로그: 켤 때 지난 로그를 `logs/*.log.1`로 한 세대 남긴다(멈춘 원인 확인용).
- 개발 서버(8000·3001)가 떠 있으면 켜지지 않는다 — 개발 서버를 먼저 끈다.

## 설정(`desktop.env`)

| 키 | 값 | 뜻 |
|---|---|---|
| `ENVIRONMENT` | production | 보안 쿠키, API 문서 닫힘, 이용 코드 게이트, 자리표시자 비밀키·MOCK면 기동 거부 |
| `PASSWORD_AUTH` | on | 이메일+비밀번호 로그인(이메일 인증 없음) |
| `ACCESS_GATE` | on | 코드를 등록한 계정만 기능을 쓴다 |
| `REGISTRATION_DAILY_CAP` / `_PER_IP_HOUR` | 20 / 5 | 가입 남용 상한 |
| `TRUST_PROXY_HEADERS` | true | 터널 뒤 실제 접속 주소로 가입 상한을 센다 |
| `GLOBAL_DAILY_USD` | 10 | 하루 전체 LLM 비용 상한. 닿으면 새 처리·질문·실시간 전사 429(열람·복습·필기는 됨) |
| `NEXT_PUBLIC_OPERATOR_CONTACT` | (비움) | 개인정보 처리 안내의 문의처. 바꾸면 프론트를 다시 빌드한다(켤 때 자동) |
| `ADMIN_EMAILS` | (비움) | 관리 화면(설정 › 관리, `/admin`)을 열 사용자 피드백 이메일. 읽기 전용 — 사용자·코드·비용·실패 현황, 이메일은 가림 |
| `INGEST_COST_CAP_USD` | 1.0 | 문서 하나 처리 상한 — 넘으면 확인을 기다린다 |
| `STT_PROVIDER` | openrouter | 수업 녹음 실시간 전사 |
| `TUNNEL` | cloudflared / tailscale / none | 아래 |

`desktop.env`에 없는 키는 저장소 루트 `.env`(개발 설정)에서 읽힌다 — 운영에 필요한 키는 `desktop.env`에 둔다.

## 터널

| | 계정 | 주소 | 비고 |
|---|---|---|---|
| `cloudflared` | 없음 | 켤 때마다 바뀜 `https://…trycloudflare.com` | 가장 간단. 주소를 매번 태블릿에 옮긴다 |
| `tailscale` | Tailscale(무료 개인) | 고정 `https://<기기>.<tailnet>.ts.net` | 북마크·홈 화면 앱으로 둘 수 있다 |
| `none` | — | `http://localhost:3001` | 이 PC에서만 |

설치(WSL):
- cloudflared: Cloudflare 공식 저장소의 `.deb` — https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
- tailscale: `curl -fsSL https://tailscale.com/install.sh | sh` → `sudo tailscale up` → 관리 화면에서 Funnel 허용 → `sudo tailscale set --operator=$USER`

## 확인한 것(2026-11-16)

- 운영 모드 기동, `/docs`·`/openapi.json` 404, `/api/*` → 백엔드.
- 화면에서 가입(코드) → 로비 → 새로고침해도 로그인 유지(보안 쿠키, 같은 출처).
- 질문 스트림(SSE): 첫 이벤트 0.03초 — 프록시가 모아 두지 않는다.
- 10MB PDF 업로드 200 — Next 프록시 기본 본문 상한(10MB)·대기(30초)를 `next.config.ts`에서 21MB·5분으로 올렸다.

## 로그

`deploy/desktop/logs/` — `backend.log`, `frontend.log`, `tunnel.log`, `frontend-build.log`, `migrate.log`.
