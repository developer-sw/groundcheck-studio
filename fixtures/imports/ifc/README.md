# IFC 합성 기준 자료

`landscape-m.ifc`와 `landscape-mm.ifc`는 GroundCheck Studio에서 직접 작성한 IFC4 STEP 파일이다. 같은 포장판을 각각 미터와 밀리미터로 표현한다.

| 설계 입력 | 예상 결과 |
|---|---|
| 길이 4m, 폭 2m의 직사각형 단면을 0.4m 돌출 | 원형은 IfcExtrudedAreaSolid, 평면 면적은 8m² |
| 부모 배치가 (10, 20, 1)m에서 Z축 기준 90° 회전, 자식 원점이 부모 기준 (2, 3, 0.5)m | 포장판 중심의 평면 좌표는 (7, 22)m. X 범위 6~8m, Y 범위 20~24m. 모델 안의 Z 범위는 1.5~1.9m이며 현장 표고 기준은 미상 |
| STEP #20 IfcSlab, GlobalId `2Rk6dWkVj0kxqQyWmR4T02` | 레이어 PAVING, Pset_GroundCheck.MaterialLabel 값 Recycled stone |
| STEP #24 IfcBuildingElementProxy, GlobalId `2Rk6dWkVj0kxqQyWmR4T05` | 형상 미제공으로 미지원 요소 1개 |

서버는 IfcOpenShell로 제품의 GlobalId·STEP 번호·클래스·속성·레이어·단위·배치를 읽는다. 표시용 삼각망은 요소 배치를 적용한 IFC 모델 좌표이며 원본 파일의 길이 단위를 따른다. 프로젝트 좌표에는 검수한 보정을 한 번 적용한다. 좌표 연산과 지도 기준이 있으면 메타데이터로 보존한다. IFC 요소 단위의 원형 자산은 원래 표현·배치·프로젝트 단위를 가진 STEP 부분 파일이다.

단일 평면 폴리곤으로 투영할 수 있는 면·입체는 삼각형 투영의 합집합을 표시한다. 분리된 다중 도형이나 면적이 없는 투영은 원형 및 메시를 보존하고 참조점으로 표시한다. 기하가 없는 제품, 독립 배치 대상이 아닌 개구부, 미지원 배치, 중복 GUID, 커널이 삼각화할 수 없는 표현은 식별자와 사유를 기록한다. 표시 메시 한도는 제품당 10만, 파일당 30만 삼각형이다. 이 한도를 넘은 요소도 미지원 항목에 남는다.
