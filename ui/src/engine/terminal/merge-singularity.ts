import { BoxGeometry, Group, InstancedBufferGeometry, Mesh, PlaneGeometry, ShaderMaterial, Vector2 } from 'three';
import { OFFICE_ISLAND_LIFT } from './office-island.ts';
import type { RepoPayload } from './repo-payload.ts';
import type { RepoIslandSlot } from './repo-scene-logic.ts';

/** Only the same open PR becoming merged is news. A freshly opened view, an absorbed
 * branch or a different repository with the same branch names proves no transition. */
export function new_merges(before: RepoPayload | null, after: RepoPayload): string[] {
    if (before?.status !== 'ready' || after.status !== 'ready' || before.repo !== after.repo || before.base !== after.base) return [];
    const open = new Map(before.islands.filter((i) => i.pr_state === 'open').map((i) => [i.key, i.pr_number]));
    return after.islands
        .filter((i) => i.band !== 'main' && i.pr_number !== null && i.pr_state === 'merged' && open.get(i.key) === i.pr_number)
        .map((i) => i.key);
}

// Lift a voxel copy of the deck. Keep the real island and its pick target in place
// until the operator cleans it up. Instance IDs supply the grid and stagger on the GPU.
export class MergeSingularity {
    readonly group = new Group();
    private readonly progress = { value: 0 };
    private readonly target = { value: new Vector2() };
    private readonly sparks: Mesh<InstancedBufferGeometry, ShaderMaterial>;
    private readonly wave: Mesh<PlaneGeometry, ShaderMaterial>;
    private started: number | null = null;

    constructor(light: boolean) {
        const side = light ? 20 : 40;
        const cube = new BoxGeometry();
        const grid = new InstancedBufferGeometry();
        grid.index = cube.index;
        grid.setAttribute('position', cube.attributes.position);
        grid.setAttribute('normal', cube.attributes.normal);
        grid.instanceCount = side * side;
        this.sparks = new Mesh(
            grid,
            new ShaderMaterial({
                uniforms: { progress: this.progress, target: this.target, side: { value: side }, footprint: { value: new Vector2() } },
                vertexShader: `
                uniform float progress, side;
                uniform vec2 target, footprint;
                varying vec3 ink;
                void main() {
                    float id = float(gl_InstanceID);
                    vec2 cell = (vec2(mod(id,side), floor(id/side)) + .5) / side - .5;
                    float seed = fract(sin(id * 78.23) * 4375.54);
                    float t = clamp((progress - .24 * seed - .08 * cell.y) / .58, 0., 1.);
                    float arc = sin(3.14159 * t);
                    float angle = t * 13. + mod(id, 2.) * 3.14159 + cell.x * .6;
                    vec2 centre = mix(cell * footprint, target, smoothstep(0.,1.,t));
                    vec2 lateral = normalize(vec2(target.y, -target.x));
                    centre += lateral * cos(angle) * arc * (.75 + .25 * cell.y);
                    float size = 1. - smoothstep(.76,1.,t);
                    vec3 p = vec3(centre.x, .04 + arc * (1.8 + .65 * sin(angle) + cell.y * .45), centre.y);
                    p += position * size * (footprint.x / side) * (1.15 - .45 * arc);
                    ink = mix(vec3(.06,1.,.72), vec3(1.,.62,.09), smoothstep(.12,.74,t));
                    ink *= (.78 + .22 * normal.y) * (.7 + .65 * seed);
                    gl_Position = projectionMatrix * modelViewMatrix * vec4(p,1.);
                }`,
                fragmentShader: `
                varying vec3 ink;
                void main(){
                    gl_FragColor = vec4(ink,1.);
                    #include <colorspace_fragment>
                }`,
            })
        );
        this.wave = new Mesh(
            new PlaneGeometry(1, 1),
            new ShaderMaterial({
                transparent: true,
                depthWrite: false,
                uniforms: { progress: this.progress },
                vertexShader: `
                varying vec2 v;
                void main() {
                    v = uv * 2. - 1.;
                    gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
                }`,
                fragmentShader: `
                uniform float progress;
                varying vec2 v;
                void main(){
                    float r = length(v);
                    float t = smoothstep(.48,1.,progress);
                    float wave = 1. - smoothstep(.0,.055,abs(r-t));
                    float glow = (1. - smoothstep(.0,.85,r)) * .8;
                    gl_FragColor = vec4(1.,.69,.16,(wave+glow) * sin(t * 3.14159));
                    #include <colorspace_fragment>
                }`,
            })
        );
        this.wave.rotation.x = -Math.PI / 2;
        this.sparks.frustumCulled = false;
        this.wave.raycast = this.sparks.raycast = () => {};
        this.group.name = 'merge-singularity';
        this.group.add(this.sparks, this.wave);
    }

    place(from: RepoIslandSlot, base: RepoIslandSlot): void {
        this.group.position.set(from.x, OFFICE_ISLAND_LIFT, from.z);
        this.target.value.set(base.x - from.x, base.z - from.z);
        this.sparks.material.uniforms.footprint.value.set(from.width, from.depth);
        this.wave.position.set(this.target.value.x, 0.012, this.target.value.y);
        this.wave.scale.setScalar(base.width * 1.7);
    }

    tick(now: number): boolean {
        this.started ??= now;
        this.progress.value = (now - this.started) / 2400;
        return this.progress.value < 1;
    }

    dispose(): void {
        this.group.removeFromParent();
        for (const mesh of [this.wave, this.sparks]) {
            mesh.geometry.dispose();
            mesh.material.dispose();
        }
    }
}
