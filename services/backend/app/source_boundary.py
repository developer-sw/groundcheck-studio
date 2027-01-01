"""Immutable, bounded side data for source/adopted boundary comparisons."""

from math import dist, hypot, isclose, isfinite, tau

from .boundary_contacts import contacts
from .boundary_math import JOIN_EPS, dot, winding

MAX_EDGES = 2048
MAX_LOOPS = 64


class SourceBoundary:
    """Collect directed segments while reading the original CAD path.

    Only the selected source reader uses this collector. A hold affects the
    diagnostic, never the adopted area, the crown overlap or the drawing.
    """

    def __init__(self, matrix):
        self.paths = []
        self.size = self.arcs = 0
        self.problem = None
        u, v = matrix[::3][:2], matrix[1::3][:2]
        a, b = hypot(*u), hypot(*v)
        self.similarity = (
            isclose(a, b, rel_tol=1e-10) and abs(dot(u, v)) <= a * b * 1e-10
        )

    def hold(self, reason):
        self.problem = self.problem or reason

    def start(self):
        if len(self.paths) >= MAX_LOOPS:
            self.hold("비교할 원문 고리 수가 한도를 넘었습니다.")
        if not self.problem:
            self.paths.append([])

    def add(self, edge):
        self.size += 1
        if len(edge) == 7:
            self.arcs += 1
        if self.size > MAX_EDGES:
            self.hold("비교할 원문 구간 수가 한도를 넘었습니다.")
        if self.problem:
            return
        if not all(isfinite(v) for v in edge):
            self.hold("원문 기하 수치가 유효하지 않습니다.")
        elif len(edge) == 6:
            u, v = edge[2:4], edge[4:]
            a, b = hypot(*u), hypot(*v)
            if min(a, b) <= JOIN_EPS or abs(dot(u, v)) > a * b * 1e-10:
                self.hold("퇴화하거나 기울어진 타원 축을 확인하세요.")
        elif len(edge) == 7:
            a, b, c = edge[:2], edge[2:4], edge[4:6]
            if not self.similarity:
                self.hold("비균일 축척·전단으로 원호의 반경이 유지되지 않습니다.")
            elif (
                dist(c, a) <= JOIN_EPS
                or not 0 < abs(edge[6]) <= tau
                or abs(dist(c, a) - dist(c, b)) > JOIN_EPS
            ):
                self.hold("원문 원호의 반경 또는 끝점을 신뢰할 수 없습니다.")
        self.paths[-1].append(edge)

    def summary(self, *, repaired, style=0):
        result = {
            "paths": [],
            "included": [],
            "source_arc_count": self.arcs,
            "reason": None,
            "contacts": None,
            "contact_xy": None,
        }

        def unavailable(reason):
            return {**result, "reason": reason}

        if self.problem:
            return unavailable(self.problem)
        if not self.paths:
            return unavailable("원문 경계 고리가 없습니다.")
        if style not in (0, 1, 2):
            return unavailable("원문 HATCH 채우기 방식을 확인하세요.")
        for ring in self.paths:
            if not ring or all(len(e) == 4 and e[:2] == e[2:4] for e in ring):
                return unavailable("판독 가능한 경계 변이 없습니다.")
            if len(ring[0]) != 6 and any(
                dist(edge[:2], ring[i - 1][2:4]) > JOIN_EPS
                for i, edge in enumerate(ring)
            ):
                return unavailable("원문 끝점이 맞닿지 않아 폐합을 확인할 수 없습니다.")
        is_ellipse = len(self.paths[0][0]) == 6
        count, first = (0, None) if is_ellipse else contacts(self.paths)
        if count is None:
            return unavailable("교차 검사 한도를 넘었습니다. 경계를 분리해 검토하세요.")
        result.update(contacts=count, contact_xy=first)
        included = list(range(len(self.paths)))
        if len(self.paths) > 1 and style:
            # Outermost holes or outer shells only. Do not assume which of
            # two intersecting loops is the containing one.
            if count:
                return unavailable(
                    "원문 교차로 HATCH 안쪽 고리의 포함 순서를 정할 수 없습니다."
                )

            def depth(i):
                p = self.paths[i][0][:2]
                return sum(
                    round(winding(other, p)) % 2
                    for j, other in enumerate(self.paths)
                    if j != i
                )

            included = [i for i in included if depth(i) <= 2 - style]
            if not included:
                return unavailable("원문 고리의 포함 순서를 확인할 수 없습니다.")
        if count:
            result["reason"] = (
                "원문 경계에 재교차·접촉·중첩이 있습니다. 홀짝 판정은 참고용이며 설계 의도는 미확정입니다."
            )
        elif repaired:
            result["reason"] = (
                "채택 다각형에 보정 이력이 있어 원문과의 대응 검토가 필요합니다."
            )
        return {**result, "paths": self.paths, "included": included}
