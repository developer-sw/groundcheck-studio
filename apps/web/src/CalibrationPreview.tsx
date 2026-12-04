import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'

type Geometry = Domain['SceneGeometry']
const vertices = (g: Geometry): XY[] =>
  g.type === 'point'
    ? [g.coordinates]
    : g.type === 'polyline'
      ? g.coordinates
      : g.rings.flat()
function draw(g: Geometry, r: number) {
  if (g.type === 'point')
    return <circle cx={g.coordinates[0]} cy={g.coordinates[1]} r={r} />
  if (g.type === 'polyline')
    return (
      <polyline
        fill="none"
        points={g.coordinates.map((p) => p.join(',')).join(' ')}
      />
    )
  return (
    <path
      fillRule="evenodd"
      d={g.rings
        .map((ring) => 'M' + ring.map((p) => p.join(' ')).join('L') + 'Z')
        .join('')}
    />
  )
}
export function GeometryPreview({
  matrix,
  geometry,
  entities,
  controls = [],
  caption,
}: {
  matrix: number[]
  geometry: Geometry[]
  entities: Domain['SceneEntity'][]
  controls?: Domain['CalibrationPoint'][]
  caption: string
}) {
  const [a, b, x, c, d, y] = matrix
  const local = ([u, v]: XY): XY => [a * u + b * v + x, c * u + d * v + y]
  let xMin = Infinity,
    xMax = -Infinity,
    yMin = Infinity,
    yMax = -Infinity
  function extend([x, y]: XY) {
    xMin = Math.min(xMin, x)
    xMax = Math.max(xMax, x)
    yMin = Math.min(yMin, y)
    yMax = Math.max(yMax, y)
  }
  for (const p of controls) {
    extend(p.target)
    extend(local(p.source))
  }
  for (const g of geometry)
    for (const vertex of vertices(g)) extend(local(vertex))
  for (const e of entities)
    for (const vertex of vertices(e.geometry)) extend(vertex)
  const width = Math.max(xMax - xMin, 1),
    height = Math.max(yMax - yMin, 1),
    margin = Math.max(width, height) * 0.05,
    r = margin * 0.25
  const scale = Math.hypot(a, c)
  return (
    <figure className="calibration-preview" data-testid="calibration-preview">
      <figcaption>{caption}</figcaption>
      <svg
        className="source-geometry"
        aria-label={caption}
        viewBox={[
          xMin - margin,
          -yMax - margin,
          width + 2 * margin,
          height + 2 * margin,
        ].join(' ')}
      >
        <g transform="scale(1,-1)">
          <g className="base-scene">
            {entities.map((e) => (
              <g key={e.entity_id}>{draw(e.geometry, r)}</g>
            ))}
          </g>
          <g
            className="projected"
            transform={`matrix(${a} ${c} ${b} ${d} ${x} ${y})`}
          >
            {geometry.map((g, i) => (
              <g key={i}>{draw(g, r / scale)}</g>
            ))}
          </g>
          {controls.map((p, i) => {
            const [x, y] = local(p.source)
            return (
              <g key={i}>
                <line
                  x1={x}
                  y1={y}
                  x2={p.target[0]}
                  y2={p.target[1]}
                  stroke="#a23016"
                  vectorEffect="non-scaling-stroke"
                />
                <circle cx={p.target[0]} cy={p.target[1]} r={r} />
              </g>
            )
          })}
        </g>
      </svg>
      <small>녹색은 현재 장면, 주황색은 원본을 투영한 위치입니다.</small>
      <dl>
        {controls.map((p, i) => (
          <div key={i}>
            <dt>
              {i < 2 ? '기준점' : '검산점'} {i + 1}
            </dt>
            <dd>
              (
              {local(p.source)
                .map((v) => v.toFixed(3))
                .join(', ')}
              ) m · 잔차{' '}
              {Math.hypot(
                local(p.source)[0] - p.target[0],
                local(p.source)[1] - p.target[1],
              ).toPrecision(4)}{' '}
              m
            </dd>
          </div>
        ))}
      </dl>
    </figure>
  )
}
