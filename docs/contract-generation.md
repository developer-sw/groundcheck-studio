# 계약 생성과 합성 자료 일치 검증

필드와 열거형은 `contracts/domain.schema.json`의 JSON Schema 2020-12 정의에서, HTTP 경로·헤더·본문은 `contracts/openapi.yaml`에서 읽는다. API 1.11.0은 공통 도메인 정의 228개와 HTTP 작업 144개를 포함한다. 환경 분석은 고정된 프로필·검토 맥락으로 작업을 생성하고 위치별 결과와 과거 이력을 제공한다. 외부 전문 결과의 JSON 형식도 같은 계약으로 검증한다. 검사·수량 요청은 대상과 비교 기준의 ReviewContext를 지정한다. 결과에는 실행 해시와 입력 버전, 판정이나 수량이 담긴다. 조회 시점의 최신 여부와 이슈 처리 이력도 각각 읽을 수 있다. 자연어 제안의 일부를 수정하거나 제외하면 새 제안과 ChangeSet을 발급한다. 미리보기와 승인은 기존 장면 편집 계약을 따른다.

DXF 반입 요청에서 `cad_mode=instances`를 선택하면 판독기 3의 블록 정의·배치를 원본 판본별로 기록한다. 기존 요청은 기존 판독기를 사용한다. 승인한 DWG 원본과 로컬 DXF 변환본은 `CadConversion`에서 두 판본의 해시·도구·옵션·handle 대조 범위로 연결한다. `CadBundle`은 프로젝트가 선택한 판본과 외부참조별 배치·정합 상태를 고정한다. 같은 참조를 여러 위치에 놓은 경우 `placement_calibrations`로 해당 삽입 경로의 검수 기준점을 따로 지정할 수 있다. `cad-definitions` 조회의 `reader_version` 기본값은 3이며 같은 원본의 표시 정의를 해당 판독기 판본으로 열 수 있다. 편집 객체의 공간 형상은 장면 판본에 보존된다. 식재 경계의 `cad_measured_areas`는 PostGIS 객체별 면적이다. 경계가 겹치거나 도면 간 정합이 보류된 합계는 `quantity: null`과 검수 사유를 반환한다.

## 재생성

루트에서 아래 명령을 실행한다. 코드 생성기는 OpenAPI의 경로·요청·응답 타입을 만들고, 같은 경로 타입과 서버 주소를 기본값으로 사용하는 fetch 클라이언트를 생성한다. 수동 수정은 다음 생성 때 덮어쓴다. [openapi-typescript Node API](https://openapi-ts.dev/node) · [openapi-fetch](https://openapi-ts.dev/openapi-fetch/api)

```powershell
npm.cmd ci
npm.cmd run generate:contracts
git diff --exit-code -- packages/contracts/generated
```

## Python과 TypeScript의 일치 확인

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tools/requirements.txt
.\.venv\Scripts\python.exe tools/validate_contracts.py
$env:PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
npm.cmd run test:contracts
```

`demo_bundle.json`과 `change_set.json`을 두 언어에서 독립적으로 검증한다. 생성 타입을 사용하는 TypeScript와 Python이 각각 15개 객체의 정점, 미터 단위 이동량, 높이 상태를 읽고 두 수목에 예제 이동을 적용한다. 이어서 각 정점의 표시 좌표 (x, z, −y), 여섯 버전의 검토 맥락 및 객체 ID가 양쪽에서 일치하는지 비교한다. 미확인 z는 null로 유지한다. 별도 앱·DB 시험 결과는 [수용 결과](acceptance-results.md)에 기록한다.

`scripts/observe-studio-contracts.mjs`는 브라우저가 호출한 API의 경로 인자, 멱등성 키, If-Match, 요청·응답 본문, 응답 코드와 브랜치 ETag를 OpenAPI와 대조한다. 기존 첫 저장 시험은 필수 작업 7개를 검사한다. 확장 편집 시험은 프로젝트 생성부터 실행 취소까지 검사하며, 최신 로컬 실행에서 서로 다른 작업 18개를 관측했다.

## 반입 기준 SHA-256

| 파일 | 해시 |
| --- | --- |
| GroundCheck_Studio_Design_v1.zip | `dc878a9b02adf718313bce3905a9bb768babf0d73322a784d63f3b60b71ee932` |
| contracts/domain.schema.json | `995c564c66715d1c476c8bf48928d029c6258e5430267b6924858ced6592dfad` |
| contracts/openapi.yaml | `cfc0e477cabbc4f207cc33e87693ef9a6cc6a892c267a4d0e424d59e7ca6e951` |
| fixtures/demo_bundle.json | `9f55d4e391934caedcaf20f94309bc0e1ee4c5c6be56348aff2ef61e19303f5b` |
