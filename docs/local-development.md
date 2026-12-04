# Windows에서 Studio 실행

프로젝트 루트에서 Docker Desktop의 Linux 엔진과 Node 24를 사용한다. Compose가 Python 3.13 API·worker와 Node 웹 환경을 구성한다.

```powershell
Set-Location 'C:\Users\swj12\Desktop\groundcheck-studio'
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
docker compose ps -a
```

[Studio](http://127.0.0.1:5173)에서 예시 수목을 선택해 평면에서 끌면 버전 번호가 바뀐다. 입체 모델에서 같은 수목을 클릭하고 새로고침해 위치를 다시 확인할 수 있다. [API 상태](http://127.0.0.1:8000/api/v1/health)에서 서버 응답을 확인한다. DB는 로컬 15432, S3는 8333 포트를 사용한다.

초기화 프로그램이 기존 `.env`를 보존하며 처음 실행할 때 DB와 S3 암호를 생성한다. `init`은 마이그레이션, S3 원본 적재 및 바이트 검증, DB seed 순서로 실행한 뒤 종료한다. 기존 시연 프로젝트와 편집 이력을 보존한다. `docker compose stop`으로 멈추고 같은 명령으로 재개한다. 프로젝트 데이터를 유지하려면 명명된 볼륨을 보관한다.

## 검증

저장소 루트에서 Python 3.13과 Node 24로 실행한다. 브라우저 시험은 이 로컬 시연 프로젝트의 수목을 이동하고 API 컨테이너를 재시작한다. DB 단위 시험은 각 시험 전용 스키마를 사용한다.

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
npm.cmd run test:browser
```

Chrome이 없는 환경에서는 `npx.cmd playwright install chromium`을 실행하고 `CHROME_CHANNEL`을 비운다. CI도 같은 검사 명령을 사용한다. 브라우저 실행은 실제 화면 캡처와 receipt·좌표를 `.local/acceptance/`에 기록한다.

## 구현 결정

- 서버는 도메인 JSON Schema로 Pydantic 입력 본문과 응답 DTO를 검증한다. PostGIS 공간 검사, 프로젝트 멤버십, 잠금, 기준 버전, 멱등성은 별도로 검사한다. [계약 생성](contract-generation.md)
- 권위 있는 좌표는 로컬 미터 XY와 구조화된 높이 구간이다. 3D 변환은 `(x, z, -y)`이고 렌더러의 높이 보조값은 DB에 쓰지 않는다. 현재 수동 명령은 `translate_entity`의 수평 이동을 처리한다.
- preview는 불변 후보를 기록하고 apply가 branch를 전진시킨다. 같은 프로젝트의 짧은 쓰기를 트랜잭션에서 직렬화한다. 인가, 멱등성 확인, 기준 버전 확인 순서를 지켜 응답 유실 후 동일 요청을 복구할 수 있다.
- 다섯 메타데이터 버전과 장면 버전을 각각 복합 외래 키로 묶는다. 요구사항 집합만 달라지는 새 context도 표현할 수 있다. 현재 웹의 쓰기 경로는 장면 이동이다.
- 로컬 S3 호환 구현으로 SeaweedFS를 사용한다. fixture가 지정한 키에 원본 바이트를 적재한다. 기본 Compose의 공개 포트는 루프백에 바인딩한다. 개발 인증을 켜려면 API의 `APP_ENV=development`, `DEV_AUTH_ENABLED=true`와 웹 프록시의 `STUDIO_LOCAL_AUTH=true`가 필요하다. 로컬 에디터 세션은 개발용이며 외부 OIDC는 E02 후속이다.
- 릴리스 버전은 npm·Python 잠금 파일에 기록한다. 검증 조합은 React 19/R3F 9, Node 24/Vite 7이다. [R3F 호환 표](https://r3f.docs.pmnd.rs/getting-started/installation) · [Vite](https://vite.dev/guide/) · [SeaweedFS](https://github.com/seaweedfs/seaweedfs)
