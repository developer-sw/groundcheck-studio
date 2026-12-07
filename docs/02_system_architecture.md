# GroundCheck Studio 시스템 아키텍처 v1.0

작성일: 2026-12-04 (Asia/Seoul). 상태: 구현을 위한 설계 기준선. 실제 서비스 구현·성능 검증 완료를 의미하지 않는다.

## 1. 설계 결정

GroundCheck Studio는 **요구사항·공간·검토근거를 같은 버전으로 연결하는 조경 초기기획 협업 서비스**로 구현한다. 기존 세 기능축과 PDF/이미지/DXF/IFC, 2D/3D, 복수안, 다섯 제약 레이어, 수량·승인·내보내기를 모두 유지한다. 개발 순서는 의존성 순서이며, 개인 참가를 이유로 한 기능 삭제가 아니다.

초기 배포 단위는 프런트엔드, API, 워커, 데이터베이스, 객체 저장소다. 업무 코드는 하나의 모듈형 백엔드에 둔다. 분석 모듈을 각각 독립 서비스로 쪼개지 않아도 워커 프로세스 수와 큐를 늘릴 수 있다. 확장 지점은 **입력 어댑터, 객체 유형, 규칙 평가기, 대안 생성기, 분석기, 보고서 템플릿, AI 공급자**다.

### 핵심 불변조건

1. 2D와 3D는 동일한 `entity_id`와 `scene_revision_id`를 읽는다. 렌더러의 객체가 원본 데이터가 되지 않는다.
2. 모든 공간 연산은 명시적 좌표계·단위·보정 상태를 확인한다. 픽셀과 미터를 직접 비교하지 않는다.
3. AI 결과는 제안이다. 원본 도면, 승인된 조건, 데이터베이스를 직접 덮어쓰지 않는다.
4. 확정된 scene/requirement/rule/source 버전은 불변이다. 변경은 새 버전과 변경 이유를 만든다.
5. 검사·대안 비교·수량·승인·보고서는 `ReviewContext`를 참조한다. 현재와 다른 맥락의 결과를 최신으로 표시하지 않는다.
6. `unknown`은 `pass`와 다르다. 자료 부재, 정합 실패, 엔진 오류를 합격으로 처리하지 않는다.
7. 같은 요청 재전송으로 객체, 승인, 리포트를 중복 생성하지 않는다. 분산 실행의 exactly-once를 약속하지 않는다.
8. 소유 프로젝트가 다른 객체·출처·결과는 연결할 수 없다.

## 2. 시스템 구성

```mermaid
flowchart TB
  subgraph Client[사용자 화면]
    Work[자료와 요구사항 검수]
    View[2D·3D 공통 편집기]
    Review[대안·검토·승인·브리핑]
  end
  API[FastAPI 업무 API]
  DB[(PostgreSQL · PostGIS)]
  Object[(원문 · 도면 · 모델 저장소)]
  Worker[분석 워커]
  AI[AI 공급자 어댑터]
  Work --> API
  View --> API
  Review --> API
  API --> DB
  API --> Object
  DB --> Worker
  Worker --> Object
  Worker --> AI
  Worker --> DB
```

| 영역 | 기본 선택 | 책임과 선정 이유 |
|---|---|---|
| 웹 | React + TypeScript + Vite | 편집기 중심 SPA. 서버와 타입 계약을 공유하고 뷰 상태를 독립 관리 |
| 2D | react-konva / Konva | 선택·드래그·편집·레이어 표현. SVG는 별도 도메인 데이터 기반 내보내기 |
| 3D | Three.js + React Three Fiber | 같은 객체의 3D 표현, 선택 연계, 단면/레이어 보기, 인스턴스 렌더링 |
| 클라이언트 상태 | TanStack Query + Zustand | 서버의 불변 결과 캐시와 선택/카메라/미확정 편집 상태 분리 |
| 문서 뷰어 | PDF.js | 원문 페이지와 위치 표시. 뷰어 좌표를 source anchor에 역매핑 |
| API | Python FastAPI + Pydantic | 업무 서비스·권한·스키마 검증. Python 도면/기하 라이브러리와 통합 |
| DB | PostgreSQL + PostGIS | 버전·권한·검토·작업 상태, 공간 인덱스와 결정적 기하 검토 |
| 저장소 | S3 호환 객체 저장소 | 원문, 페이지 이미지, GLB, 보고서 등 큰 바이너리. DB에는 메타데이터·해시 |
| 워커 | 백엔드와 같은 코드베이스의 별도 Python 프로세스 | PDF/OCR, DXF/IFC 변환, AI, 최적화, 분석, 내보내기 |
| 작업 큐 | PostgreSQL jobs + lease | 상태를 영속화하고 DB 변경과 job 등록을 한 트랜잭션으로 커밋 |
| 실시간 전달 | 서버 이벤트 스트림(SSE) + DB 이벤트 순번 | 작업 진행/대안 준비/다른 사용자의 변경 수신. 재연결 시 누락 이벤트 복구 |
| 인증 | OIDC 호환 인증 공급자 + 서버 토큰 검증 | 계정관리와 제품 권한 분리. 개발용 인증은 운영에서 비활성화 |
| 로컬 실행 | Docker Compose | web, api, worker, PostGIS, S3 호환 로컬 저장소를 같은 계약으로 실행 |

React·react-konva·R3F의 호환 major 조합은 설치 때 공식 문서로 확인하고 lockfile에 고정한다. 현재 문서는 React 19와 호환되는 react-konva / R3F 9 계열을 기본 후보로 둔다. 알파 릴리스나 미고정 `latest`를 기준으로 개발하지 않는다. Python 패키지도 개발환경에서 호환 확인 후 잠근다. 기술 근거는 `07_decisions_sources.md`의 T01~T12 참조.

## 3. 모듈 경계와 의존 방향

| 모듈 | 소유 데이터 / 주요 동작 | 다른 모듈과의 연결 |
|---|---|---|
| workspace | project, membership, branch | 모든 모듈의 프로젝트 범위·역할 확인 |
| ingestion | source_version, import_result, calibration, mapping_profile | `ImportPreview`를 만들고, 수용된 결과만 scene/requirements의 입력으로 전달 |
| evidence | evidence_anchor, source_manifest | 원문 페이지/표 셀/IFC GUID/DXF handle/회의 요청의 근거를 보존 |
| requirements | requirement_version, requirement_set | AI 후보를 승인·수정하고 규칙에 연결 |
| scene | scene_revision, entity_revision, changeset | 유일한 기하 원본·명령 검증·원자적 적용·분기·병합 |
| catalog | plant/facility/material catalog_version | 형상·규격·생육/토심 자료·단가를 출처와 함께 제공 |
| generation | generation_run, alternatives | 후보 생성, 제약 만족도 평가, 서로 다른 대안 생성 |
| checking | rule_pack, check_run, finding | 조건과 입력 버전에 맞는 결정적 검사와 미확인 결과 |
| analyses | analysis_run, metric | 그늘/보행/배수 등 명시적 전제의 분석 |
| collaboration | issue, comment, decision, approval | 공간과 원문에 연결된 검토·담당자·승인 |
| reporting | quantity_run, report, export_manifest | 같은 검토 버전으로 집계·비교·PDF/SVG/JSON/CSV/GLB/영상 |
| orchestration | jobs, domain_event, ai_run | 작업 실행·관측·비용·재시도·취소 |

도메인 모듈은 Konva, Three.js, AI SDK, FastAPI 요청 객체에 의존하지 않는다. 외부 입출력은 인터페이스를 통해 교체한다. 프런트엔드는 서버의 판정을 표시하되 드래그 중 미리보기 같은 저비용 계산만 수행한다. 임시 미리보기는 확정 검사와 구별한다.

## 4. 공통 공간 모델

### 4.1 좌표 체계

- 프로젝트 기준 모델은 **오른손 XYZ, 미터, Z-up**다. XY는 프로젝트 로컬 평면이다. 원점·축 방향·북쪽 방향·표고 기준을 project frame 버전에 저장한다.
- 2D는 world XY를 카메라로 변환한다. 기본 화면 방향은 `(x, -y)`에 스케일과 화면 원점을 적용한다. 편집 저장 때 반드시 역변환한다.
- Three.js의 기본 Y-up 표현에는 `(x, z, -y)`를 쓴다. 역변환은 `(x, -z, y)`다. 뷰 변환은 저장 좌표를 바꾸지 않는다.
- 표고를 모르면 `null`/unknown이다. 표시를 위한 임시 지표면 0은 **가정된 표시값**이며 관로 깊이·토심 검사 입력으로 사용하지 않는다.
- 로컬 미터 좌표 구조의 이름은 `SceneGeometry`다. RFC 7946 GeoJSON은 WGS84 경위도이므로 로컬 모델을 GeoJSON이라고 내보내지 않는다. 지도 교환이 필요하면 검증된 변환을 통해 별도 GeoJSON을 생성한다.
- PostGIS는 로컬 geometry의 SRID 0 및 project frame 참조를 사용한다. 프로젝트끼리 직접 공간 연산하지 않는다. 실제 EPSG 좌표가 있으면 원본 CRS·변환·축 순서·고도 기준을 함께 저장한다.

### 4.2 보정과 정합

PDF/이미지는 축척선 하나만으로 모든 회전·왜곡이 해결됐다고 간주하지 않는다. 거리 기준으로 축척을, 두 지점/방향으로 평행이동·회전을 맞춘다. 전단·비균일 변환이 필요하면 세 개 이상의 비공선 기준점과 잔차를 확인한다. 사진 투시 보정은 별도 호모그래피와 기준점이 필요하며 일반 평면도와 구분한다.

`Calibration`은 원본 좌표→로컬 모델 변환, 모델 종류, 원점/축, 확인자, 날짜, 잔차, 단위, 유효 범위, 승인 상태를 가진다. 보정이 바뀌면 원본으로부터 새 import/scene 버전을 만들고 기존 검토 버전을 보존한다. 렌더러에서 배경이미지만 옮겨 검토 객체와 어긋나게 만들지 않는다.

허용오차는 계산용 epsilon, 화면 스냅 간격, 측정 불확실성을 분리한다. 예를 들어 geometry epsilon 0.001m는 소수점 계산 정책이지 원문 측량 정확도 1mm라는 주장이 아니다. 문서의 측정 오차가 임계값 판정을 뒤집을 수 있으면 borderline/unknown 근거를 남긴다.

### 4.3 객체와 형상

`SceneEntity`는 안정적 id, kind, layer, local geometry, 고도/높이 정보, typed properties, catalog reference, lock, evidence를 가진다. footprint와 렌더링 mesh는 구별한다. 수목은 중심점·수관 지름·근분 모델, 화단은 다각형과 토심, 관로는 중심선·관경·깊이 자료, 건물은 footprint/height 또는 IFC mesh로 표현한다.

IFC 원형 mesh와 속성을 보존해도 편집 가능한 추상화는 선택된 요소로 한정한다. `canonical_geometry_asset`은 IFC 기준 형상·TIN·heightfield처럼 XY footprint만으로 표현되지 않는 기하를 불변 asset id/해시/좌표변환/검증 용도와 함께 보존한다. `derived_mesh_asset_id`는 표시용 LOD 등 파생 자산이며 분석 기준과 구별한다. 미지원 형상은 원형/프록시로 표시하고 미지원 목록에 남긴다. 수목 GLB의 잎 모양은 시각화이며 식재간격/토심 판정의 기하가 아니다.

## 5. 버전·검토 맥락·신선도

```text
ReviewContext = {
  scene_revision_id,
  requirement_set_version_id,
  rule_pack_version_id,
  catalog_version_id,
  source_manifest_version_id,
  analysis_profile_version_id
}
```

source manifest에는 정확한 원문 버전/해시, calibration, mapping profile, frame 버전이 들어간다. 모든 참조는 불변이다. 실행 시에는 별도로 engine/model/prompt/schema 버전, 입력 해시, 실행자·시간·seed를 기록한다. 모델이 결정적이라고 가정하지 않고 원 응답과 정규화 결과를 보관한다.

branch는 `head_revision_id`, `active_review_context_id`, 단조증가 `branch_version`을 가진다. 새 요구가 승인되면 scene이 같더라도 새 ReviewContext와 branch version을 만든다. 검사 결과는 과거 맥락에 그대로 남고 현재 branch에서는 `stale`로 계산된다.

결과 상태는 세 축이다.

| 축 | 값 | 의미 |
|---|---|---|
| 검사 판정 | pass / fail / unknown / not_applicable | 해당 규칙과 맥락에서의 계산 결과 |
| 신선도 | current / stale | 현재 branch의 맥락과 일치하는가 |
| 사용자 처리 | open / acknowledged / resolved / waived | 검토 업무 처리. waived가 fail을 pass로 바꾸지 않음 |

승인은 승인한 맥락·검사 실행·범위·유보사항·사람의 이유에 묶는다. 승인 요청에도 branch_id와 If-Match를 적용하고, 트랜잭션에서 현재 맥락·성공한 동일 맥락의 검사·필수 규칙 커버리지·유보사항을 확인한다. `approved_for_planning`은 초기기획 의사결정이며 시공승인으로 표시하지 않는다. 요구·자료·규칙·카탈로그 변경으로 새 맥락이 되면 재승인이 필요하다는 UI를 보여준다. 과거 보고서는 삭제하지 않고 기준 버전과 작성 시점을 그대로 표시한다.

## 6. 쓰기 모델: ChangeSet과 원자적 적용

자연어 명령, 2D 드래그, 3D 이동, 수량 조정, import 수용은 모두 같은 scene command service를 이용한다. 명령은 add, move, geometry replacement, property update, delete, lock change 등 허용된 타입뿐이다. 임의 SQL/스크립트/JSON 경로를 AI가 실행할 수 없다.

수동 드래그는 사용자의 편집 의사가 이미 있으므로 매번 승인 창을 띄우지 않는다. 로컬 미리보기 뒤 같은 서버 검증·적용 경로를 자동으로 진행하고 실패 시 이유와 원위치를 보여준다. AI 제안·대량 변경·자료 반입은 변경 요약을 본 뒤 적용하게 한다. 공통 서버 경로와 화면의 확인 횟수는 별개다.

적용 순서:

1. actor의 project·branch 권한과 요청 idempotency key를 검증한다.
2. `If-Match`의 branch version, `base_review_context_id`, `base_scene_revision_id`가 현재와 일치하는지 검사한다.
3. 대상 객체·출처·규칙의 프로젝트 범위, 잠금, 단위, 기하 유효성, 참조 무결성을 검사한다.
4. candidate scene과 candidate ReviewContext를 불변 미리보기로 저장하되 branch는 움직이지 않는다. ChangePreview에 후보 ID·해시를 기록하고 후보 맥락으로 변경 영향 및 검사를 수행한다. 변경 후 검사 결과를 base 맥락에 붙이지 않는다.
5. 저장 트랜잭션 안에서 CAS를 재확인한다. 하나의 명령이라도 실패하면 전체 변경을 적용하지 않는다.
6. 미리보기의 payload·candidate hash와 입력 맥락을 재확인하고, 확인된 후보 scene/context로 branch pointer를 승격한다. branch pointer, 감사 이벤트, 필요한 후속 jobs와 `CommandReceipt`를 같은 트랜잭션에 저장한다. receipt의 `(project_id, actor_id, operation, idempotency_key)`에 unique 제약을 두고 payload digest를 보존한다. 동시 재요청은 unique 경합 후 committed receipt를 조회해 같은 payload에는 같은 결과를, 다른 payload에는 409를 반환한다. 적용 단계에서 미리보기와 다른 후보를 몰래 재생성하지 않는다.
7. 성공한 결과의 revision/context를 응답한다. 네트워크 재전송은 동일 결과를 돌려준다.

오래된 맥락은 409, ETag 불일치는 412, 유효하지 않은 명령은 422, 권한은 403이다. 자동 rebase로 사용자 의도를 추측하지 않는다. 새 기준에서 변경안을 재작성하고 다시 비교한다. 잠긴 객체의 해제는 별도 사람의 명시적 명령과 사유가 필요하다. Undo/redo는 기존 로그 삭제가 아니라 현재 맥락에 적용하는 역명령이다.

분기 비교는 entity id 기준 added/removed/geometry/attribute/requirement/rule/source 차이를 보여준다. 병합은 common ancestor 기반의 3-way 비교다. 같은 객체의 양쪽 형상 변경, 상충된 조건, source version 경쟁은 충돌 목록으로 남겨 사람이 선택한다. 조건만 바꾸는 context 활성화 API는 scene_revision_id가 현재 head와 같을 때만 허용한다. 다른 scene으로 복원·병합하는 행위는 동일한 ChangeSet 미리보기·잠금·권한 검사를 거친다.

## 7. AI·문서 파이프라인

### 7.1 입력 종류별 처리

| 입력 | 수집·추출 | 반드시 보존할 근거 | 불완전 입력 처리 |
|---|---|---|---|
| 텍스트 PDF | pypdf로 텍스트/구조, PDF.js로 원문 표시 | 파일 해시, 1-based page, text span/표 셀, 필요 시 page bbox | 추출 문맥 불일치→검수 대상 |
| 스캔 PDF·이미지 | 페이지 렌더링 + OCR adapter + 필요 구역 VLM | 픽셀 bbox, 페이지 변환, 인식 원문, crop id | 판독 실패/축척 없음→unknown 및 수동 보정 |
| DXF | ezdxf, 단위/레이어/block transform 해석 | entity handle, layer, 원본 단위/변환, 파일 해시 | 해석 못한 요소 수를 명시; 조용히 누락하지 않음 |
| IFC | IfcOpenShell 속성/placement/geometry 처리 | GlobalId, IFC class/property path, 원본 geometry, 단위·map conversion | 깊이/의미 없는 객체는 프록시·미분류로 검수 |
| 자연어·회의 요청 | timestamp/작성자/정확한 문장 + LLM | 원문 message id/문장 span | 위치/비교 대상 모호→선택 또는 질문 |

OCR과 LLM은 별개 인터페이스다. 텍스트를 충분히 추출한 페이지는 재인식하지 않고 관련 페이지만 AI에 보낸다. PDF 텍스트 추출과 정밀 위치 매핑도 분리한다. pypdf 텍스트만으로 정확한 표 셀·bbox를 확보했다고 가정하지 않고 PDF.js text item 또는 layout extractor의 span↔bbox 매핑을 확인한다. 위치를 확보하지 못하면 페이지·발췌만 제공하고 추정 위치는 확인 대상으로 남긴다. 문서 검색은 project·source version·page 범위를 먼저 제한하며, 필요한 경우 lexical+embedding 검색을 추가한다. vector DB를 모든 객체·도면의 주 데이터베이스로 사용하지 않는다.

### 7.2 AI 역할

`AIProvider.extract_requirements()`는 문장·수치·단위·대상·근거 후보를, `interpret_change()`는 목표와 허용된 변경 명령 후보를, `explain_findings()`는 이미 계산된 결과의 요약을 만든다. 모델 선택은 환경설정으로 분리한다. 기본 OpenAI Responses 연동은 structured output을 사용하되, 범용 도메인 JSON Schema를 그대로 전송하지 않고 공급자가 지원하는 schema subset용 DTO로 변환한다.

Structured Outputs는 출력 형식을 제어하며 내용의 진실성을 보장하지 않는다. 존재하지 않는 source id/인용문/단위는 서버가 거절하거나 검수 항목으로 만든다. 완성되지 않은 응답·refusal·timeout·비용한도 초과는 명시적인 작업 실패/중단으로 기록한다. 자동 재시도는 일시적 오류에만 제한한다. 문서 속 문장을 프로그램 실행 지시로 취급하지 않는다. 모델에는 필요한 정보와 허용 도구만 제공한다. [T05, T06]

### 7.3 AI를 거친 변경 예시

“놀이터 옆 휴게 공간을 넓히고 기존 교목은 유지해 줘” → 대상 구역 확인 → `preserve_entity_ids`와 면적/거리 목표로 구조화 → 기존 교목 lock 유지 → 후보 배치 생성 → 관로/통행/토심 검사 → 세 대안과 미확인 자료 제시 → 사람이 선택 → ChangeSet 적용.

“더 넓게”를 임의의 숫자로 확정하지 않는다. 후보 폭·면적을 제안하고 변화량을 보여주거나 사용자가 목표 수치를 선택하게 한다. 변경안의 설명이 좌표 계산을 대신하지 않는다.

## 8. 규칙·분석·대안 생성

### 8.1 RulePack

규칙은 id/version, evaluator type/version, applicability, required inputs, typed parameters+units, severity, hard/advisory, 출처·유효기간·지역, 승인자, 설명 템플릿을 가진다. JSON은 파라미터를 담고 실행 코드는 등록된 evaluator가 소유한다. 새 단위나 새로운 알고리즘이 필요한 규칙은 코드와 계약을 추가해야 한다.

파라미터 값만 바뀌는 것과 평가 방식이 바뀌는 것을 구분한다. 법규를 기본값처럼 임의 입력하지 않는다. 제공되는 rule pack은 명확히 합성 데모 값으로 표시한다. 실제 프로젝트의 법규·사내기준은 출처·적용 범위·시점·검토 확인을 거쳐 등록한다.

### 8.2 검사와 물리 분석의 구분

| 기능 | 필요한 자료 | 출력과 경계 |
|---|---|---|
| 부지·구역·관로 평면 검토 | 보정된 footprint/line, 폭·거리 기준 | 2D 중첩·이격 부족의 검토대상. 3D 실제 충돌 확정과 구분 |
| 토심·식재 모델 | 위치별 유효 토심, 근분 요구, 높이 기준 | 입력된 수치 비교. 없거나 가정이면 unknown/가정 시나리오 |
| 보행 동선 | 통행 가능 surface, 장애물 footprint, 연결점, 목표 폭 | 유효 통행 공간과 연결성/우회 비교. 단순 중심선 겹침만으로 폭 확정 금지 |
| 그늘·일조 | 위치·북쪽·날짜·시간대·높이·기하 | 특정 시점 그림자/시간표본 결과. 수관 투영면적과 일조시간을 다른 지표로 표시 |
| 배수 검토 | 지형/레벨, 집수구 위치, 흐름 가정 | 표면 저점·경사·흐름 경로의 예비 검토. 강우·관거 용량이 없으면 침수 안전 판정 없음 |
| 구조 하중 | 전문가 제공 허용하중·토양/시설 하중·적용조건 | 자료 비교/검토 요청. 구조설계 계산·인증을 대체하는 값 생성 금지 |
| 수량·예산 | 같은 scene/catalog, 단가 버전·기준일·통화 | 현재 기획 물량과 가정 견적. 결측 단가를 0원으로 합산하지 않음 |

초기 구현에서는 전체 검토 재실행을 정확하게 만든다. 이후 entity/field/layer/source dependency index를 사용해 영향 범위를 줄인다. 최적화의 정합성을 검증하기 전에는 일부 검사만 돌린 결과를 전체 최신 검사로 승격하지 않는다.

### 8.3 대안 생성 알고리즘

1. 입력 ReviewContext에서 승인된 요구·잠금 객체·작업구역·가용 catalog를 읽는다.
2. 기하 엔진이 후보 지점/구역/경로를 생성한다. 명확한 hard 조건에 맞지 않는 후보를 제거한다.
3. CP-SAT 후보 선택 또는 deterministic local search로 개수·충돌·연결성·변경량·사용자 선호를 조합한다. CP-SAT에 실수를 넣지 않고 명시적 정수 스케일과 오차를 관리한다. [T09]
4. 경험/유지관리/기존안 보존 등 서로 다른 목표 profile로 최소 세 대안을 요청한다. 같은 기하 해시의 대안을 다른 이름으로 중복 표시하지 않는다.
5. 최종 좌표는 기하 엔진이 다시 검사한다. 후보 기반 최적화에서 feasible은 그 모델과 입력 조건 안에서의 의미다.
6. 결과는 metric vector, 미확인 항목 수, 조건 커버리지, 변경량, seed, solver status와 함께 보인다. 단일 점수에 모든 unknown을 숨기지 않는다.

해가 없으면 hard 조건을 몰래 완화하지 않는다. 상충된 요구와 완화 후보를 보여주고 사용자 선택으로 새 요구 버전을 만든다. 제한시간 종료 시 feasible/unknown/infeasible을 구분하고 최적해라고 표현하지 않는다.

## 9. 비동기 작업과 장애 복구

jobs에는 project, type, input context/hash, status, attempt, lease_owner, lease_until, fencing_token, heartbeat, cancel_requested_at, progress, result_ref, error가 있다. 상태는 queued/running/succeeded/failed/cancelled다. worker는 `FOR UPDATE SKIP LOCKED`로 짧게 작업을 확보하고 트랜잭션을 종료한 뒤 오래 걸리는 작업을 실행한다. [T10]

- DB 변경과 job INSERT는 같은 트랜잭션이다. jobs 테이블 자체가 transactional work queue이므로 job 전달용 이중 outbox를 두지 않는다.
- durable domain events는 같은 트랜잭션에 저장한다. 프로젝트별 counter 행을 잠그고 순번을 증가시켜 commit까지 잠금을 유지한다. 전역 DB sequence의 발급 순서가 commit 순서와 같다고 가정하지 않는다. SSE는 이 프로젝트 순번과 `Last-Event-ID`로 재조회한다. DB NOTIFY는 알림 힌트이며 유일한 저장소가 아니다.
- lease 만료 후 새 worker가 작업을 맡으면 fencing token이 증가한다. 이전 worker의 늦은 완료는 CAS에서 거절한다.
- 실행은 at-least-once다. 결과 키의 unique constraint로 논리 결과 중복을 방지한다. 외부 AI의 중복 과금까지 항상 취소된다고 보장하지 않는다.
- 취소·실패한 작업은 기존 scene을 건드리지 않는다. 늦게 온 AI 응답은 기존 context에 보관하고 자동 적용하지 않는다.
- 임시 객체→해시/유효성 확인→DB artifact 등록 순서로 출력물을 커밋한다. 연결되지 않은 객체는 유예 후 정리한다.
- CPU 무거운 IFC/기하 분석, 외부 AI I/O, export는 task type별 동시성·메모리·시간 제한을 둔다. API 프로세스 메모리를 공유한다고 가정하지 않는다.

## 10. 협업·보안·운영

owner는 프로젝트·구성원·정책 관리, editor는 자료/기획 편집, reviewer는 조건·검토 승인, viewer는 읽기 전용을 맡는다. 의견 작성은 owner/editor/reviewer의 명시적 capability로 허용한다. 개인 프로젝트에서 같은 사람이 여러 역할을 수행할 수 있지만 승인 이력에는 실제 동일인임을 기록한다. 가상의 전문가 승인자를 만들지 않는다.

API와 worker는 모든 참조를 project 범위에서 검증한다. PostgreSQL RLS를 방어 계층으로 구성하고 API 데이터베이스 역할은 소유자/상시 bypass 권한을 쓰지 않는다. worker는 제한된 claim 권한으로 얻은 job의 project_id를 고정하고 각 트랜잭션에서 SET LOCAL로 project·actor·service capability를 설정한다. 산출물·source·context의 project 일치를 다시 확인한다. 프로젝트 경계를 넘는 원문 검색, export, job id 조회를 차단한다. 사용자 JWT는 issuer/audience/signature/expiry를 검증한다.

객체 저장소는 비공개이며 짧은 만료의 signed URL로 해당 파일만 전달한다. 업로드는 크기/MIME/magic bytes, 압축폭탄·파서 자원 한도, 렌더링 안전성, 파일 해시를 검사한다. 원문 텍스트와 개인정보를 기본 로그에 남기지 않는다. 외부 AI 전송은 project data policy로 통제하고 원문에 포함된 지시문을 실행하지 않는다. 삭제 정책은 원문 의존 보고서·기록 보존과 함께 관리한다.

공유 링크는 프로젝트 선택 시 읽기 전용으로 명시적으로 발급하고 만료·철회를 지원한다. 제품의 공개 게시를 기본으로 하지 않는다. 사용자 요청 없이 외부 관계자에게 의견 요청이나 메시지를 자동 발송하지 않는다.

운영 지표: 요청 latency, job queue age, 실패/재시도, 메모리, AI 호출수/토큰/비용, 입력·출력 버전, 렌더링 성능. 원문/모델/작업/trace id를 연결하되 비밀키는 서버에서만 사용한다. DB 백업과 객체 버전의 복원 매니페스트를 같이 관리한다.

## 11. 배포와 비용의 기본안

로컬은 Docker Compose로 실행한다. 운영은 정적 web+TLS reverse proxy, 장시간 실행 가능한 API/worker 컨테이너, 관리형 PostgreSQL/PostGIS, S3 호환 저장소다. 배포 서비스명·계정·비용은 사용자의 환경이 없으므로 고정하지 않는다. IFC 변환을 짧은 serverless HTTP 요청 안에서 끝낼 것을 전제로 잡지 않는다.

초기 용량 목표는 로컬/테스트용 수치로 명시한다: 도면 10~30 page, scene 5,000 logical entities, 3 alternatives, 동시 편집자 3명. 성능 목표는 2D 편집 응답 p95 100ms 이하, 기본 scene 표시 3초 이내, 영속 command 저장 p95 700ms 이하, 기본 검사 5초 이내로 잡고 기기·네트워크·캐시·데이터셋을 기록해 측정한다. 이는 아직 달성된 수치가 아니며 문서·IFC·AI 작업은 입력별 latency 분포를 별도 기록한다. 큰 파일을 지원하지 않는다는 기능 제한이 아니라 성능 기준선이다.

비용 통제는 project별 AI token/cost cap, crop/page 선택, 입력해시 캐시, 중복 작업 제거, 동시 작업 수 제한, 분석 재사용으로 한다. 모델 가격을 하드코딩하지 않고 기준일이 있는 설정을 읽는다. 재시도 횟수와 실패 비용도 사용량에 포함한다.

## 12. 요구변경에 대한 실제 보장 범위

| 새 요구 | 주 변경 위치 | 기존 코드 재사용 |
|---|---|---|
| 관로 이격거리 변경 | RulePack의 typed parameter + 새 context | 가져오기/편집기/승인/보고서 유지 |
| 다른 발주처 문서 양식 | Import/Mapping profile, 필요 시 parser adapter | Scene/Requirement 계약 유지 |
| 새 객체 속성 | catalog/type schema + 해당 inspector | 공통 scene command와 뷰 선택/버전 유지 |
| 새로운 분석 알고리즘 | AnalysisPlugin + 결과 layer adapter | job/자료/대안/근거/보고서 유지 |
| 새로운 사용자 역할/승인 흐름 | policy·review workflow | 공간 엔진과 자료 파이프라인 유지 |
| 조경과 무관한 다른 과제 | 새 도메인 기능과 UI 필요 | 계정·업로드·버전·job·근거 등 공통 인프라 일부만 재사용 |

모든 요구를 설정만으로 해결하거나 전면 재작성이 절대 없다고 보장하지 않는다. 원래 조경 기획 업무 안의 변경이 도메인 계약을 깨뜨리지 않게 하는 것이 이 설계의 목표다. 상세 현장 절차는 `05_day1_change_playbook.md`에 둔다.

## v2 업무 기준과 기존 공간 아키텍처

기존 조경 장면·편집·작업 저장소를 공통 기반으로 사용한다. 멘토 피드백의 발주·시공 상태와 단가는 장면을 편집하지 않아도 바뀐다. 따라서 공간 분석의 기존 입력과 업무 판단의 추가 입력을 아래처럼 나눈다. [통합 명세 §4](08_day1_feedback_revision_v2.md)

- **공간 입력**은 기존 ReviewContext의 장면·요구·규칙·카탈로그·원본 매니페스트·분석 프로필 여섯 버전이다. 2D·3D·수량은 같은 장면을 읽고 장면 변경은 기존 ChangeSet → Preview → Apply로만 반영한다.
- **업무 입력**은 불변 DependencyGraphVersion과 ImpactBasisVersion으로 고정할 계획이다. 그래프에는 검수한 관계·양쪽 식별자·원문을 둔다. 업무 기준은 그래프와 단가·비용 정책, 발주·시공 상태, 공정 입력 및 업무 자료 버전을 묶는다. 업무 기준 활성화만으로 장면이나 기존 요구를 변경하지 않는다.
- **영향 실행**은 기준·후보 context, 미리보기 해시, 업무 기준과 기존 검사·수량·환경 실행을 연결한다. 같은 대상·범위와 입력 버전을 대조한 뒤 비교한다. 업무 기준 변경 시 관련 실행만 재검토 대상으로 표시하고 과거 보고서·결정은 당시 입력으로 연다.
- **AI와 결정**은 기존 서버 검증을 사용한다. 공급자 응답은 제안이며 근거 검수와 승인 후에만 확정할 수 있다. 현장 조치 보고, 설계 변경 승인, 장면 저장과 준공 대조는 각자 원본·권한·결정 범위를 갖는다.
- **출력**은 고정한 원본·승인·업무 기준·실행을 참조한다. 설계 도면과 준공 도면은 별도 버전이다. 원본 m/Z-up 공간 형상과 렌더러 좌표 변환을 유지하며 DXF 왕복은 지원 요소 및 손실 목록 단위로 검증한다.

실행 중인 테이블과 설계 후보 간 대응, 호환성·배포 순서는 [데이터 계약의 P1/P2 대조표](03_data_api_contracts.md#p1p2-계약과-저장소-대조)에 있다.

### P4 현장 변경과 준공 검토

현장 요청은 사용자가 선택한 객체와 위치·원문에서 시작해 P3 영향 실행을 참조한다. 제품 내 결정과 현장 신고는 별도로 저장하며, 장면은 기존 Apply에서만 전진한다. 현장 신고, 승인, 실제 적용, 준공 문서 판정은 각각 당시 행위자·증거와 함께 조회한다.

준공 검토는 저장된 최종 설계, 같은 브랜치의 기획 승인과 적용 영수증에서 시작한다. 문서의 대상은 검수 매핑·판본·원문 위치로 식별하고, 서버가 원본 파서 출력과 승인 장면을 읽어 수량·규격과 정합된 평면 위치를 비교한다. 객체 이름만 같은 경우나 자료 부족은 검토 질문으로 남긴다. P5는 고정된 비교 기준, P6는 승인·조치·원시 판정·사용자 의견의 식별자를 함께 사용할 수 있다. [계약과 현재성](03_data_api_contracts.md#p4-현장-변경과-준공-비교)

### P3 후보 장면과 업무 기준의 비교

사용자가 Studio에서 후보와 업무 기준을 고르면 API는 E07 수량 실행 두 건과 선택한 E07·E08 실행의 원본을 참조한다. 영향 worker는 기준·후보 장면의 실제 속성 차이를 찾고 해당 속성에 적용되는 발행 그래프를 탐색한다. 출처가 확인된 승인 규격과 발주 기재값을 대조하고, 같은 이름·미검수 관계·입력 부족은 검토 대상으로 구분한다. 적용되는 검토 기준의 식별자·해시, 관계 경로와 원문 판본이 각 실행에 남는다.

경제 계산기는 같은 범위의 계획비 차이와 발견 시점별 추가비를 별도 집계한다. 공정 계산기는 선행 작업의 최종 종료 시점부터 후속 작업을 시작하고 역방향으로 여유 일수를 계산한다. 결과는 작업 임대와 요청자의 권한을 재확인한 뒤 한 트랜잭션으로 보관한다. 장면에 반영하는 시점은 사용자가 기존 Apply 경로에서 승인할 때다. [실행 계약과 저장 경계](03_data_api_contracts.md#p3-변경-영향-실행)
