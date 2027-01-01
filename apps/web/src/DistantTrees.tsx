import { useMemo } from 'react'
import { useThree, type ThreeEvent } from '@react-three/fiber'
import { Color } from 'three'
import type { XY } from './model'
import { type Item, keyOf, radius } from './siteModel'

// Orthographic point sprites retain the individual picking index. The top-down
// silhouette uses crown width, the elevation silhouette also includes the stem.
const vertexShader = `
attribute vec3 tint;
attribute vec3 dimensions;
uniform float pixels;
varying vec3 shade;
varying vec3 crop;
void main(){
 vec4 view=modelViewMatrix*vec4(position,1.);
 float up=clamp(abs(modelViewMatrix[1].y),0.,1.);
 float w=dimensions.x;
 float h=mix(w,dimensions.y,up);
 float side=max(w,h);
 gl_PointSize=max(2.,pixels*projectionMatrix[1][1]*side*.5);
 gl_Position=projectionMatrix*view;
 shade=tint;
 crop=vec3(side/w,side/h,dimensions.z*(1.+up));
}`
const fragmentShader = `
varying vec3 shade;
varying vec3 crop;
void main(){
 vec2 p=(gl_PointCoord-.5)*crop.xy*2.;
 float up=abs(crop.z)-1.;
 float stem=.44*up;
 vec2 q=vec2(p.x,(p.y+stem*.5)/(1.-stem*.5));
 float edge=dot(q,q);
 if(crop.z>0.)edge=mix(edge,max(abs(q.x)*1.6-q.y*.62,abs(q.y)),up);
 if(edge>1.){
   if(abs(p.x)>.10||p.y<.25||p.y>1.)discard;
   gl_FragColor=vec4(.16,.094,.043,1.);
 }else{
   float light=clamp(.99-.28*edge-dot(q,vec2(.31,.4)),.44,1.51);
   gl_FragColor=vec4(shade*light,1.);
 }
 #include <tonemapping_fragment>
 #include <colorspace_fragment>
}`
export function DistantTrees({
  items,
  origin,
  pick,
}: {
  items: Item[]
  origin: XY
  pick: (item: Item, ev: ThreeEvent<MouseEvent>) => void
}) {
  const pixels = useThree((s) => s.size.height * s.viewport.dpr)
  const uniforms = useMemo(() => ({ pixels: { value: pixels } }), [pixels])
  const batch = useMemo(() => {
    const positions: number[] = [],
      dimensions: number[] = [],
      colors: number[] = [],
      sources: Item[] = []
    const color = new Color()
    for (const it of items) {
      const t = it.tree
      if (!t?.height_m || !radius(t)) continue
      positions.push(
        it.xy[0] - origin[0],
        t.height_m * 0.5,
        origin[1] - it.xy[1],
      )
      const pine = t.habit === 'evergreen'
      dimensions.push(2 * radius(t), t.height_m, pine ? 1 : -1)
      const shades = pine
        ? ['#155043', '#326544', '#386346']
        : ['#81a54b', '#579247', '#70a44c', '#53873d']
      colors.push(...color.set(shades[keyOf(it.id) % shades.length]).toArray())
      sources.push(it)
    }
    return {
      positions: new Float32Array(positions),
      dimensions: new Float32Array(dimensions),
      colors: new Float32Array(colors),
      sources,
    }
  }, [items, origin])
  return (
    <points
      name="landscape-silhouettes"
      onClick={(ev) => {
        if (ev.delta < 5 && ev.index != null) {
          ev.stopPropagation()
          pick(batch.sources[ev.index], ev)
        }
      }}
    >
      <bufferGeometry>
        <bufferAttribute
          attach="attributes-position"
          args={[batch.positions, 3]}
        />
        <bufferAttribute
          attach="attributes-dimensions"
          args={[batch.dimensions, 3]}
        />
        <bufferAttribute attach="attributes-tint" args={[batch.colors, 3]} />
      </bufferGeometry>
      <shaderMaterial
        uniforms={uniforms}
        vertexShader={vertexShader}
        fragmentShader={fragmentShader}
      />
    </points>
  )
}
