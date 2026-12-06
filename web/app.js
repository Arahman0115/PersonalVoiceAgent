"use strict";

const byId = (id) => document.getElementById(id);
const stage = document.querySelector(".stage");
const mic = byId("mic");
const settings = byId("settings");
const historyDialog = byId("chat-history");
const brain = byId("brain");
const voice = byId("voice");
const spoken = byId("spoken");
const webSearch = byId("web-search");
const prompt = byId("prompt");
const messages = byId("messages");
const modelLabels = {"qwen3:8b": "Qwen3 8B", "qwen3:4b": "Qwen3 4B", "qwen2.5-coder:7b": "Qwen2.5-Coder 7B"};
const stateLabels = {
  idle: ["Standby", "Click to talk"],
  permission: ["Opening microphone", "Cancel"],
  listening: ["Listening", "Click to send"],
  transcribing: ["Transcribing", "Cancel"],
  thinking: ["Generating reply", "Click to interrupt"],
  speaking: ["Speaking", "Click to interrupt"],
  restoring: ["Loading chat", "Cancel"],
  opening: ["Opening browser", "Cancel"],
  searching: ["Searching the web", "Cancel"],
  viewing: ["Reading screen", "Cancel"],
};
let phase = "idle";
let current = null;
let capture = null;
let preview = null;
let held = false;
let audioContext = null;
let analyser = null;
let ready = null;
let preferredVoice = "";
let catalogSignature = "";
let conversation = null;
let restoring = null;
let screenAttachment = null;
let dismissedScreen = null;

function setPhase(next) {
  phase = next;
  stage.dataset.state = next;
  const [status, label] = stateLabels[next];
  byId("state").textContent = status;
  byId("mic-label").textContent = label;
  mic.setAttribute("aria-label", next === "idle" ? "Start recording" : label);
  mic.setAttribute("aria-pressed", String(next !== "idle"));
  byId("send").hidden = next !== "idle";
  byId("stop").hidden = next === "idle";
}

function showNotice(text = "") {
  const notice = byId("notice");
  notice.textContent = text;
  notice.hidden = !text;
}

function syncSettings() {
  const [engineId, name] = voice.value.split("/");
  const engine = ready?.engines?.find((item) => item.id === engineId);
  const label = engine?.voices.find((item) => item.id === voice.value)?.label ?? name;
  byId("model-label").textContent = modelLabels[brain.value];
  const voiceLabel = label ? `${engine?.label ?? "Phonon 31M"} · ${label}` : "Voice unavailable";
  byId("voice-label").textContent = spoken.checked ? voiceLabel : "Voice muted";
  byId("voice-label").title = engine?.ready === false ? "Voice engine needs setup" : "";
  byId("preview").disabled = !voice.value || preview !== null || current !== null ||
    capture !== null || engine?.ready === false;
}

function updateVoicePicker(engines, defaultVoice) {
  const signature = JSON.stringify([engines, defaultVoice]);
  if (signature === catalogSignature) return;
  catalogSignature = signature;
  const groups = engines.map((engine) => {
    const group = document.createElement("optgroup");
    group.label = engine.ready ? engine.label : `${engine.label} · needs setup`;
    group.disabled = !engine.ready;
    for (const item of engine.voices) {
      const option = document.createElement("option");
      option.value = item.id;
      option.textContent = item.label;
      group.append(option);
    }
    return group;
  });
  voice.replaceChildren(...groups);
  const available = engines.filter((engine) => engine.ready).flatMap((engine) => engine.voices);
  const selected = available.find((item) => item.id === preferredVoice) ??
    available.find((item) => item.id === defaultVoice) ??
    available.find((item) => item.id === "kokoro/Heart") ?? available[0];
  if (selected) voice.value = selected.id;
  const setup = byId("voice-setup");
  const pending = engines.filter((engine) => !engine.ready);
  const instructions = [];
  if (pending.some((engine) => engine.id === "kokoro")) instructions.push("Kokoro · ./setup.sh");
  if (pending.some((engine) => engine.id !== "kokoro")) instructions.push("New voices · ./setup.sh --voices");
  setup.textContent = instructions.join(" • ");
  setup.hidden = !pending.length;
}

try {
  const saved = JSON.parse(localStorage.getItem("jarvis-settings"));
  if (saved && modelLabels[saved.model]) brain.value = saved.model;
  if (typeof saved?.voice === "string") {
    preferredVoice = saved.voice.includes("/") ? saved.voice : `kokoro/${saved.voice}`;
  }
  if (saved?.spoken === false) spoken.checked = false;
  if (saved?.webSearch === false) webSearch.checked = false;
} catch {}
for (const input of [brain, voice, spoken, webSearch]) {
  input.addEventListener("change", () => {
    if (input === voice) {
      preferredVoice = voice.value;
      api("settings/voice", {voice: preferredVoice}).catch((error) => showNotice(error.message));
    }
    syncSettings();
    try {
      localStorage.setItem("jarvis-settings", JSON.stringify({
        model: brain.value, voice: preferredVoice, spoken: spoken.checked, webSearch: webSearch.checked,
      }));
    } catch {}
  });
}
syncSettings();

async function checkStatus() {
  const badge = byId("connection");
  try {
    const response = await fetch("/api/status");
    if (!response.ok) throw new Error();
    ready = await response.json();
    byId("asr-engine").textContent = ready.hindi ? "English · Hindi" : "Parakeet · English";
    if (!preferredVoice && ready.preferred_voice) preferredVoice = ready.preferred_voice;
    if (ready.engines) updateVoicePicker(ready.engines, ready.default_voice);
    const connected = ready.ollama && ready.models.length > 0;
    badge.classList.toggle("online", connected);
    badge.lastElementChild.textContent = connected ? "Ollama online" :
      ready.ollama ? "Model unavailable" : "Ollama offline";
    for (const option of brain.options) {
      option.disabled = connected && !ready.models.includes(option.value);
    }
    if (connected && !ready.models.includes(brain.value)) brain.value = ready.models[0];
    syncSettings();
  } catch {
    badge.classList.remove("online");
    badge.lastElementChild.textContent = "Local server offline";
  }
}
checkStatus();
setInterval(checkStatus, 8000);

function makeMessage(role, text) {
  byId("empty").hidden = true;
  const group = document.createElement("article");
  group.className = `message ${role}`;
  const author = document.createElement("span");
  author.className = "author";
  author.textContent = role === "user" ? "You" : "Jarvis";
  const bubble = document.createElement("p");
  bubble.className = "bubble";
  bubble.textContent = text;
  group.append(author, bubble);
  messages.append(group);
  scrollChat();
  return bubble;
}

function scrollChat() {
  const scroller = byId("chat-scroll");
  scroller.scrollTop = scroller.scrollHeight;
}

function showSources(bubble, sources) {
  if (!Array.isArray(sources) || !sources.length) return;
  const group = document.createElement("div");
  group.className = "message-sources";
  group.setAttribute("aria-label", sources[0]?.kind === "search" ? "Search link" : "Web sources");
  for (const [index, source] of sources.entries()) {
    if (!source || typeof source.title !== "string" || typeof source.url !== "string" ||
        !/^https?:\/\//i.test(source.url)) continue;
    const link = document.createElement("a");
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = source.kind === "search" ? source.title : `[${index + 1}] ${source.title}`;
    group.append(link);
  }
  if (group.childElementCount) bubble.parentElement.append(group);
  scrollChat();
}

async function api(path, data, signal) {
  const binary = data instanceof Blob;
  const response = await fetch(`/api/${path}`, {
    method: "POST",
    headers: {
      "Content-Type": binary ? (data.type || "application/octet-stream") : "application/json",
      ...(path === "chat" ? {"X-Jarvis-Action": "1"} : {}),
    },
    body: binary ? data : JSON.stringify(data),
    signal,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `Local request failed (HTTP ${response.status}).`);
  }
  return response;
}

function prepareAudio() {
  audioContext ??= new AudioContext();
  if (audioContext.state !== "running") {
    return audioContext.resume();
  }
  return Promise.resolve();
}

function makeAnalyser() {
  const node = audioContext.createAnalyser();
  node.fftSize = 256;
  return node;
}

async function play(buffer, signal, onStart = () => {}) {
  const audioBuffer = await audioContext.decodeAudioData(buffer);
  signal.throwIfAborted();
  const source = audioContext.createBufferSource();
  const node = makeAnalyser();
  source.buffer = audioBuffer;
  source.connect(node);
  node.connect(audioContext.destination);
  analyser = node;
  try {
    await new Promise((resolve, reject) => {
      function abort() {
        source.stop();
        reject(signal.reason);
      }
      source.onended = () => {
        signal.removeEventListener("abort", abort);
        resolve();
      };
      signal.addEventListener("abort", abort, {once: true});
      onStart();
      source.start();
    });
  } finally {
    source.disconnect();
    node.disconnect();
    if (analyser === node) analyser = null;
  }
}

function speechQueue(turn) {
  const selectedVoice = voice.value;
  const shouldSpeak = spoken.checked && ready?.voice !== false;
  const signal = turn.signal;
  let pending = "";
  let synthesis = Promise.resolve();
  let speaking = Promise.resolve();
  let failure = null;
  const segmenter = new Intl.Segmenter("en", {granularity: "sentence"});

  function enqueue(fragment) {
    const text = fragment.trim();
    if (!text || !shouldSpeak) return;
    function voiceError(error) {
      if (signal.aborted || failure) return;
      failure = error;
      showNotice(`Voice playback failed. ${error.message}`);
    }
    const audio = synthesis.then(async () => {
      if (failure || signal.aborted || !spoken.checked) return;
      const response = await api("speak", {text, voice: selectedVoice}, signal);
      return response.arrayBuffer();
    }).catch(voiceError);
    synthesis = audio;
    speaking = speaking.then(async () => {
      const buffer = await audio;
      if (buffer && !signal.aborted && spoken.checked) {
        await play(buffer, signal, () => setPhase("speaking"));
      }
    }).catch(voiceError);
  }

  return {
    add(text) {
      if (!shouldSpeak) return;
      pending += text;
      const sentences = [...segmenter.segment(pending)];
      const completed = sentences.slice(0, -1);
      const pair = completed[1];
      const firstLength = completed[0]?.segment.length ?? 0;
      const end = pair ? pair.index + pair.segment.length : firstLength >= 180 ? firstLength : 0;
      if (end && end <= 650) {
        enqueue(pending.slice(0, end));
        pending = pending.slice(end);
      }
      while (pending.length > 650) {
        const boundary = pending.lastIndexOf(" ", 650);
        const split = boundary > 300 ? boundary + 1 : 650;
        enqueue(pending.slice(0, split));
        pending = pending.slice(split);
      }
    },
    finish() {
      enqueue(pending);
      return speaking;
    },
  };
}

async function* events(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let tail = "";
  try {
    while (true) {
      const item = await reader.read();
      if (item.done) break;
      const lines = (tail + item.value).split("\n");
      tail = lines.pop();
      for (const line of lines) {
        if (line.trim()) yield JSON.parse(line);
      }
    }
    if (tail.trim()) yield JSON.parse(tail);
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function selectConversation(id) {
  conversation = id;
  try {
    if (id) localStorage.setItem("jarvis-conversation", id);
    else localStorage.removeItem("jarvis-conversation");
  } catch {}
}

async function openConversation(id, {ignoreMissing = false} = {}) {
  stopAll();
  const request = new AbortController();
  restoring = request;
  setPhase("restoring");
  showNotice();
  try {
    const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {signal: request.signal});
    request.signal.throwIfAborted();
    if (response.status === 404 && ignoreMissing) {
      selectConversation(null);
      return;
    }
    if (!response.ok) throw new Error("Couldn't open that chat.");
    const chat = await response.json();
    request.signal.throwIfAborted();
    desktopActions.clearPage();
    selectConversation(chat.id);
    messages.replaceChildren();
    byId("empty").hidden = chat.messages.length > 0;
    for (const item of chat.messages) {
      const bubble = makeMessage(item.role, item.content);
      showSources(bubble, item.sources);
    }
  } catch (error) {
    if (!request.signal.aborted) showNotice(error.message);
  } finally {
    if (restoring === request) {
      restoring = null;
      setPhase("idle");
    }
  }
}

async function showHistory() {
  const list = byId("history-list");
  const status = byId("history-status");
  list.replaceChildren();
  status.textContent = "Loading chats…";
  historyDialog.showModal();
  try {
    const response = await fetch("/api/conversations");
    if (!response.ok) throw new Error("Couldn't load chat history.");
    const {conversations} = await response.json();
    const items = conversations.map((chat) => {
      const row = document.createElement("li");
      const button = document.createElement("button");
      const title = document.createElement("span");
      const time = document.createElement("time");
      button.type = "button";
      button.className = "utility history-item";
      button.setAttribute("aria-current", String(chat.id === conversation));
      title.textContent = chat.title;
      const date = new Date(chat.updated_at.replace(" ", "T") + "Z");
      time.dateTime = date.toISOString();
      time.textContent = date.toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
      button.append(title, time);
      button.addEventListener("click", () => {
        historyDialog.close();
        if (chat.id !== conversation || phase === "idle") openConversation(chat.id);
      });
      row.append(button);
      return row;
    });
    list.replaceChildren(...items);
    status.textContent = items.length ? "" : "No saved chats yet.";
  } catch (error) {
    status.textContent = error.message;
  }
}

function showScreen(update) {
  if (update.id === dismissedScreen) return;
  const container = byId("shared-screen");
  const thumb = byId("screen-thumb");
  const status = byId("screen-status");
  if (["idle", "sent", "speaking"].includes(update.state) || (update.state === "answering" && !update.image)) {
    if (!update.id || screenAttachment?.id === update.id) clearScreen();
    return;
  }
  if (update.error && !update.image) {
    if (screenAttachment && screenAttachment.id !== update.id) clearScreen();
    showNotice(update.error);
    return;
  }
  if (update.image && (thumb.dataset.capture !== update.id || thumb.hidden)) {
    thumb.src = `/api/screen/image/${encodeURIComponent(update.id)}`;
    thumb.dataset.capture = update.id;
  }
  const labels = {
    capturing: "Capturing display…", attached: "Screenshot attached",
    recording: "Screenshot attached · recording", transcribing: "Transcribing your question…",
    answering: "Reading your screen…", manual: "Screenshot attached · ask a question",
    error: "Screenshot attached · ask a question",
  };
  screenAttachment = update;
  thumb.hidden = !update.image;
  status.textContent = labels[update.state] || "Screenshot attached";
  container.hidden = false;
  if (update.error) showNotice(update.error);
}

function clearScreen() {
  if (screenAttachment) dismissedScreen = screenAttachment.id;
  screenAttachment = null;
  const thumb = byId("screen-thumb");
  thumb.removeAttribute("src");
  thumb.dataset.capture = "";
  byId("shared-screen").hidden = true;
}

async function sendMessage(text) {
  if (!text || current || capture) return;
  preview?.abort();
  showNotice();
  const screen = screenAttachment?.image && ["manual", "error"].includes(screenAttachment.state)
    ? screenAttachment.id : null;
  const action = screen ? null : desktopActions.parse(text);
  if (action?.kind === "command") {
    setPhase("idle");
    desktopActions.show(action);
    return;
  }
  if (action) {
    const request = new AbortController();
    current = request;
    setPhase("opening");
    syncSettings();
    showNotice(action.kind === "search" ? `Searching for “${action.target}”…` : "Opening your browser…");
    try {
      const result = await desktopActions.execute(action, request.signal);
      if (!request.signal.aborted) showNotice(result.message);
    } catch (error) {
      if (!request.signal.aborted) showNotice(error.message);
    } finally {
      if (current === request) {
        current = null;
        setPhase("idle");
        syncSettings();
      }
    }
    return;
  }
  const page = screen ? null : desktopActions.takePage();
  if (screen) clearScreen();
  const turn = new AbortController();
  current = turn;
  syncSettings();
  setPhase(screen ? "viewing" : "thinking");
  if (!conversation) selectConversation(crypto.randomUUID());
  makeMessage("user", text);
  const bubble = makeMessage("assistant", "…");
  let reply = "";
  const queue = speechQueue(turn);
  let speakReply = true;

  try {
    const response = await api("chat", {
      model: brain.value, conversation, text, page, screen, web_search: webSearch.checked,
    }, turn.signal);
    let done = false;
    for await (const event of events(response)) {
      turn.signal.throwIfAborted();
      if (event.error) throw new Error(event.error);
      if (event.searching) setPhase("searching");
      if (event.quiet) speakReply = false;
      if (event.sources) {
        setPhase("thinking");
        showSources(bubble, event.sources);
      }
      if (event.text) {
        reply += event.text;
        bubble.textContent = reply;
        scrollChat();
      }
      if (event.speech && speakReply) queue.add(event.speech + " ");
      if (event.done) done = true;
    }
    if (!done || !reply.trim()) throw new Error("Ollama did not finish a reply. Try again.");
    await queue.finish();
    turn.signal.throwIfAborted();
    if (spoken.checked && ready?.voice === false) showNotice("Install a voice engine to hear spoken replies.");
  } catch (error) {
    if (!turn.signal.aborted) showNotice(error.message);
    turn.abort();
    if (!reply.trim()) bubble.parentElement.remove();
  } finally {
    if (current === turn) {
      current = null;
      setPhase("idle");
      syncSettings();
    }
  }
}

function releaseRecording(recording) {
  clearTimeout(recording.timer);
  recording.source?.disconnect();
  recording.stream?.getTracks().forEach((track) => track.stop());
  if (analyser === recording.analyser) analyser = null;
}

function finishRecording() {
  if (capture?.recorder?.state === "recording") {
    setPhase("transcribing");
    capture.recorder.stop();
    releaseRecording(capture);
  } else if (phase === "permission") {
    stopAll();
  }
}

async function startRecording() {
  if (phase !== "idle") return;
  if (ready?.mic === false) {
    showNotice("Parakeet needs setup. Run ./setup.sh and check your OpenWhispr model path.");
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    showNotice("Microphone capture requires a supported browser on localhost.");
    return;
  }
  preview?.abort();
  showNotice();
  const recording = {controller: new AbortController()};
  capture = recording;
  syncSettings();
  setPhase("permission");
  try {
    prepareAudio().catch(() => {});
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true},
    });
    recording.stream = stream;
    if (capture !== recording) {
      releaseRecording(recording);
      return;
    }
    const recorder = new MediaRecorder(stream);
    recording.recorder = recorder;
    recording.source = audioContext.createMediaStreamSource(stream);
    recording.analyser = makeAnalyser();
    recording.source.connect(recording.analyser);
    analyser = recording.analyser;
    const chunks = [];
    recorder.ondataavailable = (event) => {
      if (event.data.size) chunks.push(event.data);
    };
    recorder.onerror = () => {
      if (capture === recording) {
        stopAll();
        showNotice("Recording failed. Check your microphone and try again.");
      }
    };
    recorder.onstop = async () => {
      if (capture !== recording) return;
      try {
        const audio = new Blob(chunks, {type: recorder.mimeType});
        const response = await api("transcribe", audio, recording.controller.signal);
        const {text} = await response.json();
        recording.controller.signal.throwIfAborted();
        capture = null;
        await sendMessage(text);
      } catch (error) {
        if (!recording.controller.signal.aborted) showNotice(error.message);
      } finally {
        if (capture === recording) {
          capture = null;
          setPhase("idle");
          syncSettings();
        }
      }
    };
    recorder.start();
    recording.timer = setTimeout(finishRecording, 60_000);
    setPhase("listening");
  } catch (error) {
    releaseRecording(recording);
    if (capture === recording) {
      capture = null;
      setPhase("idle");
      syncSettings();
      showNotice(`Can't open the microphone. ${error.message}`);
    }
  }
}

function stopAll() {
  current?.abort();
  current = null;
  restoring?.abort();
  restoring = null;
  preview?.abort();
  const recording = capture;
  capture = null;
  if (recording) {
    recording.controller.abort();
    if (recording.recorder?.state === "recording") recording.recorder.stop();
    releaseRecording(recording);
  }
  setPhase("idle");
  syncSettings();
}

mic.addEventListener("click", () => {
  if (phase === "idle") startRecording();
  else if (phase === "listening") finishRecording();
  else stopAll();
});
byId("stop").addEventListener("click", stopAll);
byId("screen-remove").addEventListener("click", () => {
  if (screenAttachment?.id) api("screen/cancel", {screen: screenAttachment.id}).catch(() => {});
  clearScreen();
});
byId("history-open").addEventListener("click", showHistory);
byId("clear").addEventListener("click", () => {
  stopAll();
  desktopActions.clearPage();
  clearScreen();
  selectConversation(null);
  messages.replaceChildren();
  byId("empty").hidden = false;
  prompt.value = "";
  showNotice();
});
function sendTyped(text) {
  if (phase !== "idle" || !text.trim()) return;
  if (spoken.checked) prepareAudio().catch(() => {});
  prompt.value = "";
  sendMessage(text.trim());
}
byId("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  sendTyped(prompt.value);
});
for (const suggestion of document.querySelectorAll("[data-prompt]")) {
  suggestion.addEventListener("click", () => sendTyped(suggestion.dataset.prompt));
}

byId("settings-open").addEventListener("click", () => settings.showModal());
settings.addEventListener("close", () => preview?.abort());
byId("preview").addEventListener("click", async () => {
  const turn = new AbortController();
  preview = turn;
  syncSettings();
  byId("preview-status").textContent = "Preparing audio…";
  try {
    await prepareAudio();
    const response = await api("speak", {
      text: "Hey, I'm Jarvis. Tell me what's on your mind, and we'll figure it out together.",
      voice: voice.value,
    }, turn.signal);
    await play(await response.arrayBuffer(), turn.signal, () => {
      byId("preview-status").textContent = "Playing preview…";
    });
    byId("preview-status").textContent = "";
  } catch (error) {
    byId("preview-status").textContent = turn.signal.aborted ? "" : error.message;
  } finally {
    preview = null;
    syncSettings();
  }
});

window.addEventListener("keydown", (event) => {
  if (settings.open || historyDialog.open || desktopActions.dialog.open) return;
  if (event.key === "Escape" && phase !== "idle") stopAll();
  if (event.code !== "Space" || event.repeat || phase !== "idle" ||
      event.target.closest?.("input, textarea, button, select, [contenteditable]")) return;
  event.preventDefault();
  held = true;
  startRecording();
});
window.addEventListener("keyup", (event) => {
  if (event.code !== "Space" || !held) return;
  event.preventDefault();
  held = false;
  finishRecording();
});
window.addEventListener("blur", () => {
  if (!held) return;
  held = false;
  finishRecording();
});

const canvas = byId("orb");
const ctx = canvas.getContext("2d");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const waveform = new Uint8Array(256);
let level = 0;

function drawOrb(now) {
  const scale = Math.min(devicePixelRatio, 2);
  const width = Math.round(canvas.clientWidth * scale);
  const height = Math.round(canvas.clientHeight * scale);
  if (!width || !height) return;
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const t = reducedMotion.matches ? 0 : now / 1000;
  let amplitude = 0;
  if (analyser && !reducedMotion.matches) {
    analyser.getByteTimeDomainData(waveform);
    amplitude = Math.sqrt(waveform.reduce((sum, point) => sum + ((point - 128) / 128) ** 2, 0) / waveform.length);
  }
  level += (Math.min(amplitude * 3.6, 1) - level) * 0.12;
  const thinking = phase === "thinking" || phase === "transcribing";
  const size = Math.min(width, height) / 2;
  const pulse = 0.56 + Math.sin(t * (thinking ? 3.8 : 1.55)) * 0.015;
  const radius = size * (pulse + level * 0.12);
  ctx.setTransform(1, 0, 0, 1, width / 2, height / 2);
  ctx.clearRect(-width / 2, -height / 2, width, height);

  const haze = ctx.createRadialGradient(0, 0, radius * .23, 0, 0, size);
  haze.addColorStop(0, "rgba(255, 141, 63, .18)");
  haze.addColorStop(.52, "rgba(253, 111, 46, .08)");
  haze.addColorStop(1, "rgba(253, 111, 46, 0)");
  ctx.fillStyle = haze;
  ctx.fillRect(-size, -size, size * 2, size * 2);

  for (const [ratio, alpha] of [[.73, .27], [.82, .18], [.91, .14]]) {
    ctx.beginPath();
    ctx.arc(0, 0, size * ratio, 0, Math.PI * 2);
    ctx.lineWidth = scale;
    ctx.strokeStyle = `rgba(222, 140, 92, ${alpha})`;
    ctx.stroke();
  }
  for (let tick = 0; tick < 100; tick += 1) {
    const angle = tick / 100 * Math.PI * 2;
    const outer = size * .895;
    const inner = outer - (tick % 5 ? size * .014 : size * .04);
    ctx.beginPath();
    ctx.moveTo(Math.cos(angle) * inner, Math.sin(angle) * inner);
    ctx.lineTo(Math.cos(angle) * outer, Math.sin(angle) * outer);
    ctx.strokeStyle = tick % 5 ? "#bc825149" : "#ffd69a96";
    ctx.stroke();
  }
  for (let arc = 0; arc < 4; arc += 1) {
    const start = arc * Math.PI / 2 + t * (thinking ? .24 : .09) + .28;
    ctx.beginPath();
    ctx.arc(0, 0, size * .82, start, start + .38);
    ctx.strokeStyle = "#e3a373a4";
    ctx.lineWidth = scale * 1.5;
    ctx.stroke();
  }

  const plasma = ctx.createRadialGradient(-radius * .3, -radius * .42, 0, 0, 0, radius * 1.17);
  plasma.addColorStop(0, "rgba(255, 171, 90, .52)");
  plasma.addColorStop(.46, "rgba(173, 63, 26, .24)");
  plasma.addColorStop(.76, "rgba(64, 25, 20, .60)");
  plasma.addColorStop(1, "rgba(24, 13, 14, 0)");
  ctx.fillStyle = plasma;
  ctx.beginPath();
  ctx.arc(0, 0, radius * 1.1, 0, Math.PI * 2);
  ctx.fill();

  ctx.save();
  ctx.rotate(-.3);
  ctx.globalCompositeOperation = "lighter";
  const filaments = 28;
  for (let line = 0; line < filaments; line += 1) {
    const latitude = (line + .7) / filaments * Math.PI;
    const lineRadius = Math.sin(latitude);
    const vertical = Math.cos(latitude);
    ctx.beginPath();
    for (let step = 0; step <= 100; step += 1) {
      const a = step / 100 * Math.PI * 2;
      const warp = Math.sin(a * 3 + latitude * 4 - t) * .07 +
        Math.sin(a * 5 - latitude * 3 + t * 1.5) * (.034 + level * .08);
      const x = Math.cos(a) * lineRadius * (1 + warp);
      const z = Math.sin(a) * lineRadius;
      const y = vertical * (1 + warp) + z * .37 +
        Math.sin(a * 2 + latitude * 5 + t * 1.1) * lineRadius * .10;
      const perspective = 1 + z * .17;
      ctx.lineTo(x * radius * perspective, y * radius * perspective * .86);
    }
    ctx.lineWidth = scale * (line % 4 === 0 ? 1.2 : .65);
    const color = ctx.createLinearGradient(-radius, -radius, radius, radius);
    color.addColorStop(0, "rgba(255, 217, 149, .75)");
    color.addColorStop(.5, line % 4 === 0 ? "rgba(255, 151, 67, .74)" : "rgba(248, 98, 53, .25)");
    color.addColorStop(1, "rgba(255, 110, 69, .31)");
    ctx.strokeStyle = color;
    ctx.stroke();
  }
  ctx.restore();

  for (let index = 0; index < 49; index += 1) {
    const angle = index * 2.399963 + t * (.018 + index % 4 * .006);
    const distance = radius * (.48 + ((index * 37) % 107) / 95);
    const alpha = .14 + (1 + Math.sin(index + t * 1.3)) * .2;
    ctx.fillStyle = `rgba(255, 185, 113, ${alpha})`;
    ctx.beginPath();
    ctx.arc(Math.cos(angle) * distance, Math.sin(angle) * distance * .92, scale * (index % 5 ? .8 : 1.5), 0, Math.PI * 2);
    ctx.fill();
  }
}

let lastFrame = -Infinity;
function animate(now) {
  if (now - lastFrame >= 32) {
    drawOrb(now);
    lastFrame = now;
  }
  if (!reducedMotion.matches) requestAnimationFrame(animate);
}
animate(0);
try {
  const savedConversation = localStorage.getItem("jarvis-conversation");
  if (savedConversation) openConversation(savedConversation, {ignoreMissing: true});
} catch {}
const screenEvents = new EventSource("/api/screen/events");
screenEvents.addEventListener("message", (event) => {
  showScreen(JSON.parse(event.data));
});
new ResizeObserver(() => drawOrb(performance.now())).observe(canvas);
reducedMotion.addEventListener("change", () => {
  if (reducedMotion.matches) drawOrb(0);
  else requestAnimationFrame(animate);
});
