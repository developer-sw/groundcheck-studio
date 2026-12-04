# 합성 DXF 기준 도면

`landscape-m.dxf`와 `landscape-mm.dxf`는 같은 평면을 미터와 밀리미터로 작성한 R2010 도면이다. 숫자와 문구는 반입 경로를 시험하기 위해 만든 값이다.

| 원본 handle | 레이어 | 미터 기준 기대 결과 |
| --- | --- | --- |
| 35 | WALK | 선 (1, 1) → (11, 1), 길이 10 m |
| 36 | PLOT | (2, 2)에서 시작하는 5 × 3 m 닫힌 경계 |
| 40/3E/3A | BAY | 두 INSERT 내부의 선. 블록 기준점 (1, 2), 내부 x축 두 배, 바깥쪽 90° 회전과 (12, 4) 이동을 적용한 결과 (12, 4) → (12, 8) |
| 42 | NOTES | (1, 2)에 놓인 TEXT ‘검수용 보행선’ |
| 43 | CURVES | 중심 (20, 4), 반지름 1.5 m 원 |
| 44 | CURVES | (1, 8) → (3, 8) 음의 bulge 반원. 중간 y의 최댓값 9 m |
| 45 | UNMAPPED | SOLID 미지원 1건 |

`survey-marker-mm.dxf`는 참조점 심볼 검증을 위해 ezdxf로 작성한 R2010 합성 도면이다. `SURVEY_CONTROL` 레이어의 POINT(handle `30`)는 원본 좌표 (1000, 2000, 7250) mm에 있다. 배치 좌표는 (1, 2) m이며 원본 Z 값은 메타데이터에 남는다. 프로젝트의 현장 표고 기준은 미확인이다. `node scripts/test-reference-points.mjs`는 두 새 QA 프로젝트에 동일한 파일을 반입한다. 한쪽은 기본 참조점, 다른 한쪽은 해당 레이어를 수목으로 매핑해 같은 점을 배치하고, 두 뷰의 심볼·선택·원문 연결과 미확인 높이를 비교한다.

## 문자 정렬 기준 도면

`text-alignment-m.dxf`는 `make_label_fixture.py`로 만든 R2010 합성 도면이다. 단위는 미터다. 블록 LABELS는 기준점 (1, 1), X·Y 배율 2·3, 회전 90°, 배치 위치 (20, 10)을 사용한다. 블록 안의 점 (x, y)가 변환되는 위치는 (20 − 3(y − 1), 10 + 2(x − 1))이다.

| 문구 | 정렬 | 원본에서 기대하는 모델 공간 위치 (m) |
| --- | --- | --- |
| 보행 폭 2m | RIGHT | 그룹 10 삽입점 (0, 0), 그룹 11 정렬점 (53, 27). 표시 기준은 (53, 27) |
| LEFT | LEFT | 그룹 10 삽입점 (1, 2). 그룹 11은 (84, 90) |
| CENTER | CENTER | 그룹 11 정렬점 (47, 31) |
| OCS RIGHT | RIGHT | extrusion (0, 0, −1)의 정렬점 (5, 9)를 변환한 (−5, 9) |
| BLOCK CENTER | MIDDLE_CENTER | 블록 내부 (4, 3)를 변환한 (14, 16) |
| BLOCK FIT | FIT | 양 끝점 (17, 12) → (17, 20), 중앙 (17, 16) |
| BLOCK ALIGNED | ALIGNED | 양 끝점 (20, 10) → (8, 10), 중앙 (14, 10) |

DXF 어댑터 v2는 정렬을 반영해 `source_anchor`를 계산한다. 두 점 정렬에서는 변환한 양 끝점을 `source_baseline`에 보관하고 중앙에 원문 선택 표시를 둔다. 동일 원본·보정·매핑으로 다시 반입하면 v2 작업을 재사용한다. 기존 v1 작업·근거는 당시 삽입점 해석으로 조회할 수 있다. [ezdxf TEXT 정렬](https://ezdxf.readthedocs.io/en/stable/dxfentities/text.html)

## 지원 범위

모델 공간의 POINT, LINE, LWPOLYLINE, 2D·3D POLYLINE, ARC, CIRCLE, TEXT, MTEXT 및 일반 INSERT를 처리한다. 텍스트는 원문과 삽입 위치를 보존한다. 블록 정의의 기준점과 중첩 변환은 ezdxf의 INSERT 행렬로 합성하고, 블록 내부 레이어 0은 삽입 레이어를 상속한다. 각 배치의 원본 handle 경로가 검수용 식별자다. [ezdxf INSERT](https://ezdxf.readthedocs.io/en/stable/blocks/insert.html)

블록 후보의 `block_to_model_row_major`에는 ezdxf의 4 × 4 행렬을 행 우선으로 기록한다. 블록 안의 행 벡터 `[x, y, z, 1]`에 오른쪽으로 이 행렬을 곱하면 모델 공간의 도면 단위 좌표를 얻는다. 이동량은 네 번째 행에 있다.

원·호·bulge는 표시와 평면 후보용 선분으로 근사한다. 단위가 확인된 도면의 현 오차 상한은 5 mm이고, 단위 미상의 경우 도면 단위 0.01로 표시한 뒤 보정을 요구한다. 선폭, 원본 Z 평면 투영, 미지원 객체·외부 참조·배열 또는 잘린 블록·도면 공간 객체는 경고에 기록한다. 3D POLYLINE의 원본 Z 범위는 도면 메타데이터로 기록한다. 모델 공간의 평면 의미와 레이어 매핑은 검수자가 결정한다. [ezdxf 경량 폴리라인](https://ezdxf.readthedocs.io/en/stable/dxfentities/lwpolyline.html)
