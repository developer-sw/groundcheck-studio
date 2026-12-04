# GroundCheck Studio 설계 결정·근거·열린 항목

작성일 및 기술 문서 열람 기준: 2026-12-04 (Asia/Seoul).

## 1. 결정 기록

| ID | 결정 | 이유 | 영향을 받는 부분 |
|---|---|---|---|
| ADR-01 | 공통 scene을 2D·3D의 유일한 원본으로 사용 | 별도 객체 목록의 좌표·수량 불일치 방지 | 편집·시각화·수량·보고서 |
| ADR-02 | 로컬 미터 XYZ/Z-up + 명시적 변환 | PDF 픽셀·DXF/IFC 단위·렌더러 축 차이를 경계에서 처리 | 자료 반입·기하·뷰어 |
| ADR-03 | 검토 맥락에 여섯 버전을 고정 | 요구/규칙만 바뀌는 Day1 변경도 재검토 필요성을 보존 | 검사·승인·대안·출력 |
| ADR-04 | API와 worker 분리, 업무 코드는 모듈형 백엔드 | 무거운 분석과 사용자 응답 분리, 불필요한 서비스 경계 최소화 | 배포·작업·오류 복구 |
| ADR-05 | PostgreSQL jobs lease·fencing | 요청과 job 등록의 원자성, 중복 실행 시 결과 안전성 | 모든 비동기 작업 |
| ADR-06 | AI는 구조화·제안·설명, 정량 판정은 등록된 엔진 | 형식 준수와 사실·공간 정확성을 구분 | AI·명령·검증 |
| ADR-07 | 모든 편집을 ChangeSet→candidate preview→CAS 적용으로 통일 | 수동/AI/반입/병합의 규칙 우회 방지 | scene command·승인 |
| ADR-08 | 규칙은 typed configuration + evaluator registry | 임계값 변화는 설정으로, 새 알고리즘은 모듈로 수용 | Day1 변경·규칙·카탈로그 |
| ADR-09 | 원형 분석 geometry asset과 표시 mesh 분리 | IFC·지형을 잃지 않고 LOD를 사용할 수 있게 함 | 3D·일조·배수·IFC |
| ADR-10 | unknown·stale·사용자 disposition 분리 | 부족한 자료와 사람이 처리한 상태를 합격으로 오인하지 않게 함 | 결과 UX·업무흐름·보고서 |
| ADR-11 | 전체 재계산의 정확성 확보 후 영향 범위 계산 최적화 | 의존성 누락으로 검사를 건너뛰는 오류 방지 | 검사 성능·버전 관리 |
| ADR-12 | 전체 기능 유지, 의존성 기반 구현 순서 | 개인 참가를 이유로 계획한 기능을 삭제하지 않음 | 제품 명세·Codex 백로그 |

위 선택은 이 제품을 위한 설계 판단이다. 공식 문서가 GroundCheck의 구조·성과·수상을 보증한다는 의미가 아니다.

## 2. 기존 프로젝트 자료

| ID | 자료 | 이번 설계에 사용한 내용 | 한계 |
|---|---|---|---|
| P01 | [GroundCheck 참가신청서 작성본](https://chatgpt.com/library?file_id=libfile_6cc430c046c08191a997e2e5e8b89066&account_id=personal) | AI 조건 구조화, 2D·3D 대안, 제약·변경·근거의 세 축 | 제출 전 초안. 사용자가 이후 수정한 이력과 실제 제출은 대화 내용 우선 |
| P02 | [19차 최종 결정 보고서](https://chatgpt.com/library?file_id=libfile_3772c7575e848191924851560760f272&account_id=personal) | 과제 ② 선정, 전체 기능 목표, 당시 실제 검증 상태 | 2026-11-22 기록. 이후 개발 상태를 자동으로 대표하지 않음 |
| P03 | [18차 보고서](https://chatgpt.com/library?file_id=libfile_5d3a22e8a4a88191867ddaf8a32a174f&account_id=personal) | 조경 기획·검토 담당자와 다분야 협업의 가치 가설 | 직접 사용자 평가나 구매 의향이 확인된 자료가 아님 |
| P04 | [12월 3일 안내의 1일 차 일정](https://chatgpt.com/library?file_id=libfile_43cee6a7872c819183474b3b1aac07da&account_id=personal) | 12/7 산업 주제·문제 정의·발표 피드백 흐름 | 이후 주최 최종 안내가 있으면 갱신 |
| P05 | [12월 3일 안내의 5일 차 일정](https://chatgpt.com/library?file_id=libfile_c27567ee2288819192c62e7ce5854b95&account_id=personal) | 12/11, 7분 발표+3분 질답 | 공식 심사 배점·최종 제출 형식은 이 화면만으로 확정하지 않음 |
| P06 | [공식 모집 페이지](https://onoffmix.com/event/353176) | 대회 식별과 원 공고 연결 | 최신 세부 운영은 참가자 안내가 우선 |

사전개발 진행은 이번 사용자의 명시적 결정에 따른다. 과거 보고서의 ‘진행 전 확인’ 문구를 새로운 개발 중지 게이트로 되살리지 않는다. 본 설계는 제출된 아이디어를 구현하는 단계이며 21차 아이디어 검증을 시작하지 않는다.

## 3. 기술 공식 문서

| ID | 공식 출처 | 확인한 내용과 설계 적용 |
|---|---|---|
| T01 | [react-konva 소개](https://konvajs.org/docs/react/index.html) | React의 Canvas 바인딩과 이벤트 기반 도형 편집. React major 호환 확인 |
| T02 | [React Three Fiber 소개](https://r3f.docs.pmnd.rs/getting-started/introduction) | Three.js의 React renderer이며 React/R3F 버전 조합 확인 필요 |
| T03 | [FastAPI Background Tasks](https://fastapi.tiangolo.com/tutorial/background-tasks/) | 무거운 계산의 별도 작업 처리 고려. 여기서는 durable DB job+worker로 설계 |
| T04 | [IfcOpenShell geometry processing](https://docs.ifcopenshell.org/ifcopenshell-python/geometry_processing.html) | IFC geometry·변환·속성 처리 및 형상 출력의 기반 |
| T05 | [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) | 구조화 출력도 의미 오류를 포함할 수 있고 불완전/거절 응답 처리가 필요 |
| T06 | [OpenAI file inputs](https://developers.openai.com/api/docs/guides/file-inputs) | PDF 텍스트와 페이지 이미지 입력을 활용할 수 있어 필요한 페이지/영역 선별 설계 |
| T07 | [pypdf text extraction](https://pypdf.readthedocs.io/en/stable/user/extract-text.html) | 텍스트 PDF 추출과 스캔/OCR의 차이, 복잡한 문서의 위치 해석 한계 |
| T08 | [PDF.js](https://mozilla.github.io/pdf.js/) | 웹 문서 파싱·렌더링 기반. 원문 화면과 anchor를 연결하는 뷰어로 사용 |
| T09 | [OR-Tools CP-SAT](https://developers.google.com/optimization/cp/cp_solver) | 정수 제약 모델과 feasible/optimal/infeasible/unknown 상태 구분 |
| T10 | [PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html) | queue-like 테이블에서 SKIP LOCKED를 사용한 작업 확보의 근거 |
| T11 | [RFC 7946 GeoJSON](https://www.rfc-editor.org/rfc/rfc7946.html) | GeoJSON의 WGS84/경위도 정의. 로컬 미터 SceneGeometry와 구분 |
| T12 | [PostGIS ST_3DIntersects](https://postgis.net/docs/ST_3DIntersects.html) | 2D와 3D 관계를 구분하며 입력 형상·수치 오차를 고려 |
| T13 | [ezdxf](https://ezdxf.readthedocs.io/en/stable/) · [DXF units](https://ezdxf.readthedocs.io/en/stable/concepts/units.html) | DXF read/modify와 문맥·block에 따른 단위 변환 확인 |
| T14 | [Three.js Object3D](https://threejs.org/docs/pages/Object3D.html) | 객체 변환·행렬·축 표현. 도메인 좌표와 renderer 좌표를 명시적으로 연결 |

문서의 현재 버전은 개발 시 바뀔 수 있다. 구현 저장소는 검증한 의존성 버전을 고정하고, 이후 업데이트는 호환성 변경으로 처리한다. 본 문서는 API 가격·특정 모델의 성능·서버 비용을 임의로 확정하지 않는다.

## 4. 설계를 멈추지 않는 열린 항목

| 항목 | 지금의 설계 기본값 | 실제 구현 때 확정할 지점 |
|---|---|---|
| 실제 도면·IFC 스키마 | 공개/합성 fixture와 형식별 adapter | 반입 지원표, 원점/레이어/속성 매핑 |
| 산업 현장 상세 조건 | versioned RequirementSet/RulePack | 1일 차 요청의 값·적용범위·출처 |
| 모델·사용량 예산 | provider adapter, server env, project cap | 사용 가능한 모델/API 키·비용 기준 |
| 인증·배포 환경 | OIDC, 관리형 PostGIS, private object storage | 사용자가 보유한 계정/호스팅 환경 |
| 실제 카탈로그·단가 | synthetic catalog, unknown 허용 | 수종·규격·기준일·사용권·단가 출처 |
| 정량 일조·배수 입력 | analyzer 입력요건 검사 | 위치/북쪽/날짜/지형/높이/집수구 자료 |
| 공식 심사 상세 | 산업 정합·AI 기여·통합 흐름의 증거 중심 | 주최 측 최종 심사표와 제출 형식 |

이 항목 때문에 전체 구조 설계를 보류하지 않는다. 기본 계약을 구현하고 실제 값을 설정·어댑터·분석 profile로 연결한다. 다만 특정 입력이 없는 분석의 결과를 임의로 채워 발표하지 않는다.

## 5. 이번 산출물의 확인 범위

기능·아키텍처·변경 대응 문서를 병행 작성한 뒤 계약 일관성을 교차 확인했다. 미리보기의 후보 context, 승인 CAS, 3D 원형 기하 참조, 입력 후보 조회 경로, scene 변경 우회 방지, 작업 재시도와 원문 위치 처리의 누락을 설계에 반영했다.

자동 검사는 JSON Schema, 합성 예시의 참조·출처 해시, OpenAPI 내부 참조·경로/헤더, 좌표 변환 예제, 잘못된 예제의 거부를 대상으로 한다. 실제 API/DB/렌더러/AI 호출/기하 엔진/성능은 이번에 실행하지 않았다. 최종 검사 결과는 `CONTRACT_VALIDATION.json`에 있다.
