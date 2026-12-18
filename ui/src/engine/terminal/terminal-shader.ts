// This transparent pass has no sampler. The renderer underneath keeps its own
// glyphs, selections and input, including when WebGL is unavailable.
const fragment = `#version 300 es
precision highp float;
uniform vec2 resolution;
uniform vec4 levels;
uniform vec3 tint;
uniform float time;
uniform float speed;
out vec4 pixel;
void main() {
    vec2 uv = gl_FragCoord.xy / resolution;
    vec2 margin = min(uv,1.-uv)*resolution;
    float edge = min(margin.x,margin.y);
    float run = margin.x < margin.y ? (uv.x < .5 ? uv.y : 1.-uv.y) : (uv.y < .5 ? 1.-uv.x : uv.x);
    float beat = fract(run - time * speed);
    float glow = exp(-edge / 12.) * (.2 + .36 * pow(beat, 4.)) + (1.-smoothstep(1.,3.,edge)) * (.35 + .6 * beat);
    float circuit = 0.;
    if (edge < 32. && levels.z > 0.) {
        float along = run * (margin.x < margin.y ? resolution.y : resolution.x);
        float phase = mod(along,110.);
        float offset = clamp(phase - 30.,0.,9.) - clamp(phase - 76.,0.,9.);
        float trace = abs(edge - 9. - offset);
        float node = length(vec2(phase-59.,edge-18.));
        circuit = .65 * (1.-smoothstep(.35,1.5,trace)) + 1.-smoothstep(1.5,3.,node);
        circuit += .55 * step(.45,fract(along/8.)) * (1.-smoothstep(.4,1.5,abs(edge-4.)));
        circuit *= .55 + .45 * cos(along * .024 - time * 3.);
    }
    float lines = .5+.5*cos(gl_FragCoord.y * 2.094395);
    float shade = levels.x * (.22*lines + .32*pow(length(uv-.5)*1.4,4.));
    float light = levels.y * glow + levels.z * circuit;
    vec3 color = mix(tint,vec3(.16,1.,.78),levels.z*.55);
    pixel = vec4(color * min(light,1.),clamp(light+shade,0.,1.)) * levels.w;
}`;

export function terminal_shader(canvas: HTMLCanvasElement) {
    const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, depth: false });
    if (!gl) return null;
    const program = gl.createProgram();
    if (!program) return null;
    function attach(kind: number, source: string) {
        if (!gl || !program) return;
        const shader = gl.createShader(kind);
        if (!shader) return;
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        gl.attachShader(program, shader);
        gl.deleteShader(shader);
    }
    attach(
        gl.VERTEX_SHADER,
        `#version 300 es
        void main() {
            vec2 p = vec2(gl_VertexID == 1 ? 3. : -1., gl_VertexID == 2 ? 3. : -1.);
            gl_Position = vec4(p,0.,1.);
        }`
    );
    attach(gl.FRAGMENT_SHADER, fragment);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        gl.deleteProgram(program);
        return null;
    }
    gl.useProgram(program);
    const uniform = (name: string) => gl.getUniformLocation(program, name);
    const time = uniform('time'),
        speed = uniform('speed'),
        tint = uniform('tint'),
        levels = uniform('levels'),
        resolution = uniform('resolution');
    return {
        draw(seconds: number, rate: number, color: string, scan: number, pulse: number, circuit: number, intensity: number) {
            gl.viewport(0, 0, canvas.width, canvas.height);
            gl.uniform2f(resolution, canvas.width, canvas.height);
            gl.uniform1f(time, seconds);
            gl.uniform1f(speed, rate);
            const rgb = Number.parseInt(color.slice(1), 16);
            gl.uniform3f(tint, (rgb >> 16) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255);
            gl.uniform4f(levels, scan / 100, pulse / 100, circuit / 100, intensity / 100);
            gl.drawArrays(gl.TRIANGLES, 0, 3);
        },
        dispose() {
            gl.useProgram(null);
            gl.deleteProgram(program);
        },
    };
}
