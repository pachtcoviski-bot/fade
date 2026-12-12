import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils } from "@pixiv/three-vrm";

const AVATAR_URL = "http://127.0.0.1:8080/avatar.vrm";
const WS_URL = "ws://127.0.0.1:8080/ws";

const canvas = document.getElementById("stage");
const subtitleEl = document.getElementById("subtitle");
const badgeEl = document.getElementById("badge");

// Renderer transparente com WebGL otimizado para a RX 580
const renderer = new THREE.WebGLRenderer({
  canvas,
  alpha: true,
  antialias: true,
  powerPreference: "high-performance",
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.outputColorSpace = THREE.SRGBColorSpace;

const scene = new THREE.Scene();

const camera = new THREE.PerspectiveCamera(28, window.innerWidth / window.innerHeight, 0.1, 20.0);
let camDistance = 1.65;
let camY = 1.28;
camera.position.set(0.0, camY, camDistance);
camera.lookAt(0.0, 1.18, 0.0);

// Iluminação estilizada suave (estúdio + recorte ciano/violeta discreto)
const keyLight = new THREE.DirectionalLight(0xffffff, 1.55);
keyLight.position.set(1.2, 2.2, 2.0);
scene.add(keyLight);

const fillLight = new THREE.HemisphereLight(0xdbeafe, 0x1e1b4b, 0.95);
scene.add(fillLight);

const rimLight = new THREE.DirectionalLight(0x38bdf8, 0.7);
rimLight.position.set(-1.5, 1.8, -1.6);
scene.add(rimLight);

let currentVrm = null;
let targetEmotion = "neutral";
let currentState = "idle";
let targetMouth = 0.0;
let smoothMouth = 0.0;
let blinkTimer = 2.8;
let blinkProgress = 0.0;
let subtitleTimeout = null;
let speechBuffer = "";

// Raycaster para click-through inteligente (só captura mouse em cima da personagem)
const raycaster = new THREE.Raycaster();
const pointerNdc = new THREE.Vector2();
let isHoveringAvatar = false;
let isDragging = false;
let lastScreenX = 0;
let lastScreenY = 0;

function applyRelaxedPose(vrm) {
  const h = vrm.humanoid;
  if (!h) return;
  const lUpper = h.getNormalizedBoneNode("leftUpperArm");
  const rUpper = h.getNormalizedBoneNode("rightUpperArm");
  const lLower = h.getNormalizedBoneNode("leftLowerArm");
  const rLower = h.getNormalizedBoneNode("rightLowerArm");
  if (lUpper) {
    lUpper.rotation.z = -1.18;
    lUpper.rotation.x = 0.08;
  }
  if (rUpper) {
    rUpper.rotation.z = 1.18;
    rUpper.rotation.x = 0.08;
  }
  if (lLower) lLower.rotation.z = -0.15;
  if (rLower) rLower.rotation.z = 0.15;
}

function loadAvatar() {
  const loader = new GLTFLoader();
  loader.register((parser) => new VRMLoaderPlugin(parser));

  loader.load(
    AVATAR_URL,
    (gltf) => {
      const vrm = gltf.userData.vrm;
      if (!vrm) return;
      VRMUtils.removeUnnecessaryVertices(gltf.scene);
      VRMUtils.removeUnnecessaryJoints(gltf.scene);

      // VRM 0.x olha para -Z, VRM 1.0 olha para +Z — garante que olhe para a câmera
      const metaVer = vrm.meta?.metaVersion;
      if (metaVer === "0") {
        vrm.scene.rotation.y = Math.PI;
      }

      scene.add(vrm.scene);
      currentVrm = vrm;
      applyRelaxedPose(vrm);
      showBadge("Fade online");
    },
    undefined,
    (err) => {
      console.error("Erro ao carregar avatar VRM:", err);
      setTimeout(loadAvatar, 2500);
    }
  );
}

function showBadge(text) {
  badgeEl.textContent = text;
  badgeEl.classList.add("visible");
  setTimeout(() => badgeEl.classList.remove("visible"), 2200);
}

function showSubtitle(text, persist = false) {
  subtitleEl.textContent = text;
  subtitleEl.classList.add("visible");
  if (subtitleTimeout) clearTimeout(subtitleTimeout);
  if (!persist) {
    subtitleTimeout = setTimeout(() => {
      subtitleEl.classList.remove("visible");
    }, 4500);
  }
}

// Expressões VRM mapeadas a partir da tag [emo:xxx]
const EMO_MAP = {
  neutral: { happy: 0, angry: 0, sad: 0, relaxed: 0.12, surprised: 0 },
  happy: { happy: 0.85, angry: 0, sad: 0, relaxed: 0.2, surprised: 0 },
  amused: { happy: 0.65, angry: 0, sad: 0, relaxed: 0.45, surprised: 0.08 },
  thinking: { happy: 0, angry: 0.08, sad: 0.1, relaxed: 0.25, surprised: 0 },
  surprised: { happy: 0.1, angry: 0, sad: 0, relaxed: 0, surprised: 0.85 },
  focused: { happy: 0, angry: 0.12, sad: 0, relaxed: 0.1, surprised: 0 },
  concerned: { happy: 0, angry: 0.1, sad: 0.55, relaxed: 0, surprised: 0.15 },
};

const currentEmoWeights = { happy: 0, angry: 0, sad: 0, relaxed: 0, surprised: 0 };

function updateExpressions(dt, t) {
  const em = currentVrm?.expressionManager;
  if (!em) return;

  const target = EMO_MAP[targetEmotion] || EMO_MAP.neutral;
  const lerpRate = Math.min(1, dt * 7.0);
  for (const key of Object.keys(currentEmoWeights)) {
    currentEmoWeights[key] += (target[key] - currentEmoWeights[key]) * lerpRate;
    try {
      em.setValue(key, currentEmoWeights[key]);
    } catch {}
  }

  // Piscada natural
  blinkTimer -= dt;
  if (blinkTimer <= 0) {
    blinkProgress += dt * 11.0;
    const blinkVal = blinkProgress < 1.0 ? blinkProgress : Math.max(0, 2.0 - blinkProgress);
    try {
      em.setValue("blink", blinkVal);
    } catch {}
    if (blinkProgress >= 2.0) {
      blinkProgress = 0.0;
      blinkTimer = 2.6 + Math.random() * 3.4;
    }
  }

  // Lip-sync suave guiado pelo RMS real do Kokoro TTS (ou animação leve enquanto fala em modo texto)
  const fallbackTalk = currentState === "speaking" ? (0.18 + Math.abs(Math.sin(t * 14.0)) * 0.25) : 0.0;
  const desiredMouth = targetMouth > 0.02 ? targetMouth : fallbackTalk;
  smoothMouth += (desiredMouth - smoothMouth) * Math.min(1, dt * 18.0);
  try {
    em.setValue("aa", Math.min(0.95, smoothMouth));
    em.setValue("oh", Math.min(0.45, smoothMouth * 0.45 * (0.5 + 0.5 * Math.sin(t * 9.0))));
  } catch {}
}

function updateProceduralMotion(t) {
  const h = currentVrm?.humanoid;
  if (!h) return;

  // Respiração e balanço natural
  const spine = h.getNormalizedBoneNode("spine");
  const chest = h.getNormalizedBoneNode("chest");
  const head = h.getNormalizedBoneNode("head");
  const neck = h.getNormalizedBoneNode("neck");

  if (spine) {
    spine.rotation.x = Math.sin(t * 1.4) * 0.018;
    spine.rotation.z = Math.sin(t * 0.7) * 0.014;
  }
  if (chest) {
    chest.rotation.x = Math.sin(t * 1.4 + 0.4) * 0.015;
  }
  if (head) {
    const speakBoost = currentState === "speaking" ? 1.8 : 1.0;
    const thinkTilt = currentState === "thinking" ? 0.14 : 0.0;
    head.rotation.y = Math.sin(t * 0.9) * 0.07 * speakBoost;
    head.rotation.x = Math.sin(t * 1.3) * 0.04 * speakBoost - (currentState === "listening" ? 0.04 : 0);
    head.rotation.z = Math.sin(t * 0.6) * 0.03 + thinkTilt;
  }
  if (neck) {
    neck.rotation.y = Math.sin(t * 0.5) * 0.03;
  }
}

// Interação do mouse: click-through fora da personagem, arrastar sobre a personagem, scroll para zoom
window.addEventListener("mousemove", (e) => {
  if (isDragging) {
    const dx = e.screenX - lastScreenX;
    const dy = e.screenY - lastScreenY;
    lastScreenX = e.screenX;
    lastScreenY = e.screenY;
    if (window.fadeDesktop) window.fadeDesktop.moveAvatarBy(dx, dy);
    return;
  }

  if (!currentVrm) return;
  pointerNdc.x = (e.clientX / window.innerWidth) * 2 - 1;
  pointerNdc.y = -(e.clientY / window.innerHeight) * 2 + 1;
  raycaster.setFromCamera(pointerNdc, camera);
  const hits = raycaster.intersectObject(currentVrm.scene, true);
  const hoveringNow = hits.length > 0;
  if (hoveringNow !== isHoveringAvatar) {
    isHoveringAvatar = hoveringNow;
    if (window.fadeDesktop) {
      window.fadeDesktop.setIgnoreMouse(!isHoveringAvatar);
    }
  }
});

window.addEventListener("mousedown", (e) => {
  if (e.button === 0 && isHoveringAvatar) {
    isDragging = true;
    lastScreenX = e.screenX;
    lastScreenY = e.screenY;
    canvas.classList.add("dragging");
  }
});

window.addEventListener("mouseup", () => {
  if (isDragging) {
    isDragging = false;
    canvas.classList.remove("dragging");
  }
});

window.addEventListener("wheel", (e) => {
  if (!isHoveringAvatar) return;
  camDistance = Math.max(0.95, Math.min(2.8, camDistance + e.deltaY * 0.001));
  camera.position.set(0.0, camY, camDistance);
  camera.lookAt(0.0, 1.18, 0.0);
});

window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// Conexão em tempo real com o cérebro e voz da Fade
function connectWs() {
  const ws = new WebSocket(WS_URL);
  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "state") {
        currentState = msg.state || "idle";
        if (window.fadeDesktop && window.fadeDesktop.syncRgbState) {
          window.fadeDesktop.syncRgbState(currentState);
        }
        if (msg.emotion) targetEmotion = msg.emotion;
        if (currentState === "listening") showBadge("Ouvindo TK...");
        else if (currentState === "thinking") {
          speechBuffer = "";
          showBadge("Pensando...");
        } else if (currentState === "private") {
          showBadge("Modo Privado");
        }
      } else if (msg.type === "emotion") {
        targetEmotion = msg.emotion || "neutral";
      } else if (msg.type === "audio_level") {
        targetMouth = Math.max(0, Math.min(1, Number(msg.rms || 0)));
      } else if (msg.type === "token") {
        speechBuffer += msg.text || "";
        showSubtitle(speechBuffer.slice(-160), true);
      } else if (msg.type === "assistant_done") {
        targetMouth = 0;
        if (msg.emotion) targetEmotion = msg.emotion;
        if (msg.text) showSubtitle(msg.text.slice(0, 180), false);
      } else if (msg.type === "emergency_stop") {
        targetMouth = 0;
        currentState = "idle";
        targetEmotion = "focused";
        showBadge("Parada de Emergência");
      }
    } catch {}
  };
  ws.onclose = () => setTimeout(connectWs, 1500);
  ws.onerror = () => ws.close();
}

if (window.fadeDesktop && window.fadeDesktop.onAvatarEmotionOverride) {
  window.fadeDesktop.onAvatarEmotionOverride((em) => {
    targetEmotion = em;
    showBadge(`Emoção: ${em}`);
  });
}

const clock = new THREE.Clock();
function animate() {
  requestAnimationFrame(animate);
  const dt = Math.min(0.05, clock.getDelta());
  const elapsed = clock.elapsedTime;
  if (currentVrm) {
    updateProceduralMotion(elapsed);
    updateExpressions(dt, elapsed);
    currentVrm.update(dt);
  }
  renderer.render(scene, camera);
}

loadAvatar();
connectWs();
animate();
