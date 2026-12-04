# GroundCheck Studio

GroundCheck Studio는 아파트 조경의 초기기획과 협업을 위한 서비스입니다. AI로 설계 요구사항을 구조화해 팀이 같은 기준으로 2D·3D 조경 배치 대안을 비교하고, 공간 제약과 설계 변경의 영향을 검토할 수 있도록 하는 것이 목표입니다.

## 현재 상태

현재 초기 구축 단계입니다. 프로젝트 목록에서 기존 합성 단지를 열거나 빈 프로젝트를 만들 수 있습니다. 소유자는 프로젝트 정보와 멤버 역할을 관리합니다. 편집자는 합성 카탈로그의 항목을 평면에 배치하고, 이동·회전·속성 변경·잠금·삭제 결과를 2D와 3D에서 확인합니다. 저장된 변경은 서버에 이력으로 남으며 실행 취소와 새로고침 후에도 복원됩니다. 실제 파일 반입·AI 추출 등 전체 계획의 진행 상태는 [구현 상태표](docs/implementation-status.md)에 기록합니다.

프로젝트 안의 **자료 반입**에서 PDF·이미지·DXF·IFC 원본을 올릴 수 있습니다. 서버가 원본과 파싱 결과를 보관하고, 사용자가 근거·단위·보정·후보를 검수한 뒤 선택한 공간 객체를 장면에 반영합니다. 네 형식은 자체 제작한 실제 형식의 합성 파일로 검증했습니다. [수용 시험과 형식별 범위](docs/acceptance-results.md)

프로젝트의 **요구사항 검수**에서는 추출할 원본 버전을 고르고 인용·대상·수치·단위와 충돌 질문을 검토합니다. 승인한 항목을 발행하면 같은 장면을 가리키는 새 요구 집합과 검토 맥락이 생깁니다. 한국어 요구서 두 버전을 사용하는 시연은 로컬 재생 방식으로 실행할 수 있습니다. [실행 방법](docs/local-development.md#e05-첫날-요구-변경)

**자연어 장면 편집**에서는 선택한 객체와 현재 확정 요구를 바탕으로 치수 변경을 제안받습니다. 원문 근거와 값 차이를 확인하고 2D·3D에서 후보 장면을 검토한 뒤 승인하면 저장됩니다. [보행로 폭 변경 시연](docs/local-development.md#e06-보행로-폭-변경-시연)

**검사·수량**에서 현재 장면이나 편집 후보를 고르면 확정 요구와 규칙 팩에 따른 판정, 수량, 단가가 있는 품목의 소계를 확인할 수 있습니다. 검사 결과에서 객체를 선택하면 평면과 입체 화면에 위치가 표시됩니다. [Windows 공간 검사 시연](docs/local-development.md#e07-공간-검사와-수량-시연)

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
