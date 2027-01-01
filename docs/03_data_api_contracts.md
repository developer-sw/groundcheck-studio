# GroundCheck Studio 데이터·API·상태 계약 v1.0

### GC-07 건물 차폐와 직사광

`POST /projects/{project_id}/scenes/{revision_id}/sunlight`는 `SunRequest`를 받아 `SunStudy`를 반환하는 읽기 전용 연산이다. 일반 POST와 같이 `Idempotency-Key`를 요구한다. 재시도는 판본을 발급하지 않는다. 프로젝트, 알고리즘, 요청 전체, 입력 파일 ID·해시, 보정 행렬과 두 장면의 객체로 계산 키를 만든다. 서버 캐시는 권한과 보정 재검사 후에만 재사용한다. 검토 보류는 별도 이슈로 저장한다.

- 입력 순서는 건물 기준, 구적, 교목, 관목·초화, 시설이다. 보정·프레임이 같은 비교 장면만 허용한다. `primary/`, `planting/` 뒤의 원문 경로를 서버가 해석한다. 직접 입력은 `probe:`와 보정된 장면 XY(m)를 함께 준다. 검토점은 최대 24개다. 건물 바닥·경계 또는 단지 밖의 점은 자료 부족이다.
- CAD 방위각은 원본 +Y에서 시계 방향이다. 북쪽 표시는 중첩 INSERT 및 배치 뷰포트의 회전 근거다. 날짜 가정은 진방위각에 선택한 북쪽 회전을 더한 후 보정의 회전을 한 번 적용한다. 평면의 화면 Y 반전과 3D의 (X,Z,−Y) 변환·표시 원점은 수치 계산에 들어가지 않는다.
- 상대 지면 0 m에서 광원 방향은 (sin A, cos A), 높이는 d tan e다. 첫 벽과 지붕 접촉 및 동률 허용오차는 1e−8 m다. 낮은 지붕 통과와 동률 접점을 구분한다. 기하 고도 0° 이하는 야간, 90°에서 외부 지면은 직사 가능하다. 태양 중심과 무굴절, 해발 0 m, ΔT 67 s를 가정한다. 현지 08시 이상 18시 미만 각 분의 30초를 표본으로 쓴다. 존재하지 않거나 중복되는 현지 시각은 보류한다.
- 각 구역의 바닥, 반대 방향으로 H/tan e 이동한 지붕과 벽 투영을 합쳐 단지 외부 지면에 자른다. 건물 바닥은 별도 집계한다. 두 판본은 공통 외부 지면에서만 차폐 차이를 구한다. `only_ground_m2`와 `other_only_ground_m2`는 각자에만 있는 비교 제외 지면이다. 곡선 근사와 경계 보정은 원본 판독 한계를 따른다.
- `zones`는 승인된 구역, `maximum`은 같은 경계에 동별 최고 높이를 덮은 대조군, `reference`는 선택한 다른 판본이다. `trees`는 교목도 순서 뒤에 비교도의 미대응 경로를 붙인다. `tree_states`는 이 순서와 같고 `timeline`은 요청 지점별 시간 순서다. 값은 clear, night, unknown 또는 첫 차폐 객체 ID와 구역 ID를 슬래시로 이은 문자열이다. 구역이 없는 건물은 끝에 슬래시만 붙는다. 면적·시간·그늘은 표준 GLB, 저장 장면이나 수량에 추가되지 않는다.

### GC-06 조경 판본과 비교 범위

`GET /projects/{project_id}/scenes/{revision_id}/landscape`는 네 개의 `source_version_id`를 `green`(구적), `primary`(교목), `planting`(관목·초화와 비교 교목), `facility`(시설)로 받는다. 건물 증거에서 얻은 공통 CAD 원본과 보정 ID가 기준이다. 장면과 원본의 프로젝트·읽기 권한을 파싱 전후 확인한다. DXF 바이트 해시를 대조하고 내부에서 만든 고정 역할 묶음만 격리 판독한다. 외부참조 경로는 열지 않는다. 네 도면의 선언 단위, 모형 공간의 공통 직접 참조 한 개와 항등 변환을 요구한다. 다른 등록 방식은 별도 정합 검토가 필요하다. 같은 참조명만으로 현장 좌표를 보증할 수 없어 사용자도 파일과 기준점을 확인해야 한다.

- `SiteStudy`는 판본·해시, 원본에서 장면 미터로 가는 행 우선 행렬, `SiteLayers`, 해당 판본의 건물과 기호 간 평면 검사 결과를 담는다. 원문 키에는 역할과 활성 삽입 경로를 사용한다. 화면에서는 같은 원점을 한 번 빼고 3D의 수평면에 (X, −Y)로 대응한다.
- 교목 배치의 코드·규격과 위치가 일치하는 원문을 일대일로 소거한다. 정확 일치와 도면 변환의 미소 오차 범위 일치, 모호한 대응을 구분한다. 잔여 그룹의 중심 거리로 개별 이동을 추론하지 않는다. 교목도만 집계하고 비교도, 범례, 공통 배경을 제외한다. W가 없으면 화면에만 기호를 대용한다.
- 면적은 원문 곡선, 표현은 구멍과 표시 보정을 반영한 별도 면을 쓴다. 식재 구역의 질감과 시설 높이는 표시용이다. 층수·표고·수량·공사비·표준 GLB와 장면을 바꾸지 않는다. 검토 보류는 해당 분기의 기존 이슈 생성 경로에서만 기록한다.

### GC-05 외벽의 원본 근거와 표시 범위

`GET /projects/{project_id}/scenes/{revision_id}/facades`는 프로젝트의 장면과 연결 자료에 대한 읽기 권한을 확인한 뒤 `FacadeReview`를 반환한다. 기존 불변 CAD 배치와 보정, 건물 외곽 및 해당 판본의 높이 구역을 읽는다. 판본·원본을 수정하지 않는다. 저장된 정의에서 닫힘 여부를 복원할 때만 해시를 검증한 원본의 제한된 파싱 결과를 재사용한다. DB 변경 없이 기존 인스턴스 반입 판본에서도 동작한다.

- `band_id`는 건물과 배치 경로, 정의, 폴리선에 귀속된다. 원본 순서와 꺾임, 층수 문자, 근거 링크를 유지한다. 주축을 따라 정렬하며 층수 문자는 열의 대응 검토에만 쓴다. 내부 교차선과 레이어 이름만으로 개구부를 판정하지 않는다.
- 얕은 닫힌 띠의 긴 변과 실제 외곽을 대조한다. 평행 편차 0.2° 이내, 이격 20 mm 이내, 원본 폭의 절반 이상이 외벽과 겹치는 경우를 조사한다. 경쟁하는 정면의 지지가 비슷하거나 배치 대응이 모호하면 표시를 보류한다. 이 값은 대응 탐색 기준이며 기하 전달 오차와 구분한다.
- `piece_id`는 벽과 높이 구역에 맞춰 자른 조각이다. `start_m`, `end_m`는 띠 시작부터의 거리이고 `gap_m`은 원본에서 외벽으로 옮기는 변위를 외향 법선에 투영한 값이다. 음수면 안쪽으로 이동한다. 지지되지 않는 잔여 폭과 돌출부를 넘어 반복하지 않는다. 구역 이동 후 원본과 표시 조각의 개수가 다를 수 있다.
- 폭 0.72 m 미만 또는 층고 1.8 m 미만인 조각은 입체 반복을 생략한다. 동 안의 필로티 주석은 수평 범위와 시작층을 확정하지 않고 하부 반복을 보류하는 데만 사용한다. 표시 비용은 반복 층수와 길이, 분할 수로 제한한다. 제한을 초과하면 높이 모델로 검토한다.
- 표시 설정은 현재 화면에서만 유효하며 새 판본에서는 기존 대응을 재사용하지 않는다. 장식은 Three.js 인스턴스다. ChangeSet, 장면 메시와 GLB의 구성 요소가 아니다.

### GC-04 회전 배치의 층수 판독과 돌출부

건물 검수 캐시 버전 5에서 [경계와 돌출부 근거](GC04-cad-evidence.md)를 확장했다. 아래 버전 4는 기존 판본의 규약이다. `HeightZoneProposal`의 선택 항목에 블록 직선의 볼록 껍질과 외곽의 차이(`mismatch_rings`), 구역을 나누는 방향, 돌출부, 직접선과 해치가 포함된다. `HeightZoneCut`은 주된 쌍 사이의 간격과 전체 쌍을 합친 뒤 남은 틈을 구분한다. 모델 공간 직접선은 해당 원문 객체, 정의 내부의 선은 INSERT와 내부 handle을 추적한다.

새로운 근거의 해시가 이전 결정과 다르면 다시 검토한다. 돌출부가 있는 제안은 `HeightZoneDecision.confirm_projection`을 별도로 확인해야 한다. 보류하면 원문과 결정을 남기며 적용 후보를 만들지 않는다. 새 모델은 `offset_direction`을 따라 오프셋을 해석하고 기존 모델은 이전 부호를 유지한다. 구역을 이동할 때 같은 판본에서 돌출부의 구역별 교집합도 다시 계산한다. 기존 변경 명령, 승인 및 출력 경로를 유지하며 DB 구조는 바꾸지 않는다.

### GC-03 한 외곽 안의 복수 높이

건물 검토 캐시 키를 4로 올렸다. DXF 인스턴스 어댑터와 불변 정의의 버전은 3이다. 기존 결과를 읽을 수 있고 새 판독은 재반입으로 요청한다. 모델 공간에서 실제 INSERT의 누적 변환과 보정 행렬을 적용해 외곽 안의 동 번호와 층수 표기를 포함하는 배치를 찾는다. 서로 다른 원문 직선의 공통 구간을 근거로 사용한다. 우세한 공통선 하나를 고를 수 없거나 표기와 충돌하는 경우, 단일 배치로 귀속되지 않는 경우는 보류한다. 해치 패턴, 곡선 근사선, 문자 중점을 이용해 경계를 확정하지 않는다.

1. `SourceFeature.attributes.building_review.zone_proposal`은 원본·보정 판본, 외곽, 배치 경로, 문자별 원문, 공통선의 두 handle과 구간, 외곽 교차점, 양끝 보정 길이를 보존한다. `delta_m`은 축의 시점과 종점 순서로 양수가 연장, 음수가 절단이다. 같은 층수 사이의 선은 `seams`에만 남는다. 원본 직선의 수치 일치 허용값 1e-7 m, 분할 교점 계산 오차 1e-8 m, 입체 전달 오차 1e-4 m는 서로 독립이다. 어느 값도 연장 승인 기준으로 쓰지 않는다.
2. `MappingProfile.height_zone_decisions`에서 handle과 `basis_hash`로 원본 근거에 판정을 묶는다. 보류(`held`)는 배치할 수 없다. 가설(`assumed`)은 임시 기준면, 기본 층고와 경계별 이동량을 명시해 새 반입 후보를 만든다. 장면 적용은 기존 승인 절차를 따른다. 원본 위치와 보정이 같으면 작업별 근거 UUID가 새로 발급돼도 수동 편집을 덮지 않는다.
3. 선택 속성 `SceneEntity.height_zones`에 검토한 구역·경계·제안, 높이 가정, 단차 메시를 고정한다. PostGIS 외곽과 기존 엔티티 판본을 유지하고 각 구역은 해당 판본의 JSON에 함께 저장한다. 실제 표고와 건물 전체의 단일 높이는 미확인이다. 이 버전은 직선 평행 분할에 한정한다.
4. `set_height_zones`는 대상 ID, 현재 `review_hash`, 전체 경계별 `offsets_m`, 구역별 `floor_heights_m`을 받는다. 양수는 시점에서 종점을 볼 때 오른쪽이다. 서버가 외곽과 다시 교차시켜 표기 귀속·구역 피복·메시를 재검산한다. 자유 형상 대체와 단일 높이 변경은 허용하지 않는다. 변경은 기존 ChangeSet → Preview → Apply 및 역명령, 권한·잠금·멱등성·ETag 검사를 거친다.
5. GLB는 건물당 한 노드를 쓰며 extras에 검토한 가설, 면별 정점 범위(`face_ranges`), 부피를 남긴다. 인접 구역 사이에는 노출된 높이 차이만큼만 면이 있다. 구역별 그림자를 지원하지 않는 일조 검사는 제한 사유를 반환한다.

### GC-02 복수 동과 외곽선 복구

검토 단위는 원본 판본, 외곽선 레이어와 단일 요소 handle이다. 모델 공간에서 건물로 지정한 원본에만 적용한다. 기존 `MappingProfile.entries`에 `building_close_gap` 또는 `building_hold_gap` 규칙을 하나만 둘 수 있다. `cad_selector`는 handle만 지정하고 두 단위 필드는 null로 둔다. 취소할 때는 해당 규칙을 제외한 새 매핑으로 재반입한다. 이전 매핑, 원문과 장면 판본을 수정하지 않는다.

서버가 `SourceFeature.attributes.building_review.closure`에 원래 점열, 양 끝점, 원본 간격과 환산 간격, 허용 상한, 병합 후보, 판정 사유 및 원본·보정·매핑 판본을 기록한다. 원본은 열린 선으로 유지한다. available은 검수 가능, held는 보류, blocked는 검증 실패, requested는 복구 요청을 반영한 검수 단계다. 실제 반입은 근거가 모두 유효한 후보만 ChangeSet → Preview → Apply로 승인한다. 미리보기 취소와 이미 적용된 변경의 역명령은 별개의 동작이다.

직선 폴리라인의 끝점을 시작점으로 대체할 때 최대 이동량은 0.0001 m와 짧은 인접 변 길이의 1% 중 작은 값이다. 원본 좌표의 수치 분해능을 같은 단위로 환산해 이 값 이상이면 보류한다. 단위 보정 미확인, 곡선 근사, 자기교차, 병합 후 중복점, 유효하지 않은 면, 로컬 float32 삼각형 퇴화도 승인 대상에서 제외한다. 정점이 연속으로 일치하는 기존 폐합 외곽은 표시와 출력에서만 중복을 제거한다.

이미 배치한 같은 판본·같은 보정·같은 원문 투영을 다시 선택하면 기존 수동 편집을 보존하고 신규 동만 제안한다. 새 명령이 없으면 `SOURCE_ELEMENT_EXISTS`를 반환한다. 원래 반입 명령을 역명령으로 취소한 기록이 확인되는 경우에 한해 같은 원본 요소를 같은 ID로 다시 배치할 수 있다. 일반 삭제는 이 조건을 충족하지 않는다.

### GC-01 건물 검수와 높이

- 기존 매핑 프로필에서 모델 공간의 외곽선은 `building`, 동 번호와 층수 표기 레이어는 각각 `building_number`, `building_floor`로 지정한다. 유효한 면 내부의 TEXT·MTEXT 근거를 연결한다. 같은 값의 반복 표기는 원문 ID를 모두 유지하고, 경계 위 표기·중복 영역·열린 선·상충값·누락은 보류한다.
- 단위 미지정 또는 원본과 파생본의 단위 충돌은 자동 배율로 승인할 수 없다. 두 쌍의 점으로 평면 유사변환을 구하고 추가 점의 최대 잔차를 사용한다. 두 점을 잇는 직선 밖에 검산점이 하나 이상 있어야 한다. 0.01 m는 프로젝트 내 정합 허용치이며 측량 정확도를 보장하지 않는다. 변환 기록이 뒤늦게 추가되면 반입·변경·정량 검사에서 다시 대조한다.
- 기존 건물 속성의 `floor_count`(count)는 검수한 표기와 근거 ID를 유지한다. `floor_height_m`은 양의 가정 층고이며 해제 시 unknown이다. `base_elevation_m`은 음수도 가능하다. 층수만 있으면 높이는 미확인이다. 층수와 층고의 곱은 assumed로 취급한다. 이 값, `height_m`, 유효한 상·하단 표고 차와 하단 표고 근거를 비교하며 0.000001 m를 넘는 불일치는 편집 시 거부한다.
- 3D와 GLB는 하단 미확인 시 표시 기준면을 사용하고 실제 표고는 unknown으로 남긴다. 일반 건물은 높이가 있을 때 외곽·내부 링을 따라 벽과 상·하단을 생성한다. 파생 IFC 메시는 기존 자산을 우선한다. GLB에서는 노드 변환과 장면 원점을 함께 적용하고, Y-up을 프로젝트 Z-up으로 돌려 비교한다. 노드 extras의 `building_height`에는 해석값·근거·상태가 담긴다. 동일 판본의 기존 산출물은 그대로 유지한다.

### P6 고정 판본과 협업

검토 대상은 프로젝트·분기·ReviewContext로 식별한다. 기존 이슈의 상태 결정과 댓글을 각각 추가 기록한다. 종합 승인에는 검토 실행, 요구·업무 기준, 미해결 필수 판정, 현장 조치·결정 ID와 해당 기록의 해시가 포함된다. 분기 통합은 공통 조상을 확인한 후 해결한 객체에 대해 서버가 ChangeSet을 만들고, Preview를 거쳐 두 분기 판본을 재검증한 뒤 Apply한다.

출력 요청 한 건은 파일 한 개와 고정 입력을 갖는다. 엔진·템플릿·입력 지문, 장면과 기준 판본, 업무 기준·관계 그래프, CAD 정의·변환·보정, 선택한 실행·기록·표시 범위를 보존한다. worker는 파일 생성 후 권한·자료 정책·임대를 다시 확인한다. 출력 센터는 파일 해시와 활성 사용자의 단기 다운로드 티켓을 사용한다.

| 지원 DXF 요소 | 출력 및 대응 범위 |
|---|---|
| 좌표·레이어 | 미터 모델 공간, 원래 장면 XY와 새 레이어 이름. XDATA에 객체 ID와 원본 레이어를 기록한다. |
| 선·보행로 | LINE 또는 LWPOLYLINE. 검수된 일정 폭은 const_width에 기록한다. |
| 폐합 면·구멍 | 외곽과 내부 링별 폐합선 및 대응 인덱스. 각 링의 용도는 매니페스트와 함께 복원한다. |
| 원·호 | 원문 유형이 확인되고 정점이 0.001 m 반지름 오차 이내일 때 CIRCLE·ARC로 복원한다. 나머지 검토 경계는 정점으로 출력한다. |
| 식재·시설물 | INSERT가 공통 블록 정의를 재사용한다. 지원되는 평면 변환, 검토 위치와 회전을 보존한다. |
| 문자 | 검수 위치와 원문 인용이 연결된 문자에 MTEXT를 사용한다. 표기 높이와 스타일은 출력용이다. |
| 제외 | 미정합 XREF·원본 시트·복잡한 곡선의 구성 이력·HATCH 패턴·특수 CAD 속성은 지원 도면의 제외 범위다. GLB는 검수된 IFC 삼각 메시의 해시와 원본→미터 변환을 고정한다. 미확인 표고는 표시 평면으로 구분한다. |

작성일: 2026-12-04. 설계 계약이며 실행 중인 API나 완성된 백엔드가 아니다. `contracts/domain.schema.json`은 JSON Schema 2020-12, `contracts/openapi.yaml`은 OpenAPI 3.1 기반의 구현 입력이다. 전체 경로는 `contracts/api_inventory.md`에 정리했다.

## 1. 계약의 우선순위와 변경 방식

- 제품 행동과 의미: `01_product_spec.md`, 시스템 불변조건: `02_system_architecture.md`, 저장/API 의미와 무결성: 이 문서.
- 실제 필드·열거형: `domain.schema.json`과 `openapi.yaml`. 보조 문서의 개념 JSON보다 우선한다.
- JSON Schema는 타입을 검사한다. 공간 유효성, 프로젝트 권한, 참조 존재, 허용 상태 전이, 원문 근거의 진실성은 별도의 서버 검사가 필요하다.
- 프런트엔드 타입은 계약에서 생성한다. Python DTO를 따로 개발하더라도 계약과 요청·응답의 동치 검사를 둔다. 여러 Codex 작업이 독립적으로 다른 스키마를 만들지 않는다.
- schema version 변경은 additive → 양쪽 호환 → 저장 자료 변환 → 옛 필드 폐기 순으로 한다. 과거 문서의 원본 payload·해시는 보존하고 읽기 projection만 변환할 수 있다.
- 예시 ID는 이해를 돕기 위한 문자열이다. 실제 구현은 같은 형식 계약 안에서 UUID/ULID 등 충돌 없는 생성 정책을 택한다. 추측하기 어려운 ID는 인가를 대신하지 않는다.

## 2. 데이터 연결

### P4.5 CAD 원문·정의·배치

1. 원본 DWG와 변환 DXF에 각자의 SourceVersion과 SHA-256을 부여한다. CadConversion은 두 판본, 변환 시각·도구·옵션, 원본 단위, 좌표 설명과 범위를 명시한 handle 대조 기록을 연결한다.
2. DXF ImportRequest에 `cad_mode: "instances"`를 지정하면 v3가 모델·배치 공간을 분리한다. 판본별 불변 정의는 S3 호환 저장소의 SHA-256으로 검증하고 API에서 프로젝트 열람 권한을 검사한다. INSERT의 원문 행렬은 CAD 행벡터 4×4 변환이며, 표시용 XY 변환은 편집 기준점 상대좌표다. PostGIS의 미터 단위 형상과 객체 버전이 편집·검사의 기준이다.
3. CadBundle은 도면별 별칭, 판독 판본·변환·보정 ID와 XREF 배치 경로를 고정한다. 도면 로컬 매트릭스와 기준점 잔차로 배치를 확인한다. 배치 공간의 참조는 원문으로 열 수 있다. 일치하는 단위만으로 도면 간 상대 위치를 확정할 수 없다.
4. SourceManifest의 선택 필드 `cad_bundle_ids`를 통해 ReviewContext에 묶음을 고정한다. 검수한 매핑과 근거를 가진 후보는 기존 ChangeSet, Preview, Apply 및 역명령을 거친다. 수량표의 실수량 셀, 인정수량 셀, 심벌·규격 근거를 각각 보존한다. 객체별 면적과 집계 가능 여부를 분리하며 중복·겹침 또는 미확인 정합에는 합계 검수 사유를 반환한다.
5. 마이그레이션 013이 정의 인덱스, 변환 기록, 묶음과 구성원 테이블을 추가한다. 기존 DXF 요청은 v2를 사용하며 이전 장면과 원문·보정 판본을 그대로 조회한다. [실행 계약](../contracts/openapi.yaml) · [로컬 실행](local-development.md#p45-cad-인스턴스-반입)

```mermaid
flowchart TB
  Source[원문 버전과 근거]
  Req[요구사항 집합]
  Scene[공간 버전]
  Config[규칙·카탈로그·분석 설정]
  Context[검토 맥락]
  Runs[검사·분석·수량 실행]
  Decide[의견·승인]
  Export[브리핑·보고서]
  Source --> Req
  Source --> Scene
  Source --> Context
  Req --> Context
  Scene --> Context
  Config --> Context
  Context --> Runs
  Runs --> Decide
  Context --> Decide
  Runs --> Export
  Decide --> Export
```

근거는 단순 URL이 아니다. 원본 bytes의 SHA-256, source version, 위치, 인용문, 확인 상태를 가진다. 링크가 열려도 그 문장이 해당 주장을 뒷받침하는지는 별도 확인한다.

## 3. 핵심 객체 사전

| 객체 | 핵심 필드 | 의미·수명 |
|---|---|---|
| Project | id, name, data_policy | 사용자/자료 경계. 프로젝트 보관은 삭제와 구분 |
| SourceVersion | source_version_id, sha256, kind, storage_key | 원문 불변 버전. 새 업로드가 과거 bytes를 덮어쓰지 않음 |
| EvidenceAnchor | source_version_id, locator_type, page, quote, locator | PDF 페이지/영역, 텍스트, DXF handle, IFC GUID, 회의 메모 |
| Calibration | frame_version_id, model, transform, source_unit, residual | 원본→프로젝트 좌표의 버전. 확인 상태 포함 |
| SourceManifest | sources, calibrations, mapping profiles, frame | 특정 검토에서 사용한 자료 집합 |
| Requirement | text, scope, values, strength, status, evidence | 제안·승인·반려·대체 관계. 문장이 곧 실행 규칙은 아님 |
| SceneEntity | stable id, geometry, vertical, properties, locks, evidence | 2D/3D/수량/검토의 공통 대상 |
| GeometryAssetRef | immutable asset hash, native→local transform, verified_for | IFC 3D/TIN/heightfield 분석용 원형. 화면용 LOD와 구분 |
| SceneRevision | parent, frame, entity revisions | 불변 장면. snapshot은 이를 직렬화한 값 |
| RulePack | evaluator versions, typed parameters, evidence | 규칙·임계값·입력 요건. 코드와 정책의 버전 연결 |
| CatalogVersion | items, dimensions, prices, evidence | 수종/시설/재료와 출처. 결측 단가는 0이 아님 |
| AnalysisProfile | analyzers, parameters, assumptions | 시간·방향·지형 등 분석의 전제 |
| ReviewContext | 여섯 개 version id | 같은 안을 검토했다는 기준 |
| Branch | head revision, active context, branch_version | 현재 선택한 대안의 가변 포인터 |
| ChangeSet | base scene/context, typed commands, reason | UI·AI·반입·병합·되돌리기의 공통 변경 단위 |
| ChangePreview | base context, candidate scene/context, payload/candidate hash | 적용 전 확인한 정확한 결과. current branch를 변경하지 않음 |
| CommandReceipt | applied scene/context, branch version, event sequence | 재요청에 반환할 확정 결과 |
| CheckRun / AnalysisRun | context, fingerprint, output | 시작 시 입력을 고정. 실행 후 최신 장면에 임의 연결하지 않음 |
| Finding | rule, outcome, target, missing inputs, evidence | 검사 판정. 사람이 이슈를 닫아도 원시 판정은 유지 |
| Approval | context, successful checks, actor, conditions | 버전·범위가 고정된 기획 검토 결정 |
| Artifact | context, hash, template, execution fingerprint | PDF/JSON/SVG/GLB/영상 산출물의 재현 기준 |

`RunFingerprint`에는 엔진/버전, 입력 해시, schema version, 실제 사용 model id, prompt version, `execution_mode`가 있다. `live`, `replay`, `synthetic_fixture`를 구분한다. Codex 개발 사용과 제품의 실제 AI 호출을 같은 run으로 기록하지 않는다.

## 4. 관계형 저장소 설계

아래는 실제 migration을 만들 때의 테이블 경계다. 아직 실행된 DDL은 아니다.

| 테이블 묶음 | 주요 키·참조 | 필수 제약/인덱스 |
|---|---|---|
| projects, memberships | project_id; project_id+user_id | 멤버 중복 방지, owner 관리 정책 |
| source_versions, source_assets | project_id+source_version_id, sha256 | 원본 불변, 파일 크기·MIME·보안 정책 |
| evidence_anchors | project_id+evidence_id → source version | source의 project가 일치, page≥1 |
| frame_versions, calibrations, mapping_profiles | project+version keys | 행렬·단위·확인 상태, 버전 불변 |
| source_manifests, manifest_entries | manifest→source/calibration/frame | 구성 원소와 project·frame 정합 |
| requirement_versions, requirement_sets, set_entries | logical requirement id+revision | accepted 조건 집합에 제안/반려 무단 포함 금지 |
| scene_revisions, scene_revision_entities | scene→entity revision manifest | parent 동일 프로젝트, 불변 snapshot |
| entity_revisions | entity_id+revision_id, geometry, props | project+scene 파티션 조회, GiST geometry 인덱스 |
| geometry_assets | asset hash, transform, verified scopes | mesh/heightfield 실제 blob hash 일치 |
| rule_pack_versions, rules | evaluator+version, parameter schema | 등록된 evaluator, 단위 및 근거 검사 |
| catalog_versions, catalog_items | item id+revision | 단가 기준일/통화/자료상태, catalog FK |
| analysis_profile_versions | analyzer registry versions | 필수 파라미터·지역/시간대·전제 검증 |
| review_contexts | 여섯 version FK | 같은 project·호환 frame·source/catalog 요구조건 |
| branches | project+branch id, head, context, version | context.scene=head, CAS update |
| change_sets, change_previews | base/candidate ids, command digest | preview 변경 불가, 적용 시 digest 재확인 |
| command_receipts | actor+project+operation+idempotency key | unique key, payload digest, 응답 영속화 |
| jobs, job_attempts | project+job, input hash, lease | 큐 index(status,available_at), fencing CAS |
| check_runs, findings, analysis_runs, quantity_runs | context + engine fingerprint | 과거 결과 불변, 부분/실패 실행 식별 |
| issues, comments, review_requests, approvals | context + actor + targets | project 범위, 상태 전이, 승인 snapshot |
| artifacts, export_manifests | context + dependency run ids + hashes | context 혼합 금지, 파일 무결성 |
| project_event_counters, domain_events | project+sequence | 같은 transaction에서 순번/이벤트 커밋 |
| share_links, audit_events | scope/context, expiry, actor | 만료/철회, 감사내용 최소화 |

PostGIS `geometry`와 구조화 필드가 entity revision의 권위 있는 원본이다. 대형 JSON scene snapshot은 entity revision manifest를 직렬화한 캐시이며 별도 수정 경로를 갖지 않는다. 기하 수정·검증·manifest 생성은 한 도메인 서비스를 통한다. 원문 바이너리·대형 mesh는 객체 저장소에 두고 DB에는 참조·해시를 둔다.

단순 FK가 다른 프로젝트의 행을 참조하지 않도록 `(project_id, id)` 복합 FK 또는 동등한 transaction 검사를 적용한다. 모든 요청은 서버에서 project membership을 확인하며 RLS를 추가 방어 계층으로 둔다.

## 5. 스키마 외의 필수 의미 검사

### 공간

1. 수치가 유한한지 검사한다. NaN·Infinity를 JSON 입력으로 허용하지 않는다.
2. polygon ring은 닫히고, 자기 교차·퇴화·잘못된 hole을 거부한다. 임의 buffer(0)로 원형을 자동 변경하면 수정 내역을 먼저 보여준다.
3. `known` vertical은 z_min/z_max가 있고 z_min≤z_max여야 한다. `unknown`은 두 값이 null이다. assumed 수치를 확정 자료 검사에 몰래 사용하지 않는다.
4. 각 typed property는 entity type registry의 field·type·unit과 일치해야 한다. 임의 key를 넣을 수 있다는 이유로 계산에 사용할 수 없다.
5. 프레임·단위·보정이 맞지 않는 기하는 정량 검사에 들어가지 않는다. unknown 지리 정보로 정량 일조를 계산하지 않는다.
6. `canonical_geometry_asset`의 변환은 역변환 가능하고 동일 frame을 가리켜야 한다. 해당 분석이 `verified_for`에 없으면 분석용 형상으로 확정하지 않는다.

### 근거·조건

1. evidence ID는 존재하고 현재 source manifest의 정확한 버전을 가리킨다.
2. quote는 해당 source에서 실제 확인 가능한 내용이어야 한다. 단순 문자열 존재만으로 의미가 입증되지는 않는다.
3. `unknown` typed value는 null이다. 알려지지 않은 가격·깊이를 0으로 바꾸지 않는다.
4. 조건을 승인할 권한과 상태 전이를 확인한다. 원문의 기준·단위·적용대상을 임의 보충하지 않는다.
5. 같은 요구에서 파생된 실행 규칙 파라미터는 일치해야 한다. 예: 요구 폭 1.8m / 실행 규칙 1.5m 상태를 활성화하면 `REQUIREMENT_RULE_MISMATCH`로 거부한다. 정량 규칙으로 변환할 수 없는 요구는 명시적 미자동검토 목록에 둔다.

### 명령·버전·결과

1. 명령의 모든 대상과 근거는 같은 프로젝트다. 잠긴 객체는 AI 제안으로 해제하지 않는다.
2. 요청 payload와 사용자가 본 preview payload/candidate hash가 같아야 한다.
3. base context가 현재 branch와 같고 `If-Match`가 맞아야 한다. idempotency replay는 인가 확인 후 기존 영속 응답을 반환하므로 성공 요청의 재전송이 낡은 ETag 때문에 실패하지 않는다.
4. metadata context 활성화는 현재 head scene에 대해서만 허용한다. scene 교체는 ChangeSet 경로를 거친다.
5. ImportCandidate.kind에 맞는 entity 또는 requirement 중 정확히 하나만 존재한다. selected candidate는 해당 import에 속해야 한다.
6. 결과에 포함된 모든 run은 같은 context여야 한다. 승인 시 성공한 check, 필수 규칙 coverage, 미해결 항목 목록이 일치해야 한다.
7. 필수 hard 조건의 fail/unknown이 있으면 완전 승인하지 않는다. 허용된 조건부 결정은 정책·유보항목·검토자를 기록하며 원시 fail을 pass로 변경하지 않는다.
8. 현재 context와 다르거나 승인·기한이 바뀐 공유 보고서는 원래 snapshot의 상태로 표시한다. 링크를 열었다고 최신안이라고 표현하지 않는다.

## 6. 가장 중요한 API 흐름

### 6.1 자료 반입

1. `POST /projects/{p}/uploads` → 원본 업로드 예약.
2. 허가된 URL로 bytes 전송 → `/uploads/finalize`에서 size/hash/MIME 검증.
3. `POST /imports` → 202 `Job`. 대형 파싱은 worker에서 실행.
4. `/imports/{id}`와 `/imports/{id}/candidates`로 누락·후보·보정 필요를 확인.
5. 필요 시 calibration/mapping profile을 생성하고 재처리.
6. 선택한 후보로 ChangeSet을 만든다. requirement 후보는 requirement candidate 조회→검수→set 생성으로 연결한다.
7. 후보를 수용해도 현행 scene은 아직 바뀌지 않는다. preview/apply 경로로 최종 반영한다.

### 6.2 AI 변경과 적용

1. `GET /branches/{b}` → head/context와 ETag `"1"` 확보.
2. `POST /proposals`에 context·요청문·대상 범위 → 202 `Job`.
3. job.result_id의 `/proposals/{id}`에서 질문 또는 후보 ChangeSet을 받는다.
4. `/change-sets/{id}/preview` → candidate scene/context, exact payload/candidate hash.
5. candidate context를 2D/3D에 표시하고 필요 검사는 `/checks`에 candidate context로 요청한다. base context를 변경 후 검사 대상으로 사용하지 않는다.
6. `/branches/{b}/change-sets/{id}/apply`에 Idempotency-Key, If-Match, preview id·hash·base context를 제출한다.
7. 적용 transaction은 후보를 그대로 승격하고 CommandReceipt를 저장한다. 다른 편집이 선행하면 409/412와 재검토 경로를 반환한다.

AI 응답이 일부 필드에서 실패하면 성공 필드만 몰래 적용하지 않는다. 사용자가 일부 명령을 선택하면 새 ChangeSet과 새 preview hash를 만든다.

### 6.3 요구만 바뀌는 경우

1. 새 요구·출처를 등록하고 RequirementSet v2를 검수한다.
2. 대응 RulePack v2가 필요한지 판단한다. requirement v2와 규칙의 값·단위가 일치하는지 검사한다.
3. `PUT /branches/{b}/context`에 현재 head scene과 새 요구·규칙·출처 버전을 넣는다. If-Match를 적용한다.
4. 새 context가 활성화된다. scene id는 같아도 branch_version은 증가한다.
5. 과거 검사·승인·AI 제안은 현재 맥락에서 stale다. 실제 scene 변경은 새 context 기반으로 다시 제안한다.

### 6.4 승인·내보내기

승인은 `/approvals`의 branch_id, context, If-Match, check_run_ids, 조건·이유를 서버가 한 transaction에서 확인한다. 기준 변경과 동시에 승인하면 오래된 맥락에 현재 승인처럼 저장하지 않는다. 과거 승인은 읽기 기록이며 별도 최신 승인으로 복제하지 않는다.

내보내기는 context와 필요한 check/analysis/quantity run IDs를 명시한다. 서로 다른 context를 섞으면 422다. 실행 중 branch가 바뀌어도 시작한 snapshot으로 출력하고 현재 화면에 과거 버전임을 표시한다. 고객의 전문 검토 승인이 없으면 시스템이 임의로 승인 스탬프를 그리지 않는다.

## 7. 공통 HTTP 규칙

| 항목 | 규칙 |
|---|---|
| Base path | `/api/v1` |
| 인증 | Bearer JWT; 서버 issuer/audience/signature/expiry 검증 |
| ID 비교 | 서버에서 요청 경로와 body의 project가 일치하는지 확인 |
| 멱등성 | 모든 mutation에 `Idempotency-Key`. key 범위: actor+project+operation. 같은 key/같은 payload→동일 receipt; 다른 payload→409 |
| 동시성 | branch 가변 포인터와 현재안 승인에 `If-Match` 필수. ETag 없으면 428 |
| 작업 응답 | 긴 작업은 202+job_id. 상태 조회와 SSE를 함께 제공 |
| 페이지 조회 | cursor+limit, 최대 200. 결과 `items,next_cursor` |
| 오류 | code, message, request_id, retryable, details[]. 원문·비밀키 노출 없음 |
| 프리뷰 | 후보 snapshot을 영속화해 같은 ID로 검토; branch 변경 없음 |
| 읽기 캐시 | immutable resource는 id/hash 캐시. current pointer는 event/ETag로 갱신 |
| SSE | 프로젝트 commit 순번, `Last-Event-ID`. 보존 범위 밖이면 full refresh 안내 |

주요 error code: `CONTEXT_CONFLICT`, `ETAG_MISMATCH`, `IDEMPOTENCY_PAYLOAD_MISMATCH`, `LOCKED_ENTITY`, `INVALID_GEOMETRY`, `UNIT_UNKNOWN`, `CALIBRATION_REQUIRED`, `CROSS_PROJECT_REFERENCE`, `MISSING_REQUIRED_INPUT`, `REQUIREMENT_RULE_MISMATCH`, `STALE_PREVIEW`, `MODEL_OUTPUT_INVALID`, `UNSUPPORTED_FORMAT`, `SOURCE_POLICY_DENIED`.

오류 우선순위는 인증/인가→기존 idempotent receipt→If-Match→base context→내용 검증→transaction 안 재확인이다. 오류 응답으로 현재 프로젝트의 불필요한 상세자료를 노출하지 않는다.

## 8. 실행·상태 전이

| 대상 | 상태 전이 | 금지 전이 |
|---|---|---|
| job | queued→running→succeeded/failed/cancelled; retry는 같은 job의 새 attempt | 실패 결과를 성공으로 덮고 이력 제거 |
| requirement | proposed→accepted/rejected; accepted→새 revision에 의해 superseded | 과거 accepted 문장·값 직접 수정 |
| proposal | proposed→needs_clarification/ready/rejected; 기준 변경 시 stale | 생성 중 자동 scene commit |
| issue | open↔acknowledged→resolved/waived; 새 증거로 재개 가능 | issue resolved를 raw finding pass로 변환 |
| branch | version n→n+1 by CAS | 이전 포인터를 확인하지 않는 last-write-wins |
| approval | 불변 결정; 새 맥락에는 별도 결정 | 조건 변경 뒤 과거 승인 자동 승계 |

협업은 우선 낙관적 동시성, 객체 잠금, 이벤트 갱신, 의견/검토를 제공한다. 동시 편집 충돌을 자동 문자열 병합으로 해결하지 않는다. presence/실시간 커서는 편의 기능이며 판단의 원본 데이터가 아니다.

## 9. 제공되는 예시 데이터

- `fixtures/demo_bundle.json`: 합성 120×80m 부지, 15개 객체 중 수목 8개, 요구 3개, 예시 규칙 3개, 검토 맥락과 기준 branch.
- `fixtures/demo_brief.txt`: 개발용 조건의 원문. 1.5m·0.8m 등 수치는 실제 법규가 아니다.
- `fixtures/demo_scene_source.json`: 합성 좌표·제원을 명시한 원본 데이터. 장면 자체를 실제 IFC에서 자동 추출한 것처럼 표현하지 않는다.
- `fixtures/change_set.json`: 두 수목을 움직이는 명령 예시. 새 검사·승인이 필요한 초안이며 최적 배치라는 뜻이 아니다.
- `fixtures/day1_request.json`: 보행 폭 1.8m로 변경을 요청하는 API 입력 예시. 그 요청의 출처는 API 수신 시 새 workshop/user message로 기록한다. `evidence_ids`는 기존 배경 근거이며 새 문장의 출처를 대신하지 않는다.

이 파일들은 계약을 구현하고 연결하는 시작 자료다. PDF/DXF/IFC 실제 파서 시험·실제 모델 호출·성능·사용자 테스트를 완료했다는 자료가 아니다.

## 10. 검증 스크립트의 범위

`python tools/validate_contracts.py`는 schema 자체·예시 payload·객체/출처/버전 연결·OpenAPI 참조·좌표 변환의 수학적 왕복·일부 잘못된 예시의 거부를 확인한다. 백엔드·DB·렌더러·실제 모델이 없으므로 HTTP 동작, 공간 알고리즘 정확도, 동시성, 권한, 처리 속도는 시험하지 않는다. 구현 이후 06의 AT 기준으로 별도 실행 증거를 기록한다.

## P1/P2 계약과 저장소 대조

아래는 P0에서 실제 구현을 대조한 다음 작업의 설계다. P0의 실행 계약과 마이그레이션에는 신규 업무 타입을 등록하지 않는다. 현재 필드·열거형은 [도메인 스키마](../contracts/domain.schema.json)와 [OpenAPI](../contracts/openapi.yaml), 신규 계약의 의미는 [v2 원문 §4.4~5](08_day1_feedback_revision_v2.md)에 따른다.

| 현재 코드·데이터 | P1에서 재사용할 의미와 추가 경계 |
|---|---|
| ReviewContext, contexts, scenes, entity_versions, scene_entities | 여섯 버전과 기존 ID·원문 해시를 유지한다. 형상·수량을 그래프에 복제하지 않는다. 객체 참조는 프로젝트·장면에서 확인하고, 문서 행은 원본 버전과 locator로 확인한다. |
| ChangeSet, change_sets | base_scene_revision_id와 base_review_context_id, 검수한 commands·evidence_ids가 변경의 출발점이다. 관계 탐색은 후보를 만들며 자동으로 연관 부재를 수정하지 않는다. |
| ChangePreview, previews | candidate_scene_revision_id·candidate_review_context_id, payload_sha256·candidate_sha256로 사용자가 본 후보와 명령을 확인한다. 영향 실행은 preview ID와 해시 및 업무 기준을 별도 참조한다. |
| CommandReceipt, command_receipts, events | 기존 Apply 응답에는 장면·context·branch_version·event_sequence가 있다. 서버의 프로젝트/actor/operation/key와 요청 해시를 재사용한다. 업무 기준 활성화는 별도 operation·영수증으로 처리한다. 기존 events는 change_set_id가 필수라 업무 기준만 바뀐 기록에는 별도 활성화 이력 또는 호환 이벤트 타입이 필요하다. |
| branches, branch_review_contexts | 신규 nullable active_impact_basis_version_id와 프로젝트 복합 FK를 계획한다. 현재 branch_version으로 If-Match를 재검사하고 같은 트랜잭션에서 활성화 이력과 영수증을 쓴다. 컨텍스트의 과거 장면 목록과 업무 기준 활성화 이력은 각각 보존한다. |
| source_versions, evidence, source_manifests, catalogs, calibrations | 원본 해시·버전·인용 위치·보정과 price_basis의 단위/통화/기준일/포함 범위를 재사용한다. 별도 DataProvenance에 origin class, 판본·라이선스, 적용 위치·기간·검수자를 둔다. synthetic 및 data_policy는 각각 합성 여부와 전송 정책이므로 출처 등급과 독립적으로 대조한다. |
| jobs, spatial_runs, spatial_results, spatial_issues, issue_decisions | job 임대·재검증·결과 단일 저장, 숫자·판정·현재성·사람의 처리를 분리하는 원칙을 재사용한다. 현재 공간 실행의 kind 제약과 단일 context만으로 양쪽 문서·후보·업무 기준을 표현할 수 없다. 후속 영향/준공 실행은 고정 참조를 갖고 기존 실행 ID로 수량·판정을 읽는다. |

**신규 저장 경계.** P1은 dependency_graph_versions와 버전별 edges, impact_basis_versions, 단가/포함 범위·공정·발주 상태의 불변 입력 스냅샷, 원본에 연결된 출처 기록을 담당한다. 모든 참조에 프로젝트를 포함한다. 수목 객체·카탈로그 항목·발주 행은 타입이 다르므로 타입별 참조·대상 존재·원문 버전을 검증한다. 후보 관계를 검수 뒤 별도 확정 버전으로 발행한다. 업무 기준의 해시는 정규화된 입력 버전·해시와 적용 범위를 포함한다. 누락·단위 불일치·중복 포함 키·순환을 감지할 수 있도록 계약과 기대값을 정의한다. 실제 영향 비용 계산, 현장 요청·결정, 준공 대조, 벤치마크 실행 테이블은 P3 이후 해당 기능과 함께 도입한다.

**호환성 및 이행 순서**

1. 기존 버전으로 작성된 장면·context·preview·Apply 영수증·근거 예제와 DB 기준 해시를 확보한다. 현재 DTO 다수는 additionalProperties=false다. 기존 응답에 무조건 필드를 넣거나 과거 지문을 재계산하면 구형 클라이언트와 재전송이 깨진다.
2. 새 DTO·경로와 읽기 협상을 먼저 정한다. 구형 Branch 응답은 기존 모양을 유지하고 업무 기준은 별도 조회 또는 명시적인 새 표현에서 제공한다. 새 SDK는 과거 필드 부재와 null을 모두 읽는다. SourceVersion.kind의 자료 형식, 업무 문서 분류, 출처·전송 정책을 각각 모델링한다. CSV·행/셀 locator를 지원하는 변경도 생성 SDK·서버에서 함께 버전 검증한다.
3. 001~008 이후 새 마이그레이션에서 테이블과 nullable 포인터를 추가한다. 기존 행의 업무 기준은 비어 있는 상태로 읽는다. 검수된 입력이 있는 프로젝트에만 새 그래프·기준을 발행한다. 이행 전후 과거 원본 바이트/해시·형상·승인 결정·영수증을 대조한다.
4. 새 기준을 활성화할 때 현재 권한, 같은 프로젝트·불변 참조, ETag, 중복 키를 검사한다. 구형 편집자가 장면을 저장해도 업무 포인터를 지우지 않도록 SQL의 갱신 열을 제한한다. 재전송·경합·타 프로젝트 참조, 구형 쓰기/신형 읽기 및 반대 조합을 시험한다. 롤백 시 새 쓰기를 중단하고 기존 읽기와 이미 저장한 버전을 보존한다.
5. P2의 provider·usage·예산 예약은 현재 RunFingerprint에 임의 속성을 넣지 않는다. 실제 열거값은 live, replay, local_rules, manual, synthetic_fixture다. 통합 명세의 local_rule은 기존 local_rules에 대응한다. 새 사용량·비용은 버전 있는 부속 기록 또는 별도 DTO로 추가한다. 모델 응답이 도착해도 취소·권한 철회·임대 만료 뒤에는 업무 결과를 발행하지 않는다. 이미 발생한 공급자 사용량은 별도로 정산한다.

대조한 코드와 실제 DDL은 [장면 명령](../services/backend/app/commands.py), [프로젝트 명령·영수증](../services/backend/app/access.py), [카탈로그 활성화](../services/backend/app/catalogs.py), [공간 실행](../services/backend/app/spatial_jobs.py), [마이그레이션 001~008](../services/backend/migrations)에 있다.

## P1에서 등록한 실행 계약

OpenAPI 1.7.0과 마이그레이션 009는 위 이행 계획 중 관계·업무 기준·출처·경제 입력을 구현한다. 기존 `Branch`와 `ReviewContext`의 응답 형태 및 저장된 ChangeSet·Preview·Apply 영수증은 유지한다. [도메인 스키마](../contracts/domain.schema.json) · [HTTP 경로와 응답 목록](../contracts/api_inventory.md) · [009 DDL](../services/backend/migrations/009_impact_foundation.sql)

| 입력 또는 동작 | 저장·검수 단위 | 후속 사용 시 확인할 값 |
|---|---|---|
| 관계 초안 → 검수 → 발행 | 각 동작이 새 `DependencyGraphVersion`을 발행하고 부모 ID를 보존한다. `DependencyRef`의 종류에 따라 장면·카탈로그·요구·규칙·원문 행 버전에서 실제 ID를 조회한다. | 발행된 그래프의 verified edge만 사용한다. 양쪽 대상과 `trigger_fields`, 범위, 요구·규칙 ID, `SourcePin`의 원본 버전·SHA-256·근거 ID를 사용한다. |
| 출처와 부재 | `DataProvenance`는 출처 등급·판본·권리·해시·적용 범위와 검수자 결정을 불변 버전으로 저장한다. `LandscapeRecord`는 여섯 부재 유형의 속성과 검수된 출처를 연결한다. | 형상과 수량은 고정한 장면/문서에서 읽는다. 수목 수고(m)·근원직경(cm)·흉고직경(cm)은 별개이며 결측값은 null이다. 원본·프로젝트별 전송 허용은 별도 확인한다. |
| 경제 입력 | `EconomicInputVersion`이 원본 매니페스트·산정 정책·검수된 단가 근거·비용 행·발주 상태·공정 DAG·범위와 가정을 고정한다. | 수량·단가·작업일은 음이 아닌 십진 문자열(정수 최대 18자리, 소수 최대 6자리)이다. 결측 단가는 null과 unknown으로 남긴다. 동일 입력의 통화, 수량/단가 단위, 포함 키, 회수 대상 및 공정 선후행을 검증한다. |
| 업무 기준 생성·활성화 | `ImpactBasisVersion`에 발행 그래프·경제 입력·업무 매니페스트 ID와 각각의 해시를 고정한다. 별도 branch 조회에서 `active_impact_basis_version_id`는 null일 수 있다. | PUT은 If-Match와 Idempotency-Key를 받는다. `ImpactBasisReceipt`와 활성 이력은 포인터 갱신과 같은 트랜잭션에 기록된다. 이전 버전 ID를 선택해 재활성화할 수 있다. |
| 데이터팩 반입 | 등록된 팩을 선택하면 별도 프로젝트에 원본 파일·근거·업무 데이터를 등록한다. 매니페스트 응답으로 저장한 원본 ID와 해시를 연다. | CSV 행은 R2, 셀은 R2C3 형태의 locator로 고정한다. 승인도·발주표·준공도는 각자의 원본 버전에서 읽는다. |

프로젝트 하위의 `/dependency-graphs`, `/provenance`, `/landscape-records`, `/economic-inputs`, `/impact-bases`는 POST 생성, GET 목록·버전 조회를 제공한다. 그래프의 `/{graph_id}/reviews`와 `/{graph_id}/publish`, 출처의 `/{provenance_id}/reviews`는 POST로 검수 이력을 추가한다. 업무 기준의 읽기·활성화·영수증 조회는 `/branches/{branch_id}/impact-basis` 및 `/history`에서 수행한다. 팩 반입은 전역 `POST /data-packs/{pack_id}/imports`, 반입 기록은 프로젝트 하위 `GET /data-packs/{pack_id}`이다. 공통 API 접두사는 `/api/v1`이다.

AT-31의 마이그레이션 시험은 독립 PostgreSQL 스키마에 001~008을 적용하고 기존 장면에 ChangeSet·Preview·Apply를 수행해 영수증까지 저장한다. 009 적용 전후 기존 모든 앱 테이블 행의 해시, 기존 Branch 표현, 이전 영수증을 비교한다. 같은 입력의 TypeScript/Python 계약 시험에서는 기존 Branch의 추가 속성 거부, 새 조회에서의 null 업무 기준, JavaScript 안전 정수 범위를 넘는 정확한 십진 문자열과 잘못된 소수 자릿수를 확인한다. [AT-31 DB 시험](../services/backend/tests/test_impact_migration.py) · [SDK·Python parity](../scripts/check-contract-parity.ts)

### P4 현장 변경과 준공 비교

현장 요청의 버전과 장면 브랜치의 버전은 각각 증가한다. 요청 생성은 브랜치 ETag를 확인하고 수정·결정·조치·적용은 요청의 ETag와 revision ID를 확인한다. 제출 → 검토 중 → 승인 또는 거절은 절차상의 결정이다. 현장 작업 완료 신고는 별도 사건이며 증빙을 확인한 권한자의 검증 이력이 남는다. P3의 기준·후보 context와 두 해시, 분석 실행, 미해결 항목의 처리 의견을 승인 시 고정한다. 적용 시에는 검토권한과 브랜치 기준을 다시 확인하며 기존 Apply가 저장한 영수증·이벤트와 현장 반영 기록이 함께 커밋된다.

최종 설계는 기존 `/approvals` 계약으로 해당 브랜치의 E07 검사 및 유보 항목과 함께 선택한다. `/as-built-mappings`는 제출 묶음의 series_id와 이전 mapping ID, 원본 판본·파싱 결과·검수 범위·대응 근거·좌표 보정·허용 오차를 불변 판본으로 등록한다. 교체본은 같은 묶음의 최신 mapping을 지정한다. 파일 업로드만으로 승인 설계·제출 묶음의 용도를 추정하지 않는다.

`/as-built-reviews`는 승인 기록, 최종 장면과 context, 업무 기준·그래프, 적용된 현장 변경의 revision·결정·영수증, 제출 판본·원본 해시를 고정한다. worker는 계산 전과 결과 저장 시 권한·자료 정책을 확인하고 유효한 임대로 한 번만 발행한다. 판정(pass/mismatch/unknown/needs_review)은 불변이다. 항목 담당·처리 의견은 별도 이력이며 의견을 추가할 때 review_version을 If-Match로 보낸다. 다음 준공 제출 또는 설계·승인·업무 기준 변경 후에도 이전 결과를 당시 버전으로 열 수 있다. [공식 연산](../contracts/api_inventory.md) · [추가 마이그레이션](../services/backend/migrations/012_field_as_built.sql)

### P3 변경 영향 실행

`POST /projects/{project_id}/change-impact-runs`에 검토한 브랜치의 If-Match, 멱등 키, ChangeSet과 Preview의 ID·해시, 기준·후보 ReviewContext, 활성 ImpactBasisVersion, 두 E07 수량 실행을 보낸다. 기준 수량은 비교 기준이 없는 실행이고 후보 수량은 그 기준 장면과 비교한 실행이다. 선택한 E07 검사·E08 분석도 같은 프로젝트·브랜치·맥락이어야 한다. 서버는 후보 해시, 그래프 기준 장면의 계보, 검토 기준 버전, 발주 행과 비용·공정 입력의 소속을 대조하고 202 Job을 반환한다.

작업이 성공하면 `GET /projects/{project_id}/change-impact-runs/{run_id}`로 원문 위치·검토 경로·경제 산식·공정 결과를 조회한다. 목록은 같은 경로의 컬렉션에서 branch_id·cursor·limit로 조회한다. 결과의 `freshness`는 후보 검토 중(candidate), 바로 그 후보가 승인된 현재 장면(current), 기준 변경 뒤 과거 결과(stale)로 구분한다. 입력과 결과는 처음 저장된 값으로 유지한다. 경제 입력은 십진 문자열과 항목별 범위·출처·포함 키를 사용한다. 확인 소계와 전체 산정 가능 여부를 따로 조회한다. [공식 계약](../contracts/openapi.yaml) · [Python 실행 경계](../services/backend/app/impact_runs_api.py)

마이그레이션 011은 불변 실행·공간 실행 참조·결과 테이블 세 개를 추가한다. P4는 프로젝트·run ID, 업무 기준, finding과 근거의 버전을 다음 조치에 참조할 수 있다. 장면 적용과 이력은 기존 ChangeSet·Preview·Apply와 CommandReceipt가 담당한다. [저장 구조](../services/backend/migrations/011_change_impact.sql)

P2의 공급자 사용량·예산 예약·환불 기록은 경제 입력의 조경 단가·발주 비용과 용도가 다르다. 공급자별 실제 요청/응답 모델 및 usage는 작업 ID·actor·프로젝트·입력 해시에 연결하는 별도 버전 계약으로 도입한다. 기존 `RunFingerprint`의 필드와 실행 모드, 원문 전송 직전과 결과 저장 전의 권한 검사 경계를 사용한다.

## P5 대안 실행과 비교

생성 요청은 브랜치 ETag와 멱등 키를 받는다. 서버는 기준 장면·ReviewContext의 요구·규칙·카탈로그·매니페스트·분석 프로필, 활성 업무 기준과 검수 그래프, CAD 판독·변환·좌표 정합 판본을 고정한다. 생성 결과에 요청 범위, 목적, 시드, 알고리즘 버전, 입력 해시가 남는다. 면적과 거리는 해당 프레임의 미터 단위를 사용한다.

`work_area`는 프로젝트 평면의 미터 사각형이다. `work_area_entity_id`를 함께 보내면 지정한 다각형과 사각형의 교집합을 사용하며 내부 구멍을 제외한다. 마이그레이션 014가 생성 입력·대안·결과·비교를 저장하고 015가 시도별 상태 전이와 실패 코드를 보존한다. 비교에 사용한 비용의 통화·단가 기준일·범위가 맞지 않으면 비용 순위를 보류한다.

`GET /branches`는 프로젝트와 자료 정책에서 열람할 수 있는 기준안 및 평가 분기를 페이지로 반환한다. 시험 분기 생성은 기존 `POST /branches`를 사용한다. 입력의 원본 브랜치·버전을 보낸 경우 그 버전을 확인한 뒤 정확한 ReviewContext에서 시작한다. 업무 기준은 해당 시점에서 확인 가능한 판본을 승계하며, 과거 업무 기준을 특정할 수 없으면 미확인 상태로 남긴다.

후보별 ChangeSet과 Preview가 개별 장면·ReviewContext를 가리킨다. 후보 수정은 새로운 평가 판본을 만든다. 재평가는 같은 실행 안에서 고정된 후보와 다른 가중치로 비교 기록을 추가한다. 원래 비교 ID에서는 당시 점수와 근거를 조회한다. 현재 브랜치에 대한 승인은 기존 Apply의 해시 확인·ETag·CommandReceipt를 거치며, 실행 취소는 그 영수증을 사용한다. [API 목록](../contracts/api_inventory.md)
