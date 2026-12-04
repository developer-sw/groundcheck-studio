# GroundCheck Studio

GroundCheck Studio는 아파트 조경의 초기기획과 협업을 위한 서비스입니다. AI로 설계 요구사항을 구조화해 팀이 같은 기준으로 2D·3D 조경 배치 대안을 비교하고, 공간 제약과 설계 변경의 영향을 검토할 수 있도록 하는 것이 목표입니다.

## 현재 상태

현재 초기 구축 단계입니다. 합성 기준 단지를 PostGIS에서 읽어 2D·3D로 확인하고, 평면에서 이동한 객체를 서버의 새 장면 버전으로 저장할 수 있습니다. 이 버전은 새로고침과 API 재시작 후에도 복원됩니다. 현대건설 연계 SVC Seoul AI 해커톤의 전체 범위와 후속 기능은 [구현 상태표](docs/implementation-status.md)에 기록합니다.

## 기술 구성

- 프론트엔드는 React·TypeScript·Vite를 사용합니다. Konva 평면도와 React Three Fiber 입체 모델은 같은 장면을 읽습니다.
- 백엔드는 Python·FastAPI·Pydantic을 사용합니다. PostgreSQL·PostGIS가 장면을 보존하며 같은 패키지의 worker가 고정된 장면 버전을 확인합니다.

## 로컬 실행

```powershell
node scripts/init-env.mjs
docker compose build api web
docker compose up -d --no-build
```

[Studio 열기](http://127.0.0.1:5173) · [Windows 실행·검증 안내](docs/local-development.md) · [설계 색인](docs/design-index.md) · [수용 결과](docs/acceptance-results.md)
