// Moving smoke background: domain-warped noise on the GPU, drawn at a fraction of the
// screen resolution and upscaled (it is soft anyway). Rests on a single frame when the
// user turned motion off or the OS asks for reduced motion; stops while the tab is hidden.
(function () {
    const canvas = document.getElementById('smoke');
    if (!canvas) return;
    const gl = canvas.getContext('webgl', {alpha: false, antialias: false, premultipliedAlpha: false});
    if (!gl) { canvas.remove(); return; }  // CSS gradient underneath stays as the fallback

    const vs = 'attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}';
    const fs = `precision mediump float;
uniform vec2 r;uniform float t;uniform vec3 c0,c1,c2,c3;
float h(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
 return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y);}
float fbm(vec2 p){float v=0.,a=.5;mat2 m=mat2(1.6,1.2,-1.2,1.6);
 for(int k=0;k<5;k++){v+=a*n(p);p=m*p;a*=.5;}return v;}
void main(){
 vec2 uv=gl_FragCoord.xy/r.y;float s=t*.035;
 vec2 q=vec2(fbm(uv*1.6+vec2(0.,s)),fbm(uv*1.6+vec2(5.2,1.3)-s));
 vec2 w=vec2(fbm(uv*1.6+3.*q+vec2(1.7,9.2)+s*1.4),fbm(uv*1.6+3.*q+vec2(8.3,2.8)-s));
 float f=fbm(uv*1.6+3.2*w);
 float vein=smoothstep(.0,.9,1.-abs(w.x-w.y)*2.4);
 vec3 col=mix(c0,c1,smoothstep(.15,.75,f));
 col=mix(col,c2,smoothstep(.38,.95,f*vein));
 col=mix(col,c3,pow(smoothstep(.52,.98,f*vein),2.)*.9);
 vec2 v=gl_FragCoord.xy/r;col*=.55+.45*smoothstep(1.25,.2,length(v-vec2(.5,.62)));
 gl_FragColor=vec4(col,1.);}`;

    const sh = (type, src) => { const o = gl.createShader(type); gl.shaderSource(o, src); gl.compileShader(o); return o; };
    const prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, vs));
    gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { canvas.remove(); return; }
    gl.useProgram(prog);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const u = name => gl.getUniformLocation(prog, name);
    const uR = u('r'), uT = u('t');

    // Palettes: [deep, body, glow, highlight], picked from the theme on <html> and Reto-Q.
    const PALETTES = {
        dark:  [[.04, .02, .07], [.24, .10, .32], [.70, .34, .62], [1., .84, .93]],
        light: [[.93, .90, .95], [.84, .76, .88], [.74, .56, .78], [.99, .93, .96]],
        retoq: [[.03, .005, .01], [.24, .03, .05], [.58, .10, .12], [1., .62, .52]],
    };
    const setPalette = () => {
        const key = document.body.classList.contains('mode-retoq') ? 'retoq' : document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
        PALETTES[key].forEach((c, i) => gl.uniform3fv(u('c' + i), c));
    };
    setPalette();
    new MutationObserver(() => { setPalette(); if (still()) draw(); })
        .observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});

    const SCALE = 0.35;
    const resize = () => {
        canvas.width = Math.max(1, Math.round(innerWidth * SCALE));
        canvas.height = Math.max(1, Math.round(innerHeight * SCALE));
        gl.viewport(0, 0, canvas.width, canvas.height);
        gl.uniform2f(uR, canvas.width, canvas.height);
    };
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const still = () => reduced.matches || document.body.classList.contains('motion-off');
    let time = 40, last = 0, raf = 0;
    const draw = () => { gl.uniform1f(uT, time); gl.drawArrays(gl.TRIANGLES, 0, 3); };
    const frame = now => {
        raf = requestAnimationFrame(frame);
        if (now - last < 33) return;   // ~30 fps is plenty for slow smoke
        time += Math.min(now - last, 100) / 1000; last = now; draw();
    };
    const start = () => { cancelAnimationFrame(raf); if (still() || document.hidden) draw(); else raf = requestAnimationFrame(frame); };
    resize(); start();
    addEventListener('resize', () => { resize(); draw(); });
    document.addEventListener('visibilitychange', start);
    reduced.addEventListener('change', start);
    canvas.classList.add('is-on');
})();
