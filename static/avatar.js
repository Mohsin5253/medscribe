// MedScribe interview avatar: a stylised female 3D doctor built from three.js primitives (no model files to
// license or download). It breathes, blinks, looks around, tilts its head while listening, and moves
// its lips with speech: driven by the real audio level when the server voice plays, or by a speech-like
// rhythm when the browser voice speaks.
import * as THREE from '/static/vendor/three.module.min.js';

const COLORS = {
  skin: 0xcf9a78, skinShade: 0xbd8463, hair: 0x1b1412, coat: 0xf5f7f8, scrubs: 0x0f766e,
  eyeWhite: 0xfbfbfb, iris: 0x3a2618, pupil: 0x0a0a0a, lip: 0xb5555d, mouth: 0x3d1714, teeth: 0xf3efe9,
  brow: 0x231b17, steth: 0x2a2f34, metal: 0xc9ced3, badge: 0xffffff, gold: 0xd4a640, lash: 0x120d0b,
};

const std = (color, rough = 0.65, metal = 0) => new THREE.MeshStandardMaterial({ color, roughness: rough, metalness: metal });

function mesh(geometry, material, { pos, scale, rot } = {}) {
  const m = new THREE.Mesh(geometry, material);
  if (pos) m.position.set(...pos);
  if (scale) m.scale.set(...scale);
  if (rot) m.rotation.set(...rot);
  return m;
}

function badgeTexture() {
  const c = document.createElement('canvas');
  c.width = 256; c.height = 96;
  const g = c.getContext('2d');
  g.fillStyle = '#ffffff'; g.fillRect(0, 0, 256, 96);
  g.fillStyle = '#0f766e'; g.fillRect(0, 0, 256, 26);
  g.fillStyle = '#ffffff'; g.font = 'bold 18px system-ui, sans-serif'; g.fillText('✚ MedScribe', 12, 19);
  g.fillStyle = '#17212b'; g.font = 'bold 26px system-ui, sans-serif'; g.fillText('AI Assistant', 12, 62);
  g.fillStyle = '#5f6b76'; g.font = '16px system-ui, sans-serif'; g.fillText('Patient intake', 12, 85);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

function buildDoctor() {
  const root = new THREE.Group();
  const m = {
    skin: std(COLORS.skin, 0.55), skinShade: std(COLORS.skinShade, 0.6), hair: std(COLORS.hair, 0.85),
    coat: std(COLORS.coat, 0.75), scrubs: std(COLORS.scrubs, 0.7), eyeWhite: std(COLORS.eyeWhite, 0.25),
    iris: std(COLORS.iris, 0.3), pupil: std(COLORS.pupil, 0.2), lip: std(COLORS.lip, 0.5),
    mouth: std(COLORS.mouth, 0.9), teeth: std(COLORS.teeth, 0.35), brow: std(COLORS.brow, 0.9),
    steth: std(COLORS.steth, 0.45), metal: std(COLORS.metal, 0.25, 0.85),
    gold: std(COLORS.gold, 0.3, 0.9), lash: std(COLORS.lash, 0.8),
  };

  // ---- body: white coat over teal scrubs (an elliptical, slightly tapered torso with rounded shoulders)
  const body = new THREE.Group();
  root.add(body);
  const FRONT = 0.168; // z of the chest surface
  body.add(mesh(new THREE.CylinderGeometry(0.265, 0.235, 0.78, 40), m.coat, { pos: [0, 0.86, 0], scale: [1, 1, 0.6] }));
  body.add(mesh(new THREE.SphereGeometry(0.265, 40, 20), m.coat, { pos: [0, 1.25, 0], scale: [1, 0.3, 0.6] }));
  for (const side of [-1, 1]) {
    body.add(mesh(new THREE.SphereGeometry(0.095, 24, 24), m.coat, { pos: [side * 0.265, 1.2, 0], scale: [1, 1, 0.85] }));
    body.add(mesh(new THREE.CapsuleGeometry(0.08, 0.5, 6, 20), m.coat, { pos: [side * 0.3, 0.9, 0], rot: [0, 0, side * 0.07] }));
  }
  // V-neck of the scrubs between the lapels, with skin at the collar
  const v = new THREE.Shape();
  v.moveTo(-0.1, 0.0); v.lineTo(0.1, 0.0); v.lineTo(0, -0.21); v.closePath();
  body.add(mesh(new THREE.ShapeGeometry(v), m.scrubs, { pos: [0, 1.27, FRONT + 0.004], rot: [-0.25, 0, 0] }));
  const vSkin = new THREE.Shape();
  vSkin.moveTo(-0.055, 0.0); vSkin.lineTo(0.055, 0.0); vSkin.lineTo(0, -0.09); vSkin.closePath();
  body.add(mesh(new THREE.ShapeGeometry(vSkin), m.skin, { pos: [0, 1.272, FRONT + 0.008], rot: [-0.25, 0, 0] }));
  for (const side of [-1, 1]) { // lapels
    body.add(mesh(new THREE.BoxGeometry(0.055, 0.25, 0.014), m.coat,
      { pos: [side * 0.082, 1.16, FRONT + 0.006], rot: [-0.12, 0, side * 0.38] }));
  }
  // name badge and a pen in the breast pocket
  body.add(mesh(new THREE.PlaneGeometry(0.14, 0.052), new THREE.MeshStandardMaterial({ map: badgeTexture(), roughness: 0.5 }),
    { pos: [-0.165, 0.95, 0.134], rot: [-0.02, -0.4, 0] }));
  body.add(mesh(new THREE.CylinderGeometry(0.006, 0.006, 0.07, 8), m.scrubs, { pos: [0.17, 1.05, FRONT + 0.004] }));

  // stethoscope draped around the neck
  const tube = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.12, 0.98, FRONT + 0.012), new THREE.Vector3(-0.14, 1.17, FRONT), new THREE.Vector3(-0.1, 1.31, 0.06),
    new THREE.Vector3(0, 1.35, -0.06), new THREE.Vector3(0.1, 1.31, 0.06), new THREE.Vector3(0.14, 1.17, FRONT),
    new THREE.Vector3(0.11, 0.99, FRONT + 0.012),
  ]);
  body.add(new THREE.Mesh(new THREE.TubeGeometry(tube, 64, 0.01, 8, false), m.steth));
  body.add(mesh(new THREE.CylinderGeometry(0.03, 0.03, 0.016, 24), m.metal, { pos: [0.11, 0.965, FRONT + 0.016], rot: [Math.PI / 2, 0, 0] }));
  body.add(mesh(new THREE.TorusGeometry(0.03, 0.005, 8, 24), m.steth, { pos: [0.11, 0.965, FRONT + 0.025] }));
  body.add(mesh(new THREE.SphereGeometry(0.013, 12, 12), m.metal, { pos: [-0.12, 0.975, FRONT + 0.014] }));

  // neck
  body.add(mesh(new THREE.CylinderGeometry(0.052, 0.062, 0.2, 24), m.skin, { pos: [0, 1.35, 0.0] }));

  // ---- head (pivots at the neck so nods look natural)
  const head = new THREE.Group();
  head.position.set(0, 1.42, 0.0);
  root.add(head);
  const face = new THREE.Group();
  face.position.set(0, 0.13, 0.0);
  head.add(face);
  face.add(mesh(new THREE.SphereGeometry(0.162, 48, 48), m.skin, { scale: [0.89, 1.1, 0.98] }));
  face.add(mesh(new THREE.SphereGeometry(0.1, 32, 32), m.skin, { pos: [0, -0.072, 0.025], scale: [0.86, 0.8, 0.9] })); // softer jaw
  for (const side of [-1, 1]) {
    face.add(mesh(new THREE.SphereGeometry(0.035, 16, 16), m.skinShade, { pos: [side * 0.152, 0.0, -0.005], scale: [0.45, 0.85, 0.6] }));
  }
  // hair: a cap with a centre parting, long hair falling behind the shoulders, and side locks framing the face
  face.add(mesh(new THREE.SphereGeometry(0.17, 48, 24, 0, Math.PI * 2, 0, Math.PI * 0.52), m.hair,
    { pos: [0, 0.03, -0.01], scale: [0.95, 1.1, 1.04], rot: [-0.3, 0, 0] }));
  face.add(mesh(new THREE.CapsuleGeometry(0.145, 0.3, 8, 24), m.hair, { pos: [0, -0.1, -0.07], scale: [1.12, 1, 0.7] }));
  for (const side of [-1, 1]) {
    face.add(mesh(new THREE.CapsuleGeometry(0.045, 0.26, 6, 16), m.hair,
      { pos: [side * 0.138, -0.07, 0.02], scale: [0.75, 1, 0.9], rot: [0.05, 0, side * -0.08] }));
    // soft swept fringe on each side of the parting
    face.add(mesh(new THREE.SphereGeometry(0.09, 32, 16), m.hair,
      { pos: [side * 0.06, 0.112, 0.075], scale: [1.05, 0.32, 0.6], rot: [0.4, 0, side * -0.35] }));
    // small gold earrings
    face.add(mesh(new THREE.SphereGeometry(0.008, 12, 12), m.gold, { pos: [side * 0.146, -0.03, 0.0] }));
  }

  // eyes
  const eyes = new THREE.Group();
  eyes.position.set(0, 0.018, 0.14);
  face.add(eyes);
  const pupils = [];
  for (const side of [-1, 1]) {
    const eye = new THREE.Group();
    eye.position.set(side * 0.055, 0, 0);
    eye.add(mesh(new THREE.SphereGeometry(0.025, 24, 24), m.eyeWhite, { scale: [1.12, 0.82, 0.75] }));
    const iris = new THREE.Group();
    iris.add(mesh(new THREE.SphereGeometry(0.0125, 20, 20), m.iris, { pos: [0, 0, 0.0165], scale: [1, 1, 0.35] }));
    iris.add(mesh(new THREE.SphereGeometry(0.0062, 16, 16), m.pupil, { pos: [0, 0, 0.0195], scale: [1, 1, 0.3] }));
    iris.add(mesh(new THREE.SphereGeometry(0.0024, 8, 8), new THREE.MeshBasicMaterial({ color: 0xffffff }), { pos: [0.0035, 0.0038, 0.0215] }));
    eye.add(iris);
    pupils.push(iris);
    eyes.add(eye);
  }
  // eyelids (skin shells that close over the eyes when blinking)
  const lids = [];
  for (const side of [-1, 1]) {
    const lid = mesh(new THREE.SphereGeometry(0.029, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), m.skin,
      { pos: [side * 0.055, 0.0, 0.0], scale: [1.14, 0.88, 0.8] });
    lid.rotation.x = -1.35; // open
    eyes.add(lid);
    lids.push(lid);
  }
  // lash lines along the top of each eye
  for (const side of [-1, 1]) {
    eyes.add(mesh(new THREE.TorusGeometry(0.026, 0.0028, 6, 24, Math.PI * 0.8), m.lash,
      { pos: [side * 0.055, 0.002, 0.012], scale: [1.12, 0.8, 1], rot: [0, 0, Math.PI * 0.1] }));
  }
  // eyebrows
  const brows = [];
  for (const side of [-1, 1]) {
    const b = mesh(new THREE.CapsuleGeometry(0.0042, 0.042, 4, 8), m.brow,
      { pos: [side * 0.056, 0.064, 0.15], rot: [0, 0, Math.PI / 2 - side * 0.16] }); // inner ends higher: friendly
    face.add(b);
    brows.push(b);
  }
  // nose
  face.add(mesh(new THREE.SphereGeometry(0.022, 20, 20), m.skinShade, { pos: [0, -0.025, 0.158], scale: [0.85, 1.1, 1] }));
  face.add(mesh(new THREE.ConeGeometry(0.016, 0.05, 16), m.skin, { pos: [0, 0.0, 0.153], rot: [-0.35, 0, 0] }));

  // mouth: dark opening + teeth + lip ring; "open" scales them
  const mouth = new THREE.Group();
  mouth.position.set(0, -0.083, 0.142);
  face.add(mouth);
  const inside = mesh(new THREE.SphereGeometry(0.026, 24, 16), m.mouth, { scale: [1.25, 0.12, 0.35] });
  const teeth = mesh(new THREE.BoxGeometry(0.036, 0.008, 0.006), m.teeth, { pos: [0, 0.006, 0.006] });
  const lips = mesh(new THREE.TorusGeometry(0.026, 0.0088, 10, 32), m.lip, { scale: [1.15, 0.34, 0.6] });
  mouth.add(inside, teeth, lips);

  return { root, head, eyes, pupils, lids, brows, mouth, inside, teeth, lips, body };
}

export function createAvatar(container) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  container.append(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 20);
  camera.position.set(0, 1.5, 1.95);
  camera.lookAt(0, 1.36, 0);

  scene.add(new THREE.HemisphereLight(0xffffff, 0xb9c4c9, 1.15));
  const key = new THREE.DirectionalLight(0xffffff, 1.6);
  key.position.set(1.2, 2.4, 2.2);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xdff3f0, 0.55);
  fill.position.set(-1.8, 1.2, 1.5);
  scene.add(fill);
  const rim = new THREE.DirectionalLight(0xffffff, 0.7);
  rim.position.set(-0.5, 2.2, -2);
  scene.add(rim);

  const doc = buildDoctor();
  scene.add(doc.root);

  let state = 'idle'; // idle | speaking | listening | thinking
  let level = -1; // external mouth level 0..1 (server voice), or -1 for a synthetic speech rhythm
  let open = 0;
  let wordEnv = 0; // envelope from the last spoken word (browser voice word boundaries)
  let lastWord = -10;
  let nextBlink = 1.5;
  let blinkT = -1;
  let raf = 0;
  const clock = new THREE.Clock();

  function resize() {
    const w = container.clientWidth || 1, h = container.clientHeight || 1;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    // Frame head and shoulders on tall screens, a little more body on wide ones.
    camera.fov = w / h < 0.8 ? 36 : 30;
    camera.updateProjectionMatrix();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(container);
  resize();

  function frame() {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(clock.getDelta(), 0.05);
    const t = clock.elapsedTime;

    // breathing and idle sway
    const breath = Math.sin(t * 1.5);
    doc.body.scale.set(1 + breath * 0.004, 1 + breath * 0.006, 1 + breath * 0.004);
    doc.head.position.y = 1.42 + breath * 0.003;
    let yaw = Math.sin(t * 0.45) * 0.07 + Math.sin(t * 0.17) * 0.04;
    let pitch = Math.sin(t * 0.6) * 0.025;
    let roll = Math.sin(t * 0.33) * 0.02;
    let lookX = Math.sin(t * 0.37) * 0.002, lookY = 0;
    let browLift = 0;

    if (state === 'listening') { roll += 0.09; pitch += 0.04; yaw *= 0.4; browLift = 0.004; }
    if (state === 'thinking') { yaw += 0.12; pitch -= 0.06; lookX = 0.006; lookY = 0.006; browLift = 0.007; }
    if (state === 'speaking') { pitch += Math.sin(t * 3.1) * 0.025; yaw += Math.sin(t * 1.3) * 0.04; browLift = 0.003 + Math.max(0, Math.sin(t * 2.3)) * 0.004; }

    const h = doc.head.rotation;
    h.y += (yaw - h.y) * 0.08;
    h.x += (pitch - h.x) * 0.08;
    h.z += (roll - h.z) * 0.06;
    for (const p of doc.pupils) { p.position.x += (lookX - p.position.x) * 0.1; p.position.y += (lookY - p.position.y) * 0.1; }
    doc.brows.forEach((b) => { b.position.y += (0.064 + browLift - b.position.y) * 0.15; });

    // mouth
    let target = 0;
    wordEnv *= Math.pow(0.02, dt); // each word's mouth movement fades over about a quarter second
    if (state === 'speaking') {
      if (level >= 0) target = level; // real audio level
      else if (t - lastWord < 0.7) {
        // Driven by the words actually being spoken: open on each word, with syllable-like flutter.
        target = Math.max(0.08, wordEnv * (0.55 + 0.45 * Math.abs(Math.sin(t * 19))));
      } else {
        target = Math.max(0, 0.45 + 0.35 * Math.sin(t * 17) * Math.sin(t * 5.3) + 0.2 * Math.sin(t * 29));
      }
    }
    open += (target - open) * (target > open ? 0.5 : 0.25);
    doc.inside.scale.y = 0.12 + open * 0.75;
    doc.lips.scale.y = 0.3 + open * 0.75;
    doc.teeth.visible = open > 0.15;
    doc.mouth.position.y = -0.083 - open * 0.006;

    // blinking
    nextBlink -= dt;
    if (nextBlink <= 0 && blinkT < 0) { blinkT = 0; nextBlink = 2 + Math.random() * 3.5; }
    let lid = -1.35; // open
    if (blinkT >= 0) {
      blinkT += dt;
      const k = blinkT / 0.16;
      lid = -1.35 + 1.25 * Math.sin(Math.min(1, k) * Math.PI);
      if (k >= 1) blinkT = -1;
    }
    for (const l of doc.lids) l.rotation.x = lid;

    renderer.render(scene, camera);
  }

  const onVisibility = () => {
    if (document.hidden) { cancelAnimationFrame(raf); raf = 0; } else if (!raf) { clock.getDelta(); frame(); }
  };
  document.addEventListener('visibilitychange', onVisibility);
  frame();

  return {
    setState(s) { state = s; if (s !== 'speaking') level = -1; },
    setLevel(v) { level = Math.max(0, Math.min(1, v)); }, // real audio level while speaking
    useSyntheticMouth() { level = -1; },
    word(chars = 4) { wordEnv = Math.min(1, 0.55 + chars * 0.06); lastWord = clock.elapsedTime; }, // a spoken word
    dispose() {
      cancelAnimationFrame(raf);
      ro.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
