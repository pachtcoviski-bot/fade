const API = "http://127.0.0.1:8080";
const WS_URL = "ws://127.0.0.1:8080/ws";

let ws = null;
let deepThink = false;
let speakReply = true;
let privateMode = false;
let dryRun = false;
let voiceRunning = false;
let requireWakeWord = true;
let streamingEl = null;

const $ = (id) => document.getElementById(id);

function appendMessage(role, text, meta = "") {
  const log = $("chat-log");
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  if (meta) {
    const span = document.createElement("span");
    span.className = "meta";
    span.textContent = meta;
    div.appendChild(span);
  }
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}

async function refreshStatus() {
  try {
    const [health, vstat] = await Promise.all([
      fetch(`${API}/health`).then((r) => r.json()),
      fetch(`${API}/voice/status`).then((r) => r.json()),
    ]);

    $("subtitle-info").textContent = `Fade v${health.version} · ${health.device} · ${health.memory_stats.memories} memórias · FL Studio 24 ready`;
    $("pill-llm").className = health.llm_ready ? "pill ok" : "pill warn";

    voiceRunning = Boolean(vstat.running);
    $("pill-voice").className = voiceRunning ? "pill ok" : "pill";
    $("btn-voice").className = voiceRunning ? "active" : "";
    $("btn-voice").textContent = voiceRunning ? '🎙️ Voz Ativa' : '🎙️ Ligar Voz';

    if (typeof vstat.require_wake_word === "boolean") {
      requireWakeWord = vstat.require_wake_word;
      $("btn-wake").className = requireWakeWord ? "" : "active";
      $("btn-wake").textContent = requireWakeWord ? '🗣️ Modo: "fala tu fade"' : "🗣️ Conversa Contínua (Livre)";
    }

    $("pill-bio").className = vstat.speaker_enrolled ? "pill ok" : "pill warn";
    $("pill-bio").lastElementChild.textContent = vstat.speaker_enrolled ? "Biometria TK OK" : "Cadastrar Voz";

    if (vstat.voice_preset && $("voice-preset")) {
      $("voice-preset").value = vstat.voice_preset;
    }
    if ($("btn-el-config")) {
      $("btn-el-config").textContent = vstat.elevenlabs_configured ? "🔑 ElevenLabs ✓" : "🔑 Configurar ElevenLabs";
      $("btn-el-config").className = vstat.elevenlabs_configured ? "active" : "";
    }
    if (vstat.elevenlabs_voice_id && $("el-voice-id") && !$("el-voice-id").value) {
      $("el-voice-id").placeholder = `Voice ID atual: ${vstat.elevenlabs_voice_id}`;
    }

    privateMode = Boolean(health.state.private_mode);
    dryRun = Boolean(health.state.dry_run);
    $("btn-private").className = privateMode ? "active" : "";
    $("btn-dryrun").className = dryRun ? "active" : "";
    $("state-label").textContent = health.state.state;
  } catch {
    $("subtitle-info").textContent = "Aguardando servidor da Fade em http://127.0.0.1:8080...";
    $("pill-llm").className = "pill warn";
  }
}

async function loadMemories() {
  try {
    const data = await fetch(`${API}/memories`).then((r) => r.json());
    const items = data.items || [];
    $("mem-count").textContent = `${items.length} itens`;
    const list = $("mem-list");
    list.innerHTML = "";
    for (const m of items) {
      const card = document.createElement("div");
      card.className = "mem-item";
      card.innerHTML = `
        <div>
          <span class="mem-cat">${escapeHtml(m.category)} · imp ${m.importance}</span>
          <div>${escapeHtml(m.content)}</div>
        </div>
        <div class="mem-actions">
          <button data-edit="${m.id}">Editar</button>
          <button data-del="${m.id}">✕</button>
        </div>
      `;
      card.querySelector("[data-edit]").onclick = async () => {
        const updated = prompt("Editar memória:", m.content);
        if (updated && updated.trim()) {
          await fetch(`${API}/memories/${m.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ content: updated.trim() }),
          });
          loadMemories();
        }
      };
      card.querySelector("[data-del]").onclick = async () => {
        await fetch(`${API}/memories/${m.id}`, { method: "DELETE" });
        loadMemories();
      };
      list.appendChild(card);
    }
  } catch {}
}

async function loadHistory() {
  try {
    const data = await fetch(`${API}/history?limit=20`).then((r) => r.json());
    $("chat-log").innerHTML = "";
    for (const m of data.items || []) {
      appendMessage(m.role === "user" ? "user" : "assistant", m.content);
    }
  } catch {}
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function sendChat() {
  const input = $("chat-input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";

  const res = await fetch(`${API}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message: text,
      voice_mode: speakReply,
      deep_think: deepThink,
    }),
  }).then((r) => r.json());

  if (speakReply && res.reply && !res.cancelled) {
    fetch(`${API}/voice/speak`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: res.reply, lang: "pt-br" }),
    }).catch(() => {});
  }
  if (res.saved_memories && res.saved_memories.length) {
    loadMemories();
  }
}

function connectWs() {
  ws = new WebSocket(WS_URL);
  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "state") {
        $("state-label").textContent = msg.state;
        $("pill-state").className = msg.state === "idle" ? "pill" : "pill ok";
        if (window.fadeDesktop && window.fadeDesktop.syncRgbState) {
          window.fadeDesktop.syncRgbState(msg.state);
        }
        privateMode = Boolean(msg.private_mode);
        dryRun = Boolean(msg.dry_run);
        $("btn-private").className = privateMode ? "active" : "";
        $("btn-dryrun").className = dryRun ? "active" : "";
      } else if (msg.type === "user_message") {
        appendMessage("user", msg.text, msg.private ? "modo privado" : "TK");
        streamingEl = null;
      } else if (msg.type === "token") {
        if (!streamingEl) {
          streamingEl = appendMessage("assistant", "");
        }
        streamingEl.textContent += msg.text;
        $("chat-log").scrollTop = $("chat-log").scrollHeight;
      } else if (msg.type === "assistant_done") {
        if (!streamingEl) {
          streamingEl = appendMessage("assistant", msg.text || "");
        } else if (msg.text) {
          streamingEl.textContent = msg.text;
        }
        const meta = document.createElement("span");
        meta.className = "meta";
        meta.textContent = `emo:${msg.emotion} · 1º token ${msg.ttft_ms}ms · total ${msg.total_ms}ms`;
        streamingEl.appendChild(meta);
        streamingEl = null;
        if (msg.saved_memories && msg.saved_memories.length) loadMemories();
      } else if (msg.type === "emergency_stop") {
        appendMessage("assistant", `[PARADA DE EMERGÊNCIA] ${msg.reason || ""}`);
        streamingEl = null;
      }
    } catch {}
  };
  ws.onclose = () => setTimeout(connectWs, 1500);
  ws.onerror = () => ws.close();
}

// Eventos dos botões
$("btn-send").onclick = sendChat;
$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendChat();
});

$("btn-think").onclick = () => {
  deepThink = !deepThink;
  $("btn-think").className = deepThink ? "active" : "";
  $("btn-think").textContent = `🧠 /think: ${deepThink ? "ON" : "OFF"}`;
};

$("btn-speak-reply").onclick = () => {
  speakReply = !speakReply;
  $("btn-speak-reply").className = speakReply ? "active" : "";
};

$("btn-clear-hist").onclick = async () => {
  await fetch(`${API}/history`, { method: "DELETE" });
  $("chat-log").innerHTML = "";
};

$("btn-voice").onclick = async () => {
  const endpoint = voiceRunning ? "/voice/stop" : "/voice/start";
  await fetch(`${API}${endpoint}`, { method: "POST" });
  refreshStatus();
};

$("btn-wake").onclick = async () => {
  await fetch(`${API}/voice/wake-mode`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled: !requireWakeWord }),
  });
  refreshStatus();
};

$("btn-avatar").onclick = async () => {
  if (!window.fadeDesktop) return;
  const vis = await window.fadeDesktop.toggleAvatar();
  $("btn-avatar").className = vis ? "active" : "";
};

$("btn-rgb").onclick = async () => {
  if (!window.fadeDesktop) return;
  const vis = await window.fadeDesktop.toggleRgb();
  $("btn-rgb").className = vis ? "active" : "";
};

$("btn-reset-pos").onclick = async () => {
  if (window.fadeDesktop) await window.fadeDesktop.resetAvatarPos();
};

$("btn-private").onclick = async () => {
  await fetch(`${API}/mode/private`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled: !privateMode }),
  });
  refreshStatus();
};

$("btn-dryrun").onclick = async () => {
  await fetch(`${API}/mode/dry-run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled: !dryRun }),
  });
  refreshStatus();
};

$("btn-stop").onclick = async () => {
  await fetch(`${API}/emergency-stop`, { method: "POST" });
};

$("voice-preset").onchange = async () => {
  const preset = $("voice-preset").value;
  await fetch(`${API}/voice/preset`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ preset }),
  });
};

$("btn-el-config").onclick = () => {
  const panel = $("el-panel");
  const show = panel.style.display === "none";
  panel.style.display = show ? "flex" : "none";
  if (show) loadElevenLabsVoices();
};

async function loadElevenLabsVoices() {
  try {
    const res = await fetch(`${API}/voice/elevenlabs/voices`);
    if (!res.ok) return;
    const data = await res.json();
    const sel = $("el-voice-select");
    if (!data.voices || !data.voices.length) return;
    sel.innerHTML = "";
    for (const v of data.voices) {
      const opt = document.createElement("option");
      opt.value = v.voice_id;
      opt.textContent = v.description ? `${v.name} (${v.description})` : v.name;
      sel.appendChild(opt);
    }
    $("el-status").textContent = `${data.voices.length} vozes carregadas`;
  } catch {}
}

$("btn-el-load").onclick = loadElevenLabsVoices;

$("btn-el-save").onclick = async () => {
  const apiKey = $("el-key").value.trim();
  const customId = $("el-voice-id").value.trim();
  const voiceId = customId || $("el-voice-select").value;
  $("el-status").textContent = "Salvando no Cofre do Windows...";
  const res = await fetch(`${API}/voice/elevenlabs/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ api_key: apiKey || null, voice_id: voiceId }),
  }).then((r) => r.json());
  $("el-key").value = "";
  $("el-status").textContent = res.configured ? "Salvo e ativo! Clique em Ouvir Voz." : "Chave ainda não informada.";
  refreshStatus();
  if (res.configured) loadElevenLabsVoices();
};

$("btn-test-voice").onclick = async () => {
  await fetch(`${API}/voice/speak`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text: "E aí, TK! Agora sim, voz no ElevenLabs calibrada e rodando liso. Que que cê achou?",
      lang: "pt-br",
    }),
  });
};

$("btn-add-mem").onclick = async () => {
  const content = $("mem-text").value.trim();
  if (!content) return;
  await fetch(`${API}/memories`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, category: $("mem-cat").value, importance: 4 }),
  });
  $("mem-text").value = "";
  loadMemories();
};

document.querySelectorAll("[data-rgb]").forEach((btn) => {
  btn.onclick = () => window.fadeDesktop && window.fadeDesktop.testRgbState(btn.dataset.rgb);
});

document.querySelectorAll("[data-emo]").forEach((btn) => {
  btn.onclick = () => window.fadeDesktop && window.fadeDesktop.testEmotion(btn.dataset.emo);
});

// Inicialização
refreshStatus();
loadHistory();
loadMemories();
connectWs();
setInterval(refreshStatus, 5000);
