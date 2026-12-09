import * as THREE from '/static/vendor/three.module.min.js';
import { GLTFLoader } from '/static/vendor/GLTFLoader.js';

function disposeModel(model) {
  const geometries = new Set();
  const materials = new Set();
  const textures = new Set();
  const skeletons = new Set();
  model.traverse((part) => {
    if (!part.isMesh) return;
    geometries.add(part.geometry);
    materials.add(part.material);
    if (part.skeleton) skeletons.add(part.skeleton);
    for (const value of Object.values(part.material)) {
      if (value?.isTexture) textures.add(value);
    }
  });
  textures.forEach((texture) => {
    texture.image?.close?.();
    texture.dispose();
  });
  materials.forEach((material) => material.dispose());
  geometries.forEach((geometry) => geometry.dispose());
  skeletons.forEach((skeleton) => skeleton.dispose());
}

function bindExpression(model, name) {
  const bindings = [];
  model.traverse((part) => {
    const index = part.morphTargetDictionary?.[name];
    if (index !== undefined) bindings.push([part.morphTargetInfluences, index]);
  });
  if (!bindings.length) throw new Error(`Missing clinician expression: ${name}`);
  return (value) => {
    for (const [weights, index] of bindings) weights[index] = value;
  };
}

export async function createAvatar(container) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
  let model;
  let expression;
  try {
    ({ scene: model } = await new GLTFLoader().loadAsync('/static/clinician/clinician.glb'));
    const names = ['mouthOpen', 'mouthWide', 'mouthRound', 'mouthClosed', 'mouthTeeth', 'blinkLeft', 'blinkRight'];
    expression = Object.fromEntries(names.map((name) => [name, bindExpression(model, name)]));
  } catch (error) {
    if (model) disposeModel(model);
    renderer.dispose();
    throw error;
  }

  const head = model.getObjectByName('head');
  const chest = model.getObjectByName('upperChest');
  model.getObjectByName('leftUpperArm').rotation.z = 1.35;
  model.getObjectByName('rightUpperArm').rotation.z = -1.35;
  model.rotation.y = Math.PI;

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.toneMapping = THREE.NeutralToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.domElement.style.touchAction = 'none';
  renderer.domElement.addEventListener('webglcontextlost', (event) => event.preventDefault());
  container.append(renderer.domElement);
  let shaderFailed = false;
  renderer.debug.onShaderError = () => { shaderFailed = true; };

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(28, 1, 0.05, 10);
  scene.add(new THREE.HemisphereLight(0xfff6ef, 0xadc4cd, 1.6));
  const key = new THREE.DirectionalLight(0xfff6ef, 1.65);
  key.position.set(-1.4, 2.5, 2.2);
  scene.add(key);
  const rim = new THREE.DirectionalLight(0xe1efff, 0.85);
  rim.position.set(1.2, 1.8, -1.5);
  scene.add(rim);

  // Rotate around the shoulders, with the face framed even in a wide mobile panel.
  const turn = new THREE.Group();
  model.position.y = -1.43;
  turn.add(model);
  scene.add(turn);
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  function resize() {
    const width = container.clientWidth || 1;
    const height = container.clientHeight || 1;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    const visibleHeight = Math.max(0.69, 0.42 / camera.aspect);
    const distance = visibleHeight / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));
    camera.position.set(0, 0.025, distance);
    camera.lookAt(0, -0.015, 0);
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
    const animate = !reducedMotion.matches && !dragging;
    const breath = animate ? Math.sin(t * 1.34) : 0;
    let headYaw = animate ? 0.035 * Math.sin(t * 0.54) : 0;
    let headPitch = animate ? 0.014 * Math.sin(t * 0.67) : 0;
    let headRoll = animate ? 0.015 * Math.sin(t * 0.37) : 0;
    if (animate && state === 'listening') {
      headRoll += 0.075;
      headPitch += 0.035;
    }
    if (animate && state === 'thinking') {
      headYaw += 0.085;
      headPitch -= 0.04;
    }
    if (animate && state === 'speaking') headPitch += 0.025 * Math.sin(t * 2.4);
    const followHead = 1 - Math.exp(-dt * 5);
    head.rotation.x += (headPitch - head.rotation.x) * followHead;
    head.rotation.y += (-headYaw - head.rotation.y) * followHead;
    head.rotation.z += (-headRoll - head.rotation.z) * followHead;
    chest.rotation.x = breath * 0.009;

    const followDrag = 1 - Math.exp(-dt * (dragging ? 22 : 7));
    turn.rotation.y += (dragYaw - turn.rotation.y) * followDrag;
    turn.rotation.x += (dragPitch - turn.rotation.x) * followDrag;
    turn.position.y = breath * 0.0018;

    let target = 0;
    wordEnv *= Math.pow(0.02, dt);
    if (state === 'speaking') {
      if (level >= 0) target = level;
      else if (t - lastWord < 0.7) target = Math.max(0.08, wordEnv * (0.55 + 0.45 * Math.abs(Math.sin(t * 19))));
      else target = Math.max(0, 0.42 + 0.33 * Math.sin(t * 17) * Math.sin(t * 5.3) + 0.18 * Math.sin(t * 29));
    }
    target = Math.pow(Math.max(0, target - 0.025) / 0.975, 0.82);
    open += (target - open) * (1 - Math.exp(-dt * (target > open ? 24 : 14)));
    const articulation = 0.5 + 0.5 * Math.sin(t * 10);
    const speech = Math.min(1, open);
    expression.mouthOpen(speech * (0.55 + 0.25 * articulation));
    expression.mouthRound(speech * 0.52 * articulation);
    expression.mouthWide(speech * 0.46 * (1 - articulation));
    const consonant = Math.max(0, Math.sin(t * 16));
    expression.mouthClosed(speech * 0.42 * Math.pow(consonant, 5));
    expression.mouthTeeth(speech * 0.24 * Math.pow(1 - consonant, 3));

    nextBlink -= dt;
    if (nextBlink <= 0 && blinkT < 0) { blinkT = 0; nextBlink = 2.4 + Math.random() * 3.2; }
    let blink = 0;
    if (blinkT >= 0) {
      blinkT += dt;
      const close = THREE.MathUtils.smoothstep(blinkT, 0, 0.075);
      const reopen = THREE.MathUtils.smoothstep(blinkT, 0.09, 0.21);
      blink = close * (1 - reopen);
      if (blinkT >= 0.21) blinkT = -1;
    }
    expression.blinkLeft(frozenBlink ?? blink);
    expression.blinkRight(frozenBlink ?? blink);

    renderer.render(scene, camera);
  }

  const onVisibility = () => {
    if (document.hidden) { cancelAnimationFrame(raf); raf = 0; } else if (!raf) { clock.getDelta(); frame(); }
  };
  document.addEventListener('visibilitychange', onVisibility);
  try {
    await renderer.compileAsync(scene, camera);
    renderer.render(scene, camera);
    if (shaderFailed) throw new Error('The clinician model could not render on this GPU');
  } catch (error) {
    dispose();
    throw error;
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
    dispose,
  };

  function dispose() {
    cancelAnimationFrame(raf);
    ro.disconnect();
    document.removeEventListener('visibilitychange', onVisibility);
    disposeModel(model);
    renderer.dispose();
    renderer.domElement.remove();
  }
}
