<div align="center">

# GroundCheck Studio

**설계 변경이 현장 오류가 되기 전에.**

AI 기반 아파트 조경 설계·시공 변경 검토 플랫폼

`Python` · `FastAPI` · `PostgreSQL` · `PostGIS` · `React` · `TypeScript` · `Docker Compose`

[![검증 기록](https://img.shields.io/badge/pytest-457%20passed-2E7D5B)](https://github.com/developer-sw/groundcheck-studio/actions/runs/48065196506) [![개발 단계](https://img.shields.io/badge/status-validated%20prototype-526C5B)](docs/implementation-status.md)

2026 SVC Seoul AI(with 현대건설) 해커톤 본선 20팀 선정 · 개인 프로젝트 · AI 개발 도구 활용

[프로젝트 소개](#프로젝트-소개) · [주요 기능](#주요-기능) · [기술적 설계](#기술적-설계) · [검증 결과](#검증-결과) · [로컬 실행](#로컬-실행)

</div>

![합성 조경공간의 2D·3D 객체 연동과 변경 후보 검토](docs/evidence/p3-scene.png)

> 위 화면은 P3 단계에서 자체 제작한 합성 조경 자료로 검증한 실행 화면입니다. 최신 P7에서는 프로젝트 홈과 설계·변경 영향·대안·현장·준공·회의·출력을 하나의 작업 공간으로 통합했습니다.

## 프로젝트 소개

아파트 조경 설계가 변경되더라도 요구사항 문서, 자재 내역서, 발주 자료와 준공도서에 변경 사항이 일관되게 반영되는 것은 아닙니다. 자료가 자동으로 연계되지 않는 업무 환경에서는 담당자가 여러 문서를 탐색하고 규격·수량·위치를 반복적으로 대조해야 합니다.

GroundCheck Studio는 **설계 변경에 따른 연관 부재와 문서의 영향을 추적하고, 불일치를 원문 근거와 함께 검토하는 업무 시스템**입니다. 기존 CAD/BIM을 대체하는 것이 아니라 변경 검토와 의사결정을 보완합니다.

- 개발 배경: 현대건설 연계 해커톤의 AI 아파트 조경공간 설계·시공 도우미 과제
- 담당 범위: 개인 프로젝트의 문제 정의, 데이터·API 계약과 시스템 설계, 프론트엔드·백엔드·AI 연동, 검증 및 통합 (Codex 등 AI 개발 도구 활용)
- 개발 기준: 2026년 12월 해커톤 개발·검증, P7 통합 구현 main 병합(12월 11일)
- 현재 상태: 로컬 실행 및 합성 데이터 통합 검증을 마친 프로토타입. 상용 배포 및 실제 현장 효율·비용 절감 검증은 후속 범위

## 주요 기능

| 영역 | 구현 내용 |
| --- | --- |
| 자료 반입·근거 | PDF·이미지·CSV·DXF·IFC 파싱, 원본 DWG 보관 및 로컬 DXF 변환본 검수, 원문 위치·SHA-256 추적 |
| AI 요구사항·편집 | OpenAI/Claude 연동, 한국어 요구 추출·검수, 변경 후보 미리보기와 담당자 승인 |
| 공간 편집·검사 | 같은 객체 ID를 공유하는 2D·3D 장면, 위치·규격·수량·공간 제약 검토, 토심·동선·일조·지표 흐름의 제한된 분석 |
| 복수 배치 대안 | 최소 변경·녹지/그늘·보행 접근성 목적의 결정적 후보 탐색, 동일 기준 비교, 미확인 지표 표시 |
| 변경 영향·경제성 | 검수한 객체/문서 관계를 따라 수목·지주·발주를 추적하고 규격 차이, 가정 기반 비용 및 공정 영향 계산 |
| 현장·준공·협업 | 현장 변경 요청, 판본별 승인, 준공도서 치수·위치·수량 비교, 이슈·댓글·조치 이력 |
| 출력·작업 복구 | 고정 판본의 PDF·JSON·CSV·SVG·GLB·지원 DXF 출력, 작업 상태 조회·취소·재시도, SSE 재접속 |

### 예시: 수목 규격 변경이 발주 오류로 이어지는 경우

공개 분쟁 사례를 모티프로 만든 독립 합성 데이터팩에서 수목 근원직경 20cm → 8cm 변경을 검토했습니다. 검수된 관계를 따라 지주대 승인 높이 1.2m와 발주 CSV 기재값 1.8m의 **0.6m 불일치**를 탐지하고 관련 원문을 연결했습니다.

![합성 시나리오의 발견 시점별 비용 계산](docs/evidence/p3-costs.png)

조기 검토·수정 추가비 10만 원과 늦은 발견 추가비 140만 원의 차이로 잠재 회피비용 130만 원을 계산합니다. 이 값은 동일 최종 설계 목표에서 설정한 합성 비용 입력의 산출 결과이며, 실제 현장 손실 또는 절감 실적이 아닙니다. [재현 데이터팩](fixtures/p1-landscape/README.md) · [경제성 계산 코드](services/backend/app/impact_economics.py)

### 예시: 승인 설계와 준공도서 대조

![합성 준공도서의 보행로 폭 불일치와 원문 근거](docs/evidence/p4-asbuilt-mismatch.png)

초기 제출 판본의 보행로 폭·시설물 위치·수목 수량 불일치 3건을 탐지하고 수정 판본에서 확인된 불일치가 0건으로 바뀌는 것을 검증했습니다. 자료가 없는 관로 깊이와 수종은 각각 미확인·추가 검토 상태로 남깁니다. 실제 시공 상태에 대한 현장 검측을 대체하지 않습니다.

## 기술적 설계

```mermaid
flowchart LR
    User["설계·현장 검토 담당자"] --> Web["React / Konva / R3F"]
    Web --> API["FastAPI · 권한 / API 계약"]
    API --> DB[("PostgreSQL / PostGIS")]
    API --> S3[("S3 호환 원본 저장소")]
    DB --> Worker["비동기 Worker"]
    Worker --> LLM["허용된 AI 공급자"]
    Worker --> Engine["규칙 · 공간 · 영향 계산"]
    Engine --> DB
    Worker --> S3
    DB --> API
```

| 설계 주제 | 해결 방법 |
| --- | --- |
| **데이터 정합성과 동시성** | 불변 장면·ReviewContext, ChangeSet → Preview → Apply, 버전 비교(CAS), 멱등성 키와 적용 영수증으로 중복 반영·구버전 충돌 제어 |
| **비동기 작업 처리** | API와 Worker 분리, PostgreSQL 작업 상태·임대(lease)·fencing·취소/재시도. 작업 실행 시 기준 판본과 권한 재검증 |
| **AI 출력 신뢰성 및 비용** | 자연어 해석·제안과 결정적 검사 분리, 스키마 및 원문 근거 검증, 승인 후 반영. Claude 예산 예약·정산 원장과 DB 행 잠금으로 경쟁 제어 |
| **공간·문서 추적** | PostGIS 기반 공간 원본과 공통 좌표·객체 ID, PDF 페이지/영역·DXF handle·CSV 셀 근거, 파일 버전 및 SHA-256 보존 |
| **계약 기반 개발** | OpenAPI·JSON Schema의 Python/TypeScript 계약 대조와 생성 SDK, 실제 DB·API·브라우저 통합 시험 |

### 트러블슈팅: 장시간 후보 생성 중 작업 취소 지연

P7에서 한 트랜잭션이 프로젝트 이벤트 순번 잠금을 오래 보유하면서 독립 작업의 취소까지 지연되는 문제를 재현했습니다. 이벤트 기록 트리거를 `DEFERRABLE INITIALLY DEFERRED`로 변경해 커밋 시점에 순번을 발급하도록 개선했습니다. 수정 전 500ms 잠금 제한에서 실패하던 회귀 시험에서 수정 후 독립 취소 완료 및 후속 이벤트 순서 조회를 확인했습니다.

[마이그레이션 019](services/backend/migrations/019_activity_commit.sql) · [프로젝트 활동 테스트](services/backend/tests/test_project_activity.py) · [P7 PR #16](https://github.com/developer-sw/groundcheck-studio/pull/16)

### 기술 스택

| 영역 | 기술 |
| --- | --- |
| Frontend | React 19, TypeScript, Vite, Konva, Three.js / React Three Fiber, TanStack Query |
| Backend | Python 3.13, FastAPI, Pydantic, psycopg, 비동기 Worker |
| Data & Storage | PostgreSQL 17, PostGIS 3.5, SeaweedFS(S3 호환), SQL migrations |
| AI | OpenAI Responses API, Claude Messages API, 구조화 응답 검증 및 로컬 규칙 |
| QA & Infra | pytest, Playwright, OpenAPI / JSON Schema, Docker Compose, GitHub Actions |

## 검증 결과

최종 P7 개발 커밋 [`1d600b9`](https://github.com/developer-sw/groundcheck-studio/commit/1d600b970320de1dc43b0e8eb25abff846a03939)의 2026년 12월 8일 [Foundation CI](https://github.com/developer-sw/groundcheck-studio/actions/runs/48065196506)를 기준으로 합니다. 12월 11일 PR #16 병합 직후 main의 소스 트리가 해당 검증 커밋과 동일함을 확인했습니다.

| 검증 항목 | 관측 결과 |
| --- | --- |
| 백엔드 pytest | **457 passed**, 경고 1건 |
| 통합 CI | 계약 검증·타입 검사·빌드·Compose·Playwright·PostGIS/S3 원본 대조 성공 |
| 동일 과업 자동화 교차 시험 (AT-47) | 독립 합성 데이터 2종, 실행 4개 기간 각각 11개 항목: TP 4 / FP 0 / FN 0, 원문 근거 11/11, 비용·면적 오차 0 |
| Claude 라이브 시험 | 합성 요청 추출 및 편집 제안 각 1회. 대상 식별 오류를 원문 검수에서 수정하고 1.5m → 1.7m 제안 확인 |
| 준공도서 시험 (AT-48 C) | 합성 초기 판본 불일치 3건 → 수정 판본 0건, 미확인 1건과 추가 검토 1건 유지 |

**검증 범위:** 위 결과는 특정 합성 시험과 CI 기준의 관측값입니다. 범용 AI 정확도, 실제 현업 시간 절감률, 실제 공사비 절감액 또는 상용 제품 대비 우위를 입증한 결과는 아닙니다. 현업 참여자 비교 시험은 미실시입니다.

[수용 시험 결과](docs/acceptance-results.md) · [동일 과업 실험 프로토콜](docs/benchmark-protocol.md) · [기능별 구현 상태](docs/implementation-status.md) · [CI 워크플로](.github/workflows/foundation.yml)

## 로컬 실행

### 요구 환경

Git, Docker Desktop 또는 Docker Engine + Compose, Node.js 24. 기본 실행은 로컬 개발·합성 데이터 검수용이며 별도 AI API 키 없이도 로컬 규칙 및 준비된 재생 시험을 사용할 수 있습니다.

```bash
git clone https://github.com/developer-sw/groundcheck-studio.git
cd groundcheck-studio
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
docker compose ps -a
```

- Studio: http://127.0.0.1:5173
- API 상태: http://127.0.0.1:8000/api/v1/health
- 프로젝트 목록에서 합성 단지 또는 합성 식재구역 데이터팩을 열어 검토합니다.

초기화 스크립트는 로컬 `.env`의 DB/S3 자격증명을 생성하고 기존 설정은 보존합니다. `init` 서비스는 DB 마이그레이션과 합성 자료 적재 후 종료합니다. 정상 종료된 init은 실패 상태가 아닙니다. 기본 포트는 루프백에 바인딩되어 있으며 개발 인증을 외부 서비스에 노출하지 마세요.

독립된 시험 DB를 사용하는 검증 환경에서 백엔드 시험을 실행할 수 있습니다.

```bash
docker compose exec -T api python -m pytest -q services/backend/tests
```

Claude/OpenAI 라이브 실행은 별도 승인·환경변수·원본 전송 정책 및 비용 설정이 필요합니다. 비밀 키를 커밋하지 마세요. 자세한 설정, 재현 절차와 데이터 보존 안내는 [로컬 개발 문서](docs/local-development.md)를 참고하세요.

## 저장소 구성

```text
apps/web/                     React / TypeScript UI
services/backend/app/         FastAPI, Worker, 도메인·검토 엔진
services/backend/migrations/  DB 스키마 변경 (001~019)
services/backend/tests/       백엔드 단위·통합·회귀 시험
contracts/                   OpenAPI 및 공통 데이터 계약
packages/contracts/          생성 TypeScript SDK
fixtures/                    자체 제작 합성 시험 자료
scripts/                     실행·검증·브라우저 자동화
docs/                        설계, 수용 결과, 재현 절차
```

## 개발 기록 및 문서

| 문서 | 내용 |
| --- | --- |
| [제품 명세](docs/01_product_spec.md) · [v2.0 설계](docs/08_day1_feedback_revision_v2.md) | 문제 정의 및 1일 차 피드백 반영 |
| [시스템 아키텍처](docs/02_system_architecture.md) · [데이터/API 계약](docs/03_data_api_contracts.md) | 구조와 데이터 정합성 |
| [수용 결과](docs/acceptance-results.md) · [검증 기준](docs/06_acceptance_demo.md) | 기능 검증, 실패 재현 및 잔여 범위 |
| [로컬 실행](docs/local-development.md) · [P7 인계](docs/p7-demo-handoff.md) | 재현 가능한 합성 시연과 제한 사항 |
| [PR 이력](https://github.com/developer-sw/groundcheck-studio/pulls?q=is%3Apr) | 기능별 개발·검증·병합 기록 |

## 한계와 데이터 보호

- 실제 현업 구매 의향, 장기 사용·동시 부하, 외부 OIDC 실계정 및 운영 DB RLS는 추가 검증이 필요합니다.
- 지원 객체 중심의 개략 3D 표현입니다. 정밀 CAD/BIM 완전 복원, 실제 구조·배수 해석 및 현장 측량을 보증하지 않습니다. 일부 PDF 출력 항목과 DXF 의미 정보 복원도 보완 대상입니다.
- 본 README의 화면·수치 예시는 공개 가능한 자체 제작 합성 시험 자료입니다. 대회에서 제공된 보호 도면과 자료는 허용된 검수 환경에서만 사용하고, 공개 재배포·무단 외부 AI 전송을 하지 않습니다.
- AI 출력은 제안이며 최종 설계·발주·시공 승인이나 법적 안전 검토를 대체하지 않습니다.

**GroundCheck Studio — 근거를 가진 변경 검토와 검증 가능한 의사결정을 지향합니다.**
