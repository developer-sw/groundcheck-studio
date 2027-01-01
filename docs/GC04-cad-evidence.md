# GC-04 층수 경계 근거와 돌출부 검수

건물의 평면 외곽은 원본 도형을 유지한다. 공통선의 길이, 경계를 완성하기 위해 추정한 길이, 검토자가 채택한 높이는 각각 별도로 추적한다. 블록 이름이나 평면 기호만으로 건축 용도와 층수를 확정하지 않는다.

## 판독과 검수

1. DXF 인스턴스 판독기 v3에서 블록 기준점과 중첩 삽입의 변환을 합성한 뒤 프로젝트 좌표계로 보정한다. 검토자가 선택한 외곽 안의 동 번호와 층수 표기를 배치별 직선 형상의 볼록 껍질과 대조한다. 삽입점이 외곽 밖에 있어도 검토할 수 있다. 귀속이 중복되거나 근거가 불충분하면 자동 적용하지 않는다.
2. 서로 다른 객체가 공유하는 직선 구간을 찾아 같은 축에서 합집합을 계산한다. 양쪽 모서리에 각각 더 긴 상대가 있는 겹침은 보조 쌍으로 남긴다. 주된 선 쌍 사이에 보이는 틈을 보조 쌍이 실제로 덮는지 확인한다. 같은 층수 사이 공통선은 단차에서 제외하고 반복 문자와 출처는 모두 유지한다.
3. 양끝이 모두 짧은 선도 가까운 끝의 부족량이 공통 구간 길이의 1% 이내이면서 2 cm 이하이면 제안할 수 있다. 내부 틈의 합에도 같은 한도를 쓴다. 이는 검토 후보를 찾는 조건이다. 원본을 자동 복구하지 않는다. 해치의 원래 직선 모서리, 10 cm 이내 평행선과 모델 공간 직접선은 별도 대조 자료로 둔다. 해치 면 생성이 거절돼도 판독 가능한 직선은 대조할 수 있다.
4. 볼록 껍질과 원본 외곽의 차이를 기록한다. 경계선 방향으로 블록 직선의 양쪽 한계를 1 cm 넘게 벗어나는 부분은 돌출부로 따로 표시한다. 외곽을 자르거나 좌표를 맞춰 옮기지 않는다. 높이 근거가 부족하면 보류하고, 전체 외곽으로 비교할 때는 돌출부를 포함하는 결정을 별도 확인한다.

## 판본과 데이터 계약

[도메인 스키마](../contracts/domain.schema.json)와 [OpenAPI](../contracts/openapi.yaml)의 기존 구역 계약을 확장했다. 좌표와 길이는 보정된 프로젝트 미터 단위이며 면적은 제곱미터다.

| 위치 | 확인할 값 |
| --- | --- |
| `HeightZoneProposal` | `axis`는 문자 정렬의 주축이고 `offset_direction`은 양의 이동 방향이다. `projections`에 돌출부 외곽·면적·깊이를, `projection_lines`에 관련 모델 선을 둔다. `missing_m2`는 외곽에서 볼록 껍질이 덮지 못한 면적이다. 돌출부 합계와 다를 수 있다. |
| `HeightZoneCut` | `raw_m`은 중복을 제거한 원문 길이, `supported_m`은 외곽 안에서 지지된 길이다. `primary_gaps`와 `gaps`는 각각 주된 쌍만 사용했을 때와 전체 쌍을 사용했을 때 남은 틈이다. `delta_m`의 양수는 연장, 음수는 절단이다. `hatches`, `parallels`, `model_lines`는 공통선 길이에 더하지 않는다. |
| `HeightZoneDecision` | `held`는 근거와 결정을 보존하고 배치 후보를 만들지 않는다. `assumed`에는 기준면, 층고, 경계별 이동량이 필요하다. 돌출부가 있으면 `confirm_projection: true`가 있어야 한다. 원문·보정·판독 근거의 `basis_hash`가 달라지면 다시 검토한다. |
| `HeightZoneModel` | 승인한 건물 안에서 구역과 경계 ID를 유지한다. 경계가 바뀔 때마다 `projection_parts`를 돌출부와 새 구역의 교집합으로 다시 만든다. 기존 구역 판본에 방향 정보가 없으면 당시의 오른쪽 법선 부호를 쓴다. |

건물 반입 작업의 검수 버전은 5다. 기존 v3 표시 정의와 과거 결과를 보존하며 새 작업이 과거 검수 결과를 재사용하지 않도록 구분한다. 수정을 저장할 때 `set_height_zones`와 현재 `review_hash`를 사용해 ChangeSet → Preview → Apply를 거친다. 원문 귀속 변경, 분리된 구역, 교차·중첩·누락은 저장 전에 거절한다.

## 합성 회귀 실행

[로컬 개발 절차](local-development.md)의 GC-01 전용 QA를 사용한다. 저장소 루트의 PowerShell에서 프로젝트명과 포트, 격리 DB·파일 저장소, 현재 계약 및 실행 코드가 일치하는지 먼저 확인한다.

```powershell
$qa = @('compose','-p','gc01-qa','-f','.local/gc01/compose.yaml')
if (Test-Path .local/gc03/contract.yaml) { $qa += @('-f','.local/gc03/contract.yaml') }
docker @qa ps
docker @qa run --rm --no-deps -T api python -m pytest -q services/backend/tests/test_cad_projection_review.py services/backend/tests/test_cad_height_lines.py services/backend/tests/test_adapter_dxf_instances.py
$env:STUDIO_TEST_URL = 'http://127.0.0.1:28106'
$env:CHROME_CHANNEL = 'chrome'
$env:PYTHON = Join-Path (Split-Path (git rev-parse --path-format=absolute --git-common-dir)) '.venv\Scripts\python.exe'
node scripts/test-gc03-browser.mjs --projections
```

Chrome 시험은 별도 합성 DXF와 새 프로젝트를 만든다. 수동 검토용 파일은 `python scripts/generate-gc04.py .local/gc04/sample.dxf`로 생성한다. 기존 파일은 덮어쓰지 않는다. FACES를 건물, NAMES를 동 번호, LEVELS를 층수로 지정하고 보류와 전체 외곽 채택을 각각 확인한다. 경계를 양의 방향으로 이동한 뒤 두 인접 구역과 돌출부 표시, 같은 블록의 다른 배치, 저장 및 되돌리기 결과를 대조한다.

평행 직선으로 분할 가능한 한 건물을 대상으로 한다. 곡선·자유형 경계, 실제 층고와 표고, 돌출부의 용도와 층별 존속 여부는 이 판독으로 검증할 수 없다. 구역별 높이를 지원하지 않는 일조 분석에는 한계를 표시한다.
