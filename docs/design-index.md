# GroundCheck Studio — 전체 기능·아키텍처 설계 v1.0

**2026-12-04 · 현대건설 연계 SVC Seoul AI 해커톤 · 개인 참가 / Codex 활용**

목표: 조경 초기기획의 요구·자료·공간·대안·검토·변경 기록을 연결하고, 1일 차 새 요구를 기존 서비스 위에 반영한다. 기존 20차 기획 검증은 종료했으며 이 묶음은 실제 구현을 시작하기 위한 설계 기준선이다.

## 확정한 핵심

1. **전체 20개 기능 모듈 유지:** PDF·이미지·DXF·IFC, AI 구조화, 2D·3D, 복수 대안, 관로·보행·토심·일조·배수, 수량·협업·버전·승인·내보내기.
2. **한 공간 원본:** 미터·Z-up의 SceneGeometry와 불변 scene revision을 2D/3D가 함께 읽는다.
3. **검토 버전:** scene·요구·규칙·카탈로그·출처·분석 설정을 ReviewContext로 고정한다.
4. **안전한 변경:** 요청→제안→후보 미리보기→서버 검사→사용자 적용. 현재 기준이 바뀌면 낡은 제안을 자동 적용하지 않는다.
5. **변경 가능한 경계:** 임계값은 규칙 설정, 새 파일은 adapter, 새 분석은 analyzer, 새 화면은 업무 모듈에서 확장한다.
6. **구현 순서:** 12개 에픽, 30개 수용 시나리오, 7개 완료 게이트. 개인 참가를 이유로 기능을 삭제하지 않는다.

## 1일 차 개편 기준선

기존 v1 설계 패키지 위에 현장 피드백을 반영했다. 원문 49,062바이트의 SHA-256은 `ec53f6196af9f863cc71a18b7d9fa9dd64a3fa4c489cda1342e48a0c6d487619`이다. [v2.0 통합 원문](08_day1_feedback_revision_v2.md) · [기능과 실행 순서](04_codex_implementation_plan.md#v2-실행-순서와-기능-책임) · [AT-31~AT-48](06_acceptance_demo.md#v2-수용-시험-추적표)

## 읽는 순서

| 파일 | 내용 |
|---|---|
| `01_product_spec.md` | 20개 모듈의 입력·출력·예외·수용 기준, 사용자 여정, 10개 화면 |
| `02_system_architecture.md` | 스택, 모듈, 공간/버전/명령/AI/분석/작업·배포 구조 |
| `03_data_api_contracts.md` | 데이터 사전, DB 경계, API 흐름, 상태·동시성·참조 무결성 |
| `04_codex_implementation_plan.md` | E01~E12 작업과 의존성, 전체 기능 매핑, 첫 Codex 프롬프트 |
| `05_day1_change_playbook.md` | 첫날 변경 유형별 수정 위치, 접수·새 버전·검토·승인 절차 |
| `06_acceptance_demo.md` | AT-01~AT-30, G1~G7, 7분 발표·3분 질답 시연·증거 계획 |
| `07_decisions_sources.md` | 설계 결정, 기존 프로젝트 자료와 공식 기술 문서, 열린 항목 |
| `contracts/domain.schema.json` | 공통 객체·명령·검토·예시의 JSON Schema |
| `contracts/openapi.yaml` | OpenAPI 3.1 설계 계약 |
| `contracts/api_inventory.md` | API 전체 경로와 요청·응답 목록 |
| `fixtures/` | 합성 120×80m 단지, 수목 8개 등 기준 데이터와 변경 요청 |
| `tools/validate_contracts.py` | 계약·예시 일관성 검사. 실제 서비스 검증을 대신하지 않음 |
| `CONTRACT_VALIDATION.json` | 이번 계약 확인 결과와 범위 |

## Codex로 시작하기

설계 문서는 저장소의 `docs/`, `contracts/`와 `fixtures/`는 같은 이름의 루트 폴더에 배치한다. `04_codex_implementation_plan.md`의 첫 작업 프롬프트를 사용한다. 이미 저장소가 있다면 기존 AGENTS.md와 사용자 작업을 먼저 확인한다.

첫 통합 목표는 **기준 단지 불러오기 → 동일 객체의 2D·3D 선택/이동 → 서버 명령 저장 → 새로고침 후 같은 버전 재현**이다. 그 위에 실제 입력·AI·규칙·복수안·검토·출력을 연결한다. 이는 전체 범위를 완성하는 의존성 순서다.

계약 확인:

```bash
python -m pip install -r tools/requirements.txt
python tools/validate_contracts.py
```

모든 수치·도면·수종이 합성인 fixture는 실제 단지·법규·현장 검증으로 표현하지 않는다. 이 묶음은 서비스 소스코드 완성본이나 수상 보증이 아니다. 구현·실제 AI·실제 파일·사용자 평가의 결과는 수행한 시점에 상태표와 증거로 추가한다.
