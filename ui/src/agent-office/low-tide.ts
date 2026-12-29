import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import {
    BackSide,
    BufferGeometry,
    DoubleSide,
    Float32BufferAttribute,
    Mesh,
    MeshBasicMaterial,
    PlaneGeometry,
    SphereGeometry,
    type Group,
} from 'three';
import type { AddSurface } from './agent-scenery.ts';

const noise = `
float grain(vec2 p) {
    vec2 i=floor(p), f=fract(p);
    f=f*f*(3.0-2.0*f);
    return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+1.0),f.x),f.y);
}
float brush(vec2 p){
    return grain(p)*0.56+grain(p*2.52+13.0)*0.28+grain(p*6.3)*0.16;
}
`;

const sky =
    noise +
    `
void main(){
    vec3 dir=normalize(ray);
    float y=max(0.0,dir.y);
    vec3 blue=mix(vec3(0.83,0.945,1.0),vec3(0.09,0.49,0.81),smoothstep(0.0,0.42,sqrt(y)*0.65));
    vec2 wind=dir.xz / (y+0.06) * vec2(1.35,2.9);
    float cloud=brush(wind+3.1)+0.12*brush(wind*4.0);
    float rim=smoothstep(0.58,0.75,cloud)*(1.0-smoothstep(0.32,0.86,y));
    vec3 sun=vec3(-0.65,0.55,-0.52);
    float gleam=pow(max(0.0,dot(dir,sun)),8.0);
    gl_FragColor=vec4(mix(blue,vec3(0.96,0.985,1.0),0.81*rim)+0.23*gleam,1);
}`;

const meadow =
    noise +
    `
// Stagger tapered dabs across the wash. Measure their footprint before
// wrapping the cells so distant strokes soften without seams as the camera moves.
float bristles(vec2 uv){
    vec2 footprint=fwidth(uv);
    float pixel=max(footprint.x,footprint.y);
    uv.x+=hash(vec2(floor(uv.y),3.2));
    vec2 cell=floor(uv);
    float seed=hash(cell);
    vec2 q=fract(uv)-0.5;
    q.x+=0.34*(hash(cell+1.7)-0.5)+q.y*(seed-0.4)*0.75;
    q.y+=0.20*(hash(cell+7.0)-0.5);
    float d=length(q*vec2(5.7+4.6*q.y,2.84));
    float dab=1.0-smoothstep(0.28,1.0+pixel*0.5,d);
    return (seed-0.5)*dab*(1.0-smoothstep(0.15,0.65,pixel));
}
void main(){
    vec2 p=local.xz;
    float distanceToBank=paint.x;
    float m=brush(p*vec2(0.78,1.36));
    float strokes=grain(p*vec2(6.3,14.2)+m*3.4);
    float light=smoothstep(0.23,0.74,brush(p*0.14)+0.45*(m-0.5));
    vec3 grass=mix(vec3(0.20,0.58,0.43),vec3(0.75,0.91,0.44),light*0.76+m*0.3);
    vec2 sweep=vec2(p.x+0.55*p.y,p.y-0.52*p.x)+vec2(0.20,-0.24)*m;
    float tufts=bristles(sweep*vec2(10.0,4.5));
    vec2 fine=vec2(p.x+0.16*p.y,p.y-0.24*p.x)*vec2(27.0,10.0)+m*3.2;
    float tips=(grain(fine)-0.5)*(1.0-smoothstep(0.35,1.25,length(fwidth(fine))));
    grass+=vec3(0.36,0.27,0.13)*(tufts+0.45*tips);
    float sandy=smoothstep(-1.46,-0.26,distanceToBank+0.77*(m-0.5));
    float trail=1.0-smoothstep(0.26,0.57,paint.y+0.32*(strokes-0.5));
    vec3 sand=mix(vec3(0.94,0.78,0.54),vec3(1.0,0.93,0.69),m);
    vec3 c=mix(grass,sand,max(sandy,0.87*trail));
    c+=vec3(0.14,0.13,0.08)*(strokes-0.5);
    c=mix(c,c*vec3(0.39,0.63,0.78),smoothstep(0.1,0.93,paint.z+0.32*(m-0.5)));
    c*=0.83+0.17*max(0.0,dot(axis,vec3(-0.52,0.82,0.21)));
    gl_FragColor=vec4(mix(c,vec3(0.75,0.89,0.93),smoothstep(18.0,65.0,length(p))),1);
}`;

const water =
    noise +
    `
void main(){
    vec2 p=local.xz;
    float depth=max(0.0,paint.x);
    float waves=grain(p*vec2(1.8,12.0)+0.34*sin(p.yx*4.0));
    float swell=brush(p*vec2(0.34,0.83));
    vec3 c=mix(vec3(0.46,0.92,0.80),vec3(0.07,0.65,0.72),smoothstep(0.0,7.0,depth+swell));
    c+=vec3(0.07,0.09,0.10)*(swell+0.38*waves-0.62);
    float foam=1.0-smoothstep(0.02,0.17,depth+0.08*waves-0.1*swell);
    float glint=smoothstep(0.83,0.98,waves)*smoothstep(0.34,0.7,swell);
    float ripples=1.0-smoothstep(0.02,0.09,abs(depth-0.17-swell*0.54));
    c=mix(c,vec3(0.9,1.0,0.98),0.87*foam+0.54*glint+0.29*ripples);
    gl_FragColor=vec4(mix(c,vec3(0.75,0.91,0.94),smoothstep(15.0,50.0,length(p))),1);
}`;

const relief =
    noise +
    `
// Soften the edges of shadow bands as each pixel covers more terrain.
float sunlight(vec3 n, float cuts) {
    float exposure=dot(n,vec3(-0.81,0.51,0.29))+cuts;
    float feather=clamp(length(fwidth(local))*0.82,0.065,0.35);
    return 0.5*smoothstep(0.03-feather,0.03+feather,exposure)
         + 0.5*smoothstep(0.16,0.82,exposure);
}
`;

const rock =
    relief +
    `
void main(){
    vec3 n=normalize(cross(dFdx(local),dFdy(local)));
    float strata=brush(vec2(0.36*local.x+0.27*local.z,local.y*2.4));
    float vein=grain(local.xz*1.1);
    float sun=sunlight(n,0.39*(strata-0.5)+0.26*(vein-0.5)-0.57*paint.y);
    vec3 c=mix(vec3(0.74,0.36,0.28),vec3(1.0,0.83,0.53),sun);
    c+=0.14*(vein+strata-1.0);
    float green=smoothstep(0.79,0.86,paint.x+0.053*vein+0.044*strata+0.38*paint.z);
    c=mix(c,mix(vec3(0.3,0.66,0.33),vec3(0.8,0.94,0.36),sun),green);
    gl_FragColor=vec4(mix(c,vec3(1.0,0.87,0.73),0.38*(1.0-smoothstep(-0.7,1.6,local.y))+0.14),1);
}`;

const alpine =
    relief +
    `
void main(){
    vec3 facet=normalize(cross(dFdx(local),dFdy(local)));
    vec3 n=normalize(mix(axis,facet,0.32));
    vec2 strata=vec2(local.x+0.7*local.z,local.y);
    float cleft=brush(strata*vec2(1.4,0.48))-0.5;
    float grit=grain(strata*vec2(4.3,2.5))-0.5;
    float band=paint.x;
    float spine=paint.z+cleft*0.033 + grit*0.009;
    float flank=1.0-2.0*smoothstep(-0.008,0.008,spine);
    float light=sunlight(n,cleft*0.68+grit*0.24-0.13);
    light=mix(light,0.5+0.48*flank,paint.y*0.74);
    vec3 dark=mix(vec3(0.12,0.37,0.35),vec3(0.18,0.26,0.49),band);
    vec3 bright=mix(vec3(0.58,0.82,0.45),vec3(0.52,0.64,0.81),sqrt(band));
    vec3 face=mix(dark,bright,light)+0.09*cleft;
    float line=local.y+3.2*(n.y-0.53)+cleft*4.4+grit*1.55;
    float ice=smoothstep(8.55,9.26,line)*step(0.8,band);
    vec3 snow=mix(vec3(0.48,0.58,0.81),vec3(1.0,0.995,0.96),smoothstep(0.05,0.73,light+cleft*0.33+0.10*grit));
    vec3 air=mix(vec3(0.70,0.89,0.72),vec3(0.78,0.87,0.98),band);
    float fog=0.20+0.07*band+0.59*(1.0-smoothstep(0.44,2.8+4.2*band,local.y));
    gl_FragColor=vec4(mix(mix(face,snow,ice),air,fog*(1.0-0.67*ice)),1);
}`;

type Grove = [x: number, z: number, size: number];
const { sin, cos, abs, hypot, max, min, exp } = Math;
const clamp = (v: number) => max(0, min(1, v));
const bank = (z: number) => 2.7 + 1.72 * sin(z * 0.48 + 0.15) + 1.5 * sin(z * 0.23 + 0.45) + 0.26 * sin(1.5 * z) + max(0, -z - 13) * 1.24;
const trail = (x: number, z: number) => abs(x + 3.75 + 1.4 * sin(z * 0.45) - 1.15 * cos(z * 0.66));
const elevation = (x: number, z: number) => {
    const slope = clamp((hypot(x, z) - 11) / 12);
    const hill = 1.45 + 0.76 * sin(x * 0.3 + cos(0.35 * z)) + 0.54 * cos(z * 0.51 - x * 0.22) + 0.19 * sin(x * 1.2 + z * 0.59);
    return -0.3 + slope * hill * clamp((bank(z) - x) * 0.36) - clamp(x - bank(z) + 0.08) * 0.8;
};

// Use extra samples near the islands where the two surfaces meet. The inlet carries
// the same signed shoreline distance as the land, so the foam follows the sand.
function valley(add: AddSurface, trees: Grove[]) {
    const ground = new PlaneGeometry(2, 2, 164, 164).rotateX(-Math.PI / 2);
    const pos = ground.getAttribute('position');
    const stretch = (u: number) => u * (18 + 44 * u ** 4);
    const pigment: number[] = [];
    for (let i = 0; i < pos.count; i++) {
        const x = stretch(pos.getX(i)),
            z = stretch(pos.getZ(i));
        pos.setXYZ(i, x, elevation(x, z), z);
        let shadow = 0;
        for (const [tx, tz, size] of trees) {
            const d = ((x - tx) / size - 0.28) ** 2 + ((z - tz) / size + 0.22) ** 2;
            shadow = max(shadow, exp(-d * 3.2));
        }
        pigment.push(x - bank(z), trail(x, z), shadow);
    }
    ground.setAttribute('pigment', new Float32BufferAttribute(pigment, 3));
    ground.computeVertexNormals();
    add('shore', ground, meadow);
    const inlet = ground.clone();
    const wet = inlet.getAttribute('position');
    for (let i = 0; i < wet.count; i++) wet.setY(i, -0.37);
    add('inlet', inlet, water);
    return 2 * stretch(1);
}

// Concentrate samples along the valley sightline. Each lower contour sweeps
// sideways from its crest, so the light follows slanted spurs down the slope.
function mountain_belt(band: number) {
    const range = new PlaneGeometry(1, 1, 160 + 352 * band, 6 + 16 * band);
    const pos = range.getAttribute('position');
    const pigment: number[] = [];
    const radius = 37 + 20 * band + 23 * band * band;
    for (let i = 0; i < pos.count; i++) {
        const turn = pos.getX(i) * Math.PI * 2;
        const a = turn - 0.75 * sin(turn);
        const u = pos.getY(i) + 0.5;
        const run = 1 - u;
        const spine = a - 0.158 + run * 0.058;
        const crest = band === 1 ? exp(-abs(spine) * 13.0) : 0;
        const drift = run * (0.062 * sin(9 * a + band) + 0.041 * cos(24 * a - 2.1 * run));
        const w = a + drift + band * 2.5;
        const ripple = sin(8 * w) + 0.59 * cos(17 * w + 0.9) + 0.27 * sin(43 * w) + 0.13 * sin(104 * w + 2 * run);
        const fold = 32 * w + 1.2 * sin(15 * w) + run * 1.8;
        const spur = 0.65 - abs(cos(fold) + 0.24 * cos(4 * fold + run));
        const cut = 0.54 - abs(sin(108 * w + 1.25 * sin(51 * w) - 5 * run)) + 0.31 * sin(209 * w + run * 3);
        const rough = 0.28 + band * 0.8;
        const height =
            1.92 + 3.87 * band + rough * (0.74 * ripple + (0.38 + band * 1.24) * spur + (0.25 + band * 0.68) * cut) + crest * 6.16;
        const r = radius * (1 - run * 0.3) + rough * (1.1 * ripple + (0.67 + 1.95 * band) * spur + 0.85 * band * cut);
        pos.setXYZ(i, r * sin(a), height * u ** 1.3 - 1.5 * run, -r * cos(a));
        pigment.push(band, clamp(crest * 1.6) * u, spine - 0.013 * u);
    }
    range.setAttribute('pigment', new Float32BufferAttribute(pigment, 3));
    range.computeVertexNormals();
    return range;
}

function ridges(add: AddSurface) {
    const pass = mergeGeometries([0, 0.5, 1].map(mountain_belt));
    const mountains = add('alpine-pass', pass, alpine);
    mountains.material.side = DoubleSide;

    // A wider apron and a recessed ledge break up the vertical sandstone faces.
    const cliffs: BufferGeometry[] = [];
    for (const side of [-1, 1]) {
        for (let i = 0; i < 10; i++) {
            const cliff = new PlaneGeometry(1, 1, 58, 22);
            const p = cliff.getAttribute('position'),
                growth: number[] = [];
            const x = side * (15.4 + i * 1.12 + 1.86 * sin(i * 1.7)),
                z = -30 + 2.85 * i;
            const h = 5.25 + 2.8 * cos(i * 1.55 + side) + 1.83 * sin(3.8 * i) + 2.5 * sin(i * 0.62);
            for (let j = 0; j < p.count; j++) {
                const a = p.getX(j) * Math.PI * 2,
                    t = p.getY(j) + 0.5;
                const cut = a + 0.13 * t + 0.055 * sin(5 * a + i + 2 * t);
                const ledge = clamp((t - 0.5) * 22);
                const notch = 0.25 * abs(sin(9 * cut + i)) + 0.11 * abs(sin(17 * cut + 3 * t));
                const wall = 4.48 - 1.52 * t + 0.85 * exp(-t * 9) - 0.48 * ledge;
                const r = (wall + 0.38 * sin(4 * cut + i) + 0.14 * cos(7 * cut) + 0.07 * sin(28 * t + i) - notch) * clamp((1 - t) * 10);
                const y = min(1, t * 1.11) * (h + 1.6) + 0.16 * r * sin(2 * a + i) + 0.04 * r * sin(8 * a + t);
                p.setXYZ(j, x + r * cos(a) + t * sin(i * 4), y - 1.6, z + r * sin(a));
                growth.push(t, notch, exp(-(((t - 0.52) * 24) ** 2)) * clamp(0.7 + sin(4 * a + i)));
            }
            cliff.setAttribute('pigment', new Float32BufferAttribute(growth, 3));
            cliffs.push(cliff);
        }
    }
    const mesas = add('headlands', mergeGeometries(cliffs), rock);
    mesas.material.side = DoubleSide;
    return [mountains, mesas];
}

// One batch of tapered branches, leaf clusters, grass and little shore plants.
function groves(add: AddSurface, trees: Grove[]) {
    const foliage = [0x195354, 0x157460, 0x239655, 0x55b449, 0x92ce46, 0xc5e760];
    let seed = 948;
    function random() {
        seed = (seed * 16807) % 2147483647;
        return seed / 2147483647;
    }
    const points: number[] = [],
        colors: number[] = [];
    function triangle(color: number, ...vertices: number[]) {
        points.push(...vertices);
        for (let i = 0; i < 3; i++) colors.push((color >> 16) / 255, ((color >> 8) & 255) / 255, (color & 255) / 255);
    }
    function stem(x: number, y: number, z: number, dx: number, h: number, dz: number, w: number, color: number) {
        for (const a of [0, 1.57]) {
            const rx = w * cos(a),
                rz = w * sin(a);
            triangle(color, x - rx, y, z - rz, x + rx, y, z + rz, x + dx, y + h, z + dz);
        }
    }
    for (const [x, z, size] of trees) {
        const y = elevation(x, z);
        stem(x, y - 0.22, z, 0.06 * size, 0.85 * size, 0, 0.057 * size, 0x503933);
        for (let j = 0; j < 16; j++) {
            const a = j * 2.4 + z,
                spread = (0.39 - j * 0.015) * size;
            const dx = cos(a) * spread,
                dz = sin(a) * spread,
                h = (0.54 + j * 0.019 + random() * 0.09) * size;
            stem(x + 0.02 * size, y + size * 0.3, z, dx, h - size * 0.29, dz, size * 0.024, 0x54403a);
            for (let k = 0; k < 68; k++) {
                const t = random() * 6.28,
                    v = random() * 2 - 1,
                    r = Math.sqrt(1 - v * v);
                const ox = cos(t) * r,
                    oz = sin(t) * r;
                const cx = x + dx + ox * 0.18 * size,
                    cy = y + h + v * 0.145 * size,
                    cz = z + dz + oz * 0.18 * size;
                const w = size * (0.052 + 0.05 * random());
                const light = v * 0.34 - ox * 0.23 + oz * 0.12 + (h / size - 0.54) * 1.26 + random() * 0.21;
                const leaf = foliage[Math.min(foliage.length - 1, Math.max(0, Math.floor(light * 4.6) + 1))];
                const angle = random() * 6.28;
                const x1 = cos(angle) * w,
                    y1 = sin(angle) * w;
                triangle(leaf, cx - x1, cy - y1, cz - w, cx + x1, cy + y1, cz + w * 0.5, cx - y1, cy + x1, cz - w * oz);
            }
        }
    }
    for (let i = 0; i < 4400; i++) {
        const x = random() * 34 - 19,
            z = random() * 30 - 21;
        if (x > bank(z) - 1.4 || trail(x, z) < 0.6 || sin(x * 1.9 + z) + cos(z * 2.4) < 0.24) continue;
        const y = elevation(x, z);
        const h = 0.051 + random() * 0.106;
        for (let j = -1; j <= 1; j++) stem(x, y - 0.026, z, j * h * 0.63, h, random() * h, 0.021, random() > 0.6 ? 0xc6e67d : 0x65ab53);
        if (random() < 0.13) triangle(random() < 0.65 ? 0xffed89 : 0xffffff, x - 0.055, y + h, z, x + 0.055, y + h, z, x, y + h + 0.096, z);
    }
    for (const z of [-12, -7, 3.7, 6.1, 11]) {
        for (let i = 0; i < 16; i++) {
            const x = bank(z) + random() * 0.63;
            stem(x, -0.42, z + random() * 0.25, random() * 0.58 - 0.29, 0.23 + random() * 0.93, 0.12, 0.033, i % 2 ? 0x216a54 : 0x679443);
        }
    }
    // Broken clusters of wet pebbles along the tide line.
    for (const z of [-8.9, -5.8, 2.9, 7.2]) {
        for (let i = 0; i < 11; i++) {
            const cz = z + random() * 1.5;
            const cx = bank(cz) + random() * 0.6 - 0.35;
            const size = 0.04 + 0.23 * random() ** 2;
            for (let j = 0; j < 7; j++) {
                const a = (j * 2 * Math.PI) / 7;
                triangle(
                    cos(a) < 0 ? 0xb49773 : 0x73675d,
                    cx,
                    -0.31 + size * 0.64,
                    cz,
                    cx + size * cos(a),
                    -0.4,
                    cz + size * sin(a),
                    cx + size * cos(a + 0.9),
                    -0.4,
                    cz + size * sin(a + 0.9)
                );
            }
        }
    }
    const mesh = new BufferGeometry();
    mesh.setAttribute('position', new Float32BufferAttribute(points, 3));
    mesh.setAttribute('pigment', new Float32BufferAttribute(colors, 3));
    add(
        'groves',
        mesh,
        `
        void main(){
            float mist=0.58*smoothstep(7.0,39.0,length(local.xz));
            gl_FragColor=vec4(mix(paint,vec3(0.73,0.87,0.94),mist),1);
        }
    `
    ).material.side = DoubleSide;
}

export function build_coast(add: AddSurface, group: Group) {
    const trees: Grove[] = [
        [-10.4, -9, 4.5],
        [-12, -10, 3.5],
        [-8, -17, 2.5],
        [-6, -19, 1.8],
        [4, -19, 2.8],
        [6, -18, 2.1],
        [10, -21, 1.8],
        [-17, 4, 4.5],
        [-19, 8, 2.8],
        [-9, -12, 1.8],
        [7, -19, 1.9],
        [-12, -18, 1.7],
    ];
    const dome = add('sky', new SphereGeometry(140, 36, 24), sky);
    dome.material.side = BackSide;
    dome.renderOrder = 1;
    const span = valley(add, trees);
    const highlands = ridges(add);
    groves(add, trees);
    // A level grab plane under the islands keeps a drag steady across the shoreline
    // and spares every pointer move a raycast through the hills, trees and sky.
    const surface = new Mesh(new PlaneGeometry(span, span), new MeshBasicMaterial());
    surface.name = 'coast-floor';
    surface.rotation.x = -Math.PI / 2;
    surface.position.y = -0.3;
    const resize = (width: number, depth: number) => {
        const scale = max(1, hypot(width, depth) / 21);
        group.scale.set(scale, 1, scale);
        surface.scale.set(scale, scale, 1);
        // Keep distant silhouettes in proportion without lifting the ground under the tiles.
        for (const layer of highlands) layer.scale.y = scale;
        return max(width, depth) / 2;
    };
    return { surface, resize };
}
