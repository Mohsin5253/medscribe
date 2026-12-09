// MedScribe interview avatar: a full 360° 3D model of the clinic's doctor.
//
// The model was generated from the doctor photo (AI-upscaled) by Microsoft TRELLIS (image-to-3D, MIT
// licence), and her mouth, chin and eyes were located on it with MediaPipe (static/model3d/model.json).
// Drag to turn her all the way round; she turns back to face the patient when left alone or speaking.
// Speech opens her jaw (vertices below the lip line move down in a rounded profile; the stretched gap
// between the lips is shaded as the inside of the mouth), and her eyelids close when she blinks.
// Same API as avatar.js / portrait-avatar.js.
import * as THREE from '/static/vendor/three.module.min.js';
import { GLTFLoader } from '/static/vendor/GLTFLoader.js';

const VERTEX_HEAD = /* glsl */ `
  uniform float uMouth;
  uniform vec4 uMouthGeo;   // centre x, lip line y, half width, chin y
  uniform float uMaxDrop;
  uniform float uFrontZ;
  uniform mat4 uCalibVP;    // the front camera the photo was aligned to
  varying vec3 vOrig;
  varying float vShift;
  varying vec4 vCalib;
  varying vec3 vObjNormal;
`;

const VERTEX_BODY = /* glsl */ `
  vOrig = position;
  vCalib = uCalibVP * vec4(position, 1.0);   // undeformed, so the photo moves with the jaw
  vObjNormal = normal;
  {
    float dx = (position.x - uMouthGeo.x) / (uMouthGeo.z * 1.05);
    float across = pow(max(0.0, 1.0 - dx * dx), 0.85);                 // rounded: deepest in the middle
    float jawWide = 1.0 - smoothstep(uMouthGeo.z * 1.1, uMouthGeo.z * 3.2, abs(position.x - uMouthGeo.x));
    float towardsChin = smoothstep(uMouthGeo.y - 0.012, uMouthGeo.y - 0.035, position.y);
    float profile = mix(across, max(across, jawWide * 0.3), towardsChin);
    float below = smoothstep(uMouthGeo.y + 0.0015, uMouthGeo.y - 0.0015, position.y);
    float aboveChin = smoothstep(uMouthGeo.w - 0.03, uMouthGeo.w + 0.004, position.y);
    float front = smoothstep(uFrontZ - 0.03, uFrontZ, position.z);
    vShift = uMouth * uMaxDrop * below * aboveChin * front * profile;
    transformed.y -= vShift;
    transformed.z -= vShift * 0.12;                                     // the jaw swings slightly back
  }
`;

const FRAGMENT_HEAD = /* glsl */ `
  uniform float uMouth;
  uniform float uBlink;
  uniform vec4 uEyeL;       // centre x, centre y, half width, half height
  uniform vec4 uEyeR;
  uniform vec3 uSkin;
  uniform float uMaxDrop;
  uniform float uFrontZ;
  uniform sampler2D uPhoto;
  uniform sampler2D uPhotoDepth;   // where the doctor is in the photo (near = bright)
  uniform float uChinY;
  uniform vec3 uAffU;       // render pixel -> photo u
  uniform vec3 uAffV;       // render pixel -> photo v (down)
  uniform float uCalibSize;
  varying vec3 vOrig;
  varying float vShift;
  varying vec4 vCalib;
  varying vec3 vObjNormal;

  float lid(vec3 p, vec4 e) {
    vec2 q = (p.xy - e.xy) / vec2(e.z * 1.5, e.w * 2.6);
    return (1.0 - smoothstep(0.55, 1.0, length(q))) * smoothstep(uFrontZ - 0.02, uFrontZ, p.z);
  }
`;

const FRAGMENT_BODY = /* glsl */ `
  vec3 lidSkin = uSkin;
  // The real photo, projected onto the front of the model (like a projector on a statue): the face and
  // front look exactly like the doctor; the sides and back keep the generated texture.
  {
    vec2 ndc = vCalib.xy / vCalib.w;
    vec2 px = vec2((ndc.x + 1.0) * 0.5, (1.0 - ndc.y) * 0.5) * uCalibSize;
    vec2 uv = vec2(dot(uAffU, vec3(px, 1.0)), dot(uAffV, vec3(px, 1.0)));
    float inside = step(0.0, uv.x) * step(uv.x, 1.0) * step(0.0, uv.y) * step(uv.y, 1.0);
    float facing = smoothstep(0.35, 0.75, normalize(vObjNormal).z);
    // Only where the photo shows her (not the room behind her), and only the head and neck, where the
    // photo lines up best with the model; the coat keeps the model's own texture.
    float person = smoothstep(0.5, 0.62, texture2D(uPhotoDepth, vec2(uv.x, 1.0 - uv.y)).r);
    float headNeck = smoothstep(uChinY - 0.1, uChinY - 0.05, vOrig.y);
    vec3 photo = texture2D(uPhoto, vec2(uv.x, 1.0 - uv.y)).rgb;
    float fromPhoto = facing * inside * person * headNeck;
    // The generator invented a pale streak in the hair it could not see: grey/white pixels on the head,
    // outside the photo's coverage, become her dark hair. Skin is saturated, so it is never touched.
    vec3 c = diffuseColor.rgb;
    float lum = dot(c, vec3(0.299, 0.587, 0.114));
    // The pale streak runs from the crown down behind the ear to the nape, so the zone reaches down to the
    // jaw line, but never the face (eyes, brows and lashes are in front of the temples).
    float headZone = smoothstep(uChinY - 0.05, uChinY + 0.01, vOrig.y) * (1.0 - smoothstep(uFrontZ - 0.09, uFrontZ - 0.05, vOrig.z) * (1.0 - smoothstep(uEyeL.y + 0.05, uEyeL.y + 0.09, vOrig.y)));
    float skinLike = smoothstep(0.025, 0.07, c.r - c.b);               // skin (and ears) are clearly warm
    float streak = headZone * (1.0 - fromPhoto) * (1.0 - skinLike) * smoothstep(0.02, 0.10, lum);
    // Not flat black: a warm dark brown that keeps the texture's own strands and highlights, so the side
    // and back of her head read as hair and not as a cap.
    float strand = smoothstep(0.0, 0.7, lum);
    vec3 hair = vec3(0.045, 0.030, 0.024) + vec3(0.17, 0.115, 0.09) * strand * strand;
    // The rest of the hair is a cold blue-black in the generated texture: warm it towards natural dark brown.
    float hairMask = headZone * (1.0 - fromPhoto) * (1.0 - skinLike);
    vec3 warmed = c * vec3(1.35, 1.1, 0.9) + vec3(0.014, 0.008, 0.004);
    diffuseColor.rgb = mix(mix(c, warmed, hairMask), hair, streak);
    diffuseColor.rgb = mix(diffuseColor.rgb, photo, fromPhoto);
    // Her own skin tone just above the eye, so a closed eyelid matches the light on her face.
    lidSkin = mix(uSkin, texture2D(uPhoto, vec2(uv.x, 1.0 - (uv.y - 0.016))).rgb, fromPhoto);
  }
  // Inside of the mouth: where a triangle is being stretched by the jaw (shift changes much faster than
  // the original height), the surface is the opening between the lips.
  {
    float stretch = fwidth(vShift) / max(fwidth(vOrig.y), 1e-5);
    float gap = smoothstep(0.25, 0.7, stretch) * step(0.0005, uMouth);
    vec3 cavity = mix(vec3(0.06, 0.012, 0.015), vec3(0.16, 0.03, 0.035), smoothstep(0.0, 0.5, vShift / 0.02));
    // The top of the opening shows her upper teeth; how far down the opening this pixel is = shift / full drop.
    float depth = clamp(vShift / max(uMouth * uMaxDrop, 1e-5), 0.0, 1.0);
    float teeth = (1.0 - smoothstep(0.28, 0.45, depth)) * smoothstep(0.12, 0.3, uMouth);
    vec3 inside = mix(cavity, vec3(0.74, 0.70, 0.64), teeth * 0.85);
    diffuseColor.rgb = mix(diffuseColor.rgb, inside, gap * 0.92);
  }
  // Eyelids: skin over the eye while blinking, with a lash line when closed.
  {
    float l = max(lid(vOrig, uEyeL), lid(vOrig, uEyeR));
    float cover = l * smoothstep(0.05, 0.6, uBlink);
    diffuseColor.rgb = mix(diffuseColor.rgb, lidSkin * 0.96, cover);
    vec4 e = vOrig.x < (uEyeL.x + uEyeR.x) * 0.5 ? uEyeL : uEyeR;
    vec2 q = (vOrig.xy - e.xy) / vec2(e.z, e.w);
    float lash = (1.0 - smoothstep(0.0, 0.3, abs(q.y + 0.1 + 0.3 * q.x * q.x))) * (1.0 - smoothstep(0.85, 1.15, abs(q.x)));
    diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.05, 0.035, 0.03), lash * l * smoothstep(0.6, 0.95, uBlink));
  }
`;

function smoothNormals(geometry) {
  geometry.computeVertexNormals();
  const pos = geometry.attributes.position, nrm = geometry.attributes.normal;
  const key = (i) => `${Math.round(pos.getX(i) * 1e4)},${Math.round(pos.getY(i) * 1e4)},${Math.round(pos.getZ(i) * 1e4)}`;
  const sums = new Map();
  for (let i = 0; i < pos.count; i++) {
    const k = key(i);
    const s = sums.get(k) || [0, 0, 0];
    s[0] += nrm.getX(i); s[1] += nrm.getY(i); s[2] += nrm.getZ(i);
    sums.set(k, s);
  }
  for (let i = 0; i < pos.count; i++) {
    const [x, y, z] = sums.get(key(i));
    const len = Math.hypot(x, y, z) || 1;
    nrm.setXYZ(i, x / len, y / len, z / len);
  }
  nrm.needsUpdate = true;
}

export async function createAvatar(container, base = '/static/model3d/') {
  const meta = await (await fetch(`${base}model.json`)).json();
  const [gltf, photo, photoDepth] = await Promise.all([
    new GLTFLoader().loadAsync(base + meta.model),
    new THREE.TextureLoader().loadAsync(base + meta.photo),
    new THREE.TextureLoader().loadAsync(base + meta.photo_depth),
  ]);
  photo.colorSpace = THREE.SRGBColorSpace;
  photo.anisotropy = 4;
  // The camera the photo was aligned to (same as the calibration render that located her face).
  const cal = meta.calibration;
  const bmin = new THREE.Vector3(...meta.bounds.min), bmax = new THREE.Vector3(...meta.bounds.max);
  const bc = bmin.clone().add(bmax).multiplyScalar(0.5);
  const calCam = new THREE.PerspectiveCamera(cal.fov, 1, 0.01, 10);
  calCam.position.set(bc.x, bc.y + cal.lift, bc.z + cal.distance);
  calCam.lookAt(bc.x, bc.y + cal.lift, bc.z);
  calCam.updateMatrixWorld();
  const calibVP = new THREE.Matrix4().multiplyMatrices(calCam.projectionMatrix, calCam.matrixWorldInverse);

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.domElement.style.touchAction = 'none';
  container.append(renderer.domElement);
  // A GPU that cannot compile the face shader would otherwise draw nothing at all: report it so the caller
  // can fall back to the flat portrait instead of showing an empty box.
  let shaderFailed = false;
  renderer.debug.onShaderError = () => { shaderFailed = true; };
  // Phones drop the GL context when the tab is in the background; allow it to come back.
  renderer.domElement.addEventListener('webglcontextlost', (e) => e.preventDefault());

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(24, 1, 0.01, 20);
  // The texture already carries the photo's lighting, so the lights only add gentle shape when she turns.
  scene.add(new THREE.HemisphereLight(0xffffff, 0xd9e2e4, 2.1));
  const key = new THREE.DirectionalLight(0xffffff, 0.9);
  key.position.set(0.6, 1.2, 1.5);
  scene.add(key);

  const m = meta.mouth;
  const uniforms = {
    uMouth: { value: 0 }, uBlink: { value: 0 },
    uMouthGeo: { value: new THREE.Vector4(m.center[0], m.lip_y, m.half_width, m.chin_y) },
    uMaxDrop: { value: m.half_width * 0.32 },
    uFrontZ: { value: m.center[2] - 0.04 },
    uEyeL: { value: new THREE.Vector4(meta.left_eye.center[0], meta.left_eye.center[1], meta.left_eye.half_width, meta.left_eye.half_height) },
    uEyeR: { value: new THREE.Vector4(meta.right_eye.center[0], meta.right_eye.center[1], meta.right_eye.half_width, meta.right_eye.half_height) },
    uSkin: { value: new THREE.Color().setRGB(meta.skin[0], meta.skin[1], meta.skin[2], THREE.SRGBColorSpace) },
    uPhoto: { value: photo }, uPhotoDepth: { value: photoDepth }, uChinY: { value: m.chin_y }, uCalibVP: { value: calibVP }, uCalibSize: { value: cal.size },
    uAffU: { value: new THREE.Vector3(...meta.photo_affine[0]) },
    uAffV: { value: new THREE.Vector3(...meta.photo_affine[1]) },
  };

  const model = gltf.scene;
  model.traverse((o) => {
    if (!o.isMesh) return;
    // The generated mesh has no normals, and its vertices are split wherever the texture layout is cut;
    // normals computed on that would leave faint lines at every cut. Average them across shared positions.
    if (!o.geometry.attributes.normal) smoothNormals(o.geometry);
    const map = o.material.map;
    if (map) { map.colorSpace = THREE.SRGBColorSpace; map.anisotropy = 4; }
    const mat = new THREE.MeshStandardMaterial({ map, roughness: 0.9, metalness: 0 });
    mat.onBeforeCompile = (shader) => {
      Object.assign(shader.uniforms, uniforms);
      shader.vertexShader = shader.vertexShader
        .replace('#include <common>', `#include <common>\n${VERTEX_HEAD}`)
        .replace('#include <begin_vertex>', `#include <begin_vertex>\n${VERTEX_BODY}`);
      shader.fragmentShader = shader.fragmentShader
        .replace('#include <common>', `#include <common>\n${FRAGMENT_HEAD}`)
        .replace('#include <map_fragment>', `#include <map_fragment>\n${FRAGMENT_BODY}`);
    };
    o.material = mat;
  });

  // Turn around a vertical axis through the middle of the body; frame head and shoulders.
  const turn = new THREE.Group();
  const box = new THREE.Box3().setFromObject(model);
  const centre = box.getCenter(new THREE.Vector3());
  model.position.set(-centre.x, 0, -centre.z);
  turn.add(model);
  scene.add(turn);
  const focusY = (meta.nose_tip[1] + m.chin_y) / 2 - 0.06;

  function resize() {
    const w = container.clientWidth || 1, h = container.clientHeight || 1;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    // A wide, short box (a phone, where the doctor sits above the form) needs more height in view so the top
    // of her head (y about 0.5, and nearer the camera than the centre line) is not cut off. It used to be a
    // tighter 0.66 here.
    const visibleH = w / h < 0.85 ? 0.78 : 0.82;
    const dist = visibleH / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    camera.position.set(0, focusY + 0.03, dist);
    camera.lookAt(0, focusY, 0);
    camera.updateProjectionMatrix();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(container);
  resize();

  // ---- drag to turn her round (360°), tilt a little; she turns back to the patient when let go
  let dragYaw = 0, dragPitch = 0, dragging = false, lastX = 0, lastY = 0, lastTouch = -10;
  const el = renderer.domElement;
  el.style.cursor = 'grab';
  el.addEventListener('pointerdown', (e) => { dragging = true; lastX = e.clientX; lastY = e.clientY; el.setPointerCapture(e.pointerId); el.style.cursor = 'grabbing'; });
  el.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    dragYaw += (e.clientX - lastX) * 0.012;
    dragPitch = Math.max(-0.35, Math.min(0.35, dragPitch + (e.clientY - lastY) * 0.006));
    lastX = e.clientX; lastY = e.clientY; lastTouch = clock.elapsedTime;
  });
  const release = () => { dragging = false; el.style.cursor = 'grab'; lastTouch = clock.elapsedTime; };
  el.addEventListener('pointerup', release);
  el.addEventListener('pointercancel', release);

  let state = 'idle';
  let level = -1;
  let open = 0;
  let wordEnv = 0;
  let lastWord = -10;
  let nextBlink = 1.5;
  let blinkT = -1;
  let frozenBlink = null;
  let raf = 0;
  const clock = new THREE.Clock();

  function frame() {
    raf = requestAnimationFrame(frame);
    const dt = Math.min(clock.getDelta(), 0.05);
    const t = clock.elapsedTime;

    // Back to facing the patient after 3 s alone, or straight away when she starts to speak.
    const settle = !dragging && (t - lastTouch > 3 || state === 'speaking');
    if (settle) {
      const nearest = Math.round(dragYaw / (Math.PI * 2)) * Math.PI * 2; // the shortest way round
      dragYaw += (nearest - dragYaw) * Math.min(1, dt * 2.2);
      dragPitch += (0 - dragPitch) * Math.min(1, dt * 2.2);
    }
    let yaw = Math.sin(t * 0.43) * 0.04 + Math.sin(t * 0.17) * 0.025;
    let pitch = Math.sin(t * 0.61) * 0.012;
    let roll = Math.sin(t * 0.29) * 0.01;
    if (state === 'listening') { roll += 0.035; pitch += 0.02; yaw *= 0.5; }
    if (state === 'thinking') { yaw += 0.08; pitch -= 0.02; }
    if (state === 'speaking') pitch += Math.sin(t * 3.0) * 0.012;
    turn.rotation.y += (dragYaw + yaw - turn.rotation.y) * (dragging ? 0.35 : 0.08);
    turn.rotation.x += (dragPitch + pitch - turn.rotation.x) * (dragging ? 0.35 : 0.08);
    turn.rotation.z += (roll - turn.rotation.z) * 0.06;
    const breath = Math.sin(t * 1.45);
    turn.position.y = breath * 0.002;
    turn.scale.set(1 + breath * 0.0015, 1 + breath * 0.0025, 1 + breath * 0.0015);

    let target = 0;
    wordEnv *= Math.pow(0.02, dt);
    if (state === 'speaking') {
      if (level >= 0) target = level;
      else if (t - lastWord < 0.7) target = Math.max(0.08, wordEnv * (0.55 + 0.45 * Math.abs(Math.sin(t * 19))));
      else target = Math.max(0, 0.42 + 0.33 * Math.sin(t * 17) * Math.sin(t * 5.3) + 0.18 * Math.sin(t * 29));
    }
    open += (target - open) * (target > open ? 0.5 : 0.28);
    uniforms.uMouth.value = Math.min(1, open);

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
  await renderer.compileAsync(scene, camera);
  if (shaderFailed) {
    ro.disconnect();
    document.removeEventListener('visibilitychange', onVisibility);
    renderer.dispose();
    renderer.domElement.remove();
    throw new Error('the 3D face shader did not compile on this GPU');
  }
  frame();

  return {
    setState(s) { state = s; if (s !== 'speaking') level = -1; },
    setLevel(v) { level = Math.max(0, Math.min(1, v)); },
    useSyntheticMouth() { level = -1; },
    word(chars = 4) { wordEnv = Math.min(1, 0.55 + chars * 0.06); lastWord = clock.elapsedTime; },
    pose({ mouth, blink, yaw } = {}) { // fixed pose for previews and screenshots
      if (mouth !== undefined) { state = 'speaking'; level = mouth; }
      if (blink !== undefined) { nextBlink = 1e9; blinkT = -1; frozenBlink = blink; }
      if (yaw !== undefined) { dragYaw = yaw; lastTouch = 1e9; dragging = true; }
    },
    dispose() {
      cancelAnimationFrame(raf);
      ro.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
      model.traverse((o) => { if (o.isMesh) { o.geometry.dispose(); o.material.map?.dispose(); o.material.dispose(); } });
      photo.dispose();
      photoDepth.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
