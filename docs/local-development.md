# Windows에서 Studio 실행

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
