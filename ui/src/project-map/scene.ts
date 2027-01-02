import {
    Box3,
    Box3Helper,
    BoxGeometry,
    BufferGeometry,
    Color,
    CircleGeometry,
    DirectionalLight,
    HemisphereLight,
    InstancedMesh,
    LineBasicMaterial,
    LineSegments,
    Matrix4,
    MeshLambertMaterial,
    MeshBasicMaterial,
    Raycaster,
    Scene,
    Vector2,
    Vector3,
    WebGLRenderer,
} from 'three';
import { effectScope } from 'vue';
import { OFFICE_PINCH } from '../agent-office/office-pinch.ts';
import { OfficeFrames } from '../agent-office/office-frames.ts';
import { office_pixel_ratio } from '../agent-office/office-render-quality.ts';
import { STILL } from '../engine/terminal/scene-motion.ts';
import { PITCH, scene_camera, scene_labels, stack_pitch, stack_top } from './scene-camera.ts';
import { parent_line, ROOT_SPACING, scene_places, type SpaceMark, type SpacePlot } from './space-layout.ts';

export const TREE_STACK_SIDE = 0.67;
export const INK = {
    change: '#4289dc',
    decision: '#ad77de',
    experiment: '#14a59b',
    verification: '#68af49',
    refuted: '#e34155',
    issue: '#e36840',
};
export interface SceneSelection {
    feature: string;
    entry?: string;
}
export type SceneLabels = ReturnType<typeof scene_labels>;
export type SceneState = 'ready' | 'lost' | 'unavailable';

function evidence(plot: SpacePlot) {
    const world = new Scene();
    const places = scene_places(plot.places, plot.features);
    const nested = places.some((place) => place.branch);
    // A flat plot can fill the lanes reserved for children at the same bearing.
    if (!nested) {
        for (const place of places) {
            place.x /= ROOT_SPACING;
            place.z /= ROOT_SPACING;
        }
    }
    const by_id = new Map(places.map((place) => [place.id, place]));
    const pitch = stack_pitch(places);
    const stack_side = nested ? TREE_STACK_SIDE : 0.53;
    const count = plot.places.reduce(
        (n, place) => n + 1 + place.marks.length + place.marks.filter((mark) => mark.kind === 'refuted').length,
        0
    );
    const blocks = new InstancedMesh(new BoxGeometry(), new MeshLambertMaterial(), count);
    const matrix = new Matrix4();
    const color = new Color();
    const targets: SceneSelection[] = [];
    function layer(x: number, y: number, z: number, side: number, height: number, ink: string, angle = 0) {
        if (angle) matrix.makeRotationY(angle).scale(new Vector3(side, height, side * 0.18));
        else matrix.makeScale(side, height, side);
        blocks.setMatrixAt(targets.length, matrix.setPosition(x, y, z));
        blocks.setColorAt(targets.length, color.set(ink));
    }
    function thickness(mark: SpaceMark) {
        return by_id.get(mark.feature)?.marks.length === mark.y ? PITCH : pitch;
    }
    function center(mark: SpaceMark) {
        return (mark.y - 1) * pitch + thickness(mark) / 2;
    }
    for (const { id, x, z, marks, size } of places) {
        layer(x, -0.04, z, 0.78 * size, 0.08, '#788699');
        targets.push({ feature: id });
        for (const mark of marks) {
            const target = { feature: id, entry: mark.entry };
            const height = thickness(mark) * 0.9;
            if (mark.kind === 'refuted') {
                for (const angle of [-Math.PI / 4, Math.PI / 4]) {
                    layer(x, center(mark), z, 0.74 * size, height, INK.refuted, angle);
                    targets.push(target);
                }
            } else {
                layer(x, center(mark), z, stack_side * size, height, INK[mark.kind]);
                targets.push(target);
            }
        }
    }

    // The layout already orders stops and proves the shared run. Link only adjacent stops of that run.
    const segments: Vector3[] = [];
    const ranges = new Map<string, { start: number; count: number }>();
    const runs = new Map<SpaceMark, string>();
    for (const { run, stops } of plot.paths) {
        const start = segments.length;
        let previous: Vector3 | undefined;
        for (const { mark } of stops) {
            if (!runs.has(mark)) runs.set(mark, run);
            const { x, z } = by_id.get(mark.feature) ?? mark;
            const point = new Vector3(x, center(mark), z);
            if (previous) segments.push(previous, point);
            previous = point;
        }
        ranges.set(run, { start, count: segments.length - start });
    }
    const paths = new LineSegments(new BufferGeometry().setFromPoints(segments), new LineBasicMaterial({ color: '#cf8728' }));
    const links: Vector3[] = [];
    for (const child of places) {
        const parent = child.parent && by_id.get(child.parent);
        if (!parent) continue;
        const points = parent_line(parent, child, places).map(({ x, z }) => new Vector3(x, -0.04, z));
        for (let i = 1; i < points.length; i++) links.push(points[i - 1], points[i]);
    }
    const family = new LineSegments(
        new BufferGeometry().setFromPoints(links),
        new LineBasicMaterial({ color: '#8296ac', transparent: true, opacity: 0.8 })
    );
    // Subtle pools under each open branch keep a family legible even at a
    // bearing where a stack hides most of its line.
    const groups = places.filter((place) => place.branch && !place.closed);
    const pools = groups.length
        ? new InstancedMesh(
              new CircleGeometry(1, 40),
              new MeshBasicMaterial({ color: '#8296ac', transparent: true, opacity: 0.17, depthWrite: false }),
              groups.length
          )
        : undefined;
    for (const [index, group] of groups.entries()) {
        const radius = Math.min(
            1.92,
            ...places
                .filter((other) => other !== group && other.parent !== group.id && other.id !== group.parent)
                .map((other) => Math.hypot(other.x - group.x, other.z - group.z) - 0.5 * other.size)
        );
        pools?.setMatrixAt(
            index,
            matrix
                .makeRotationX(-Math.PI / 2)
                .scale(new Vector3(radius, radius, 1))
                .setPosition(group.x, -0.081, group.z)
        );
    }
    if (pools) world.add(pools);
    const outline = new Box3Helper(new Box3(), 0xe05883);
    if (outline.material instanceof LineBasicMaterial) outline.material.depthTest = false;
    outline.renderOrder = 1;
    const sun = new DirectionalLight(0xffffff, 2);
    sun.position.set(4, 8, 3);
    world.add(new HemisphereLight(0xffffff, 0xbac9e2, 1.6), sun, blocks, paths, outline);
    if (links.length) world.add(family);
    function highlight(selection?: SceneSelection, run?: string) {
        const place = selection && by_id.get(selection.feature);
        const mark = place?.marks.find((row) => row.entry === selection?.entry);
        const range = ranges.get(run ?? (mark && runs.get(mark)) ?? '');
        paths.visible = !!range;
        if (range) paths.geometry.setDrawRange(range.start, range.count);
        outline.visible = !!place && (!selection?.entry || !!mark);
        if (!place || !outline.visible) return;
        const bottom = mark ? center(mark) - thickness(mark) / 2 : -0.08;
        const top = mark ? center(mark) + thickness(mark) / 2 : stack_top(place, pitch);
        const radius = (mark ? stack_side / 2 + 0.02 : 0.41) * place.size;
        outline.box.min.set(place.x - radius, bottom, place.z - radius);
        outline.box.max.set(place.x + radius, top, place.z + radius);
    }
    function dispose() {
        blocks.dispose();
        blocks.geometry.dispose();
        blocks.material.dispose();
        paths.geometry.dispose();
        paths.material.dispose();
        family.geometry.dispose();
        family.material.dispose();
        pools?.geometry.dispose();
        pools?.material.dispose();
        pools?.dispose();
        outline.dispose();
        world.clear();
    }
    return { world, places, pitch, highlight, dispose, blocks, targets };
}

type Renderer = Pick<WebGLRenderer, 'clear' | 'getContext' | 'setDrawingBufferSize' | 'render' | 'dispose' | 'forceContextLoss'>;
interface SceneHost {
    labels: (labels: SceneLabels) => void;
    state: (state: SceneState) => void;
}

const INITIAL_BEARING = Math.PI / 8;

export function create_scene(
    canvas: HTMLCanvasElement,
    host: SceneHost,
    make_renderer: (canvas: HTMLCanvasElement) => Renderer = (element) =>
        new WebGLRenderer({ canvas: element, alpha: true, antialias: true })
) {
    let plot: SpacePlot | undefined;
    let selection: SceneSelection | undefined;
    let run: string | undefined;
    let renderer: Renderer | undefined;
    let stage: ReturnType<typeof evidence> | undefined;
    let width = 0,
        height = 0;
    let visible = false,
        lost = false,
        disposed = false;
    let resize = true;
    let bearing = INITIAL_BEARING;
    let focus: string | null = null;
    let zoom = 1;
    let camera: ReturnType<typeof scene_camera> = null;
    let labels: SceneLabels = [];
    const scope = effectScope();
    let frames: OfficeFrames;
    scope.run(() => {
        frames = new OfficeFrames({
            step: () => Infinity,
            due: () => true,
            draw: () => {
                try {
                    draw();
                } catch {
                    dispose();
                    host.state('unavailable');
                }
                return STILL;
            },
        });
    });

    function draw() {
        if (!plot) return;
        if (frames.take('stage')) {
            stage?.dispose();
            stage = plot.places.length ? evidence(plot) : undefined;
        }
        if (!stage) {
            renderer?.clear();
            host.labels([]);
            return;
        }
        if (!renderer) {
            renderer = make_renderer(canvas);
            // Three restores its own context before we request the next picture.
            canvas.addEventListener('webglcontextlost', on_loss);
            canvas.addEventListener('webglcontextrestored', on_restore);
        }
        if (resize) {
            const gl = renderer.getContext();
            const limit = Math.min(gl.getParameter(gl.MAX_RENDERBUFFER_SIZE), ...gl.getParameter(gl.MAX_VIEWPORT_DIMS));
            const ratio = office_pixel_ratio(width, height, window.devicePixelRatio, limit, 'light');
            renderer.setDrawingBufferSize(width, height, ratio);
            resize = false;
        }
        camera = scene_camera(stage.places, stage.pitch, width / height, bearing, focus, zoom);
        if (!camera) return;
        stage.highlight(selection, run);
        renderer.render(stage.world, camera);
        labels = scene_labels(camera, stage.places, stage.pitch, width, height, selection?.feature);
        host.labels(labels);
        host.state('ready');
    }

    function sync() {
        if (disposed) return;
        if (visible && !document.hidden && width && height && !lost) frames.start(performance.now());
        else frames.stop();
    }
    function on_loss(event: Event) {
        event.preventDefault();
        lost = true;
        sync();
        host.labels([]);
        host.state('lost');
    }
    function on_restore() {
        lost = false;
        resize = true;
        sync();
    }
    const size = new ResizeObserver(([{ contentRect }]) => {
        if (width === contentRect.width && height === contentRect.height) return;
        resize = true;
        width = contentRect.width;
        height = contentRect.height;
        frames.wake();
        sync();
    });
    const intersection = new IntersectionObserver((entries) => {
        visible = entries[entries.length - 1].isIntersecting;
        sync();
    });
    size.observe(canvas);
    intersection.observe(canvas);
    document.addEventListener('visibilitychange', sync);

    function pick(x: number, y: number) {
        if (lost || disposed || !stage || !camera || frames.pending('stage') || !width || !height) return;
        const label = labels.find((box) => x >= box.left && x <= box.left + box.width && y >= box.top && y <= box.top + box.height);
        if (label) return { feature: label.session };
        const ray = new Raycaster();
        ray.setFromCamera(new Vector2((2 * x) / width - 1, 1 - (2 * y) / height), camera);
        const index = ray.intersectObject(stage.blocks)[0]?.instanceId;
        return index === undefined ? undefined : stage.targets[index];
    }
    function reset() {
        zoom = 1;
        bearing = INITIAL_BEARING;
        focus = null;
        frames.wake();
    }
    function update(next: SpacePlot, selected?: SceneSelection, route?: string) {
        if (disposed) return;
        if (next.project !== plot?.project) reset();
        if (next !== plot) frames.wake('stage');
        else if (route !== run || selected?.feature !== selection?.feature || selected?.entry !== selection?.entry) frames.wake();
        plot = next;
        selection = selected;
        run = route;
    }
    function dispose() {
        if (disposed) return;
        disposed = true;
        frames.stop();
        scope.stop();
        size.disconnect();
        intersection.disconnect();
        document.removeEventListener('visibilitychange', sync);
        canvas.removeEventListener('webglcontextlost', on_loss);
        canvas.removeEventListener('webglcontextrestored', on_restore);
        stage?.dispose();
        renderer?.dispose();
        renderer?.forceContextLoss();
    }
    return {
        update,
        dispose,
        reset,
        pick,
        zoom(notches: number) {
            zoom = Math.min(5, Math.max(0.5, zoom * 2 ** (-notches / OFFICE_PINCH.notches_per_doubling)));
            frames.wake();
        },
        fit(feature: string | null) {
            zoom = 1;
            focus = feature;
            frames.wake();
        },
        turn(direction: number) {
            bearing += (direction * Math.PI) / 4;
            frames.wake();
        },
    };
}

export type MapScene = ReturnType<typeof create_scene>;

export function update_scene(scene: MapScene, plot: SpacePlot, selection?: SceneSelection, run?: string) {
    scene.update(plot, selection, run);
}

export function dispose_scene(scene: MapScene) {
    scene.dispose();
}
