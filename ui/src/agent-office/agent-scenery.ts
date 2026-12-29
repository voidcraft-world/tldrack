import { BackSide, BoxGeometry, Group, Mesh, ShaderMaterial, Vector3, type BufferGeometry, type Material } from 'three';
import { build_coast } from './low-tide.ts';

export const SCENE_KEY = 'tldrack:agent-scene-v1';
export function read_scene(value: string | null): 'tide' | 'tiles' | 'desks' {
    return value === 'desks' || value === 'tiles' ? value : 'tide';
}

export interface AgentScenery {
    group: Group;
    /** Only this face or shell joins the office for camera picking. */
    surface: Mesh;
    /** Return the half-span for grabbing islands and the floor beside them at the same range. */
    resize: (width: number, depth: number, height?: number) => number;
    dispose: () => void;
}

// The box is viewed from inside. Its near walls and roof disappear when orbiting outside.
// Measure the seams and perforations in world units so the tiles stay square as sessions join.
function tile_room(add: AddSurface) {
    const half = new Vector3(9, 6, 9);
    const room = add(
        'porcelain',
        new BoxGeometry(2, 2, 2),
        `
        uniform vec3 halfSize;
        void main() {
            vec3 p = local * halfSize;
            vec3 gap = halfSize - abs(p);
            bool horizontal = abs(axis.y) > 0.5;
            vec2 panel = horizontal ? p.xz : vec2(abs(axis.x) > 0.5 ? p.z : p.x, p.y + halfSize.y);
            vec2 size = horizontal ? vec2(1.25) : vec2(2.5,4.0);
            vec2 uv = panel / size;
            vec2 edge = (0.5 - abs(fract(uv) - 0.5)) * size;
            float d = min(edge.x,edge.y);
            float pixel = max(0.0001,length(fwidth(panel)));
            float joint = 1.0 - smoothstep(0.002,0.012 + pixel * 0.5,d);
            float bevel = exp(-d * 42.0);
            float side = edge.x < edge.y ? fract(uv.x) : fract(uv.y);
            float rim = bevel * (side < 0.5 ? 0.115 : -0.085);
            float board = hash(floor(uv));
            vec2 holes = panel * 20.0;
            float dots = 1.0 - smoothstep(0.11,0.33,length(fract(holes)-0.5));
            float grain = (dots-0.12) * (1.0 - smoothstep(0.26,0.9,20.0*pixel));
            // Ambient occlusion at the wall returns and along the recessed base rail.
            vec2 clearance = horizontal ? gap.xz : vec2(gap.y,max(gap.x,gap.z));
            float shade = dot(0.11*exp(-clearance*1.4) + 0.12*exp(-clearance*18.0),vec2(1.0));
            vec3 eye = normalize(-ray);
            vec3 n = -axis;
            vec3 bounce = reflect(-eye,n);
            float window = exp(-pow(abs(p.x - 0.33*p.z + halfSize.x*0.39) / (halfSize.x*0.42),2.0));
            float gloss = exp(-8.0*pow(abs(bounce.x+0.38),2.0)) * smoothstep(0.1,0.8,-bounce.z);
            float wash = 0.5-0.5*local.x;
            float light = 0.65 + 0.15*wash + 0.195*window + 0.12*gloss + 0.04*local.y;
            float finish = (board-0.5)*0.117 + rim - 0.19*joint - 0.165*grain;
            if (!horizontal) {
                float lip = 1.0-smoothstep(0.045,0.062+pixel,d);
                finish += lip*0.051 - 0.083*exp(-80.0*abs(d-0.064));
            }
            vec3 tint = vec3(0.922,0.982,1.018);
            gl_FragColor = vec4(tint*(light+finish-shade),1.0);
        }
    `
    );
    room.material.side = BackSide;
    room.material.uniforms.halfSize = { value: half };
    room.position.y = half.y - 0.3;
    room.scale.copy(half);
    const resize = (width: number, depth: number, height = 0) => {
        half.y = Math.max(6, Math.ceil((height + 2) / 5) * 2.5);
        room.position.y = half.y - 0.3;
        half.x = Math.ceil((width / 2 + 5) / 2.5) * 2.5;
        half.z = Math.ceil((depth / 2 + 5) / 2.5) * 2.5;
        room.scale.copy(half);
        return Math.max(half.x, half.z);
    };
    return { surface: room, resize };
}

export type AddSurface = (name: string, geometry: BufferGeometry, fragment: string) => Mesh<BufferGeometry, ShaderMaterial>;

/** All surfaces share the agent camera and depth buffer. Keep them out of the pick group and FIT bounds. */
export function create_scenery(scene: 'tide' | 'tiles' = 'tide'): AgentScenery {
    const group = new Group();
    group.name = scene === 'tiles' ? 'white-tiles' : 'low-tide';
    const layers = new Set<Mesh<BufferGeometry, Material>>();
    const add: AddSurface = (name, geometry, fragment) => {
        const varyings = `
            varying vec3 local;
            varying vec3 axis;
            varying vec3 ray;
            varying vec3 paint;
        `;
        const material = new ShaderMaterial({
            vertexShader:
                varyings +
                `
                attribute vec3 pigment;
                void main(){
                    local=position;
                    axis=normal;
                    ray=(modelMatrix*vec4(position,1.0)).xyz-cameraPosition;
                    paint=pigment;
                    gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);
                }
            `,
            fragmentShader:
                varyings +
                `
                float hash(vec2 p){
                    vec3 q=fract(p.xyx*vec3(0.1031,0.1030,0.0973));
                    q+=dot(q,q.yzx+33.33);
                    return fract((q.x+q.y)*q.z);
                }
            ` +
                fragment,
        });
        const mesh = new Mesh(geometry, material);
        mesh.name = name;
        layers.add(mesh);
        group.add(mesh);
        return mesh;
    };
    const { surface, resize } = scene === 'tiles' ? tile_room(add) : build_coast(add, group);
    layers.add(surface);
    return {
        group,
        surface,
        resize,
        dispose() {
            group.removeFromParent();
            for (const layer of layers) {
                layer.geometry.dispose();
                layer.material.dispose();
            }
            group.clear();
        },
    };
}
