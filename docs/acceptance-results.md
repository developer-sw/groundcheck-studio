# 첫 장면 저장 흐름 수용 결과

2026-12-04, Windows·Docker Desktop Linux 엔진. Node 24.18.0, npm 11.16.0, Python 3.13.7, Docker 29.9.3, Compose 5.7.1, PostgreSQL 17.5, PostGIS 3.5.2, Chrome 158.0.8127.107. 로컬 개발 인증과 합성 프로젝트 `project_demo`를 사용했다. 기준 코드 이력은 `7e4ccc7`에서 시작하는 `feat/foundation-scene-flow`이며, CI는 각 PR 커밋에서 같은 검증 명령을 다시 실행한다.

- 설계 ZIP SHA-256은 `dc878a9b02adf718313bce3905a9bb768babf0d73322a784d63f3b60b71ee932`이다. 원본과 전체 압축 해제 자료는 로컬 `.local/design-import/`에 보관했다.
- `fixtures/demo_bundle.json` SHA-256은 `9f55d4e391934caedcaf20f94309bc0e1ee4c5c6be56348aff2ef61e19303f5b`이다. 최초 검토 맥락은 `ctx_demo_v1`, 장면은 `scene_demo_v1`, 브랜치는 `branch_main` v1이다.

| 시험 입력 | 기대 결과 | 관측 결과 |
|---|---|---|
| 원본 계약 검사, 타입 재생성, TypeScript/Python fixture 대조 | 같은 도메인과 좌표를 해석 | 정상 검사 9개 묶음 통과, 오류 예제 8개 거부. 정의 96개, HTTP 작업 77개, 객체 15개, 이동 2건 및 여섯 버전 대조 통과 |
| TypeScript 검사와 Vite 프로덕션 빌드 | 생성 타입을 사용하는 웹 번들 생성 | 성공. Three.js 포함 청크 크기 안내가 출력됨 |
| 마이그레이션·seed 반복, S3 원본 읽기 | 처음에만 기준 자료를 만들고 기존 버전을 유지 | DB에서 fixture와 같은 장면 복원. S3에서 읽은 원문 569바이트와 장면 원본 15,801바이트 일치. 익명 원본 GET은 403 |
| 실제 Chrome의 목록·2D·3D 선택과 수목 드래그 | 같은 ID가 선택되고 새 위치에서 3D 선택 가능 | `tree_001`을 다른 객체로 선택 전환 후 Konva와 3D 각각에서 실제 포인터로 다시 선택. 3D 클릭 위치가 화면상 (1102.63, 474.10)에서 (1122.82, 469.88)로 이동 |
| ChangeSet 생성 → Preview → Apply | 본문·헤더와 서버 응답이 계약에 맞고 버전 1회 증가 | 실 HTTP 7개 작업의 요청·응답 일치. 위치가 (30, 30)에서 약 (33.912232, 34.887888) m로 바뀌고 v2 저장. 새 장면과 context가 receipt와 일치 |
| 새로고침 및 API 컨테이너 재시작 | 같은 버전·객체·속성·기하 유지 | 두 단계 각각 branch·context·전체 scene JSON을 저장 직후와 비교해 일치. 재시작 뒤 3D에서 해당 수목을 클릭해 목록 선택과 속성 좌표도 일치 |
| 이전 버전을 보고 있던 두 번째 탭에서 이동 | 기존 저장 보존, 오류 이유 표시와 최신 상태 회복 | CONTEXT_CONFLICT 표시 후 v2를 다시 로드. 서버의 branch·context·장면이 첫 탭의 결과와 일치 |
| 실제 DB 통합 시험 3개, 매번 분리된 스키마 | 재시도·경합·권한·공간·복원 검사가 서버에서 적용 | 같은 키 동시 apply와 이전 ETag 재전송에 같은 receipt. 서로 다른 편집은 한 요청만 성공. hash·키 재사용 불일치, 잠금, 부지 밖 이동, 다른 프로젝트 참조, 권한 회수 거부. branch·이벤트·job 한 번 갱신 |
| worker snapshot 검증과 임대 회수 | 적용 시 지정한 버전을 확인하고 이전 lease로 완료할 수 없음 | 실제 worker 작업 `verify_snapshot` 성공, 시도 횟수 1. 분리된 DB 시험에서 임대 만료 후 재획득·fencing 확인 |
| 카메라 조작·다른 화면 폭 | 화면 이동과 저장 좌표 분리 | 데스크톱에서 2D 확대·팬, 3D 회전에 따른 투영점 변경 확인. 390×844 화면에서 3D 단독 뷰 표시 확인 |

첫 저장의 receipt는 `f4252179-40ba-4421-9356-3149bb7c1f6d`이며, 저장한 장면은 `e0d41bf6-fb20-4f33-8b72-c4a4b10fff86`, 검토 맥락은 `adb12a1a-8383-467f-b360-28eb0616a5b7`이다. [브라우저 관측값](evidence/windows-chrome.json) · [저장 직후 화면](evidence/windows-studio.png) · [재현 명령](local-development.md)

구현 커밋 `6c7a6b9a87835870562f4778850cf1725aeb2ee1`의 최종 이미지에서도 Windows Chrome 시험을 반복했다. v2에서 약 (30, 30) m로 이동해 v3가 되었고, 재시작 뒤에도 같은 장면 `ab451ca2-f826-4c65-9eb0-356cb7241cab`을 확인했다. Linux CI는 새 볼륨에서 계약 검사, 빌드, 마이그레이션, DB 통합 시험 3개, Chromium 포인터 입력과 API 재시작 시험을 2분 28초에 통과했다. [검증 실행과 브라우저 산출물](https://github.com/developer-sw/groundcheck-studio/actions/runs/47287080464)

**AT 적용 범위.** AT-03·10의 합성 단위와 좌표, AT-09의 선택·이동, AT-11·12의 잠금·이동 유효성, AT-13·14의 충돌·재전송, AT-25의 편집 권한, AT-30의 장면 복원을 부분 확인했다. 실제 파일 정합, 모든 편집 명령·무효 형상, 승인·다운로드, 과거 보고서와 대안 복원은 후속 시험이다.

외부 OIDC, PDF·이미지·DXF·IFC 반입, 실제 AI와 전체 제약·분석·수량·대안·협업·승인·내보내기는 이번 구현 이후에 시험한다. 전체 AT와 G1~G7의 통과 판정은 보류했다. [전체 상태와 의존성](implementation-status.md)
