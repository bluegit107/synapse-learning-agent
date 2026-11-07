# 평가용 실문서 코퍼스 (git 미추적)

실제 사용자 문서와 같은 경로로 인제스천 품질을 확인하기 위한 로컬 전용 파일들이다.
강의 슬라이드·교재 같은 저작물이라 **저장소와 Docker 이미지에 넣지 않는다**
(`.gitignore`, `backend/.dockerignore`). 이 README만 추적된다.

| 폴더 | 내용 | 쓰임 |
|---|---|---|
| `cs-systems-lectures/` | 시스템 프로그래밍 강의 PDF 11개(ECF·시그널·I/O·네트워크·동시성·동기화·병렬성·malloc, 영문 슬라이드) | 실제 OpenRouter 경로 E2E 점검 (`devtools/e2e_real.py`) |

새 머신에서는 이 폴더에 파일을 직접 복사해 넣는다.
