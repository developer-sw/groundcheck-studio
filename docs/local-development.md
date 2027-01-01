# Windows에서 Studio 실행

도면 반입이나 고정 출력이 오래 걸리면 [작업 대기와 재계산 범위](import-performance.md)에서 작업 번호, 워커 로그, 판본 확인 순서를 먼저 살핀다.

## GC-11 단지 탐색과 교목 판정

- 건물과 조경 원문이 연결된 장면에서 **나란히**를 선택한다. 현재 분기의 버전과 장면 판본 앞자리를 확인한다. 건물을 고른 뒤 입체 시점 또는 외관 시점을 바꿀 수 있다. **조경 검색**에서 배치 경로나 수종을 입력한다. Enter는 첫 결과로 이동하고 Esc는 검색을 지운다. 같은 이름의 여러 배치는 반드시 경로로 구별한다.
- **직전 구도**는 현재 판본에서 직전 확대 전의 선택·평면 이동·입체 회전을 복원한다. **단지 복귀**는 선택과 표시 옵션을 초기화한다. 검색한 지점이 입체 시선에 가리거나 도면 차이를 비교할 때는 **건물 복원**을 눌러 배경을 다시 살핀다. 선택 표시 옆 거리는 저장된 중심과 최근접 외곽 사이의 평면 거리다. 이동안은 **교목 이동 검토**에서 따로 확인한다.
- 표시용 면이 자기 접촉 등으로 보정됐으면 구역별 채택 경계와 원호의 부호 거리를 비교한다. 닫힌 원호 열에서 판독 가능한 경우에만 원호의 짝홀수 규칙으로 국소 안팎을 표시한다. 꼬인 경계의 설계 의도는 보류한다. 진단값은 채택 경계, 수관 교집합, 저장 이력, 일조 조건이나 GLB를 바꾸지 않는다. 오래된 검토에는 원호 진단이 없을 수 있다.
- 입력 중에는 임시 위치를 확인하고 서버 비교값이 도착해야 결정을 저장할 수 있다. 승인 응답 이후 새 판본이 준비되는 동안 과거 편집기는 잠긴다. 저장 후 다시 읽기에 실패하면 최신 판본을 열어 해당 경로의 이력을 확인한다. 과거 장면은 고정 판본 링크로 확인한다.

### 합성 장면에서 본 선택 비용

근접 평면에서는 화면 범위와 겹치는 기호만 Konva에 올린다. 수관이 화면에 걸친 나무도 포함한다. 원문 식별자와 근거 패널은 전체 인벤토리를 유지한다. 3D는 인스턴스별 메시를 다시 만들지 않고 가시 범위와 선택 표식을 관리한다.

| 원문 객체 | 2D 클릭 → 3D 강조 p95 전후 (ms) | 전체 회전 간격 p95 전후 (ms) | 프레임당 호출 p95 전후 |
|---:|---:|---:|---:|
| 1,000 | 29.2 → 24.2 | 16.8 → 16.8 | 11 → 11 |
| 5,000 | 63.9 → 24.7 | 16.8 → 16.8 | 43 → 43 |
| 10,000 | 117.2 → 27.9 | 16.8 → 16.8 | 83 → 83 |

기준은 `6f5d91a`다. 동일한 합성 어댑터로 Studio 구성 요소에 직접 입력했다. Windows·Intel Arc 140T·Chrome 159·60Hz·585×595·DPR 1에서 각 규모마다 선택 해제 후 30회 클릭하고 300프레임을 회전했다. 선택은 양쪽 강조와 원문 패널까지, 회전은 브라우저 프레임 간격을 쟀다. 순수 GPU 시간과 API·DB 지연은 이 표에 포함하지 않았다.

1만 객체의 근접 구도에서 평면 노드가 10,000개에서 100개로 줄었다. 반면 5천 객체 최초 진입 5회의 최대 시간은 1,048ms에서 2,314ms로 늘었다. 1,451ms의 긴 작업이 관찰됐고 별도 추적 10회에서 재현되지 않았다. 첫 진입과 선택 지연은 분리해 해석한다.

### 회귀 확인

동일한 도면·보정·배경과 동일한 화면 범위에서만 주석 없는 바탕을 재사용한다. 원기호·표고와 교목 그림자는 분리한다. 확대·축소와 원기호 전환 전후에 같은 판본의 후보 해시, 수관 투영 면적, 차폐 원문과 보류 사유를 대조한다. 기호 가장자리와 타일 경계는 원문 배치 경로를 기준으로 양쪽 화면에서 다시 선택한다.

격리된 개발용 컨테이너에서 다음 합성 시험을 실행한다. 실제 도면·개인 측정 로그·비공개 검산 도구는 저장소에 넣지 않는다.

```powershell
python -m pytest -q services/backend/tests/test_site_decode.py services/backend/tests/test_site_review.py services/backend/tests/test_tree_metrics.py services/backend/tests/test_tree_moves.py services/backend/tests/test_export_detail_lifecycle.py
```

## GC-10 교목 이동 검토

1. 편집 권한으로 보정된 건물 장면을 열고 [조경 연결 근거와 판본](landscape-links.md)에 따라 구적·교목·관목 및 초화·시설 도면을 연결한다. 조경 검색은 수종, 규격, 블록과 원문 배치 경로를 받는다. 평면이나 입체에서 교목을 선택한 후 **교목 이동 검토**를 누른다. 비교도 쪽 표식은 원문 비교용이다.
2. 주황색 손잡이를 평면의 선택 모드에서 끌거나 CAD ΔX·ΔY를 미터로 입력한다. GC-11부터 화살표 한 칸은 0.001 m다. 카메라 회전과 무관하게 도면 축 기준이며 A·B·C는 모두 같은 편집 시작점에서 출발한다. 기준점 확대, 초기화, 이동 취소, 단지 복귀를 구분한다. 후보 입력은 임시 상태다.
3. 파란 원은 시작 위치, 주황 원은 후보, 십자 표시는 가장 가까운 외곽점이다. 중심에서 외벽까지의 최단거리와 규격 W의 절반을 뺀 여유를 확인한다. W가 없으면 도면 기호만 비교한다. 구역의 음수 거리는 중심이 안에 있음을 뜻한다. 투영 교집합은 평면 검토용이다. 출입구 유효 구간, 보행면 및 해당 높이의 줄기 단면이 없으면 통행 폭을 보류한다.
4. **가정 편집**에서 고정 광선 또는 날짜별 조건을 선택한다. 날짜별 비교는 위치, 한국 표준시와 도면 방위표 또는 명시된 진북 가정이 필요하다. 하루 08:00:30부터 17:59:30까지 600개 표본을 쓰며 추가 표본일 둘까지 비교한다. 직사 전환, 최초 차폐 동·구역과 원문을 펼쳐 확인한다. 접촉은 검토 보류이며 조명 색이나 수목의 자체 그림자는 산정에서 제외한다.
5. 서버 결과를 확인하고 사유를 남겨 **보류**, **폐기** 또는 **채택 · 새 판본 저장**을 선택한다. 건물 내부·외벽 접촉, 다른 교목과 같은 중심, 변위 없음은 채택할 수 없다. 충돌 시 최신 판본을 다시 열고 변위와 근거를 재검토한다. 결정 이력은 조경 원문 패널과 저장된 장면에서도 볼 수 있다. 채택 후 **직전 이동 실행 취소 검토**로 역이동을 확인하고 사유를 남겨 채택한다. 재적용도 같은 절차를 따른다.
6. **보고서·내보내기**에서 해당 판본과 조경 포함을 확인한다. 상세 GLB에는 승인된 배치가 들어간다. 표준 GLB와 조경을 뺀 상세 GLB는 기존 건물 경로를 유지한다.

### 판본 처리와 합성 회귀

교목의 식별 기준은 프로젝트의 교목 원본 판본과 INSERT 경로다. 보정 판본이 다른 경우에는 기존 이동을 자동 전용하지 않는다. 서버는 입력 판본과 광원, 계산 근거를 다시 확인한 뒤 프로젝트 잠금 안에서 ETag와 검토 해시를 검사한다. 보류와 폐기는 결정만 남긴다. 채택은 기존 change_sets, previews, scenes, contexts, events, command_receipts에 한 트랜잭션으로 저장한다. 원문과 비교도 대응, 수량표는 유지한다. 장면 계보에서 발행한 이동만 읽고, 상세 출력의 조경 해시에는 최종 위치와 이동 ID를 포함한다. 구조 변경을 위한 DB 이관은 없다.

아래 명령은 테스트 전용 DB와 저장소가 연결된 격리 백엔드에서 저장소 루트를 기준으로 실행한다.

```powershell
python -m pytest -q services/backend/tests/test_tree_metrics.py services/backend/tests/test_tree_moves.py services/backend/tests/test_sun_study.py services/backend/tests/test_export_detail_lifecycle.py
npm.cmd run generate:contracts
npm.cmd run test:contracts
npm.cmd run typecheck
```

## GC-09 판본을 고정한 상세 GLB

1. 격리된 프로젝트에서 단위와 정합을 검수한 CAD 건물을 승인한다. 단일 높이 또는 구역별 경계와 높이를 확인한다. 조경을 함께 내보낼 때는 설계 화면에서 기준 도면과 조경 도면을 연결해 저장한 판본의 배치를 먼저 확인한다.
2. 왼쪽 메뉴에서 **보고서·내보내기**를 누른다. 상단에서 검토 판본을 고른 뒤 **출력 센터**에서 파일 형식을 선택한다. **기존 건물 높이 GLB**는 이전 요청과 같은 경로를 사용한다. **검토용 상세 GLB**는 채택한 CAD 건물과 판독된 외관을 포함한다. 연결된 조경의 판본·수량과 동별 보류 사유를 검토한다. 조경 없이 내보내려면 포함 체크를 해제하고 건물 범위를 확인한다.
3. 판본 확인란을 선택하고 **상세 GLB 생성 또는 기존 결과 열기**를 누른다. 작업 중 취소, 실패·취소 후 재시도, 재접속 후 출력 이력의 **상세 GLB 다운로드**를 사용할 수 있다. 파일명에 작업 ID가 붙는다. 원문 조회 권한이 바뀌면 이전 다운로드도 제한된다.
4. 내려받은 파일 하나를 별도 폴더에서 로컬 glTF 2.0 뷰어로 연다. 선택 강조, 일조 색, 표고 주석, 원기호 전환과 미승인 후보는 포함하지 않는다. 재질·창호 깊이·수형·시설 외형은 검토용 표현이다. 평면의 표고 문자를 실측 지형으로 해석하지 않는다. GLB 자체에 원문 식별자와 형상이 들어가므로 원본과 같은 접근 범위에서 보관한다.

기본 장면의 `extras.origin_xy_m`과 노드의 누적 월드 변환을 사용한다. 월드 좌표가 `(X,Y,Z)`이면 장면의 미터 좌표는 `(originX + X, originY - Z, Y)`다. CAD 원시 좌표로 돌아갈 때는 해당 판본의 보정도 역으로 적용한다. 건물별 임의 정렬은 상대 거리 검산에 사용할 수 없다. 반복 요소의 배치와 출처는 노드, 지붕·벽·단차 구분은 메시의 primitive, 지면의 도면·대응 구역은 장면의 `extras`에서 확인한다.

API는 기존 `CreateExport`의 `format: glb`에 선택 필드 `detail_glb`를 받는다. 여기에는 장면 판본 ID와 필요한 경우 네 조경 원본 판본 ID를 넣는다. 작업자는 입력 사본과 생성기 버전을 대조한다. 같은 사용자·프로젝트·분기·검토 판본과 같은 의존성 해시에서만 활성 작업 또는 성공한 결과를 재사용한다. 화면 상태와 보고서 섹션은 상세 모델의 입력으로 받지 않는다. 지원할 수 없는 형상, 확인되지 않은 높이 또는 용량 초과는 오류로 반환한다. 기존 저장소에 별도 마이그레이션은 필요 없다.

격리된 테스트 DB와 객체 저장소에 연결한 백엔드 시험 환경에서 다음 두 파일로 합성 형상, 실제 작업 경합, 판본·권한과 재시도를 검증한다.

```powershell
python -m pytest -q services/backend/tests/test_detail_glb.py services/backend/tests/test_export_detail_lifecycle.py
```

아래 GC-01 합성 브라우저 시험에서는 건물 높이 GLB를 독립 판독한 뒤 같은 장면을 조경 없이 상세 GLB로 내보낸다. 첫 다운로드에만 503 응답을 주입한다. 해당 행에서 다시 시도해 이전 오류가 사라지고 새로고침 후 파일 해시가 유지되는지 확인한다. 두 형식은 서로 다른 파일명과 바이트를 가진다.

조경을 포함하면 상세 경계 밖의 판독 가능한 시설만 입체화한다. 상세 경계 안의 기호는 근거로 남는다. 근접 화면의 군식 표현과 내장 지면 이미지는 표현 방식이 다르므로 위치와 면적은 고정 장면의 원문 경계로 대조한다.

## GC-08B 조경 레이어 전환

조경 도면을 연결하고 전체 단지와 선택 확대 화면에서 **원기호**와 **표고 주석**을 번갈아 누른다. 원기호는 채움, 선, 수목 그림자와 수관 표시가 함께 바뀐다. 표고 주석은 원문에 기록된 표시 위치를 따르며 상대 지면 높이나 일조 입력을 바꾸지 않는다. 근접에서 주석이 보이지 않으면 단지 복귀 후 다시 확인한다.

전체 3072²와 근접 2048²에 대해 일반·원기호 바탕을 처음 쓸 때 그린다. 두 보기는 같은 캔버스를 공유한다. 판본과 보정·원본을 담은 도면 응답이 교체되면 바탕을 다시 만들고 확대 범위만 바뀌면 근접 바탕만 교체한다. 별도 전역 캐시에 보관하지 않는다. 한 작업화면의 두 범위와 두 스타일이 모두 활성화된 적이 있으면 RGBA8 바탕 상한은 104 MiB다. 글자 복원용 조각은 바탕마다 128개 및 2 MiB 이내다. 이 한도를 넘는 조밀한 도면에서는 주석을 끌 때 벡터 원본을 같은 캔버스에 다시 그린다. 이 상한은 브라우저 내부 복사본이나 그래픽 드라이버 점유량을 포함하지 않는다.

3D에서는 범위마다 일반·원기호 바탕과 마지막 주석 포함 화면까지 텍스처를 최대 3장 유지한다. 조경을 끄거나 확대 범위를 교체하면 해당 텍스처를 해제한다. 두 범위에서 모두 사용하면 RGBA8 기준 밉맵을 포함해 약 208 MiB로 추산한다. 주석을 켠 상태에서 스타일을 바꾸면 직전 주석 텍스처를 교체한다.

합성 도면 회귀는 Node 24와 로컬 Chrome에서 실행한다. 아래 격리 QA 웹 주소가 맞는지 먼저 확인한다. 시험은 API 요청에 합성 응답을 돌려주며 외부 요청과 쓰기 요청을 차단한다.

```powershell
$env:STUDIO_TEST_URL='http://127.0.0.1:28106'
$env:CHROME_CHANNEL='chrome'
node scripts/test-gc08b-browser.mjs
```

원기호 복귀와 겹친 주석 삭제 시 캔버스의 동일성과 실제 RGBA 복원을 검사한다. 보관 판본에서는 명시한 건물, 도면에서 복원할 수 있는 조경 선택, 기본 건물 순으로 연다. 응답을 기다리며 직접 선택한 건물을 오래된 링크로 덮어쓰지 않는다.

성능 비교에서는 전체·근접과 일반·원기호를 따로 고정한다. 클릭 입력 대기, 두 화면의 제출, 렌더 직후 삽입한 WebGL 완료 신호, 연속 프레임 간격을 분리한다. 작업이 없는 동안의 제출 공백은 정지 횟수를 의미하지 않는다. 최초 표시 이후에도 전 판본의 선택이나 바탕이 다시 보이는지 관찰한다. 시간 측정과 픽셀 판독, 화면 캡처, 강제 메모리 회수는 별개로 진행한다.

## GC-08 일조 전환과 검토 근거

시각을 연속 입력하면 다음 화면 갱신까지 마지막 입력을 모은다. 산출물은 전체 요청과 프로젝트로 구분한다. 창을 다시 열거나 이전 시각으로 돌아가면 서버가 접근 권한과 판본을 확인한다. 같은 검토점의 카메라 구도는 기다리는 동안 유지하지만 이전 광선·접점·검토 기록 입력란은 현재 결과로 사용하지 않는다. 서버 오류가 나면 **다시 계산**을 누른다.

서버 프로세스마다 검증에 통과한 장면의 전체 내용 해시를 최대 32개 기억한다. DB 장면과 원문은 매번 다시 읽는다. 건물 기하, 일별 표본 판정, 완성 응답은 각각 최근 12개로 제한한다. 같은 날짜에도 해당 분의 광선과 그림자 면적은 그 시각으로 계산한다. 판본 비교에서만 같은 요청의 투영을 양방향으로 공유한다. 검토점·시각·북쪽·보정·도면·층수나 경계를 바꾸는 시험에서 **직사 여부뿐 아니라 최초로 가리는 구역의 원문**을 확인한다. 비교 중인 두 판본을 바꿔도 검토 기록의 판본과 입력 해시는 유지되어야 한다.

아래 시험은 저장소 루트에서 실행한다. Node 24와 격리된 QA 웹을 사용한다. 브라우저 시험은 합성 요청에만 응답한다. 실제 외부 서비스나 도면이 필요하지 않다.

```powershell
node --experimental-strip-types scripts/test-sun-ground.mjs
$env:STUDIO_TEST_URL='http://127.0.0.1:28106'
$env:CHROME_CHANNEL='chrome'
node scripts/test-gc08-browser.mjs
```

대기 시간을 진단할 때는 전용 QA 프로세스에서만 Uvicorn 진입점을 `services.backend.tests.sun_timing:app`으로 바꾼다. `Server-Timing`의 total은 요청 처리 전체이며 db는 원문·권한과 장면 복원 및 검증을 포함한다. X-Solar-Detail의 세부 시간은 그 안에 포함된다. 응답 해석까지 걸린 브라우저의 시간에 서버 측 시간을 다시 더하지 않는다. 처음 여는 경우, 새 시각, 재조회, 날짜 변경, 빠른 연속 입력을 분리한다. 같은 카메라·해상도·렌더러에서 입력부터 표시까지 재고 Konva 그리기와 Three 렌더 제출 후에 시각·판본·광선·삼각형 면적·원문이 모두 맞는지 확인한다. GPU 카메라 회전 중 프레임 간격은 별도 지표다.

표시용 그림자는 외곽에서 구멍을 뺀 면적과 삼각형 면적을 비교한다. 원점을 옮길 때 거의 맞닿은 변이 겹쳐 삼각형 합계가 달라지면 해당 폴리곤만 꼭짓점 높이별로 나누어 평면과 같은 짝홀 규칙으로 채운다. GPU에 보낼 때 면적이 정확히 0이 된 삼각형만 제외한다. 이 처리는 원본, 분석 형상 및 서버 면적을 변경하지 않는다.

## GC-07 건물 일조

1. 아래 GC-06 절차로 도면을 연결한다. 외곽·높이 구역과 단지 경계를 검수한 장면에서 **건물 일조**를 켜고 광원 방위와 고도를 입력한다. 교목을 선택하거나 **검토점 지정**에 장면 XY를 m로 넣는다.
2. 상단의 지점과 2D·3D 표식으로 위치를 전환한다. 주황색은 차폐, 노란색은 직사 가능, 청록색은 광선이 넘은 지붕이다. 광선은 가린 벽 너머도 읽을 수 있도록 표시된다. 접점의 지상고와 원문은 보기 아래 **접점과 구역 원문**에서 연다. **광선 맞춤**을 끄거나 시점을 바꿔 주변을 확인한다.
3. **최고층 일괄 대조**와 **이전 판본 비교**는 검토용 단순 외곽으로 표시한다. 최근 건물 장면 최대 12개를 조회한다. 다시 **채택 구역**으로 돌아와 판정 차이 목록에서 다른 위치를 고를 수 있다.
4. **날짜 가정**에서 위경도, 시간대, 날짜와 시각 및 기준 북쪽을 정하고 가정 확인을 누른다. 두 위치의 시간표에서 서로 다른 구간을 누르면 첫 분으로 간다. **일조 보류 저장** 후 같은 지점에서 이전 검토 이슈를 확인한다. 미확정 필로티는 불투명이다. 기상·지형·생육·법적 일조의 검증은 별도로 필요하다.

격리된 QA의 Vite가 실행 중이면 다음 Chrome 시험은 모든 API를 모의 응답으로 대체한다.

```powershell
$env:STUDIO_TEST_URL='http://127.0.0.1:28106'
$env:CHROME_CHANNEL='chrome'
node scripts/test-gc07-browser.mjs
```

## GC-06 조경 도면 대조

1. 독립 검산점을 포함해 보정한 건물 CAD 장면을 연다. **조경 도면 연결** 또는 **연결 판본**에서 구적, 교목, 관목·초화, 시설의 DXF를 선택한다. 등록할 때 외부 전송은 꺼 둔다. **도면 역할 확인**으로 원문과 판본을 대조한다. **저장 없이 비교**는 읽기 전용이다. 편집자는 사유를 입력하고 **연결 · 새 판본 저장**을 눌러 확정한다. 다른 브라우저에서는 프로젝트와 해당 분기·장면·검토 판본만 열면 된다. 이전 브라우저의 기억값은 신규 연결을 검토할 때 참고할 수 있다. [복원과 오류별 확인 방법](landscape-links.md)을 참고한다.
2. 검색에서 수종이나 원문 경로를 선택한다. 평면 기호와 입체 수형을 클릭해 근거를 대조한다. **원기호**로 수관폭과 심벌 지름을 비교한다. **도면 비교**에서 파란 원은 교목도, 주황 마름모는 비교도다. 차이 그룹을 선택하면 지시선, 양쪽 경로와 그룹 중심 거리가 나온다. **건물 숨김**, **차이만**을 조합하고 **단지 복귀**로 돌아간다.
3. 검토 이슈를 남기려면 편집할 수 있는 현재 장면에서 사유를 입력하고 저장한다. 판본 자료를 외부로 내보내지 않는다. 표고 주석은 삽입 위치에 놓이며 지표면은 상대 0 m다. 개별 수목 이동이나 수량 승인은 이 검토에서 수행하지 않는다.
4. 격리된 합성 개발 서버로 `STUDIO_TEST_URL`을 먼저 설정한다. `PYTHON`은 ezdxf를 설치한 가상환경 실행 파일로 지정한다. `CHROME_CHANNEL=chrome` 환경에서 `node scripts/test-gc06-browser.mjs`로 UI를 검증한다. 조경 연결과 레이어 응답을 합성으로 대체한다. 실제 판독기와 권한 시험은 격리 백엔드에서 `python -m pytest -q services/backend/tests/test_landscape_links.py services/backend/tests/test_site_role_evidence.py services/backend/tests/test_site_review.py`로 실행한다.

## GC-05 외관 근거 검토

GC-01 격리 합성 환경에서 DB와 버킷, 웹 주소를 확인하고 GC-03과 같이 현재 코드·계약·생성 SDK를 사용한다. API 재시작 시험과 동시에 실행하지 않는다.

```powershell
$env:STUDIO_TEST_URL = 'http://127.0.0.1:28106'
$env:CHROME_CHANNEL = 'chrome'
$env:PYTHON = Join-Path (Split-Path (git rev-parse --path-format=absolute --git-common-dir)) '.venv\Scripts\python.exe'
node scripts/test-gc03-browser.mjs --facade
```

실행마다 새 합성 프로젝트와 `.local/gc05/browser` 하위 폴더가 생긴다. DXF만 만들려면 `& $env:PYTHON scripts/generate-gc05.py .local/gc05/study.dxf`를 사용한다. 출력 경로가 비어 있어야 한다.

검수한 건물을 선택하고 **외관 예시**에서 평면의 외벽 선을 누른다. 입체 시점을 정면·사선·후면 또는 구간 확대로 바꾸고 유리나 난간을 누르면 원본과 해당 구역으로 연결된다. **이 구간 표시**와 유리·난간·마감 옵션을 개별 전환한다. **높이 모델**은 장식이 빠진 기본 검토 상태다. 보류된 후보는 구간 목록에서 선택해 평면 원본과 보류 사유를 확인한다. 실제 도면과 검토 화면은 합성 시험 폴더나 저장소에 복사하지 않는다.

## GC-04 회전 배치와 돌출부 검수

[검수 원리와 합성 DXF 생성 절차](GC04-cad-evidence.md)를 참고한다. 아래 GC-03과 동일한 격리 환경에서 현재 계약과 코드를 읽는지 확인한 뒤 진행한다. API를 재시작하는 다른 브라우저 시험과 시간대를 분리한다.

```powershell
$env:STUDIO_TEST_URL = 'http://127.0.0.1:28106'
$env:CHROME_CHANNEL = 'chrome'
$env:PYTHON = Join-Path (Split-Path (git rev-parse --path-format=absolute --git-common-dir)) '.venv\Scripts\python.exe'
node scripts/test-gc03-browser.mjs --projections
```

새 합성 프로젝트에서 보류와 재접속, 돌출부 별도 확인, 구역별 선택과 편집, 실행 취소·재적용 및 과거 판본을 검증한다. 산출물은 `.local/gc04/browser`에 저장한다. 검수 화면에서 종류·레이어·handle로 근거를 찾고 선택하면 원문 위치와 길이를 확인할 수 있다.

## GC-03 층수 구역 검수

아래 GC-01 전용 합성 QA에서 실행한다. 루프백 주소와 전용 DB·버킷을 확인한다. 이전 이미지가 구버전 계약을 담고 있다면 생성 파일을 갱신한 뒤 해당 QA의 api와 web만 다시 빌드하고 같은 QA의 api, worker, web을 갱신한다. 기존 계약과 SDK를 읽기 전용으로 연결한 별도 Compose 파일이 있으면 동일한 파일을 함께 지정한다. 기존 DB 마이그레이션을 다시 실행할 필요는 없다.

```powershell
$qa = @('compose','-p','gc01-qa','-f','.local/gc01/compose.yaml')
if (Test-Path .local/gc03/contract.yaml) { $qa += @('-f','.local/gc03/contract.yaml') }
docker @qa ps
$env:STUDIO_TEST_URL = 'http://127.0.0.1:28106'
$env:CHROME_CHANNEL = 'chrome'
$env:PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
docker @qa run --rm --no-deps -T api python -m pytest -q services/backend/tests/test_cad_height_lines.py services/backend/tests/test_stepped_mesh.py
node scripts/test-gc03-browser.mjs
```

스크립트는 독립 합성 DXF와 새 프로젝트를 만들며 결과는 `.local/gc03/browser/<실행 ID>/`에 남긴다. 수동 재현 시 FACES를 건물, NAMES를 동 번호, LEVELS를 층수로 연결한다. 건물 행에서 공통선, 연장과 반복 표기를 확인한다. 보류 또는 가설 채택 후 새 자료 기준을 활성화하고 대상만 선택해 미리보기에서 승인한다.

장면에서 건물을 먼저 누른 뒤 평면의 구역·경계 또는 입체의 지붕·외벽·단차를 누른다. 다른 건물에 가리면 ‘이 동만’을 켠다. 객체 편집에서 경계 이동량이나 층고를 바꾸고, 후보를 검토해 저장한다. 원본 축 스냅은 이동량을 0으로 돌린다. 최근 변경 되돌리기도 별도 승인이 필요하다. 이전 장면과 고정 판본 GLB에서 이력을 검토한다.

## GC-02 복수 건물과 끝점 병합

아래 GC-01 전용 합성 QA 구성을 재사용한다. 같은 worktree에서 GC-01을 실행했다면 기존 설정과 볼륨을 유지한다. `docker @qa ps`로 프로젝트명과 포트를 확인하고 코드가 바뀐 경우에만 해당 QA의 api, worker, web을 재시작한다. 아래 예시는 루프백 웹, 전용 DB·버킷 및 Python 경로를 확인한 후 실행한다.

```powershell
$qa = @('compose','-p','gc01-qa','-f','.local/gc01/compose.yaml')
$env:STUDIO_TEST_URL = 'http://127.0.0.1:28106'
$env:CHROME_CHANNEL = 'chrome'
$env:PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
docker @qa run --rm --no-deps -T api python -m pytest -q services/backend/tests/test_cad_closure.py services/backend/tests/test_campus_glb.py
node scripts/test-gc02-browser.mjs
```

스크립트가 새 합성 프로젝트를 만든다. 결과는 `.local/gc02/browser/<실행 ID>/`에서 확인한다. 전체 회귀는 아래 GC-01 절차와 함께 실행한다. 입력 자료, 화면, 실제 배치 좌표 및 내보낸 검수 파일은 Git에 추가하지 않는다.

건물 일괄 검수에서 개별 동이나 적용 가능한 동 전체를 선택할 수 있다. 열린 선은 행을 눌러 간격과 중첩을 확인하고 문제 구간을 확대한다. 보류와 취소는 매핑 이력에 남는다. 복구 후보 생성 후 새 판본에서 자료 기준을 활성화하고 미리보기의 실제 변경 대상과 유지 대상을 확인한다. 장면에 적용한 뒤 외곽선 원문에서 검수 기록을 다시 열 수 있다. 층고 가정은 동별로 입력한다. 전체 단지 맞춤으로 돌아오면 한 좌표계에서 건물 사이의 배치를 비교할 수 있다.

## GC-01 건물 반입과 GLB 회귀

새 worktree의 루트에서 PowerShell, Python 3.13, Node 24, Docker Desktop, Chrome을 사용한다. 아래 절차는 합성 자료 전용이다. 기존 프로젝트·볼륨을 연결하지 않는다. 처음 실행할 때 `gc01-qa`라는 프로젝트와 같은 이름의 볼륨, 전용 이미지 태그, 루프백 포트 28103~28106이 다른 용도로 쓰이지 않는지 확인한다. 두 기반 이미지는 미리 로컬에 준비한다.

```powershell
npm.cmd ci
py -3.13 -m venv .venv
$env:PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
& $env:PYTHON -m pip install -r tools/requirements.txt -r services/backend/requirements.lock
& $env:PYTHON scripts/prepare-gc01-qa.py
docker image tag postgis/postgis:17-3.5 gc01-db:qa
docker image tag chrislusf/seaweedfs:4.22 gc01-objects:qa
$qa = @('compose','-p','gc01-qa','-f','.local/gc01/compose.yaml')
docker @qa build api web
docker @qa up -d --no-build --wait
```

생성기는 인증값을 새로 만들고 로컬 설정 파일이 이미 있으면 중단한다. 같은 환경의 재실행은 아래부터 시작한다. 중지된 경우에만 위의 `up`을 다시 실행한다. 출력 전체에 인증값이 담길 수 있는 Compose 설정은 공유하지 않는다.

```powershell
$qa = @('compose','-p','gc01-qa','-f','.local/gc01/compose.yaml')
docker @qa ps
docker @qa exec -T db psql -U groundcheck -d gc01qa -Atc 'select current_database()'
docker @qa exec -T api python -c "import os, urllib.parse as u; print(u.urlsplit(os.environ['DATABASE_URL']).hostname, os.environ['S3_ENDPOINT'], os.environ['S3_BUCKET'])"
$env:STUDIO_TEST_URL = 'http://127.0.0.1:28106'
$env:CHROME_CHANNEL = 'chrome'
$env:P6_TEST_OUTPUT = '.local/gc01/exports'
Invoke-RestMethod "$env:STUDIO_TEST_URL/api/v1/health"
```

DB는 `gc01qa`, 컨테이너 내부 주소는 `db`와 `http://objects:8333`, 버킷은 `gc01-qa`, 웹의 API 상태는 `ok`여야 한다. 연결 대상이 다르면 중단한다. 별도 PowerShell에서는 위 Python 경로도 다시 지정한다.

```powershell
& $env:PYTHON tools/validate_contracts.py
npm.cmd run generate:contracts
git diff --exit-code -- packages/contracts/generated
npm.cmd run test:contracts
npm.cmd run typecheck
npm.cmd run build
docker @qa run --rm --no-deps -T api python -m pytest -q services/backend/tests
node scripts/test-gc01-browser.mjs
node scripts/test-gc01-browser.mjs --instances
node scripts/test-cad-display.mjs
node scripts/test-reference-points.mjs
node scripts/test-review-exports.mjs
node scripts/test-import-browser.mjs
```

마지막 시험은 이 URL에서만 `gc01-qa` API를 재시작한다. 각 실행은 전용 QA 안에 새 프로젝트와 이력을 남긴다. 합성 DXF와 화면, 판본 ID, 독립 판독 결과, 다운로드는 `.local/gc01/browser/<실행 ID>/`에 저장한다. 일반 반입은 자동 인스턴스 전환까지, `--instances`는 처음부터 인스턴스 모드를 검사한다.

수동 검수는 자료 화면에서 외곽선·동 번호·층수 레이어를 따로 지정하고 단위 경고를 먼저 확인한다. 변환 이력은 원본 판본에 맞게 등록한다. 기준점 두 쌍에 더해 직선 밖의 검산점으로 확인한 후 대상 한 개만 승인한다. 장면 속성에서 가정 층고를 입력하고 후보와 원문을 비교한 뒤 승인한다. 출력에서 같은 장면 판본의 GLB를 내려받고, 층고 가정을 해제한 뒤 되돌려 원문과 층수 보존을 확인한다. [판정 기준](03_data_api_contracts.md) · [검증 결과](acceptance-results.md)

## P7 단일 통합 환경

이번 Windows 검증 환경은 API·worker·PostGIS·S3 원본과 웹 UI를 [Studio 열기](http://127.0.0.1:19471)에서 제공한다. 프로젝트 홈의 왼쪽 메뉴에서 설계, 변경 영향, 대안, 현장·준공, 회의와 출력으로 이동한다. 작업 현황은 실시간 이벤트 연결이 끊기면 상태 조회로 전환한다. 로컬 검수용 서비스와 기존 운영 DB는 독립된 저장소를 사용한다.

```powershell
$studioStack = Join-Path $env:LOCALAPPDATA 'GroundCheckStudio\P7-local\compose.yaml'
docker compose -f $studioStack up -d --no-build
$env:STUDIO_TEST_URL = 'http://127.0.0.1:19471'
$env:CHROME_CHANNEL = 'chrome'
node scripts/test-workspace-navigation.mjs
node scripts/test-project-activity.mjs
node scripts/test-change-impact-browser.mjs --integration
```

이 PC의 검증 환경에는 프로젝트와 원본 사본이 들어 있다. 새 PC에서는 아래의 일반 Compose 절차로 합성 프로젝트를 만든다. 보호 자료·로컬 백업·실행 증거의 공개 업로드를 피한다. [동일 과업 절차](benchmark-protocol.md) · [고정 시연 인계](p7-demo-handoff.md)

운영 013 백업을 별도 DB에 복원하고 S3 파일의 SHA-256을 대조한 뒤 014~018을 시험했다. 사용자 승인 후 운영 DB에도 동일 SQL과 해시를 적용했다. 대안 이력·협업 출력·실험·프로젝트 이벤트는 새 테이블에 기록된다. 구형 작업은 마이그레이션 시 관측한 상태만 기록한다. 019는 018의 작업·장면 이벤트 트리거를 커밋 시점에 실행한다. 복원본에서 기존 이력을 대조하고 프로젝트의 긴 후보 작업 중 독립 취소가 가능한지 시험했다.

기존 운영 worker 이미지에는 추론 토큰 호환 수정이 없었다. 승인받은 독립 합성 검증은 동일 컨테이너에서 수정 모듈 해시를 확인한 일회성 작업 프로세스로 수행했고 기존 원장을 사용했다. 이후 운영 worker의 일반 실행 경로를 업데이트할 때에는 사용자가 키를 등록한 PowerShell에서 검토된 코드로 아래 명령을 실행한다.

```powershell
if (-not (Test-Path Env:ANTHROPIC_API_KEY)) { throw '키가 등록된 기존 PowerShell 세션을 사용하세요.' }
docker compose up -d --no-deps --build worker
docker compose ps worker
```

기존 운영 이미지에는 OCI 커밋 레이블이 없었다. 실제 API·worker 각각의 Python 모듈 77개를 비교한 결과 저장소의 `68eae0d`와 모두 일치했다. 라이브 검증 프로세스에는 `9d0833e`의 Claude 호환 모듈을 사용했다. 이전 미정산 실행은 공급자 실제 청구액과 대조 식별자가 확인된 뒤 정산한다. 이번 검증의 모델 응답과 원장은 독립 실행 두 건에 해당한다. [Claude 예산·대조 절차](#p2-claude-공급자와-예산)

## P6 공동 검토와 출력

P6은 DB 마이그레이션 001~016과 최신 API·worker·web을 사용한다. 기존 업무 DB와 분리한 Compose 프로젝트 및 새 볼륨을 사용한다. 포트가 겹치는 경우 로컬 Compose override에서 web의 호스트 포트를 별도로 지정한다. 기존 운영 DB의 후속 마이그레이션은 별도 승인과 복원 시험이 필요하다.

검증 환경의 Studio에서 프로젝트를 열고 **회의·출력**으로 이동한다. 분기와 검토 판본을 고르고 대상 객체에 의견을 등록한다. 담당자·기한을 지정한 뒤 검토자는 해당 판본의 필수 판정과 유보 사유를 확인하고 결정을 기록한다. **출력 센터**에서 비교 기준과 기록을 선택하고 PDF·CSV·JSON·SVG·GLB·DXF 중 하나를 요청한다. 파일 무결성 항목에서 해시와 제외 범위를 확인한다. **저장한 JSON 다시 열기**는 선택 파일의 SHA-256으로 권한 있는 프로젝트의 고정 장면을 연다.

격리 서비스가 실행 중인 Windows에서 다음 명령으로 회의·출력 수용 시험을 반복할 수 있다. 아래 주소는 P6 검증 환경의 루프백 포트다. 각 실행은 합성 프로젝트에 새 시험 분기를 만든다.

```powershell
$env:STUDIO_TEST_URL = 'http://127.0.0.1:19461'
$env:CHROME_CHANNEL = 'chrome'
node scripts/test-review-exports.mjs
```

이미 받은 파일은 PowerShell의 `Get-FileHash -Algorithm SHA256 -LiteralPath <파일경로>`로 대조할 수 있다. DXF는 미터 단위 수정본으로 새 프로젝트의 자료 반입에서 인스턴스 모드를 선택한다. 원본·CAD 검증 증거와 실자료 출력물의 보관 위치는 Git 외부에 둔다.

P6에는 AI 자격 증명이 필요하지 않다. 향후 별도 승인된 라이브 작업에서 운영 worker를 교체할 때는 키를 숨김 입력한 기존 PowerShell 세션에서 `if (-not (Test-Path Env:ANTHROPIC_API_KEY)) { throw '기존 키 등록 세션을 사용하세요.' }`로 존재 여부만 확인한다. 해당 프로젝트의 배포와 스키마가 승인된 뒤 같은 세션에서 `docker compose up -d --no-deps --build worker`를 실행한다.

프로젝트 루트에서 Docker Desktop의 Linux 엔진과 Node 24를 사용한다. Compose가 Python 3.13 API·worker와 Node 웹 환경을 구성한다.

```powershell
Set-Location 'C:\Users\swj12\Desktop\groundcheck-studio'
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
docker compose ps -a
```

[Studio](http://127.0.0.1:5173) 첫 화면에서 합성 단지를 열거나 새 프로젝트를 만든다. 새 프로젝트의 카탈로그에서 ‘합성 휴게시설’을 선택하고 평면에서 위치를 찍은 뒤 ‘배치 확정’을 누른다. 평면·입체 모델·목록에서 같은 객체를 선택해 편집하고, ‘최근 변경 되돌리기’로 자신의 마지막 저장을 취소할 수 있다. [API 상태](http://127.0.0.1:8000/api/v1/health)에서 서버 응답을 확인한다. DB는 로컬 15432, S3는 8333 포트를 사용한다.

초기화 프로그램이 기존 `.env`를 보존하며 처음 실행할 때 DB와 S3 암호를 생성한다. `init`은 마이그레이션, S3 원본 적재 및 바이트 검증, DB seed 순서로 실행한 뒤 종료한다. 기존 시연 프로젝트와 편집 이력을 보존한다. `docker compose stop`으로 멈추고 같은 명령으로 재개한다. 프로젝트 데이터를 유지하려면 명명된 볼륨을 보관한다.

## P5 대안 생성과 비교

승인 장면이 있는 프로젝트에서 **대안 생성·비교**를 연다. 검토 중인 브랜치 버전을 확인하고 평면 미터 좌표로 작업 구역과 탐색 반경을 정한 뒤, 이동 가능 객체와 유지할 객체를 지정한다. 현재 배치의 변경량, 녹지·그늘, 보행 접근성 중 목적을 선택해 생성한다. 후보를 전환하면 같은 작업 구역의 평면과 입체 화면에서 이전·이후 형상을 볼 수 있다. 비교표의 결측 사유, 원문과 계산 범위를 확인한 뒤 사용할 후보를 승인한다. 새로고침 후 **최근 변경 되돌리기**를 사용하면 실행 영수증에 대한 역명령을 검토할 수 있다.

기존 승인 장면을 보존하려면 **기준 장면**에서 비교할 시점을 고르고 **이 시점에서 시험 분기 만들기**를 누른다. 상단 분기 이름과 버전을 확인한다. 이 분기에서 생성·승인·실행 취소한 후 **기본안 돌아가기**를 누르면 원래 기본안이 열린다. 구역 객체를 선택해 범위를 정한 경우 서버는 오목한 경계와 내부 구멍까지 검사한다.

승인 직후 화면의 저장 완료 안내를 확인한다. 안내가 뜨기 전에 새로고침하거나 과거 후보 링크를 다시 열면 고정된 후보가 표시될 수 있다. **현재 저장 장면 보기**를 누르면 분기의 저장 결과와 **최근 변경 되돌리기**를 확인할 수 있다.

합성 회귀를 재현할 때는 전용 검증 Compose 프로젝트와 DB를 사용한다. 아래 브라우저 시험은 프로젝트를 생성한다. 개발 인증이 활성화된 검증 서비스 주소를 사용한다. 기존 Studio에 마이그레이션할 때는 먼저 복원 가능한 DB 백업을 확인한다. 서비스 이미지를 교체해야 하는 경우 기존 AI 환경변수를 설정한 PowerShell 세션을 사용한다.

~~~powershell
npm.cmd run generate:contracts
npm.cmd run typecheck
npm.cmd run build
docker compose exec -T api python -m pytest -q services/backend/tests/test_generation_jobs.py services/backend/tests/test_alternative_engine.py
$env:STUDIO_TEST_URL = 'http://127.0.0.1:5173'  # 전용 검증 Studio가 실제 사용하는 주소
$env:CHROME_CHANNEL = 'chrome'
node scripts/test-requirements-browser.mjs --generation
~~~

비용 시나리오는 검수한 객체·속성·값과 연결한다. 발주·단가·공정 자료가 없는 도면에서는 경제 지표를 미산정으로 확인할 수 있다. 이 검증의 생성기는 로컬에서 실행한다.

## P4.5 CAD 인스턴스 반입

승인한 건물의 반대편·측면, 해치와 내부선 확인 및 선택적 상세 GLB 발급은 [건물 원선 검토](building-lines.md)를 따른다.

DWG 원본·변환 DXF·변환 로그·LibreDWG의 원본 JSON 인벤토리는 저장소 밖의 로컬 작업 폴더에 둔다. Studio에서 외부 AI 전송을 차단한 프로젝트를 만들고 두 파일을 각각 전송 차단 원본으로 등록한다. 서비스는 DWG 바이트와 해시를 보관한다. CAD 판독 입력은 로컬에서 변환한 DXF다.

1. 변환 로그에서 도구 버전·입력 옵션·시간대를 확인한다. 원본과 변환본의 Studio 판본 ID를 확인한다. 아래 예에서 경로와 기록값은 사용한 변환에 맞게 지정한다. CLI는 원본을 읽고 새 JSON을 작성한다.

   ```powershell
   .\.venv\Scripts\python.exe scripts/audit-cad-conversion.py --dwg $dwg --native-json $nativeJson --dxf $dxf --original-source-id $dwgVersion --derived-source-id $dxfVersion --tool LibreDWG --tool-version $converterVersion --converted-at $convertedAt --coordinate-note $coordinateNote --option=-o --option=$outputName --output $newPrivateAudit
   ```

2. 자료 반입의 **반복 CAD 블록을 인스턴스로 반입**을 선택한다. **CAD 원본·변환 기록과 외부참조 정합**에서 변환 기록 JSON을 등록하고 각 도면의 별칭·판독 판본을 선택한다. 묶음의 누락·순환·보정 필요 상태를 확인한다.
3. 공통 기준점은 동일한 도면 요소의 모서리나 절점에서 고른다. 서로 떨어진 두 점으로 평면 보정을 계산하고 두 점을 잇는 직선에서 떨어진 제3점과 독립 치수로 확인한다. 원본 단위가 미지정이면 그대로 두고 근거·목적 좌표·허용오차(m)를 기록한다. 모델·배치 공간, 도곽·범례·주석은 구분해서 검수한다.
4. 모델 레이어와 블록명·객체 유형을 조합해 교목·관목·초화·시설물 등으로 매핑하고, 개별 예외는 handle로 선택한다. 표의 심벌과 실수량·인정수량·규격 셀을 지정한다. 같은 심벌에 여러 규격 행이 연결된 경우 개별 규격은 미확인으로 둔다.
5. 검토 기준을 활성화한 후 배치할 후보를 선택한다. 변경 미리보기에 동의한 뒤 장면을 저장한다. 2D·3D·목록의 선택 ID와 원문 근거를 확인하고 대상 이동을 미리본 뒤 승인한다. 새로고침과 실행 취소 후에도 원문을 다시 열 수 있다. 단위가 확인된 곡선은 분석 시 최대 현 편차 목표 0.001 m, 표시 정의는 0.02 m를 사용한다. 실제 면적 오차는 경계마다 독립 계산값과 대조한다.

공개 회귀 자료는 시험 코드가 직접 만든다. 사용이 제한된 도면과 검증 화면은 로컬에 보관한다. 계약 검증에는 `tools/requirements.txt`를 설치한 Python을 사용한다. PowerShell에서 `$env:PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path`로 지정한 뒤 `npm.cmd run generate:contracts`, `npm.cmd run test:contracts`, `npm.cmd run typecheck` 순으로 실행한다. 프런트엔드 합성 회귀는 웹 실행 후 `node scripts/test-cad-display.mjs`로 수행한다. [API 계약](03_data_api_contracts.md#p45-cad-원문정의배치)

## P4 현장 요청과 준공도서 검토

Windows PowerShell 7, Node 24 및 Docker Desktop에서 위 Compose 절차로 Studio를 연다. 원본과 DB 볼륨을 유지한 채 012가 추가된다. 아래 시험은 별도 합성 프로젝트를 사용한다.

```powershell
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:field-as-built
$demo = Get-Content -Raw -Encoding utf8 .local/acceptance/p4-browser.json | ConvertFrom-Json
Get-Content -Raw -Encoding utf8 scripts/verify-as-built-field.py | docker compose exec -T api python - $demo.field.project_id $demo.field.field_id $demo.asbuilt.project_id $demo.asbuilt.run_ids[0] $demo.asbuilt.run_ids[1]
```

1. 수목·지주 데이터팩을 초안 장면으로 열고 현장 변경관리에서 대상과 근거를 선택해 구두 변경을 기록한다. 선시공 완료를 신고한 뒤 현재 도면과 검토 상태를 확인한다.
2. 배치 Studio에서 후보를 만들고 P3 영향 분석을 실행한다. 현장 요청의 수정본에 이 실행을 연결하고 미확인 사항·발주 불일치의 처리 사유를 기록한다. 검토 후 제품 내 승인, 설계 적용을 차례로 수행하고 실제 영수증을 연다.
3. 준공 검토에서 저장 장면의 공간 검사를 확인하고 유보 사항과 최종 설계 판본을 승인한다. 독립된 준공 원본과 파싱 결과를 선택하고 대상·행·셀·도면 요소, 제출 범위·정합·허용오차를 검수한다.
4. 준공 비교를 실행하고 항목에서 기준 원문과 준공 원문, 대상의 2D·3D 위치를 연다. 수정본은 같은 제출 묶음의 새 판본으로 등록한다. 두 실행의 값과 판정·이슈 처리 이력을 각각 조회한다.

보행로 합성 자료는 [원본과 독립 기대값](../fixtures/p4-asbuilt/oracle.json)에 있다. P1 수목·지주 자료와 분리된 프로젝트에서 실행한다.

## P3 수목·지주 변경 영향 비교

위 Compose 서비스를 실행하고 Studio의 프로젝트 목록에서 조경 데이터팩을 고른다. 시작 장면으로 **초안 장면에서 개정 규격과 발주 비교**를 선택해 새 프로젝트를 만든다. 기존 프로젝트와 과거 실행은 각각 자신의 원본 판본을 유지한다.

1. 배치 Studio에서 T-A를 선택한다. 자연어 편집에서 승인한 근원직경 8cm에 맞추는 로컬 제안을 요청해 20cm → 8cm 후보를 만든다.
2. 후보의 변경 영향 검토에서 활성 업무 기준과 발주 PO-A를 선택한다. 변경 전후 계획비 및 조기·늦은 발견 비용에 포함할 입력 행을 확인한다. A 작업의 추가 기간으로 1일과 3일을 각각 실행한다.
3. 불일치 행에서 T-A·S-A를 선택해 양쪽 장면에서 위치를 찾고, 승인 원문의 페이지 영역 및 발주 CSV의 해당 셀을 연다. 정상 변경비, 미산정 항목, 비용별 출처, 공정의 기준·후보 종료일을 확인한다.
4. 기존 승인 버튼으로 변경을 저장하고 새로고침한다. 관계·업무 기준 화면의 과거 실행에서 당시의 입력과 원문을 다시 연다. 업무 기준이 바뀌면 과거 실행의 현재성 표시가 바뀐다.

Windows Chrome에서 자동 재현할 때는 프로젝트 루트에서 다음을 실행한다. 각 시연은 독립된 합성 프로젝트를 생성하며 로컬 규칙과 기존 계산 엔진을 사용한다.

```powershell
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:change-impact
npm.cmd run test:spatial
npm.cmd run test:environment
```

DB 독립 대조는 위 브라우저 시험이 출력한 프로젝트와 두 실행 ID를 사용한다. 보관한 실행 결과의 금액·공정을 직접 읽어 원본 CSV의 산술, 공정의 경로별 기간, PostGIS 객체 위치, S3 원본 SHA-256과 대조한다.

```powershell
$impactDemo = Get-Content -Raw .local/acceptance/p3-browser.json | ConvertFrom-Json
Get-Content -Raw scripts/verify-change-impact.py | docker compose exec -T api python - $impactDemo.project $impactDemo.run_ids[0] $impactDemo.run_ids[1]
```

## P2 Claude 공급자와 예산

### 과금 없는 Windows 재현

Docker Desktop과 Node 24, Chrome이 설치된 PC에서 저장소 루트를 연다. 아래 브라우저 시험은 새 합성 프로젝트에서 요구 재생·수동 검수·로컬 제안·승인·복원을 수행한다. 백엔드 시험은 분리된 시험 DB와 HTTP 모의 응답을 사용한다.

```powershell
node scripts/init-env.mjs
npm.cmd ci
$env:AI_PROVIDER = 'anthropic'
$env:ANTHROPIC_SPEND_APPROVED = 'false'
docker compose up -d --build
docker compose exec -T api python -m pytest -q services/backend/tests/test_claude_jobs.py
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:proposals
node scripts/test-ai-accounting-browser.mjs
```

[Studio](http://127.0.0.1:5173)에서 **요구 검수**의 추출 방식 또는 장면 **자연어 편집**에서 실행 방식을 선택한다. 라이브를 선택하면 서버 공급자·모델·설정 상태를 확인할 수 있다. 과거 실행의 **실행 모드·사용량**을 펼치면 해당 실행의 모드·입력 해시와 과금 상태를 볼 수 있다. 실행 중인 작업은 같은 곳에서 취소한다. 원래 Compose 설정으로 돌아가려면 현재 PowerShell에서 설정한 두 환경변수를 제거한 뒤 `docker compose up -d`를 실행한다. [API 상태](http://127.0.0.1:8000/api/v1/health)

### 직접 API 사용 승인 후 설정

1. 지급 계정의 직접 API 사용 권한, 사용 가능한 **정확한 모델 ID**와 구조화 출력 지원, 잔액·만료일·사용 범위를 운영진 및 Anthropic 콘솔에서 확인한다. 실행 시 worker가 같은 키로 Models API를 조회해 ID·구조화 출력·최대 입력/출력을 확인하고 Messages API에 표준 요금으로 JSON Schema를 요청한다. [Models API](https://platform.claude.com/docs/en/api/models/list) · [Messages API](https://platform.claude.com/docs/en/api/messages/create) · [구조화 출력](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
2. 팀 비용 담당자가 승인한 아래 공개 설정값을 로컬의 Git 제외 `.env`에 입력한다. 실제 입력·출력 단가는 해당 모델, 긴 컨텍스트를 포함해 사용할 수 있는 **최대 적용 요율**을 기준으로 확인한다. 설정한 값은 앱의 추정·예약에 쓰인다. P3 이후를 위해 양수의 유보액을 설정한다. [Anthropic 가격표](https://platform.claude.com/docs/en/about-claude/pricing)

| 설정 | 입력값 |
|---|---|
| `AI_PROVIDER`, `ANTHROPIC_MODEL` | `anthropic`, 키에 허용된 모델 ID |
| `ANTHROPIC_VERIFIED_CREDIT_USD` | 이 원장에 최초 배정한 확인된 사용 가능 USD. 같은 계정의 외부 사용분을 반영해 팀 한도를 낮추고, 매 실행 때 잔액을 새로 충전한 것으로 입력하지 않는다. |
| `ANTHROPIC_TEAM_LIMIT_USD`, `ANTHROPIC_KEEP_USD` | 팀 공통 지출 한도와 향후 단계 유보액 |
| `ANTHROPIC_PRICE_DATE`, `ANTHROPIC_INPUT_USD_PER_MTOK`, `ANTHROPIC_OUTPUT_USD_PER_MTOK` | 확인한 가격 기준일(YYYY-MM-DD), 백만 토큰당 입력·출력 USD |
| `ANTHROPIC_APPROVAL_UNTIL`, `ANTHROPIC_SPEND_APPROVED` | 직접 API 사용 기한 이내의 만료 시각과 비용 승인 여부. 시간대가 있는 예시 `2026-12-08T18:00:00+09:00`은 한국 시간 18시 정각부터 전송을 차단한다. 기존 `YYYY-MM-DD` 설정은 그 UTC 날짜가 끝날 때까지 유효하다. 명시적 승인 이후에만 `true` |

3. 키는 아래 PowerShell 프롬프트에 숨김 입력한다. 값을 명령줄·채팅·파일에 붙여 넣거나 전체 Compose 환경을 로그로 출력하지 않는다. 이전 시험에서 설정한 세션 변수는 먼저 제거한다. Docker 관리자는 worker의 환경을 읽을 수 있으므로 신뢰하는 로컬 Docker 엔진에서 수행한다.

```powershell
Remove-Item Env:\AI_PROVIDER, Env:\ANTHROPIC_SPEND_APPROVED -ErrorAction SilentlyContinue
$studioApiSecret = Read-Host 'Anthropic API Key' -AsSecureString
try {
    $env:ANTHROPIC_API_KEY = [System.Net.NetworkCredential]::new('', $studioApiSecret).Password
    docker compose up -d --build api worker web
} finally {
    Remove-Item Env:\ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
    $studioApiSecret.Dispose()
}
```

4. 전송을 허가받은 별도 프로젝트와 원본 판본을 사용한다. P1 데이터팩 원본은 전송 금지다. 새 합성 요구서로 시험할 때 **자료 반입**에서 원본별 정책을 확인하고 파싱을 끝낸 뒤, **요구 검수**에서 그 판본만 골라 라이브 추출한다. 예시 CSV의 R2C2(근원직경 8cm), R3C2(승인 지주 높이 1.2m), R4C2(발주 1.8m), R6C2(흉고직경·관계 미확인)를 사람이 원문과 대조한다. 요구 집합은 별도로 검수·발행한다. 장면에서는 선택한 객체와 승인 근거로 라이브 제안을 한 건 요청하고 미리보기 전후의 대상·값을 비교한 뒤 승인한다. 각 실행의 ID·요청 해시·실제 모델·사용량·예상/추정 비용·근거 및 사람의 차이 판정을 기록한다. [새 한국어 시험 원본](../fixtures/p2-claude/day2-brief.csv)
5. 팀의 가용 금액은 `min(35, 확인 배정액, 팀 한도) − 향후 유보액 − 반영 사용액 − 미정산 예약액`이다(최소 0). 한 건의 최대 비용은 모델 최대 입력과 요청 최대 출력에 해당 단가를 곱해 예약한다. 모델 입력창이 크면 짧은 문서도 거절될 수 있다. 응답 유실·정산 실패는 미결 예약으로 남는다. 같은 입력 재전송에 앞서 공급자 내역을 확인한다. 청구 내역을 확인한 운영자만 종료된 작업에 대해 아래 명령을 실행한다. 마지막 인수에는 개인정보 없는 대조 참조번호를 사용한다. 반복 실행 시 같은 금액과 참조번호만 허용한다.

```powershell
$studioProject = Read-Host '프로젝트 ID'
$studioJob = Read-Host '종료된 작업 ID'
$confirmedUsd = Read-Host '공급자 내역에서 확인한 USD'
$billingRef = Read-Host '대조 참조번호'
docker compose exec -T api python -m services.backend.app.ai_accounting $studioProject $studioJob $confirmedUsd $billingRef
```

공급자를 지정하지 않은 기존 배포는 OpenAI Responses와 기존 `OPENAI_MODEL`, worker의 `OPENAI_API_KEY`를 사용한다. OpenAI 사용량에 Claude 크레딧은 적용하지 않는다. 공급자 오류가 발생하면 오류와 복구 방법을 확인한 뒤 사용자가 직접 새 실행 또는 수동 검수를 선택한다.

### 이미 키를 등록한 IntelliJ PowerShell에서 워커 갱신

수정 커밋이 있는 로컬 체크아웃에서, 기존 워커에 키를 전달했던 IntelliJ PowerShell 세션을 사용한다. Studio의 작업 목록에서 라이브 작업이 종료됐음을 확인한 뒤 실행한다. 아래 검사는 환경변수 이름의 존재 여부만 확인한다.

```powershell
if (-not (Test-Path Env:ANTHROPIC_API_KEY)) { throw '키를 등록했던 PowerShell 세션에서 실행하세요.' }
docker compose build worker
if ($LASTEXITCODE -ne 0) { throw '워커 이미지 빌드 실패' }
docker compose up -d --no-deps --no-build --force-recreate worker
if ($LASTEXITCODE -ne 0) { throw '워커 교체 실패' }
docker compose ps worker
```

**미정산 실행 대조.** 운영진 또는 공급자의 청구 내역에서 요청 식별자·시각·모델과 실제 청구액을 대조한다. 청구액을 특정할 수 있을 때 위의 정산 명령에 확인 금액과 근거 참조를 입력한다. 미확인 동안 예약액은 팀 한도에 계속 포함된다. 정산은 원장에만 기록되며 이전 작업과 후보 발행 이력은 유지된다.

**후속 라이브 재검증.** 동일 입력은 기존 미정산 건을 대조한 후, 지출 승인 유효기간·잔액·프로젝트와 각 원본의 외부 전송 허가를 확인하고 **요구 검수 → 라이브 → 새 추출**을 한 번 실행한다. 새 작업의 모델·입력 해시·사용량·추정액과 원본 셀의 값·단위·인용을 대조한다. 추정 비용은 입력 총량과 출력 총량으로만 계산한다. `output_tokens_details.thinking_tokens`는 출력 총량의 일부다. Sonnet 5.5는 추론 표시 생략이 기본이므로 별도 요청 파라미터가 필요하지 않다. [추론 표시](https://platform.claude.com/docs/en/build-with-claude/thinking) · [토큰 집계](https://platform.claude.com/docs/en/build-with-claude/thinking-steering-and-cost) · [모델 단가](https://platform.claude.com/docs/en/models/sonnet-5-5/overview)

## P1 관계와 업무 기준

Windows에서 Docker Desktop, Node 24와 Chrome을 준비하고 저장소 루트에서 실행한다. 기존 볼륨에는 009가 추가된다. 브라우저 시험은 실행할 때마다 별도 합성 프로젝트를 만든다.

```powershell
node scripts/init-env.mjs
npm.cmd ci
docker compose build api web
docker compose up -d --no-build
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:impact
```

1. [Studio](http://127.0.0.1:5173) 첫 화면의 **데이터팩 프로젝트명**을 입력하고 **데이터팩으로 프로젝트 만들기**를 누른다. **관계·업무 기준**에서 수목 T-A와 지주 S-A 관계를 고르고 발주 행을 가리키는 근거를 열면 선택한 원본 판본의 행·셀을 확인할 수 있다.
2. **관계 후보 입력**에서 두 대상과 관계 유형·변경 속성·범위·원문 근거를 지정한다. **입력 목록에 추가 → 후보 그래프 저장 → 관계 확인 → 확인된 관계만 발행** 순서로 각 버전을 만든다. 그래프 버전을 바꾸면 후보 상태와 검수 이후 상태를 다시 열 수 있다.
3. **부재·출처**에서 수목의 직경 항목, 지주 제원과 검수한 참고자료의 판본·범위를 확인한다. **업무 기준 → 업무 기준 만들기**에서 발행 그래프·같은 매니페스트의 경제 입력·가정을 고르고 **업무 기준 저장 → 선택한 기준 활성화**를 누른다. 새로고침 후 활성 기준을 확인한다. 두 탭에서 같은 branch 버전으로 활성화를 시도하면 먼저 저장된 기준을 유지하고 다른 탭에 충돌을 표시한다.
4. 같은 탭의 **경제 입력 등록**에서 원장 행, 적용할 작업 범위, 단가의 포함 범위·수량·단위·기준일과 검수된 출처를 입력한다. **비용 행 추가**를 누른 뒤 비용 산정 정책과 공정 미확인 사유를 기록하고 **입력 버전 저장**을 누른다. 새 버전의 ID로 저장한 값과 근거를 다시 조회할 수 있다.
5. 자동 시연이 남긴 `.local/acceptance/p1-browser.json` 및 `p1-*.png`에서 장면·검토 맥락·업무 기준 버전과 브라우저 관측을 확인한다. 원본 12개의 SHA-256과 독립 기대값은 [시험 매니페스트](../fixtures/p1-landscape/manifest.json)에 있다.

Compose API에서 기존 DB 호환성·관계 및 비용 입력 검증·실제 파일 파싱 회귀를 반복할 수 있다.

```powershell
docker compose exec -T api python -m pytest -q services/backend/tests/test_impact_migration.py services/backend/tests/test_foundation.py services/backend/tests/test_landscape_pack.py
```

## E08 환경 분석 시연

프로젝트 루트에서 PowerShell로 실행한다. 기존 볼륨에 마이그레이션 008을 추가한다. 기본 합성 단지와 별도로 합성 측량 프로젝트를 만들며, 같은 명령을 다시 실행하면 그 프로젝트의 저장 상태를 유지한다.

```powershell
npm.cmd ci
node scripts/init-env.mjs
docker compose up -d --build
docker compose exec -T api python -m services.backend.app.manage seed-physical
```

[측량 입력을 갖춘 사례](http://127.0.0.1:5173/?project=project_physical_demo)와 [기존 합성 단지](http://127.0.0.1:5173/?project=project_demo)를 각각 연다. **환경 분석 → 분석 종류 → 분석 실행**을 선택한다. 결과의 **분석 위치 보기**를 누르면 양쪽 작업공간에 같은 구간·대상·단면이 뜬다. **실행 입력과 가정**에서 검토 맥락, 장면, 프로필, 입력 해시를 확인할 수 있다. 과거 실행은 **분석 이력 → 실행 당시 장면**으로 연다.

- **토심**에서 시험목의 근분 0.8m, 조사 토심 1.0m, 인공지반 상한 0.9m와 적용 식재대를 확인한다.
- **보행 접근성**에서 주 출입구~놀이터 구간의 설계 폭 1.8m와 가장자리 시설물 옆의 유효 폭 1.4m를 비교한다. 연결 여부와 우회거리는 별도 결과로 표시한다.
- **일조·그림자**에서 평면 피복과 수직 시험 기둥의 그림자를 확인한다. 45° 조건은 5m이고, 관측 시각을 선택하면 서울의 오전과 정오에 다른 투영을 볼 수 있다. **분석 프로필**에서 날짜·현지 시각과 UTC 오프셋을 바꿔 활성화한 뒤 다시 실행한다.
- **지표 배수**에서 경사 2%, 하강 방향과 집수구에 이르는 흐름선을 연다. 강우 강도와 관거 자료를 제공하지 않은 사례이므로 통수능에는 추가 입력이 표시된다.

설치된 Windows Chrome으로 재실행하려면 다음 명령을 사용한다. 브라우저 시험은 실행마다 별도 프로젝트를 만든다. 자료 부족 시험에서는 기존 합성 단지의 현재 장면으로 분석 이력만 추가한다.

```powershell
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:environment
npm.cmd run test:specialist
docker compose exec -T api python -m pytest -q services/backend/tests
```

관측 JSON과 화면은 `.local/acceptance/`에 저장된다. 입력 원본은 [합성 측량 사례](../fixtures/physical/study-v1.json)다. 외부 결과는 UTF-8 JSON 문서로 **환경 분석 → 분석 프로필 → 전문 결과 업로드 → 프로필 버전 활성화** 순서로 반입한다. 원본 스키마 `SpecialistReport`에 따라 장면·프레임 ID, 작성자 또는 기관, 방법, 작성 시각, 관측 시각, 구역 및 대상 객체 ID와 단위를 지정한다. [외부 결과 형식 예](../fixtures/analysis/specialist-shadow.json)

일조의 시간별 태양 위치는 위도·경도와 현지 시각에서 균시차·태양 적위를 근사한다. 그림자는 수평 수광면의 불투명한 기하 투영이다. 지표 배수는 측량 삼각면 중심에서 하강 벡터를 따라 경계와 집수구를 추적한다. 범위를 벗어난 경사면 일조량, 관거 유량, 구조 하중 검증은 별도 전문 자료가 필요하다. [NOAA 태양 위치 계산식](https://gml.noaa.gov/grad/solcalc/solareqns.PDF)


## 검증

### E07 공간 검사와 수량 시연

저장소 루트에서 실행한다. 마지막 명령이 새 합성 프로젝트를 만들고, 한국어 초안과 개정본 발행부터 후보 승인·새로고침·실행 취소까지 Windows Chrome으로 조작한다. 원래 시연 프로젝트와 다른 프로젝트를 사용한다.

```powershell
npm.cmd ci
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
$env:CHROME_CHANNEL='chrome'
npm.cmd run test:spatial
```

[Studio](http://127.0.0.1:5173)에서 출력된 프로젝트를 열고 **검사·수량**을 선택한다. **검사 실행**과 **수량 산출**은 표시 중인 장면·후보의 검토 맥락을 고정한다. **비교 기준**을 선택하면 포장면적 증감과 이동한 수목을 확인할 수 있다. 검사 행의 **대상 객체 보기**, **원문 근거**, **이슈 만들기**로 지도·도면과 검토 기록을 연다. **적용 규칙 → 규칙 편집**에서 임계값, 적용 객체, 수량 산식 및 제외 사유를 바꾸면 새 규칙 버전으로 같은 장면을 재검사할 수 있다.

실행 JSON과 화면은 `.local/acceptance/spatial-*`에 기록된다. E05는 저장 응답을 재생하고 E06은 로컬 한국어 규칙을 사용한다. 공간 계산은 로컬 PostGIS에서 실행한다. 통합 서버 시험은 `docker compose exec -T api python -m pytest -q services/backend/tests`로 실행한다. 개별 결과는 [API](http://127.0.0.1:8000/docs)와 [수용 기록](acceptance-results.md)에서 확인할 수 있다.

저장소 루트에서 Python 3.13과 Node 24로 실행한다. DB 통합 시험은 시험 전용 스키마를 사용한다. `test:editing`은 별도 프로젝트를 생성해 편집한다. 기존 첫 저장 시험인 `test:browser`는 시연 프로젝트에 이동 이력을 추가하고 API를 재시작하므로, 기존 장면을 유지하려면 이 시험은 CI의 독립 볼륨에서 실행한다.

```powershell
npm.cmd ci
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r services/backend/requirements.lock
$env:PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
& $env:PYTHON tools/validate_contracts.py
npm.cmd run generate:contracts
git diff --exit-code -- packages/contracts/generated
npm.cmd run test:contracts
npm.cmd run typecheck
npm.cmd run build
docker compose exec -T api python -m pytest -q services/backend/tests
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:editing
```

Chrome이 없는 환경에서는 `npx.cmd playwright install chromium`을 실행하고 `CHROME_CHANNEL`을 비운다. CI도 같은 검사 명령을 사용한다. 브라우저 실행은 실제 화면 캡처와 receipt·좌표를 `.local/acceptance/`에 기록한다.

## 파일 반입 실행

프로젝트에서 **자료 반입**을 열고 [자체 제작 표본](../fixtures/imports)을 선택한다. 시연 표본에는 ‘합성 시연 자료’를 표시한다. 원본 바이트를 검증한 뒤 worker가 비동기로 처리한다. 일반 개발 환경은 API·worker 모두 같은 비공개 S3 호환 저장소를 사용하며 OCR 엔진과 영어·한국어 언어 자료는 백엔드 이미지에 들어 있다.

1. 원본·작업 상태·경고를 확인한다. PDF·이미지의 텍스트 후보를 선택하면 원문 영역이 강조된다. DXF·IFC에서는 handle·GlobalId로 원본 요소와 속성을 확인한다.
2. 축척이나 정합이 필요하면 같은 원본 평면의 두 점과 대응 프로젝트 좌표를 입력한다. 추가 점으로 잔차를 확인한다. PDF는 페이지별로 보정한다. 단위가 알려진 DXF·IFC는 미터 정규화 결과를 먼저 확인할 수 있다.
3. 레이어 매핑 또는 보정을 저장해 재처리한다. 자료 기준을 활성화하면 새 ReviewContext가 발급된다. 장면에는 후보 선택, 미리보기, 적용을 거쳐 저장한다.
4. 현재 장면에서 반입 객체를 선택하고 원문 근거를 열면 사용한 파일 버전과 위치로 이동한다. 중복 원본은 같은 바이트와 버전을 공유하며, 개정된 바이트에는 새 버전이 부여된다.

`npm.cmd run test:imports`는 전용 시연 프로젝트에서 여섯 파일의 업로드, 확대·회전된 PDF와 OCR, DXF 주석 정렬, 좌표 보정 및 재보정, 후보 적용과 API 재시작 후 복원을 확인한다. 실행 시 프로젝트와 이력이 남는다. API·DB·S3 및 파서 검증은 `docker compose run --rm --no-deps -T api python -m pytest -q services/backend/tests`로 실행할 수 있다.

## E05 첫날 요구 변경

Docker Desktop의 Linux 엔진과 Node 24에서 저장소 루트의 다음 명령으로 한국어 시연을 재현한다. Windows에 설치된 Chrome을 사용한다. 이 시험은 새 QA 프로젝트를 만들고 합성 수목 8개와 깊이 미상 관로를 포함한 초기 장면을 저장한다.

```powershell
Set-Location 'C:\Users\swj12\Desktop\groundcheck-studio'
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
npm.cmd ci
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:requirements
```

수동 시연은 [Studio](http://127.0.0.1:5173)에서 프로젝트를 열고 **자료 반입**으로 시작한다.

1. [한국어 초안과 개정본](../fixtures/requirements/README.md)의 두 DXF를 합성 시연 자료로 업로드한다. 각 파일에서 파싱이 완료되는지 확인한다.
2. **요구사항 검수**에서 초안만 선택하고 **저장된 결과 재생**으로 추출한다. 원문 근거를 열어 handle 30의 1.5m 문장을 확인한다. 폭과 수목 8개 유지 조건을 승인하고, 깊이 미상 관로는 사유를 적어 보류한다. 발행할 항목을 선택해 사유와 함께 발행한다.
3. 개정본만 선택해 1.8m 근거를 연다. 이어서 두 버전을 선택하면 1.5m와 1.8m가 각각의 원문에 연결되고 충돌 질문이 표시된다. 개정본 카드에서 대체할 기존 요구를 고르고 승인·발행한다. **요구사항 버전**에서 초안 결정·원문을 다시 확인한다.

**라이브 AI**를 사용하려면 로컬 `.env` 또는 Compose 실행 환경에 `OPENAI_API_KEY`와 구조화 출력을 지원하는 API 모델 ID `OPENAI_MODEL`을 설정하고 `docker compose up -d --no-build`를 실행한다. 키는 worker에만 전달한다. 프로젝트를 **외부 AI 사용 허용**으로 설정하고 업로드할 때 **이 원본 버전의 외부 AI 전송 허용**을 선택한다. 기존 버전의 저장된 정책도 검사한다. 실행 기록에서 실제 응답 모델 ID·입력 SHA-256·프롬프트 버전·실행 방식을 확인할 수 있다. 재생은 명시적으로 선택한 두 합성 표본의 저장된 응답을 사용한다. 수동 검수는 실제 보관된 원문을 사용하며 외부 호출이 없다.

라이브 요청이 시간 초과·형식 오류로 종료되면 실행 기록에서 같은 방식으로 재시도하거나 같은 버전으로 수동 검수를 시작한다. 정책이 외부 전송을 막은 자료는 **수동 검수**에서 처리한다. 서버와 공급자 경계의 자동 시험은 `docker compose exec -T api python -m pytest -q services/backend/tests`로 실행한다. [공식 구조화 출력 계약](https://developers.openai.com/api/docs/guides/structured-outputs)

검토자의 수정이 충돌 판정에 반영되는 과정은 `npm.cmd run test:review-conflicts`로 재현한다. 같은 구간의 상한과 하한, 초안·개정본의 선택, 기존 수목 유지 요구와 삭제 요청의 대상 변경을 별도 시연 프로젝트에서 확인한다.

## E06 보행로 폭 변경 시연

Windows에서 Docker Desktop의 Linux 엔진, Node 24, Chrome을 사용한다. 아래 명령은 전용 프로젝트를 만들고 한국어 초안·개정 DXF를 실제 업로드해 개정본의 폭을 확정한 뒤 장면 편집을 시작한다. 기존 합성 단지와 이전 시연 프로젝트는 보존한다.

```powershell
Set-Location 'C:\Users\swj12\Desktop\groundcheck-studio'
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
npm.cmd ci
$env:CHROME_CHANNEL = 'chrome'
npm.cmd run test:proposals
```

1. [Studio](http://127.0.0.1:5173)에서 해당 시연 프로젝트를 열고 목록에서 **주 출입구~놀이터 계획 경로**를 선택한다. **자연어 장면 편집**에서 실행 방식을 로컬 규칙으로 두고 ‘선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘’라고 입력한다.
2. **제안 만들기**를 누른 뒤 원문 근거와 현재·제안 폭을 확인한다. **현재 장면**과 **후보 장면**을 전환해 2D·3D를 비교한다. 값을 고치거나 대상 한 개를 제외했다면 **수정한 제안 미리보기**로 새 변경을 확인한다.
3. **미리보기 승인** 후 새로고침해서 1.8m를 확인한다. **최근 변경 되돌리기**로 폭을 1.5m로 복원하고 **요구사항 검수**에서 1.8m 확정 결정과 개정본 원문을 연다.

이 시연은 E05의 저장된 응답 재생, E06의 로컬 한국어 규칙, 두 번째 탭의 수동 잠금 저장을 각각 실행한다. 라이브 제안은 실행 방식을 직접 선택하고 공급자 설정과 자료 전송 허용을 갖춘 프로젝트에서 실행한다. 라이브를 사용하려면 worker에 `OPENAI_API_KEY`와 `OPENAI_MODEL`을 설정한다. 자동 시험은 실행 방식, 입력·미리보기 해시, receipt와 장면 ID를 `.local/acceptance/proposals-browser.json`에 남긴다.

## 외부 OIDC 연결

공급자에 Authorization Code + PKCE를 사용하는 공개 SPA 클라이언트와 별도의 API 리소스를 등록한다. 브라우저의 콜백은 로컬 `http://127.0.0.1:5173/auth/callback`, 배포 시 `https://<Studio 호스트>/auth/callback`이다. 공급자에 정확한 콜백과 브라우저 origin을 등록한다.

| .env 설정 | 등록할 값 |
|---|---|
| `APP_ENV`, `DEV_AUTH_ENABLED`, `STUDIO_LOCAL_AUTH` | `production`, `false`, `false` |
| `OIDC_ISSUER` | discovery 문서의 HTTPS issuer. 끝 슬래시까지 토큰의 iss와 일치 |
| `OIDC_JWKS_URL` | 같은 공급자의 HTTPS 공개 서명 키 주소 |
| `OIDC_CLIENT_ID` | 공개 SPA 클라이언트 ID |
| `OIDC_AUDIENCE` | API의 고유 audience. SPA 클라이언트 ID와 별도 등록 |
| `OIDC_SCOPE` | openid와 공급자가 API access token 발급에 요구하는 위임 범위 |
| `OIDC_RESOURCE` | 공급자가 resource 인자를 요구할 때 등록한 리소스 식별자 |

설정 후 `docker compose up -d --no-build`로 환경을 반영한다. API는 RS256 서명과 issuer, audience, 만료, 발행 시각 및 subject를 검증하고 프로젝트 멤버십을 DB에서 확인한다. SPA에는 클라이언트 비밀키가 필요하지 않다. 실제 공급자 연동은 미검증이며, 이번 수용 시험은 테스트 발급자의 키로 서명한 JWT와 실제 프로젝트 인가 경로를 사용했다.

## 구현 결정

- 서버는 도메인 JSON Schema로 Pydantic 입력 본문과 응답 DTO를 검증한다. PostGIS 공간 검사, 프로젝트 멤버십, 잠금, 기준 버전, 멱등성은 별도로 검사한다. [계약 생성](contract-generation.md)
- 기준 좌표는 로컬 미터 XY와 구조화된 높이 구간이다. 3D 변환은 `(x, z, -y)`이고 렌더러의 높이 보조값은 DB에 쓰지 않는다. 회전은 적용 가능한 선·면의 평면 정점을 변환해 계약의 `replace_geometry`로 보낸다.
- preview는 불변 후보를 기록하고 apply가 branch를 전진시킨다. 같은 프로젝트의 짧은 쓰기를 트랜잭션에서 직렬화한다. 인가, 멱등성 확인, 기준 버전 확인 순서를 지켜 응답 유실 후 동일 요청을 복구할 수 있다.
- 다섯 메타데이터 버전과 장면 버전을 각각 복합 외래 키로 묶는다. 검토 입력을 변경하면 장면을 그대로 두고 새 context와 branch version을 발급한다. 실행 취소는 저장 영수증으로부터 현재 장면에 적용할 역명령을 만들고 같은 preview·apply를 거친다.
- 로컬 S3 호환 구현으로 SeaweedFS를 사용한다. fixture가 지정한 키에 원본 바이트를 적재한다. 기본 Compose의 공개 포트는 루프백에 바인딩한다. 개발 인증을 켜려면 API의 `APP_ENV=development`, `DEV_AUTH_ENABLED=true`와 웹 프록시의 `STUDIO_LOCAL_AUTH=true`가 필요하다.
- 릴리스 버전은 npm·Python 잠금 파일에 기록한다. 검증 조합은 React 19/R3F 9, Node 24/Vite 7이다. [R3F 호환 표](https://r3f.docs.pmnd.rs/getting-started/installation) · [Vite](https://vite.dev/guide/) · [SeaweedFS](https://github.com/seaweedfs/seaweedfs)

### 발주·준공 검사

[검사와 고정 보고서 재현](inspection-review.md)에서 문서 역할, 판본 경계, 개발 QA 실행 순서를 확인한다.
