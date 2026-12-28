/* Stage 3: the 3D world. Our own WebGL, ~400 lines, no dependency.
 *
 * WHY NOT THREE.JS. It is a good library and it is 600 KB that must be
 * bundled and served, and this product's promise is that it works with
 * nothing fetched at view time. What is actually needed here — extruded
 * prisms, roof planes, a terrain grid, an orbit camera and one
 * directional light — is a few hundred lines of WebGL. The trade only
 * favours a library when you need what a library has: skinning,
 * post-processing, glTF. We need none of it yet, and when we do the
 * renderer is behind an interface.
 *
 * WHAT IS HONEST IN 3D. Classification survives into the third
 * dimension: verified geometry is gold, derived is blue, estimated is
 * violet, user edits are green. A block whose storey count was guessed
 * does not get to look like a surveyed one just because it is now a
 * solid with a shadow on it.
 */
'use strict';

const VERT = `
attribute vec3 aPos;
attribute vec3 aNormal;
attribute vec3 aColor;
attribute vec3 aUV;          /* s, t, and 1.0 where the vertex is mapped */
uniform mat4 uMVP;
uniform mat4 uModel;
uniform mat4 uView;
varying vec3 vNormal;
varying vec3 vColor;
varying vec3 vWorld;
varying vec3 vUV;
varying float vViewZ;        /* distance along the camera axis, metres */
void main() {
  vNormal = mat3(uModel) * aNormal;
  vColor = aColor;
  vUV = aUV;
  vec4 world = uModel * vec4(aPos, 1.0);
  vWorld = world.xyz;
  vViewZ = -(uView * world).z;
  gl_Position = uMVP * vec4(aPos, 1.0);
}`;

const FRAG = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying vec3 vNormal;
varying vec3 vColor;
varying vec3 vWorld;
varying vec3 vUV;
varying float vViewZ;
uniform vec3 uSun;
uniform float uOpacity;
uniform sampler2D uGround;
uniform int uMode;           /* 0 lit, 1 depth, 2 building mask */
/* Brickwork and tiling, worked out per pixel from metres on the wall.
   Fades with distance, where a 10 mm joint is thinner than a pixel. */
float hash(vec2 p) {
  p = fract(p * vec2(0.1031, 0.1030));
  p += dot(p, p.yx + 33.33);
  return fract((p.x + p.y) * p.x);
}
vec3 courses(vec3 c, vec2 uv, vec2 unit, float joint, float light) {
  float row = floor(uv.y / unit.y);
  float x = uv.x / unit.x + 0.5 * mod(row, 2.0);
  vec2 f = vec2(fract(x) * unit.x, fract(uv.y / unit.y) * unit.y);
  float px = vViewZ * 0.0011;
  float line = 1.0 - smoothstep(0.0, px, min(f.x, f.y) - joint);
  float tone = 0.74 + 0.52 * hash(vec2(floor(x), row) + 7.0);
  float near = clamp(1.25 - vViewZ / 45.0, 0.0, 1.0);
  vec3 body = c * mix(1.0, tone, 0.35 + 0.65 * near);
  return mix(body, c * light + vec3(0.10) * step(1.0, light), line * near * 0.75);
}
uniform float uNear;
uniform float uFar;
void main() {
  /* THE TWO PASSES THAT TIE A PICTURE TO THE SURVEY. Depth is what a
     depth-conditioned image model is steered by (white near, black
     far, the convention ControlNet-depth expects); the mask is what
     the fidelity check scores against, so the ground never counts.
     Both come from the same vertices as the lit view, so they cannot
     disagree with it. */
  if (uMode == 1) {
    float t = clamp((vViewZ - uNear) / (uFar - uNear), 0.0, 1.0);
    gl_FragColor = vec4(vec3(1.0 - t), 1.0);
    return;
  }
  if (uMode == 2) {
    float b = vUV.z < 0.5 ? 1.0 : 0.0;   /* 0 = building; 1 image; 2 env */
    gl_FragColor = vec4(vec3(b), 1.0);
    return;
  }
  vec3 n = normalize(vNormal);
  float d = max(dot(n, normalize(uSun)), 0.0);
  /* Sky fill from above, warm sun, and a touch of ambient so a north
     face is shaded rather than black — a black wall reads as a hole. */
  float sky = 0.5 + 0.5 * n.y;
  /* Third UV component: 0 plain, -1 brick, -2 tiles on the building;
     1 aerial image; 2 plain, 3 brick, 4 tiles on anything else. */
  float skin = vUV.z < 0.0 ? -vUV.z : vUV.z > 2.5 ? vUV.z - 2.0 : 0.0;
  vec3 base = vColor;
  if (skin > 1.5) base = courses(vColor, vUV.xy, vec2(0.165, 0.10), 0.006, 0.45);
  else if (skin > 0.5) base = courses(vColor, vUV.xy, vec2(0.225, 0.075), 0.005, 1.35);
  vec3 lit = base * (0.30 + 0.30 * sky + 0.62 * d);
  if (vUV.z > 0.5 && vUV.z < 1.5) {
    /* AERIAL IMAGERY IS ALREADY LIT. It was photographed in real sun,
       so running it through the same lambert as a wall lights it
       twice and it comes out looking like painted card. Show it near
       enough as captured, knocked back a shade so the model reads in
       front of it. */
    lit = texture2D(uGround, vUV.xy).rgb * 0.94;
  }
  gl_FragColor = vec4(lit, uOpacity);
}`;

function compile(gl, type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    throw new Error('shader: ' + gl.getShaderInfoLog(s));
  }
  return s;
}

/* --- small matrix library. Column-major, like GL wants. ------------- */
export const M4 = {
  identity: () => new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]),
  perspective(fovy, aspect, near, far) {
    const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
    return new Float32Array([
      f / aspect,0,0,0, 0,f,0,0, 0,0,(far+near)*nf,-1, 0,0,2*far*near*nf,0]);
  },
  ortho(l, r, b, t, n, f) {
    return new Float32Array([
      2/(r-l),0,0,0, 0,2/(t-b),0,0, 0,0,-2/(f-n),0,
      -(r+l)/(r-l), -(t+b)/(t-b), -(f+n)/(f-n), 1]);
  },
  lookAt(eye, at, up) {
    const z = norm(sub(eye, at)), x = norm(cross(up, z)), y = cross(z, x);
    return new Float32Array([
      x[0],y[0],z[0],0, x[1],y[1],z[1],0, x[2],y[2],z[2],0,
      -dot(x,eye), -dot(y,eye), -dot(z,eye), 1]);
  },
  mul(a, b) {
    const o = new Float32Array(16);
    for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) {
      o[i * 4 + j] = a[j] * b[i * 4] + a[4 + j] * b[i * 4 + 1] +
                     a[8 + j] * b[i * 4 + 2] + a[12 + j] * b[i * 4 + 3];
    }
    return o;
  },
};
const sub = (a, b) => [a[0]-b[0], a[1]-b[1], a[2]-b[2]];
const cross = (a, b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2],
                         a[0]*b[1]-a[1]*b[0]];
const dot = (a, b) => a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
const norm = (a) => { const l = Math.hypot(...a) || 1;
                      return [a[0]/l, a[1]/l, a[2]/l]; };

export const CLASS_RGB = {
  verified:  [1.00, 0.84, 0.18],
  derived:   [0.31, 0.76, 0.97],
  estimated: [0.69, 0.52, 0.96],
  user:      [0.22, 1.00, 0.53],
};

/* --- mesh building --------------------------------------------------
 * All geometry is built on the CPU into one buffer per frame-set. The
 * models here are tens of triangles, not millions; a rebuild costs
 * microseconds and removes every class of stale-buffer bug. */
class MeshBuilder {
  constructor() {
    this.pos = []; this.nrm = []; this.col = []; this.uv = [];
  }

  /* `uvs` is optional: three [s, t] pairs when this triangle is to be
   * drawn from the ground image instead of its own colour. The third
   * component is the flag the shader branches on, so an untextured
   * mesh needs no second draw call and no second program. */
  /* `flag` is the third UV component for untextured geometry: 0 for the
   * building itself, 2 for the environment (ground plane, traced
   * outline). The mask pass keys on it, so what counts as "the house"
   * in a fidelity check is decided here, at the vertex, not guessed
   * later from colours. */
  tri(a, b, c, colour, uvs, flag = 0) {
    const n = norm(cross(sub(b, a), sub(c, a)));
    [a, b, c].forEach((p, i) => {
      this.pos.push(p[0], p[1], p[2]);
      this.nrm.push(n[0], n[1], n[2]);
      this.col.push(colour[0], colour[1], colour[2]);
      if (uvs) this.uv.push(uvs[i][0], uvs[i][1], 1);
      else this.uv.push(0, 0, flag);
    });
  }

  quad(a, b, c, d, colour, uvs, flag = 0) {
    this.tri(a, b, c, colour, uvs && [uvs[0], uvs[1], uvs[2]], flag);
    this.tri(a, c, d, colour, uvs && [uvs[0], uvs[2], uvs[3]], flag);
  }

  /* A block: walls from base to eaves, plus its roof. Plan coordinates
   * are (x, y) metres in the building frame; GL is y-up, so plan y maps
   * to -z, exactly as the OBJ exporter in building/ does. */
  block(solid, colour) {
    const r = solid.ring.slice(0, -1);
    const b = solid.base_m, e = solid.eaves_m;
    const P = (x, y, z) => [x, z, -y];
    for (let i = 0; i < r.length; i++) {
      const [x0, y0] = r[i], [x1, y1] = r[(i + 1) % r.length];
      this.quad(P(x0, y0, b), P(x1, y1, b), P(x1, y1, e), P(x0, y0, e), colour);
    }
    const roof = solid.roof || {};
    const kind = roof.kind || 'flat';
    const xs = r.map((p) => p[0]), ys = r.map((p) => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    const y0 = Math.min(...ys), y1 = Math.max(...ys);
    const rc = colour.map((v) => v * 0.82);

    if (kind === 'flat' || !roof.pitch_deg) {
      this.quad(P(x0, y0, e), P(x1, y0, e), P(x1, y1, e), P(x0, y1, e), rc);
      return;
    }
    const alongX = (roof.ridge_along || 'y') === 'x';
    const span = alongX ? (y1 - y0) : (x1 - x0);
    const t = Math.tan(roof.pitch_deg * Math.PI / 180);

    if (kind === 'monopitch') {
      const rise = span * t, top = e + rise;
      const high = roof.high_side === 'max';
      if (alongX) {
        const ry = high ? y1 : y0, ly = high ? y0 : y1;
        this.quad(P(x0, ly, e), P(x1, ly, e), P(x1, ry, top), P(x0, ry, top), rc);
        this.tri(P(x0, ly, e), P(x0, ry, top), P(x0, ry, e), rc);
        this.tri(P(x1, ly, e), P(x1, ry, e), P(x1, ry, top), rc);
      } else {
        const rx = high ? x1 : x0, lx = high ? x0 : x1;
        this.quad(P(lx, y0, e), P(lx, y1, e), P(rx, y1, top), P(rx, y0, top), rc);
        this.tri(P(lx, y0, e), P(rx, y0, top), P(rx, y0, e), rc);
        this.tri(P(lx, y1, e), P(rx, y1, e), P(rx, y1, top), rc);
      }
      return;
    }
    // gabled / hipped. A side joined to the house next door has no hip.
    const joined = new Set(roof.joined || []);
    const rise = (span / 2) * t, top = e + rise;
    if (alongX) {
      const my = (y0 + y1) / 2;
      const [rx0, rx1] = kind === 'hipped'
        ? [joined.has('left') ? x0 : x0 + (y1 - y0) / 2,
           joined.has('right') ? x1 : x1 - (y1 - y0) / 2] : [x0, x1];
      this.quad(P(x0, y0, e), P(x1, y0, e), P(rx1, my, top), P(rx0, my, top), rc);
      this.quad(P(x1, y1, e), P(x0, y1, e), P(rx0, my, top), P(rx1, my, top), rc);
      this.tri(P(x0, y1, e), P(x0, y0, e), P(rx0, my, top), rc);
      this.tri(P(x1, y0, e), P(x1, y1, e), P(rx1, my, top), rc);
    } else {
      const mx = (x0 + x1) / 2;
      const [ry0, ry1] = kind === 'hipped'
        ? [joined.has('front') ? y0 : y0 + (x1 - x0) / 2,
           joined.has('rear') ? y1 : y1 - (x1 - x0) / 2] : [y0, y1];
      this.quad(P(x0, y0, e), P(x0, y1, e), P(mx, ry1, top), P(mx, ry0, top), rc);
      this.quad(P(x1, y1, e), P(x1, y0, e), P(mx, ry0, top), P(mx, ry1, top), rc);
      this.tri(P(x0, y0, e), P(x1, y0, e), P(mx, ry0, top), rc);
      this.tri(P(x1, y1, e), P(x0, y1, e), P(mx, ry1, top), rc);
    }
  }

  /* The detailed house (blender.screen_look), one entry per material. */
  look(look, photo) {
    const C = Object.assign({
      glass: [0.36, 0.45, 0.52], obscure: [0.55, 0.61, 0.62],
      gutter: [0.13, 0.13, 0.14], sill: [0.66, 0.64, 0.60],
      metal: [0.82, 0.81, 0.79], pot: [0.60, 0.36, 0.25],
      road: [0.05, 0.05, 0.06], pavement: [0.55, 0.54, 0.51],
      drive: [0.32, 0.16, 0.12], doorx: [0.80, 0.79, 0.77],
      white: [0.86, 0.85, 0.83], timber: [0.24, 0.18, 0.15],
      slab: [0.53, 0.50, 0.45], planter: [0.72, 0.72, 0.72],
      net: [0.88, 0.89, 0.88], sooty: [0.36, 0.34, 0.32],
      felt: [0.27, 0.28, 0.27], leanroof: [0.37, 0.25, 0.21], lead: [0.40, 0.41, 0.43], joint: [0.28, 0.28, 0.21],
    }, look.colours);
    for (const m of look.meshes) {
      // A photograph of the real street beats our drawing of it.
      if (photo && ['road', 'pavement', 'drive'].includes(m.mat)) continue;
      const tone = C[m.mat] || [0.6, 0.6, 0.6];
      const colour = m.own ? tone : tone.map((v) => v * 0.6 + 0.29);
      const skin = m.mat === 'roof' ? 2
        : look.brick && ['wall', 'soldier', 'dressing'].includes(m.mat) ? 1 : 0;
      const flag = m.own ? -skin : skin ? skin + 2 : 2;
      const v = m.verts, at = (i) => [v[3 * i], v[3 * i + 1], v[3 * i + 2]];
      for (let t = 0; t < m.tris.length; t += 3) {
        const p = [at(m.tris[t]), at(m.tris[t + 1]), at(m.tris[t + 2])];
        const gl = p.map(([x, y, z]) => [x, z, -y]);
        this.tri(gl[0], gl[1], gl[2], colour, null, flag);
        if (!skin) continue;
        // metres along and up the face, so courses run level
        const n = norm(cross(sub(p[1], p[0]), sub(p[2], p[0])));
        const L = Math.hypot(n[0], n[1]) || 1;
        const a = [-n[1] / L, n[0] / L, 0], b = cross(n, a);
        const k = this.uv.length - 9;
        p.forEach((q, i) => {
          const s = dot(q, a), u = dot(q, b);
          this.uv[k + 3 * i] = m.mat === 'soldier' ? u : s;
          this.uv[k + 3 * i + 1] = m.mat === 'soldier' ? s : u;
        });
      }
    }
  }

  ground(x0, y0, x1, y1, colour) {
    const P = (x, y, z) => [x, z, -y];
    this.quad(P(x0, y0, 0), P(x1, y0, 0), P(x1, y1, 0), P(x0, y1, 0), colour,
              null, 2);
  }

  /* The surveyed ground, with the imagery on it where there is any. One
   * mesh does both, so a photograph can never float over a slope. */
  terrain(t, colour, corners) {
    const n = t.z.length, far = 400;
    const line = (o) => [o - far, ...Array.from({ length: n },
      (_, i) => o + i * t.step), o + (n - 1) * t.step + far];
    const X = line(t.x0), Y = line(t.y0), last = n - 1;
    const c = (i) => Math.max(0, Math.min(last, i - 1));
    const P = (i, j) => [X[i], t.z[c(j)][c(i)] - 0.03, -Y[j]];
    let uv = null;
    if (corners) {
      const [sw, se, , nw] = corners;
      const a = [se[0] - sw[0], se[1] - sw[1]];
      const b = [nw[0] - sw[0], nw[1] - sw[1]];
      const D = a[0] * b[1] - a[1] * b[0];
      uv = (i, j) => {
        const x = X[i] - sw[0], y = Y[j] - sw[1];
        return [(x * b[1] - y * b[0]) / D, 1 - (a[0] * y - a[1] * x) / D];
      };
    }
    for (let j = 0; j <= n; j++) {
      for (let i = 0; i <= n; i++) {
        const q = [[i, j], [i + 1, j], [i + 1, j + 1], [i, j + 1]];
        const w = uv && q.map(([u, v]) => uv(u, v));
        const on = w && w.every(([u, v]) => u >= 0 && u <= 1 && v >= 0 && v <= 1);
        this.quad(...q.map(([u, v]) => P(u, v)), on ? [1, 1, 1] : colour,
                  on ? w : null, on ? undefined : 2);
      }
    }
  }

  /* The imagery, draped where it actually belongs. The corners arrive
   * from the server already rotated into the building frame, so a house
   * that sits at 20 degrees to north gets imagery at 20 degrees too
   * rather than an axis-aligned smear under a rotated model. */
  groundImage(corners) {
    const P = (x, y, z) => [x, z, -y];
    const [sw, se, ne, nw] = corners;
    const z = 0.015;            // clear of the plane it lies on
    this.quad(P(sw[0], sw[1], z), P(se[0], se[1], z),
              P(ne[0], ne[1], z), P(nw[0], nw[1], z),
              [1, 1, 1], [[0, 1], [1, 1], [1, 0], [0, 0]]);
  }

  count() { return this.pos.length / 3; }
}

/* --- the viewer ----------------------------------------------------- */
export class Viewer3D {
  constructor(canvas) {
    this.canvas = canvas;
    /* preserveDrawingBuffer so the canvas can be READ BACK. Without it
     * the buffer is thrown away at composite and toDataURL returns a
     * blank frame — silently, with no error — which for the impression
     * would mean sending an empty image and getting back a beautiful
     * photo of a house that is not this one. */
    const gl = canvas.getContext('webgl',
      { antialias: true, alpha: false, preserveDrawingBuffer: true });
    if (!gl) throw new Error('WebGL is not available in this browser');
    this.gl = gl;
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, VERT));
    gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      throw new Error('link: ' + gl.getProgramInfoLog(p));
    }
    this.prog = p;
    this.loc = {
      aPos: gl.getAttribLocation(p, 'aPos'),
      aNormal: gl.getAttribLocation(p, 'aNormal'),
      aColor: gl.getAttribLocation(p, 'aColor'),
      aUV: gl.getAttribLocation(p, 'aUV'),
      uMVP: gl.getUniformLocation(p, 'uMVP'),
      uModel: gl.getUniformLocation(p, 'uModel'),
      uSun: gl.getUniformLocation(p, 'uSun'),
      uOpacity: gl.getUniformLocation(p, 'uOpacity'),
      uGround: gl.getUniformLocation(p, 'uGround'),
      uView: gl.getUniformLocation(p, 'uView'),
      uMode: gl.getUniformLocation(p, 'uMode'),
      uNear: gl.getUniformLocation(p, 'uNear'),
      uFar: gl.getUniformLocation(p, 'uFar'),
    };
    this.mode = 0;              // 0 lit, 1 depth, 2 mask — see capture()
    this.buf = { pos: gl.createBuffer(), nrm: gl.createBuffer(),
                 col: gl.createBuffer(), uv: gl.createBuffer() };
    this.groundTex = null;      // GL texture, once imagery has arrived
    this.groundQuad = null;     // its four corners, in building metres
    this.groundInfo = null;     // source, licence, attribution
    this.vertices = 0;
    this.yaw = 0.7; this.pitch = 0.55; this.dist = 40;
    this.target = [0, 0, 0];
    this.projection = 'perspective';
    this.sun = [-0.45, 0.78, 0.44];
    this._bind();
    this.resize();
  }

  get pixelRatio() { return Math.min(2, window.devicePixelRatio || 1); }

  resize() {
    const r = this.pixelRatio;
    this.canvas.width = Math.floor((this.canvas.clientWidth || 800) * r);
    this.canvas.height = Math.floor((this.canvas.clientHeight || 600) * r);
    this.render();
  }

  /* Build from a massing payload: solids in building-frame metres. */
  setMassing(massing, opts = {}) {
    const mb = new MeshBuilder();
    // `look` is the detailed house for THIS massing, or null for plain
    // provenance-coloured blocks. Never carried over from another one.
    if ('look' in opts) this._lookFor = opts.look || null;
    const look = this.plain ? null : this._lookFor;
    const solids = massing.solids || [];
    let minx = 1e9, miny = 1e9, maxx = -1e9, maxy = -1e9;
    for (const s of solids) {
      for (const [x, y] of s.ring) {
        minx = Math.min(minx, x); maxx = Math.max(maxx, x);
        miny = Math.min(miny, y); maxy = Math.max(maxy, y);
      }
    }
    if (!solids.length) { minx = miny = -5; maxx = maxy = 5; }
    this._massing = massing;
    const pad = Math.max(8, (maxx - minx) * 0.8);
    /* The plain plane is drawn EITHER WAY, and the imagery sits just
     * above it. The imagery covers a fixed box round the house, so on
     * its own it left a void at the edge of the world that read as a
     * hole in the ground. Underlay first, photograph on top. */
    // Big enough that the camera never sees its edge at any orbit;
    // it costs two triangles.
    const gpad = Math.max(pad, 400);
    const photo = this.groundTex && this.groundQuad;
    if (look && look.ground) {
      mb.terrain(look.ground, [0.42, 0.52, 0.30], photo ? this.groundQuad : null);
    } else {
      mb.ground(minx - gpad, miny - gpad, maxx + gpad, maxy + gpad,
                look ? [0.42, 0.52, 0.30] : [0.18, 0.21, 0.17]);
      if (photo) mb.groundImage(this.groundQuad);
    }
    if (massing.traced_ring && opts.showTraced !== false && !look) {
      // The surveyed outline, laid on the ground as a thin plate so the
      // fitted rectangle can be compared against what was actually there.
      const r = massing.traced_ring;
      const P = (x, y, z) => [x, z, -y];
      for (let i = 1; i < r.length - 1; i++) {
        mb.tri(P(r[0][0], r[0][1], 0.02), P(r[i][0], r[i][1], 0.02),
               P(r[i + 1][0], r[i + 1][1], 0.02), [0.42, 0.40, 0.30],
               null, 2);
      }
    }
    if (look) mb.look(look, !!photo);
    else {
      for (const s of solids) {
        mb.block(s, CLASS_RGB[s.classification] || CLASS_RGB.estimated);
      }
    }
    this._skyOn = !!look;
    this._upload(mb);
    // Look at the middle of the house, not at its doorstep: aiming at
    // the ground pushed the roof off the top of the screen.
    const tall = Math.max(3, ...solids.map((s) => s.eaves_m || 0));
    this.target = [(minx + maxx) / 2, tall * 0.6, -(miny + maxy) / 2];
    this.extent = Math.max(maxx - minx, maxy - miny, 6);
    if (opts.frame !== false) {
      this.dist = Math.max(this.extent, tall * 1.45) * 2.3;
      this.setView('iso');
    }
    this.render();
    return { vertices: mb.count(), solids: solids.length };
  }

  _upload(mb) {
    const gl = this.gl;
    const put = (b, arr) => {
      gl.bindBuffer(gl.ARRAY_BUFFER, b);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(arr), gl.STATIC_DRAW);
    };
    put(this.buf.pos, mb.pos);
    put(this.buf.nrm, mb.nrm);
    put(this.buf.col, mb.col);
    put(this.buf.uv, mb.uv);
    this.vertices = mb.count();
  }

  /* Drape real imagery under the model.
   *
   * WHY THIS MATTERS MORE THAN IT LOOKS. A correct model on a blank
   * plane still reads as CGI, because a building with no context looks
   * like a render of nothing — which is exactly the complaint that a
   * measured model "does not look like the house". The imagery is not
   * decoration: it is the only thing on screen that tells you the
   * model is standing in the right place, at the right angle, at the
   * right size, against its actual neighbours.
   *
   * It stays a TEXTURE and never becomes geometry. Nothing measured is
   * taken from it, so no licence that permits display but forbids
   * extraction is strained by it — and the attribution travels with it
   * in groundInfo for whatever is showing the canvas to print.
   */
  setGround(imageUrl, cornersM, info) {
    return new Promise((resolve, reject) => {
      const gl = this.gl;
      const im = new Image();
      im.onload = () => {
        const t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB,
                      gl.UNSIGNED_BYTE, im);
        /* WebGL1 will not mipmap a non-power-of-two image, and every
         * stitched crop is one. Clamp and stay linear, or the ground
         * comes back black with no error anywhere. */
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        if (this.groundTex) gl.deleteTexture(this.groundTex);
        this.groundTex = t;
        this.groundQuad = cornersM;
        this.groundInfo = info || null;
        if (this._massing) this.setMassing(this._massing, { frame: false });
        else this.render();
        resolve(true);
      };
      im.onerror = () => reject(new Error('ground imagery would not load'));
      im.src = imageUrl;
    });
  }

  clearGround() {
    if (this.groundTex) this.gl.deleteTexture(this.groundTex);
    this.groundTex = null;
    this.groundQuad = null;
    this.groundInfo = null;
    if (this._massing) this.setMassing(this._massing, { frame: false });
  }

  setView(name) {
    // A semi is looked at from its open side, not across next door.
    const joined = (this._lookFor && this._lookFor.joined) || [];
    const open = joined.includes('right') && !joined.includes('left') ? -1 : 1;
    const v = {
      top:   [0, 1.5533],       // yaw, pitch (near vertical)
      front: [0, 0.05],
      rear:  [Math.PI, 0.05],
      left:  [-Math.PI / 2, 0.05],
      right: [Math.PI / 2, 0.05],
      iso:   [0.7 * open, this._lookFor ? 0.34 : 0.55],
    }[name];
    if (v) { this.yaw = v[0]; this.pitch = v[1]; this.render(); }
    return this;
  }

  setProjection(kind) {
    this.projection = kind === 'ortho' ? 'ortho' : 'perspective';
    this.render();
  }

  camera() {
    const d = this.dist;
    return [
      this.target[0] + Math.sin(this.yaw) * Math.cos(this.pitch) * d,
      this.target[1] + Math.sin(this.pitch) * d,
      this.target[2] + Math.cos(this.yaw) * Math.cos(this.pitch) * d,
    ];
  }

  render() {
    const gl = this.gl;
    const w = this.canvas.width, h = this.canvas.height;
    gl.viewport(0, 0, w, h);
    // Depth and mask passes clear to black: "far" and "not building".
    if (this.mode) gl.clearColor(0, 0, 0, 1);
    else if (this._skyOn) gl.clearColor(0.66, 0.77, 0.88, 1);
    else gl.clearColor(0.055, 0.067, 0.086, 1);
    gl.enable(gl.DEPTH_TEST);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!this.vertices) return;
    const eye = this.camera();
    const view = M4.lookAt(eye, this.target, [0, 1, 0]);
    const aspect = w / Math.max(1, h);
    const proj = this.projection === 'ortho'
      ? M4.ortho(-this.dist * 0.5 * aspect, this.dist * 0.5 * aspect,
                 -this.dist * 0.5, this.dist * 0.5, -2000, 4000)
      : M4.perspective(45 * Math.PI / 180, aspect, 0.1, 6000);
    const model = M4.identity();
    gl.useProgram(this.prog);
    gl.uniformMatrix4fv(this.loc.uMVP, false, M4.mul(proj, view));
    gl.uniformMatrix4fv(this.loc.uModel, false, model);
    gl.uniformMatrix4fv(this.loc.uView, false, view);
    gl.uniform3fv(this.loc.uSun, new Float32Array(this.sun));
    gl.uniform1f(this.loc.uOpacity, 1.0);
    gl.uniform1i(this.loc.uMode, this.mode | 0);
    // Depth range is centred on the MODEL, sized by its extent, so the
    // house spans most of the grey scale — the near corner white, the
    // far eaves dark — instead of sitting in one mid tone with the
    // ground taking the range. A depth-conditioned image model reads
    // geometry from that contrast; a flat grey house gives it nothing.
    const ext = Math.max(this.extent || 10, 4);
    gl.uniform1f(this.loc.uNear, Math.max(0.1, this.dist - ext * 1.1));
    gl.uniform1f(this.loc.uFar, this.dist + ext * 1.6);
    const attach = (buf, loc, size) => {
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 0, 0);
    };
    attach(this.buf.pos, this.loc.aPos, 3);
    attach(this.buf.nrm, this.loc.aNormal, 3);
    attach(this.buf.col, this.loc.aColor, 3);
    attach(this.buf.uv, this.loc.aUV, 3);
    if (this.groundTex) {
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.groundTex);
      gl.uniform1i(this.loc.uGround, 0);
    }
    gl.drawArrays(gl.TRIANGLES, 0, this.vertices);
  }

  /* The three images an impression is made from — and checked against.
   * colour: what the user sees; depth: what steers the image model;
   * mask: where the building is, for the fidelity score. All three from
   * one camera and one vertex buffer, so they agree by construction. */
  capture() {
    const out = {};
    const was = this.mode, plain = this.plain;
    // Scored on the measured blocks alone: the drawn-in windows are
    // indicative, so no picture may be refused for moving one.
    this.plain = true;
    if (this._massing) this.setMassing(this._massing, { frame: false });
    try {
      for (const [name, mode] of [['colour', 0], ['depth', 1], ['mask', 2]]) {
        this.mode = mode;
        this.render();
        out[name] = this.canvas.toDataURL('image/png');
      }
    } finally {
      this.mode = was;
      this.plain = plain;
      if (this._massing) this.setMassing(this._massing, { frame: false });
      this.render();
    }
    return out;
  }

  /* Sun direction for a real date, time and latitude — Stage 3 groundwork
   * for the shadow study. NOAA's low-precision algorithm, good to about
   * a degree, which is far inside what a massing study can justify. */
  /* bearingDeg is the compass bearing of the building's own +y. The model
   * is drawn in the building's frame, not north-up, so a compass azimuth
   * used raw lit the wrong walls by exactly that angle. */
  setSun(lat, lonDeg, date, bearingDeg = 0) {
    const rad = Math.PI / 180;
    const start = Date.UTC(date.getUTCFullYear(), 0, 0);
    const day = (date.getTime() - start) / 86400000;
    const g = (357.529 + 0.98560028 * day) * rad;
    const q = (280.459 + 0.98564736 * day) * rad;
    const L = q + (1.915 * Math.sin(g) + 0.020 * Math.sin(2 * g)) * rad;
    const e = (23.439 - 0.00000036 * day) * rad;
    const dec = Math.asin(Math.sin(e) * Math.sin(L));
    const hours = date.getUTCHours() + date.getUTCMinutes() / 60;
    const ha = ((hours - 12) * 15 + lonDeg) * rad;
    const la = lat * rad;
    const alt = Math.asin(Math.sin(la) * Math.sin(dec) +
                          Math.cos(la) * Math.cos(dec) * Math.cos(ha));
    const az = Math.atan2(-Math.sin(ha),
                          Math.tan(dec) * Math.cos(la) - Math.sin(la) * Math.cos(ha));
    // Below the horizon is night: keep a dim fill rather than a black model.
    const a = Math.max(alt, 0.08);
    const b = az - bearingDeg * rad;
    this.sun = [Math.sin(b) * Math.cos(a), Math.sin(a), -Math.cos(b) * Math.cos(a)];
    this.render();
    return { altitude_deg: alt / rad, azimuth_deg: ((az / rad) + 360) % 360,
             above_horizon: alt > 0 };
  }

  _bind() {
    const cv = this.canvas;
    cv.style.touchAction = 'none';
    const pts = new Map();
    let drag = null, pinch = null;
    cv.addEventListener('pointerdown', (e) => {
      cv.setPointerCapture(e.pointerId);
      pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
      drag = pts.size === 1 ? { id: e.pointerId, x: e.clientX, y: e.clientY }
                            : null;
      pinch = null;
    });
    cv.addEventListener('pointermove', (e) => {
      if (pts.has(e.pointerId)) pts.set(e.pointerId,
                                        { x: e.clientX, y: e.clientY });
      if (pts.size === 2) {
        const [a, b] = [...pts.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch) this.dist = Math.max(3, Math.min(this.extent * 12,
                                                    this.dist * pinch / d));
        pinch = d; this.render(); return;
      }
      if (!drag || e.pointerId !== drag.id) return;
      this.yaw -= (e.clientX - drag.x) * 0.008;
      this.pitch = Math.max(0.02, Math.min(1.553,
                            this.pitch + (e.clientY - drag.y) * 0.006));
      drag.x = e.clientX; drag.y = e.clientY;
      this.render();
    });
    const end = (e) => { pts.delete(e.pointerId);
                         if (pts.size < 2) pinch = null;
                         if (drag && e.pointerId === drag.id) drag = null; };
    cv.addEventListener('pointerup', end);
    cv.addEventListener('pointercancel', end);
    cv.addEventListener('wheel', (e) => {
      e.preventDefault();
      this.dist = Math.max(3, Math.min(this.extent * 12,
                                       this.dist * (1 + e.deltaY / 600)));
      this.render();
    }, { passive: false });
    window.addEventListener('resize', () => this.resize());
  }
}
