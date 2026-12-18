import { BufferGeometry, DoubleSide, Float32BufferAttribute, Mesh, ShaderMaterial, Vector3 } from 'three';
import type { TeamLink } from './office-vision.ts';

// A single ribbon mesh for the whole team. Extrude across the projected tangent so the
// strand stays legible at any zoom and from either side of the desk.
export class OfficeLinks {
    private readonly time = { value: 0 };
    readonly drawing = new Mesh(
        new BufferGeometry(),
        new ShaderMaterial({
            uniforms: { seconds: this.time },
            transparent: true,
            depthTest: false,
            depthWrite: false,
            side: DoubleSide,
            forceSinglePass: true,
            vertexShader: `
            attribute vec3 tangent;
            attribute vec3 trace;
            varying vec3 path;
            void main() {
                path = trace;
                vec4 p = modelViewMatrix * vec4(position, 1.);
                vec3 dir = mat3(modelViewMatrix) * tangent;
                vec2 side = vec2(-dir.y, dir.x);
                p.xy += side / max(length(side), .0001) * trace.y * max(.055, -p.z * .004);
                gl_Position = projectionMatrix * p;
            }`,
            fragmentShader: `
            uniform float seconds;
            varying vec3 path;
            void main() {
                float d = abs(path.y);
                float phase = fract(path.x * 2. - seconds * .85);
                float pulse = smoothstep(.68, 1., phase);
                vec3 ink = mix(vec3(.035,.96,.68), vec3(1.,.55,.085), path.z);
                float alpha = (.3 + .7 * pulse) * (1. - smoothstep(.05, 1., d));
                gl_FragColor = vec4(mix(ink, vec3(1.), pulse * .7), alpha + .5 * (1. - smoothstep(.0,.23,d)));
                #include <colorspace_fragment>
            }`,
        })
    );
    private key = '';

    constructor() {
        this.drawing.name = 'office-dependencies';
        this.drawing.renderOrder = 1;
        this.drawing.raycast = () => {};
    }

    update(links: TeamLink[], anchor: (session: string) => Vector3 | undefined): void {
        const paths = links.flatMap(({ parent, child, returning }) => {
            const start = anchor(parent);
            const end = anchor(child);
            return start && end ? [{ start, end, returning }] : [];
        });
        const key = JSON.stringify(paths);
        if (key === this.key) return;
        this.key = key;
        const positions: number[] = [],
            tangents: number[] = [],
            traces: number[] = [],
            indices: number[] = [];
        for (const { start, end, returning } of paths) {
            const height = Math.min(1.8, start.distanceTo(end) * 0.25);
            const delta = end.clone().sub(start);
            // Bow around the seats even when two desks are in the same column.
            const bend = new Vector3(delta.z, 0, -delta.x).setLength(height * 0.72);
            bend.y = height;
            for (let i = 0; i <= 32; i++) {
                const t = i / 32,
                    p = start.clone().lerp(end, t);
                p.addScaledVector(bend, 4 * t * (1 - t));
                const tangent = delta.clone().addScaledVector(bend, 4 * (1 - 2 * t));
                const n = positions.length / 3;
                for (const side of [-1, 1]) {
                    positions.push(p.x, p.y, p.z);
                    tangents.push(tangent.x, tangent.y, tangent.z);
                    traces.push(returning ? 1 - t : t, side, Number(returning));
                }
                if (i > 0) indices.push(n - 2, n - 1, n, n, n - 1, n + 1);
            }
        }
        this.drawing.geometry.dispose();
        this.drawing.geometry = new BufferGeometry()
            .setAttribute('position', new Float32BufferAttribute(positions, 3))
            .setAttribute('tangent', new Float32BufferAttribute(tangents, 3))
            .setAttribute('trace', new Float32BufferAttribute(traces, 3))
            .setIndex(indices);
    }

    tick(now: number): void {
        this.time.value = (now % 20000) / 1000;
    }

    dispose(): void {
        this.drawing.removeFromParent();
        this.drawing.geometry.dispose();
        this.drawing.material.dispose();
    }
}
