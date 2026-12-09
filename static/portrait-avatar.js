// MedScribe interview avatar from a real photo: a "living 3D portrait".
//
// The doctor photo (AI-upscaled) is drawn on a finely subdivided surface pushed into 3D by a depth map
// (Depth Anything V2), so small head movements show real parallax. A shader brings the face to life using
// landmarks found by MediaPipe: the jaw drops to open the mouth (dark interior, a hint of teeth) in time
// with speech, and the upper eyelids slide down to blink. Same API as avatar.js, so the interview code
// doesn't care which avatar it drives. Assets: /static/portrait/ (made by tools/make_portrait.py).
import * as THREE from '/static/vendor/three.module.min.js';

const VERT = /* glsl */ `
  uniform sampler2D uDepth;
  uniform float uDepthScale;
  varying vec2 vUv;
  void main() {
    vUv = uv;
    vec3 p = position;
    p.z += texture2D(uDepth, uv).r * uDepthScale;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
  }
`;

const FRAG = /* glsl */ `
  uniform sampler2D uPhoto;
  uniform float uMouth;      // 0 closed .. 1 wide open
  uniform float uBlink;      // 0 open .. 1 closed
  uniform vec3 uMouthBox;    // centre x, lip line y, half width (image coords, y down)
  uniform float uChinY;
  uniform float uMaxDrop;
  uniform vec4 uEyeL;        // centre x, centre y, width, height
  uniform vec4 uEyeR;
  varying vec2 vUv;

  // A closing upper eyelid. The lid is built column by column by blending the skin just above the eye
  // into the skin just below it, so it joins the face seamlessly; a closed eye gets its curved lash line.
  // blink = 0 open, 1 closed.
  vec3 eyelid(vec3 col, vec2 p, vec4 e) {
    vec2 q = (p - e.xy) / vec2(e.z * 0.8, e.w * 1.7);
    float shape = 1.0 - smoothstep(0.78, 1.0, length(q));           // soft almond, wider than the eye itself
    if (shape <= 0.0 || uBlink < 0.02) return col;
    float edge = -1.0 + 2.1 * uBlink;                               // lid edge in q.y, top (-1) to below (+1)
    float covered = (1.0 - smoothstep(edge - 0.12, edge + 0.12, q.y)) * shape;
    vec3 above = texture2D(uPhoto, vec2(p.x, 1.0 - (e.y - e.w * 1.8))).rgb;
    vec3 below = texture2D(uPhoto, vec2(p.x, 1.0 - (e.y + e.w * 2.0))).rgb;
    vec3 lid = mix(above, below, smoothstep(-1.0, 1.0, q.y)) * 0.97;
    col = mix(col, lid, covered);
    // Lash line along the lid edge; when closed it settles into a gentle downward curve.
    float lashY = mix(edge, 0.22 - 0.3 * q.x * q.x, smoothstep(0.7, 1.0, uBlink));
    float lash = (1.0 - smoothstep(0.0, 0.1, abs(q.y - lashY))) * shape * smoothstep(0.3, 0.75, uBlink)
               * (1.0 - smoothstep(0.6, 0.85, abs(q.x)));
    return mix(col, vec3(0.13, 0.09, 0.08), lash * 0.85);
  }

  void main() {
    vec2 p = vec2(vUv.x, 1.0 - vUv.y);          // image coordinates, y down
    vec2 src = p;

    // Jaw drop: below the lip line the face moves down, most in the middle and not at the mouth corners,
    // so the opening is rounded like a real mouth.
    float mx = uMouthBox.x, lipY = uMouthBox.y, hw = uMouthBox.z;
    float dx = (p.x - mx) / (hw * 0.95);
    float across = max(0.0, 1.0 - dx * dx);                       // lens-shaped: deepest in the middle
    across = pow(across, 0.9);
    float below = smoothstep(lipY - 0.0015, lipY + 0.0015, p.y);
    float toChin = 1.0 - smoothstep(uChinY - 0.005, uChinY + 0.045, p.y);
    // At the lips the opening follows the rounded profile (corners stay closed); further down, the chin
    // moves with the jaw across its whole width.
    float jawWide = 1.0 - smoothstep(hw * 0.9, hw * 2.4, abs(p.x - mx));
    float towardsChin = smoothstep(lipY + 0.012, lipY + 0.04, p.y);
    float profile = mix(across, max(across, jawWide * 0.6), towardsChin);
    float shift = uMouth * uMaxDrop * below * toChin * profile;
    src.y -= shift;

    vec3 col = texture2D(uPhoto, vec2(src.x, 1.0 - src.y)).rgb;

    // The opening between the lips: dark, a little lighter at the centre, upper teeth just visible.
    float gap = uMouth * uMaxDrop * across * below;
    if (gap > 0.0005) {
      float g = (p.y - lipY) / gap;                                  // 0 at the upper lip .. 1 at the lower lip
      float inGap = smoothstep(-0.02, 0.06, g) * (1.0 - smoothstep(0.78, 0.98, g));
      vec3 mouth = mix(vec3(0.24, 0.07, 0.08), vec3(0.11, 0.03, 0.04), smoothstep(0.1, 0.9, g));
      mouth *= 0.75 + 0.25 * across;                                 // darker towards the corners
      float teeth = (1.0 - smoothstep(0.06, 0.22, g)) * smoothstep(0.4, 0.8, uMouth) * across * across;
      mouth = mix(mouth, vec3(0.74, 0.70, 0.66), teeth * 0.45);
      col = mix(col, mouth, inGap * smoothstep(0.0005, 0.003, gap));
    }

    col = eyelid(col, p, uEyeL);
    col = eyelid(col, p, uEyeR);
    gl_FragColor = vec4(col, 1.0);
    #include <colorspace_fragment>
  }
`;

function loadTexture(url) {
  return new Promise((resolve, reject) => new THREE.TextureLoader().load(url, resolve, undefined, reject));
}

export async function createAvatar(container, base = '/static/portrait/') {
  const meta = await (await fetch(`${base}portrait.json`)).json();
  const [photo, depth] = await Promise.all([loadTexture(base + meta.image), loadTexture(base + meta.depth)]);
  photo.colorSpace = THREE.SRGBColorSpace;
  photo.anisotropy = 4;
  for (const t of [photo, depth]) { t.minFilter = THREE.LinearFilter; t.generateMipmaps = false; }

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'low-power' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  container.append(renderer.domElement);

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xe9eef0);
  const camera = new THREE.PerspectiveCamera(28, 1, 0.05, 10);

  const m = meta.mouth;
  const uniforms = {
    uPhoto: { value: photo }, uDepth: { value: depth }, uDepthScale: { value: 0.11 },
    uMouth: { value: 0 }, uBlink: { value: 0 },
    uMouthBox: { value: new THREE.Vector3(m.cx, (meta.upper_lip[1] + meta.lower_lip[1]) / 2, m.w / 2) },
    uChinY: { value: meta.chin[1] }, uMaxDrop: { value: m.h * 0.95 },
    uEyeL: { value: new THREE.Vector4(meta.left_eye.cx, meta.left_eye.cy, meta.left_eye.w, meta.left_eye.h) },
    uEyeR: { value: new THREE.Vector4(meta.right_eye.cx, meta.right_eye.cy, meta.right_eye.w, meta.right_eye.h) },
  };
  const material = new THREE.ShaderMaterial({ uniforms, vertexShader: VERT, fragmentShader: FRAG });
  const plane = new THREE.Mesh(new THREE.PlaneGeometry(1, 1, 320, 320), material);
  // Rotate around a point inside the head, so turns look like the person moving, not the picture.
  const pivot = new THREE.Group();
  const face = meta.face;
  const focus = { x: (face.x0 + face.x1) / 2, y: face.y0 + (face.y1 - face.y0) * 0.75 }; // a little below the eyes
  plane.position.set(0.5 - focus.x, focus.y - 0.5, -0.09);
  pivot.add(plane);
  pivot.position.z = 0.09;
  scene.add(pivot);

  // Frame head and upper body, cropping the photo to fill the stage at any aspect ratio.
  function resize() {
    const w = container.clientWidth || 1, h = container.clientHeight || 1;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    let visibleH = Math.min(0.62, 0.86 / camera.aspect); // never show past the photo's edges
    const dist = visibleH / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    camera.position.set(0, -0.07 * visibleH, 0.09 + dist); // keep the face in the upper part of the frame
    camera.lookAt(0, -0.07 * visibleH, 0.09);
    camera.updateProjectionMatrix();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(container);
  resize();

  let state = 'idle';
  let level = -1;
  let open = 0;
  let wordEnv = 0;
  let lastWord = -10;
  let nextBlink = 1.2;
  let blinkT = -1;
  let raf = 0;
  let frozenBlink = null;
  const clock = new THREE.Clock();

  function frame() {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(clock.getDelta(), 0.05);
    const t = clock.elapsedTime;

    // Gentle, natural movement: breathing, small sways; tilt while listening, look aside while thinking.
    let yaw = Math.sin(t * 0.43) * 0.022 + Math.sin(t * 0.17) * 0.012;
    let pitch = Math.sin(t * 0.61) * 0.01;
    let roll = Math.sin(t * 0.29) * 0.008;
    if (state === 'listening') { roll += 0.025; pitch += 0.012; yaw *= 0.5; }
    if (state === 'thinking') { yaw += 0.03; pitch -= 0.012; }
    if (state === 'speaking') { pitch += Math.sin(t * 3.0) * 0.008; }
    pivot.rotation.y += (yaw - pivot.rotation.y) * 0.06;
    pivot.rotation.x += (pitch - pivot.rotation.x) * 0.06;
    pivot.rotation.z += (roll - pivot.rotation.z) * 0.05;
    const breath = Math.sin(t * 1.45);
    pivot.position.y = breath * 0.0018;
    pivot.scale.setScalar(1 + breath * 0.0012);

    // Mouth: real audio level, else the words being spoken, else a speech-like rhythm.
    let target = 0;
    wordEnv *= Math.pow(0.02, dt);
    if (state === 'speaking') {
      if (level >= 0) target = level;
      else if (t - lastWord < 0.7) target = Math.max(0.08, wordEnv * (0.55 + 0.45 * Math.abs(Math.sin(t * 19))));
      else target = Math.max(0, 0.42 + 0.33 * Math.sin(t * 17) * Math.sin(t * 5.3) + 0.18 * Math.sin(t * 29));
    }
    open += (target - open) * (target > open ? 0.5 : 0.28);
    uniforms.uMouth.value = Math.min(1, open);

    // Blinking every few seconds.
    nextBlink -= dt;
    if (nextBlink <= 0 && blinkT < 0) { blinkT = 0; nextBlink = 2.4 + Math.random() * 3.2; }
    let blink = 0;
    if (blinkT >= 0) {
      blinkT += dt;
      const k = blinkT / 0.17;
      blink = Math.sin(Math.min(1, k) * Math.PI);
      if (k >= 1) blinkT = -1;
    }
    uniforms.uBlink.value = frozenBlink ?? blink;

    renderer.render(scene, camera);
  }

  const onVisibility = () => {
    if (document.hidden) { cancelAnimationFrame(raf); raf = 0; } else if (!raf) { clock.getDelta(); frame(); }
  };
  document.addEventListener('visibilitychange', onVisibility);
  frame();

  return {
    setState(s) { state = s; if (s !== 'speaking') level = -1; },
    setLevel(v) { level = Math.max(0, Math.min(1, v)); },
    useSyntheticMouth() { level = -1; },
    word(chars = 4) { wordEnv = Math.min(1, 0.55 + chars * 0.06); lastWord = clock.elapsedTime; },
    pose({ mouth, blink } = {}) { // fixed pose for previews and screenshots
      if (mouth !== undefined) { state = 'speaking'; level = mouth; }
      if (blink !== undefined) { nextBlink = 1e9; blinkT = -1; uniforms.uBlink.value = blink; frozenBlink = blink; }
    },
    dispose() {
      cancelAnimationFrame(raf);
      ro.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
      plane.geometry.dispose();
      material.dispose();
      photo.dispose();
      depth.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
