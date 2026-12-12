const apiParam = new URLSearchParams(window.location.search).get("api");
  const API_BASE = apiParam
    || window.API_BASE
    || (window.location.protocol.startsWith("http") ? window.location.origin : "http://127.0.0.1:8000");
  const SESSION_STORAGE_KEY = "palaceAgentSessionId";
  const STACKCHAN_ENTRY_KEY = "palaceStackchanEntry";
  const WORLD_PET_POSITION_KEY = "palaceAgentWorldPetPosition";
  const STACKCHAN_COMPANION_POSITION_KEY = "palaceAgentStackchanCompanionPosition";
  const sessionFromUrl = new URLSearchParams(window.location.search).get("session") || "";
  const launchFromUrl = new URLSearchParams(window.location.search).get("tour") || "";
  let pairedEntrySession = "";
  let storedSessionId = "";
  try {
    pairedEntrySession = sessionStorage.getItem(STACKCHAN_ENTRY_KEY) || "";
    storedSessionId = localStorage.getItem(SESSION_STORAGE_KEY) || "";
    // Older pairing links overwrote the independent visitor session.
    if (storedSessionId === "public-demo") storedSessionId = "";
  } catch (err) {
    storedSessionId = "";
  }
  const sessionId = (sessionFromUrl || pairedEntrySession || storedSessionId || (
    window.crypto?.randomUUID
      ? window.crypto.randomUUID()
      : `session-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
  )).replace(/[^a-zA-Z0-9_.:-]/g, "_").slice(0, 80);
  try {
    if (!sessionFromUrl && !pairedEntrySession) localStorage.setItem(SESSION_STORAGE_KEY, sessionId);
  } catch (err) {
    // Private browsing may disable persistent storage.
  }
  const nativeFetch = window.fetch.bind(window);
  const apiOrigin = new URL(API_BASE, location.href).origin;
  window.fetch = (input, init = {}) => {
    const inputUrl = new URL(input instanceof Request ? input.url : String(input), location.href);
    if (!inputUrl.pathname.startsWith("/api/") || inputUrl.origin !== apiOrigin) return nativeFetch(input, init);
    const headers = new Headers(init.headers || (input instanceof Request ? input.headers : {}));
    headers.set("X-Session-ID", sessionId);
    return nativeFetch(input, { ...init, headers });
  };
  let palace = null;
  let galleries = [];
  let activeGallery = null;
  let activeArtifact = null;
  let activeVoiceTarget = null;
  let recognition = null;
  let transcript = "";
  let artifactOrder = [];
  let relationshipState = {};
  let lastStackchanEventId = "";
  let stackchanSyncInitialized = false;
  let requestSerial = 0;
  let activeRequestController = null;
  let stackchanSessionId = pairedEntrySession || "public-demo";
  const browserVoiceAllowed = () => sessionId !== stackchanSessionId;
  const visitStorageKey = (key) => browserVoiceAllowed() ? key : `${key}:stackchan:${sessionId}`;
  let activeRouteTheme = "main";
  let activeItineraryTheme = "power";
  let activeEvidenceLayer = "visible";
  let evidenceItems = { visible: [], documented: [], uncertain: [] };
  let charactersById = {};
  let worldState = null;
  let livingWorld = null;
  let livingPollTimer = null;
  let lastLivingEventId = null;
  let storyActive = false;
  let storyInitiativeTimer = null;
  let storyDialogue = [];
  let deliveryAckQueue = Promise.resolve();
  let webStateSync = Promise.resolve();
  let webStateContextKey = null;
  let activeStory = null;
  let playbackSequence = 0;
  let worldTurnHistory = [];
  let lastWorldLocationId = null;
  let lastWorldArtifactId = null;
  let worldSpeechToken = 0;
  let worldPetDrag = null;
  let worldPetReactionIndex = 0;
  let suppressStackchanCompanionClick = false;
  let worldChatHistory = [];
  const storyHistories = new Map();
  let storyChoiceToken = 0;

  const $ = (id) => document.getElementById(id);
  function mobileAsset(source) {
    if (!source || window.innerWidth > 760) return source;
    // Map pin coordinates are calibrated against the full map composition.
    // Always keep the same map ratio on phones instead of swapping in a
    // differently scaled background.
    if (source.includes("palace-map-generated")) return source;
    return source.replace(/-fast\.webp$/i, "-mobile.webp");
  }

  function portraitThumbnail(source) {
    if (!source || !/\.webp$/i.test(source)) return source;
    return source.replace(/\.webp$/i, "-thumb.webp");
  }

  const gateBackdrop = document.querySelector("#gateScreen .liuguang-backdrop");
  if (window.innerWidth > 760 && gateBackdrop?.dataset.desktopSrc) {
    gateBackdrop.src = gateBackdrop.dataset.desktopSrc;
  }

  const screens = ["gateScreen", "mapScreen", "deviceScreen", "galleryScreen", "detailScreen"];
  const spriteColumns = 6;
  const spriteRows = 3;
  const storyStage = new window.PalaceStoryStage({
    character: storyCharacter,
    apiBase: API_BASE,
    allowVoice: browserVoiceAllowed,
    onPresent: (line) => visitRoom.showVisitorReply(line),
    onLine(line) {
      appendStoryLine(line.character_id, line.text);
      renderStoryDialogue();
      if (activeStory) updateWorldState({ current_speaker: line.character_id }, {
        type: `story_line:${activeStory.sceneId}`, text: line.text, character_id: line.character_id
      });
    },
    onPlayback(status, line) {
      reportStoryDelivery(status, line);
      if (status === "displayed" || status === "interrupted") return;
      if (line) reportPlayback(status === "paused" ? "ready" : status,
        `${activeStory?.sceneId}:${storyStage.index}`, line.character_id);
    },
    onComplete() {
      reportPlayback("completed");
      visitRoom.completedSpeech();
    }
  });
  const visitRoom = new window.PalaceVisitRoom({
    stage: storyStage, apiBase: API_BASE, sessionId,
    character: storyCharacter,
    localActor: (id) => palace?.world_local_actors?.[id] || "display_officer",
    applyVisual(element, artifact) {
      const visual = artifactVisualTheme(artifact);
      element.setAttribute("aria-label", artifact.title);
      element.classList.toggle("is-sprite", !visual);
      if (visual) {
        element.style.cssText = "";
        element.style.backgroundImage = `url("${visual.image}")`;
      } else {
        element.style.cssText = artifactSpriteVars(artifact);
        element.style.backgroundImage = 'url("/assets/artifact-sprite-generated.webp")';
      }
    },
    consume: consumeEventStream,
    history: () => storyDialogue,
    record(id, text) { appendStoryLine(id, text); renderStoryDialogue(); },
    open: () => openStory(true),
    interruptDevice: () => reportPlayback('interrupted'),
    leave() {
      closeStory(true);
      showScreen("mapScreen");
      if (!applyingDeviceEvent) publishWebState("map");
    },
    publish(artifact) {
      if (artifact) setStoryArtifact(artifact.id);
      return publishWebState(artifact ? "detail" : "gallery");
    },
    world: () => worldState,
    refreshWorld: () => loadWorldState(),
    gallery: (id) => galleries.find((gallery) => gallery.id === id),
    galleries: () => galleries,
    openGallery,
    gameplay: (id) => ({
      ...(palace?.gallery_gameplay?.defaults || {}),
      ...(palace?.gallery_gameplay?.galleries?.[id] || {}),
    }),
    building: (id) => palace?.building_history?.galleries?.[id] || {},
    recordArrival: (id, previous) => updateWorldState({ gallery_id: id, artifact_id: null }, {
      type: `room_arrival:${id}`, text: previous ? `从${previous}转入${id}` : `进入${id}`, character_id: "stackchan",
    }),
    evidence(artifact) { renderEvidenceLens(artifact, activeGallery); $("roomEvidenceMount").append($("evidenceLens")); },
    giftReceived: (id) => Boolean(galleryGifts[id]),
    card: (id, artifactId) => showNftPopup(id, artifactId),
    story: () => { openStory(); },
    openMemory: () => openMemoryBook(),
    openStation: () => openActivity(),
    living: () => worldLife.living,
    host: (characterId, locationId) => webStateSync.catch(() => {}).then(() => {
      if (visitRoom.active && visitRoom.gallery?.id === locationId) {
        return worldLife.livingAction("host", { characterId, locationId });
      }
    }),
    storyReply: (draft) => showLetterDraft(draft),
    retryStoryReply: (promptId, text) => showStoryReplyForm(promptId, text),
    resumeStory: (beat) => renderStoryBeat(beat),
  });
  const worldIntro = new window.PalaceWorldIntro({
    character: storyCharacter,
    onOpen() { cancelActiveRequest(); },
    onLine: (line) => worldLife.playAudio(line),
    onStop: () => worldLife.stopAudio(),
    onVisitorReply: (text) => updateWorldState({}, { type: "opening_visitor_reply", character_id: "visitor", text }),
    onEnter({ returning = false } = {}) {
      if (returning) setOverlayActive($("resumeDialogOverlay"), true);
      else showScreen("mapScreen");
    },
    onExit() {
      showScreen("gateScreen");
    },
  });
  window.worldIntro = worldIntro;
  const worldLife = new window.PalaceWorldLife({
    character: storyCharacter,
    apiBase: API_BASE,
    sessionId,
    allowVoice: browserVoiceAllowed,
    galleryName: (id) => galleries.find((gallery) => gallery.id === id)?.name || id,
    onOpen() { cancelActiveRequest(); visitRoom.menuClose(); },
    onClose: () => {
      const target = visitRoom.active ? $("roomQuestion") : $("memoryBookBtn");
      target?.focus?.({ preventScroll: true });
    },
  });
  window.worldLife = worldLife;
  worldLife.currentRoom = () => visitRoom.active ? visitRoom.gallery.id : null;
  worldLife.incoming = () => visitRoom.incoming;
  worldLife.visitActor = (id, galleryId) => {
    worldLife.close();
    if (!visitRoom.active || galleryId !== visitRoom.gallery.id) openGallery(galleryId);
    visitRoom.invite(id);
  };

  function stopAllPlayback(reason = "interrupted") {
    window.worldLife?.cancelPendingActions();
    if (reason === "yielding_to_stackchan") window.worldIntro?.dismiss();
    if (reason === "yielding_to_stackchan" && window.worldLife?.root.classList.contains("active")) window.worldLife.close();
    else window.worldLife?.stopAudio();
    const hadActivePlayback = Boolean(activeRequestController) || storyActive
      || ["galleryAudio", "detailAudio", "deviceAudio"].some((id) => {
        const audio = $(id);
        return audio && (audio.currentSrc || audio.getAttribute("src")) && !audio.paused;
      });
    playbackSequence += 1;
    visitRoom.cancel();
    storyStage.stop();
    ["galleryAudio", "detailAudio", "deviceAudio"].forEach((id) => {
      const audio = $(id);
      if (!audio) return;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    });
    stopWorldSpeech();
    stopStoryInitiative();
    if (worldState?.active && hadActivePlayback) {
      updateWorldState(
        { current_speaker: null, playback: { status: reason, line_id: null } },
        { type: "playback_interrupted", text: reason, character_id: null }
      );
    }
  }

  function reportPlayback(status, lineId = null, characterId = null, eventText = "") {
    return updateWorldState(
      {
        current_speaker: status === "playing" ? characterId : null,
        playback: { status, line_id: lineId }
      },
      eventText
        ? { type: `playback_${status}`, text: eventText, character_id: characterId }
        : null
    );
  }

  function reportStoryDelivery(status, line) {
    if (!line?.delivery_id || !["displayed", "completed", "failed", "interrupted"].includes(status)) return;
    const lineId = line.delivery_id;
    deliveryAckQueue = deliveryAckQueue.catch(() => {}).then(async () => {
      const response = await fetch(`${API_BASE}/api/world/delivery`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        signal: AbortSignal.timeout(5000),
        body: JSON.stringify({ session_id: sessionId, line_id: lineId, status }),
      });
      if (!response.ok) return;
      const receipt = await response.json();
      if (receipt.resolved_thread_count) loadWorldState();
    }).catch(() => {});
  }

  let applyingDeviceEvent = false;
  function cancelActiveRequest() {
    requestSerial += 1;
    stopAllPlayback(applyingDeviceEvent ? "yielding_to_stackchan" : "interrupted");
    if (activeRequestController) {
      activeRequestController.abort();
      activeRequestController = null;
    }
    [
      "galleryAskBtn", "galleryIntroBtn", "gallerySceneBtn",
      "detailAskBtn", "detailIntroBtn", "detailSceneBtn", "deviceAskBtn"
    ].forEach((id) => {
      const button = $(id);
      if (button) button.disabled = false;
    });
  }

  function setOverlayActive(element, active) {
    if (!element) return;
    if (active) element._returnFocus = document.activeElement;
    element.classList.toggle("active", active);
    element.setAttribute("aria-hidden", String(!active));
    if (active) {
      const focusTarget = element.querySelector(
        "[data-dialog-autofocus], button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])"
      );
      focusTarget?.focus({ preventScroll: true });
    } else if (element._returnFocus instanceof HTMLElement) {
      element._returnFocus.focus({ preventScroll: true });
    }
  }

  function showScreen(id) {
    if (window.worldLife?.root.classList.contains("active")) window.worldLife.close();
    if (window.worldIntro?.isOpen() && id !== "gateScreen") window.worldIntro.dismiss();
    if (visitRoom.active) {
      visitRoom.active = false;
      document.body.classList.remove("room-open");
      $("storyOverlay").classList.remove("visit-room");
    }
    if (storyActive) closeStory(true);
    cancelActiveRequest();
    if (id !== "galleryScreen") cancelNftReveal();
    screens.forEach((screenId) => $(screenId).classList.toggle("active", screenId === id));
    document.body.dataset.screen = id;
    const fontPanel = $("fontSizeControl");
    const fontSlot = $(id === "mapScreen" ? "mapFontSlot" : id === "galleryScreen" ? "galleryFontSlot" : "detailFontSlot");
    if (fontPanel && fontSlot && ["galleryScreen", "detailScreen", "mapScreen"].includes(id)) {
      fontSlot.append(fontPanel);
    } else if (fontPanel) {
      document.body.append(fontPanel);
    }
    const guide = $("guideWidget");
    const guideSlot = $(id === "galleryScreen" ? "galleryGuideSlot" : "detailGuideSlot");
    if (guide && guideSlot && ["galleryScreen", "detailScreen"].includes(id)) {
      guideSlot.append(guide);
    }
    if (guide) guide.classList.toggle("active", id !== "gateScreen");
    const worldDock = $("worldDock");
    if (worldDock && guideSlot && ["galleryScreen", "detailScreen"].includes(id)) {
      guideSlot.append(worldDock);
    } else if (worldDock) {
      document.body.append(worldDock);
    }
    if (worldDock) worldDock.classList.toggle("active", id !== "gateScreen");
  }

  function renderSessionPairing() {
    const voice = $("storyVoiceBtn");
    if (voice) {
      voice.disabled = !browserVoiceAllowed();
      voice.setAttribute("aria-pressed", String(storyStage.voiceEnabled));
      voice.textContent = voice.disabled ? "StackChan 播报" : storyStage.voice ? "语音开启" : "语音关闭";
    }
    const text = $("sessionPairingText");
    if (!text) return;
    const paired = sessionId === stackchanSessionId;
    text.replaceChildren(
      document.createTextNode("当前网页会话："),
      Object.assign(document.createElement("span"), {
        className: "session-code",
        textContent: sessionId
      }),
      document.createTextNode("；展台会话："),
      Object.assign(document.createElement("span"), {
        className: "session-code",
        textContent: stackchanSessionId
      }),
      document.createTextNode(
        paired
          ? "。当前网页已与展台绑定。"
          : "。点击“使用展台会话”可让网页切换到展台配置。"
      )
    );
  }

  async function loadPublicConfig() {
    try {
      const response = await fetch(`${API_BASE}/api/config`, { cache: "no-store" });
      if (!response.ok) return;
      const config = await response.json();
      const configured = String(config.stackchan_session_id || "").replace(/[^a-zA-Z0-9_.:-]/g, "_").slice(0, 80);
      if (configured) stackchanSessionId = configured;
      renderSessionPairing();
    } catch (err) {
      renderSessionPairing();
    }
  }

  async function copyCurrentPairingLink() {
    const url = new URL(window.location.href);
    url.searchParams.set("session", sessionId);
    url.hash = "";
    try {
      await navigator.clipboard.writeText(url.toString());
      setAudioStatus("device", "配对链接已复制", "可在展台网页或小智配置中使用当前会话。");
    } catch (err) {
      window.prompt("请复制当前配对链接：", url.toString());
    }
  }

  function useStackSession() {
    const url = new URL(window.location.href);
    url.searchParams.delete("session");
    url.searchParams.set("tour", "stackchan");
    try { sessionStorage.setItem(STACKCHAN_ENTRY_KEY, stackchanSessionId); }
    catch { url.searchParams.set("session", stackchanSessionId); }
    window.location.assign(url.toString());
  }

  function useOrdinarySession(mode = "ordinary") {
    const url = new URL(window.location.href);
    url.searchParams.delete("session");
    url.searchParams.set("tour", mode);
    try {
      sessionStorage.removeItem(STACKCHAN_ENTRY_KEY);
      if (localStorage.getItem(SESSION_STORAGE_KEY) === stackchanSessionId) localStorage.removeItem(SESSION_STORAGE_KEY);
    } catch { /* Storage unavailable. */ }
    window.location.assign(url.toString());
  }

  function activeScreenId() {
    const active = document.querySelector(".screen.active");
    return active?.id || "";
  }

  function publishWebState(view = "gallery") {
    if (view !== "map" && (!activeGallery || !activeArtifact)) return;
    const context = view === "map" ? { gallery_id: null, artifact_id: null } : {
      gallery_id: activeGallery.id,
      artifact_id: visitRoom.active ? visitRoom.artifact?.id || null : activeArtifact.id,
    };
    const contextKey = JSON.stringify({ ...context, view });
    if (contextKey === webStateContextKey) return webStateSync;
    webStateContextKey = contextKey;
    webStateSync = webStateSync.catch(() => {}).then(async () => {
      const response = await fetch(`${API_BASE}/api/web/state`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...context, view, source: "museum_ui", session_id: sessionId }),
        keepalive: true,
      });
      if (!response.ok) throw new Error("参观位置未同步，请稍后重试。");
      await updateWorldState({ scene_id: context.gallery_id || "map", ...context });
    });
    webStateSync.catch(() => { if (webStateContextKey === contextKey) webStateContextKey = null; });
    return webStateSync;
  }

  async function loadWorldState() {
    try {
      const response = await fetch(
        `${API_BASE}/api/world/state?session_id=${encodeURIComponent(sessionId)}`,
        { cache: "no-store" }
      );
      if (!response.ok) throw new Error(`world state failed: ${response.status}`);
      worldState = await response.json();
      lastWorldLocationId = worldState.gallery_id || null;
      lastWorldArtifactId = worldState.artifact_id || null;
      worldLife.worldState = worldState;
    } catch (err) {
      worldState = null;
    }
    return worldState;
  }

  async function openMemoryBook() {
    await loadWorldState();
    worldLife.openMemory(worldState || {});
  }

  function openActivity() {
    worldLife.openHub({ worldState });
    loadLivingWorld();
  }

  function showStackchanThought(text) {
    const line = $("stackchanThoughtText");
    if (line && text) line.textContent = text;
  }

  function stackchanPetIsMobile() {
    return window.matchMedia("(max-width: 760px)").matches;
  }

  function setStackchanBubbleOpen(open) {
    const companion = $("stackchanCompanion");
    const button = $("stackchanCompanionBtn");
    if (!companion || !button) return;
    companion.classList.toggle("is-bubble-open", Boolean(open) && stackchanPetIsMobile());
    button.setAttribute("aria-expanded", String(stackchanPetIsMobile() ? Boolean(open) : true));
    if (open) requestAnimationFrame(positionStackchanBubble);
  }

  function positionStackchanBubble() {
    const companion = $("stackchanCompanion");
    const bubble = $("stackchanCompanionBubble");
    if (!companion || !bubble || !stackchanPetIsMobile()
      || !companion.classList.contains("is-bubble-open")) return;
    const rect = companion.getBoundingClientRect();
    const margin = 8;
    const width = Math.min(245, window.innerWidth - margin * 2);
    const height = bubble.offsetHeight || 0;
    bubble.style.width = `${width}px`;
    const center = rect.left + rect.width / 2;
    const left = Math.min(window.innerWidth - width - margin, Math.max(margin, center - width / 2));
    const aboveTop = rect.top - 10 - height;
    const belowTop = rect.bottom + 10;
    const placeBelow = aboveTop < margin && belowTop + height <= window.innerHeight - margin;
    const top = Math.min(
      window.innerHeight - height - margin,
      Math.max(margin, placeBelow ? belowTop : aboveTop),
    );
    bubble.style.left = `${left - rect.left}px`;
    bubble.style.top = `${top - rect.top}px`;
    bubble.style.right = "auto";
    bubble.style.bottom = "auto";
    bubble.style.setProperty("--bubble-tail-x", `${Math.min(width - 18, Math.max(18, center - left))}px`);
    bubble.dataset.placement = placeBelow ? "below" : "above";
  }

  function applyStackchanPetPosition(left, top, { persist = false } = {}) {
    const companion = $("stackchanCompanion");
    if (!companion || !stackchanPetIsMobile()) return;
    const size = companion.offsetWidth || 54;
    const minX = 8;
    const maxX = Math.max(minX, window.innerWidth - size - 8);
    const minY = 72;
    const maxY = Math.max(minY, window.innerHeight - size - 72);
    const nextLeft = Math.min(maxX, Math.max(minX, Number(left) || minX));
    const nextTop = Math.min(maxY, Math.max(minY, Number(top) || maxY));
    companion.style.left = `${nextLeft}px`;
    companion.style.top = `${nextTop}px`;
    companion.style.right = "auto";
    companion.style.bottom = "auto";
    positionStackchanBubble();
    if (persist) {
      try {
        localStorage.setItem(STACKCHAN_COMPANION_POSITION_KEY, JSON.stringify({
          left: nextLeft / window.innerWidth,
          top: nextTop / window.innerHeight,
        }));
      } catch (err) {
        // Dragging still works when storage is unavailable.
      }
    }
  }

  function restoreStackchanPetPosition() {
    const companion = $("stackchanCompanion");
    if (!companion) return;
    if (!stackchanPetIsMobile()) {
      companion.classList.remove("is-bubble-open", "is-dragging");
      companion.style.removeProperty("left");
      companion.style.removeProperty("top");
      companion.style.removeProperty("right");
      companion.style.removeProperty("bottom");
      $("stackchanCompanionBtn")?.setAttribute("aria-expanded", "true");
      return;
    }
    setStackchanBubbleOpen(false);
    let saved = null;
    try {
      saved = JSON.parse(localStorage.getItem(STACKCHAN_COMPANION_POSITION_KEY) || "null");
    } catch (err) {
      saved = null;
    }
    if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
      applyStackchanPetPosition(saved.left * window.innerWidth, saved.top * window.innerHeight);
    } else {
      companion.style.removeProperty("left");
      companion.style.removeProperty("top");
      companion.style.removeProperty("right");
      companion.style.removeProperty("bottom");
      requestAnimationFrame(positionStackchanBubble);
    }
  }

  function setupStackchanCompanionPet() {
    const companion = $("stackchanCompanion");
    const avatar = $("stackchanCompanionBtn");
    if (!companion || !avatar) return;
    let dragging = false;
    let dragged = false;
    let startX = 0;
    let startY = 0;
    let initialLeft = 0;
    let initialTop = 0;
    const finishDrag = () => {
      if (!dragging) return;
      dragging = false;
      companion.classList.remove("is-dragging");
      if (dragged) {
        applyStackchanPetPosition(
          parseFloat(companion.style.left),
          parseFloat(companion.style.top),
          { persist: true },
        );
        suppressStackchanCompanionClick = true;
        setTimeout(() => { suppressStackchanCompanionClick = false; }, 0);
      }
    };
    avatar.addEventListener("pointerdown", (event) => {
      if (!stackchanPetIsMobile() || event.button > 0) return;
      const rect = companion.getBoundingClientRect();
      dragging = true;
      dragged = false;
      startX = event.clientX;
      startY = event.clientY;
      initialLeft = rect.left;
      initialTop = rect.top;
      companion.classList.add("is-dragging");
      avatar.setPointerCapture?.(event.pointerId);
    });
    avatar.addEventListener("pointermove", (event) => {
      if (!dragging) return;
      const dx = event.clientX - startX;
      const dy = event.clientY - startY;
      if (!dragged && Math.hypot(dx, dy) < 7) return;
      dragged = true;
      setStackchanBubbleOpen(false);
      event.preventDefault();
      applyStackchanPetPosition(initialLeft + dx, initialTop + dy);
    });
    avatar.addEventListener("pointerup", finishDrag);
    avatar.addEventListener("pointercancel", finishDrag);
    document.addEventListener("pointerdown", (event) => {
      if (!stackchanPetIsMobile() || !companion.classList.contains("is-bubble-open")) return;
      if (!companion.contains(event.target)) setStackchanBubbleOpen(false);
    });
    window.addEventListener("resize", () => {
      if (!stackchanPetIsMobile()) restoreStackchanPetPosition();
      else if (companion.style.left) {
        applyStackchanPetPosition(parseFloat(companion.style.left), parseFloat(companion.style.top));
      } else positionStackchanBubble();
    });
    const mobileQuery = window.matchMedia("(max-width: 760px)");
    mobileQuery.addEventListener?.("change", restoreStackchanPetPosition);
    const mapScreen = $("mapScreen");
    if (mapScreen && "ResizeObserver" in window) {
      new ResizeObserver(() => requestAnimationFrame(positionStackchanBubble)).observe(mapScreen);
    }
    restoreStackchanPetPosition();
  }

  async function loadLivingWorld({ announce = false } = {}) {
    try {
      const response = await fetch(
        `${API_BASE}/api/world/living?session_id=${encodeURIComponent(sessionId)}`,
        { cache: "no-store" }
      );
      if (!response.ok) return livingWorld;
      const next = await response.json();
      livingWorld = next;
      worldLife.updateLiving(next);
      const latestId = next.stackchan?.latest_event_id || null;
      const changed = latestId && latestId !== lastLivingEventId;
      if (changed) lastLivingEventId = latestId;
      if (announce && changed && activeScreenId() === "mapScreen"
        && !worldLife.root.classList.contains("active")
        && next.stackchan?.latest_observation) {
        showStackchanThought(next.stackchan.latest_observation);
      }
    } catch (err) {
      // The living world is an enhancement; the map and galleries stay usable without it.
    }
    return livingWorld;
  }

  async function askLivingStackchan() {
    const button = $("stackchanThoughtNext");
    if (button) button.disabled = true;
    const result = await worldLife.livingAction("companion", {
      locationId: "map",
      characterId: "stackchan",
      trigger: "map_companion_click",
    });
    if (button) button.disabled = false;
    if (result?.utterance?.text) {
      showStackchanThought(result.utterance.text);
      worldLife.playAudio({ character_id: "stackchan", text: result.utterance.text });
    }
  }

  function setupStackchanConsciousness() {
    $("stackchanThoughtNext").onclick = askLivingStackchan;
    $("stackchanCompanionBtn").onclick = (event) => {
      if (!stackchanPetIsMobile()) {
        askLivingStackchan();
        return;
      }
      event.preventDefault();
      if (suppressStackchanCompanionClick) return;
      setStackchanBubbleOpen(!$("stackchanCompanion").classList.contains("is-bubble-open"));
    };
    setupStackchanCompanionPet();
    showStackchanThought("留光境里的时间正在往前走。我会记下真正发生的事。");
    window.clearInterval(livingPollTimer);
    livingPollTimer = window.setInterval(() => {
      if (!document.hidden) loadLivingWorld({ announce: true }).then(() => visitRoom.renewHosts());
    }, 12000);
  }

  async function updateWorldState(patch = {}, event = null) {
    const payload = {
      session_id: sessionId,
      ...patch
    };
    if (event) payload.event = event;
    try {
      const response = await fetch(`${API_BASE}/api/world/state`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      if (response.ok) {
        worldState = await response.json();
      }
    } catch (err) {
      // The world state is an enhancement; direct browsing remains usable offline.
    }
    return worldState;
  }

  async function resetWorldState() {
    try {
      await fetch(
        `${API_BASE}/api/world/state?session_id=${encodeURIComponent(sessionId)}`,
        { method: "DELETE" }
      );
    } catch (err) {
      // Local progress is reset even if the server is unavailable.
    }
    worldState = null;
    worldTurnHistory = [];
    storyHistories.clear();
    storyDialogue = [];
    lastWorldLocationId = null;
  }

  function worldRuntimeContext() {
    const screen = activeScreenId();
    let gallery;
    let artifact;
    if (screen === "mapScreen") {
      gallery = galleries.find((item) => item.id === "original_display") || galleries[0];
      artifact = gallery?.artifacts?.[0];
    } else if (screen === "deviceScreen") {
      ({ gallery, artifact } = selectedDeviceBundle());
    } else {
      gallery = activeGallery || galleries.find((item) => item.id === "original_display") || galleries[0];
      artifact = activeArtifact || gallery?.artifacts?.[0];
    }
    return { gallery, artifact };
  }

  function renderWorldTurns(response) {
    if (!response?.turns?.length) return;
    response.turns.forEach((turn) => {
      worldTurnHistory.push(turn);
      const item = document.createElement("div");
      item.className = "world-turn-item";
      item.style.setProperty("--turn-accent", personaAccent({
        character_id: turn.speaker_id,
        name: turn.display_name
      }));
      const speaker = document.createElement("strong");
      speaker.textContent = turn.display_name;
      const text = document.createElement("p");
      text.textContent = turn.text;
      const channel = document.createElement("small");
      const channelLabel = turn.channel_id === "stackchan" ? "StackChan 通道" : "场景发声";
      const etiquette = turn.etiquette?.bow ? " · 向乾隆行礼" : "";
      channel.textContent = `${channelLabel}${etiquette} · ${turn.status || "已提交"}`;
      item.append(speaker, text, channel);
      $("worldTurnFeed").prepend(item);
      if ($("worldAskHistory")) $("worldAskHistory").append(item.cloneNode(true));
    });
    while ($("worldTurnFeed").children.length > 5) {
      $("worldTurnFeed").lastElementChild.remove();
    }
    const host = response.host;
    if (host) {
      const hostCharacter = storyCharacter(host.character_id);
      $("worldHostName").innerText = hostCharacter.name;
      $("worldHostLine").innerText = host.presence === "on_site"
        ? `乾隆正在${response.location_name}，并已让${host.delegated_name}接话。`
        : `乾隆通过 StackChan 听见这里的讲解，并让${host.delegated_name}先答。`;
      const portrait = $("worldPetPortrait");
      if (portrait && hostCharacter.portrait) {
        portrait.src = hostCharacter.portrait;
        portrait.alt = `${hostCharacter.name}桌宠`;
      }
    }
    const lastTurn = response.turns.at(-1);
    if (lastTurn) {
      setWorldSpeaker(lastTurn.speaker_id, lastTurn.display_name, lastTurn.text);
      $("worldDock").classList.add("pet-speaking");
      const persona = {
        ...storyCharacter(lastTurn.speaker_id),
        character_id: lastTurn.speaker_id,
        name: lastTurn.display_name
      };
      updateGuide(persona, {
        state: "speaking",
        line: lastTurn.text,
        status: `${lastTurn.channel_id === "stackchan" ? "StackChan 通道" : "场景发声"} · 已提交`
      });
    }
  }

  async function triggerWorldEvent(eventType, text = "") {
    if (!galleries.length) return null;
    const { gallery, artifact } = worldRuntimeContext();
    if (!gallery || !artifact) return null;
    const requestId = requestSerial;
    try {
      const response = await fetch(`${API_BASE}/api/world/turn`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          event_type: eventType,
          location_id: gallery.id,
          gallery_id: gallery.id,
          artifact_id: artifact.id,
          text,
          channel_id: "stackchan"
        })
      });
      if (!response.ok) return null;
      const data = await response.json();
      if (requestId !== requestSerial) return null;
      renderWorldTurns(data);
      lastWorldLocationId = gallery.id;
      return data;
    } catch (err) {
      return null;
    }
  }

  function clampWorldPetPosition(left, top) {
    const dock = $("worldDock");
    if (!dock) return { left: 0, top: 0 };
    const rect = dock.getBoundingClientRect();
    return {
      left: Math.max(8, Math.min(left, window.innerWidth - rect.width - 8)),
      top: Math.max(8, Math.min(top, window.innerHeight - rect.height - 8))
    };
  }

  function positionWorldPet(left, top, persist = false) {
    const dock = $("worldDock");
    if (!dock) return;
    const position = clampWorldPetPosition(left, top);
    dock.style.left = `${position.left}px`;
    dock.style.top = `${position.top}px`;
    dock.style.right = "auto";
    dock.style.bottom = "auto";
    if (persist) {
      try {
        localStorage.setItem(WORLD_PET_POSITION_KEY, JSON.stringify(position));
      } catch (err) {
        // Dragging still works when storage is unavailable.
      }
    }
  }

  function restoreWorldPetPosition() {
    let saved = null;
    try {
      saved = JSON.parse(localStorage.getItem(WORLD_PET_POSITION_KEY) || "null");
    } catch (err) {
      saved = null;
    }
    if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
      positionWorldPet(saved.left, saved.top);
    }
  }

  function pulseWorldPet(className, duration = 900) {
    const dock = $("worldDock");
    if (!dock) return;
    dock.classList.remove("pet-wave", "pet-nudge", "pet-speaking");
    void dock.offsetWidth;
    dock.classList.add(className);
    window.setTimeout(() => dock.classList.remove(className), duration);
  }

  function setWorldPetSpeaking(active) {
    $("worldDock")?.classList.toggle("pet-speaking", active);
  }

  function setupWorldPetInteractions() {
    const dock = $("worldDock");
    const handle = $("worldPetDragHandle");
    const action = $("worldPetAction");
    if (!dock || !handle || !action) return;
    restoreWorldPetPosition();

    handle.addEventListener("pointerdown", (event) => {
      if (event.button !== undefined && event.button !== 0) return;
      const rect = dock.getBoundingClientRect();
      worldPetDrag = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        left: rect.left,
        top: rect.top
      };
      dock.classList.add("pet-dragging");
      handle.setPointerCapture?.(event.pointerId);
      event.preventDefault();
    });

    handle.addEventListener("pointermove", (event) => {
      if (!worldPetDrag || event.pointerId !== worldPetDrag.pointerId) return;
      positionWorldPet(
        worldPetDrag.left + event.clientX - worldPetDrag.startX,
        worldPetDrag.top + event.clientY - worldPetDrag.startY
      );
    });

    const finishDrag = (event) => {
      if (!worldPetDrag || event.pointerId !== worldPetDrag.pointerId) return;
      const rect = dock.getBoundingClientRect();
      worldPetDrag = null;
      dock.classList.remove("pet-dragging");
      positionWorldPet(rect.left, rect.top, true);
    };
    handle.addEventListener("pointerup", finishDrag);
    handle.addEventListener("pointercancel", finishDrag);

    handle.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 40 : 16;
      const rect = dock.getBoundingClientRect();
      const directions = {
        ArrowLeft: [-step, 0],
        ArrowRight: [step, 0],
        ArrowUp: [0, -step],
        ArrowDown: [0, step]
      };
      const direction = directions[event.key];
      if (!direction) return;
      event.preventDefault();
      positionWorldPet(
        rect.left + direction[0],
        rect.top + direction[1],
        true
      );
    });

    action.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      const reactions = [
        "朕听着呢。来客想先问器物，还是先问宫里的规矩？",
        "别只盯着朕看，眼前这件器物也有话。",
        "来客这一问，倒让朕想换一个角度看。",
        "轻些逗。朕还在听陈设官回话。"
      ];
      $("worldHostLine").innerText = reactions[worldPetReactionIndex % reactions.length];
      worldPetReactionIndex += 1;
      pulseWorldPet(
        worldPetReactionIndex % 2 ? "pet-wave" : "pet-nudge",
        850
      );
    });

    window.addEventListener("resize", () => {
      const rect = dock.getBoundingClientRect();
      positionWorldPet(rect.left, rect.top);
    });
  }

  function openWorldAsk() {
    if (activeGallery) {
      if (!visitRoom.active) openGallery(activeGallery.id);
      visitRoom.talk();
    }
  }

  function openLegacyWorldAsk() {
    const { gallery, artifact } = worldRuntimeContext();
    if (!gallery) return;
    const localId = palace?.world_local_actors?.[gallery.id];
    const localName = localId
      ? storyCharacter(localId).name
      : getArtifactPersona(artifact, gallery).name;
    const sceneImage = gallery.image
      || galleryCardVisuals?.[gallery.id]?.[0]
      || "/assets/palace-map-generated.webp";
    const scenePath = mobileAsset(sceneImage);
    const sceneUrl = scenePath.startsWith("/") ? scenePath : `/${scenePath}`;
    document.querySelector(".world-ask-panel").style.setProperty(
      "--world-ask-scene-image",
      `url("${sceneUrl}")`
    );
    stopWorldSpeech();
    $("worldAskHistory").replaceChildren();
    worldTurnHistory = [];
    worldChatHistory = [];
    const location = activeScreenId() === "mapScreen"
      ? `宫城总览；乾隆在原状陈列接待`
      : gallery.name;
    $("worldAskStatus").innerText = `当前位置：${location}。可以直接点名乾隆、StackChan 或${localName}。`;
    setOverlayActive($("worldAskOverlay"), true);
    $("worldAskInput").focus();
  }

  function appendWorldAskMessage(speaker, text, isUser = false) {
    const item = document.createElement("div");
    item.className = `world-ask-message${isUser ? " user" : ""}`;
    const name = document.createElement("strong");
    name.textContent = speaker;
    const copy = document.createElement("p");
    copy.textContent = text;
    item.append(name, copy);
    setWorldMessagePortrait(item, isUser ? "visitor" : "", speaker);
    $("worldAskHistory").append(item);
    $("worldAskHistory").scrollTop = $("worldAskHistory").scrollHeight;
    return item;
  }

  function appendWorldStreamMessage(speaker = "正在回应") {
    const item = document.createElement("div");
    item.className = "world-ask-message streaming";
    const name = document.createElement("strong");
    name.textContent = speaker;
    const copy = document.createElement("p");
    copy.textContent = "…";
    item.append(name, copy);
    $("worldAskHistory").append(item);
    $("worldAskHistory").scrollTop = $("worldAskHistory").scrollHeight;
    return { item, name, copy };
  }

  function setWorldMessagePortrait(item, characterId, name) {
    if (!characterId) return;
    const character = storyCharacter(characterId);
    item.dataset.characterId = characterId;
    const source = portraitThumbnail(character.portrait);
    if (!source) return;
    let portrait = item.querySelector(".world-message-portrait");
    if (!portrait) {
      portrait = document.createElement("img");
      portrait.className = "world-message-portrait";
      portrait.onerror = () => { portrait.hidden = true; };
      item.prepend(portrait);
    }
    portrait.src = source;
    portrait.hidden = false;
    portrait.alt = name || character.name;
  }

  function setWorldSpeaker(characterId, name, text) {
    const character = storyCharacter(characterId);
    $("worldHostName").innerText = name || character.name;
    $("worldHostLine").innerText = text;
    if (character.portrait) {
      $("worldPetPortrait").src = portraitThumbnail(character.portrait);
      $("worldPetPortrait").alt = name || character.name;
    }
  }

  async function consumeEventStream(response, onEvent) {
    if (!response.body) throw new Error("浏览器不支持流式响应");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      buffer = buffer.replace(/\r\n/g, "\n");
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        let event = "message";
        const dataLines = [];
        block.split("\n").forEach((line) => {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        });
        if (dataLines.length) {
          let data = null;
          try {
            data = JSON.parse(dataLines.join("\n"));
          } catch (err) {
            data = { text: dataLines.join("\n") };
          }
          onEvent(event, data);
        }
        boundary = buffer.indexOf("\n\n");
      }
      if (done) break;
    }
  }

  function stopWorldSpeech() {
    worldSpeechToken += 1;
    setWorldPetSpeaking(false);
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    const audio = $("worldAskAudio");
    if (audio) {
      audio.pause();
      audio.hidden = true;
      audio.removeAttribute("src");
      audio.load();
    }
  }

  function playWorldTurnAudio(url, token) {
    const audio = $("worldAskAudio");
    if (!browserVoiceAllowed() || !audio || !url || token !== worldSpeechToken) return Promise.resolve(false);
    return new Promise((resolve) => {
      let settled = false;
      const finish = (played) => {
        if (settled) return;
        settled = true;
        audio.onended = null;
        audio.onerror = null;
        audio.onpause = null;
        audio.onplay = null;
        setWorldPetSpeaking(false);
        resolve(played);
      };
      audio.onended = () => finish(true);
      audio.onerror = () => finish(false);
      audio.onpause = () => finish(false);
      audio.onplay = () => setWorldPetSpeaking(true);
      audio.hidden = false;
      audio.src = url;
      audio.load();
      audio.play().catch(() => finish(false));
    });
  }

  async function speakWorldTurns(turns = []) {
    stopWorldSpeech();
    if (!turns.length) return false;
    const token = worldSpeechToken;
    let played = 0;
    for (const turn of turns) {
      if (token !== worldSpeechToken) return false;
      const audioPlayed = await playWorldTurnAudio(turn.audio_url, token);
      if (audioPlayed) {
        played += 1;
        continue;
      }
      return false;
    }
    return played === turns.length;
  }

  async function requestWorldAudio(turns = []) {
    if (!browserVoiceAllowed() || !turns.length) return turns;
    try {
      const response = await fetch(`${API_BASE}/api/world/tts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          turns: turns.map((turn) => ({
            speaker_id: turn.speaker_id,
            text: turn.text
          }))
        })
      });
      if (!response.ok) return turns;
      const data = await response.json();
      return turns.map((turn, index) => ({
        ...turn,
        audio_url: data.turns?.[index]?.audio_url || ""
      }));
    } catch (err) {
      return turns;
    }
  }

  async function sendWorldQuestion() {
    const input = $("worldAskInput");
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    cancelActiveRequest();
    const requestId = requestSerial;
    activeRequestController = new AbortController();
    const history = worldChatHistory.slice(-12);
    appendWorldAskMessage("游客", text, true);
    worldChatHistory.push({ role: "user", text });
    const streaming = appendWorldStreamMessage();
    $("worldAskStatus").innerText = "正在连接人物……";
    const { gallery, artifact } = worldRuntimeContext();
    if (!gallery || !artifact) {
      streaming.copy.textContent = "当前场景还没有准备好，请先进入一个展馆。";
      return;
    }
    let fullText = "";
    let speakerId = palace?.world_local_actors?.[gallery.id] || "qianlong";
    let speakerName = storyCharacter(speakerId).name;
    let source = "llm";
    let aiStatus = null;
    try {
      const response = await fetch(`${API_BASE}/api/world/chat/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Accept": "text/event-stream"
        },
        body: JSON.stringify({
          session_id: sessionId,
          gallery_id: gallery.id,
          artifact_id: artifact.id,
          text,
          history
        }),
        signal: activeRequestController.signal
      });
      if (!response.ok) throw new Error(`stream failed: ${response.status}`);
      let firstToken = true;
      await consumeEventStream(response, (event, data) => {
        if (requestId !== requestSerial) return;
        if (event === "meta") {
          speakerId = data.speaker_id || speakerId;
          speakerName = data.display_name || speakerName;
          streaming.name.textContent = speakerName;
          setWorldMessagePortrait(streaming.item, speakerId, speakerName);
          setWorldSpeaker(speakerId, speakerName, "正在回应……");
          $("worldAskStatus").innerText = `${speakerName}正在回应……`;
          setWorldPetSpeaking(true);
        } else if (event === "token") {
          if (firstToken) {
            streaming.copy.textContent = "";
            firstToken = false;
          }
          fullText += data.text || "";
          streaming.copy.textContent = fullText;
          $("worldHostLine").innerText = fullText;
          $("worldAskHistory").scrollTop = $("worldAskHistory").scrollHeight;
        } else if (event === "done") {
          fullText = data.text || fullText;
          speakerId = data.speaker_id || speakerId;
          speakerName = data.display_name || speakerName;
          source = data.source || source;
          aiStatus = data.ai_status || null;
        }
      });
    } catch (err) {
      if (requestId !== requestSerial) return;
      const fallback = await triggerWorldEvent("user_question", text);
      const turn = fallback?.turns?.[0];
      if (!turn) {
        streaming.name.textContent = "小世界";
        streaming.copy.textContent = "人物暂时没有回应，请稍后再试。";
        setWorldPetSpeaking(false);
        return;
      }
      speakerId = turn.speaker_id;
      speakerName = turn.display_name;
      fullText = turn.text;
      source = "fallback";
      streaming.name.textContent = speakerName;
      streaming.copy.textContent = fullText;
    }
    if (requestId !== requestSerial) return;
    streaming.item.classList.remove("streaming");
    streaming.name.textContent = speakerName;
    streaming.copy.textContent = fullText || "……";
    worldChatHistory.push({
      role: "assistant",
      speaker_id: speakerId,
      text: fullText
    });
    setWorldMessagePortrait(streaming.item, speakerId, speakerName);
    setWorldSpeaker(speakerId, speakerName, fullText);
    $("worldAskStatus").innerText = source === "llm"
      ? "实时回应完成 · 正在准备讲解声线音频"
      : aiStatus?.message || "模型暂不可用，本次使用离线回答 · 正在准备讲解声线音频";
    const voicedTurns = await requestWorldAudio([
      { speaker_id: speakerId, text: fullText }
    ]);
    if (requestId !== requestSerial) return;
    const hasNarrationAudio = voicedTurns.some((turn) => turn.audio_url);
    if (hasNarrationAudio) {
      $("worldAskStatus").innerText = "讲解声线音频已生成 · 正在朗读";
    }
    const completed = await speakWorldTurns(voicedTurns);
    setWorldPetSpeaking(false);
    if (completed) {
      $("worldAskStatus").innerText = source === "llm"
        ? "实时回答与讲解声线朗读完成。"
        : "离线回答已保留；讲解声线朗读完成。";
    } else if (hasNarrationAudio) {
      $("worldAskStatus").innerText = "音频已就绪，可点击播放器播放。";
    } else {
      $("worldAskStatus").innerText = source === "llm"
        ? "实时回答已完成；讲解声线音频暂未生成。"
        : aiStatus?.message || "模型暂不可用；回答文字已保留。";
    }
    input.focus();
  }

  function setBusy(scope, busy, text) {
    const output = scope === "device" ? $("deviceOutput") : scope === "detail" ? $("detailAiOutput") : $("galleryAiOutput");
    if (text) output.innerText = text;
    ["galleryAskBtn", "galleryIntroBtn", "gallerySceneBtn", "detailAskBtn", "detailIntroBtn", "detailSceneBtn", "deviceAskBtn"].forEach((id) => {
      const el = $(id);
      if (el) el.disabled = busy;
    });
  }

  function clearSources(scope) {
    const sourceBox = scope === "device" ? $("deviceSources") : scope === "detail" ? $("detailSources") : $("gallerySources");
    sourceBox.classList.remove("active");
    sourceBox.replaceChildren();
  }

  function renderSources(scope, contexts = []) {
    const sourceBox = scope === "device" ? $("deviceSources") : scope === "detail" ? $("detailSources") : $("gallerySources");
    const unique = [];
    const seen = new Set();
    contexts.forEach((item) => {
      const key = `${item.title}-${item.source}`;
      if (!seen.has(key)) {
        unique.push(item);
        seen.add(key);
      }
    });
    sourceBox.replaceChildren(...unique.slice(0, 4).map((item) => {
      const chip = document.createElement(item.source_url ? "a" : "span");
      chip.className = "source-chip";
      if (item.source_url) {
        chip.href = item.source_url;
        chip.target = "_blank";
        chip.rel = "noopener noreferrer";
      }
      const title = document.createElement("strong");
      title.textContent = item.title || "";
      const status = item.citation_status ? `（${item.citation_status}）` : "";
      chip.append(title, document.createTextNode(` · ${item.source || ""}${status}`));
      return chip;
    }));
    sourceBox.classList.toggle("active", unique.length > 0);
  }

  function setVoiceStatus(scope, title, text = "", active = true) {
    const box = scope === "detail" ? $("detailVoiceStatus") : $("galleryVoiceStatus");
    box.replaceChildren();
    if (title) {
      const heading = document.createElement("strong");
      const copy = document.createElement("span");
      heading.textContent = title;
      copy.textContent = text;
      box.append(heading, copy);
    }
    box.classList.toggle("active", active && Boolean(title));
  }

  function setAudioStatus(scope, title, text = "", active = true) {
    const box = scope === "device" ? $("deviceAudioStatus") : scope === "detail" ? $("detailAudioStatus") : $("galleryAudioStatus");
    box.replaceChildren();
    if (title) {
      const heading = document.createElement("strong");
      heading.textContent = title;
      box.append(heading);
      if (text) box.append(document.createTextNode(` ${text}`));
    }
    box.classList.toggle("active", active && Boolean(title));
  }

  const audioScopeConfig = {
    device: { audio: "deviceAudio", button: "devicePlayBtn", link: "deviceAudioLink" },
    gallery: { audio: "galleryAudio", button: "galleryPlayBtn", link: "galleryAudioLink" },
    detail: { audio: "detailAudio", button: "detailPlayBtn", link: "detailAudioLink" }
  };

  function setAudioPlaybackAvailable(scope, available, url = "") {
    const config = audioScopeConfig[scope] || audioScopeConfig.gallery;
    const button = $(config.button);
    const link = $(config.link);
    if (!button) return;
    button.hidden = !available;
    button.textContent = "播放讲解";
    if (link) {
      link.hidden = !available || !url;
      link.href = url || "#";
    }
  }

  async function toggleScopedAudio(scope) {
    const config = audioScopeConfig[scope] || audioScopeConfig.gallery;
    const audio = $(config.audio);
    const button = $(config.button);
    if (!browserVoiceAllowed() || !audio || !button || !audio.currentSrc) return;
    if (audio.paused) {
      try {
        await audio.play();
        reportPlayback("playing", worldState?.playback?.line_id || null);
        setAudioStatus(scope, "正在播放", "可以继续使用播放器暂停或调整进度。");
      } catch (err) {
        const mediaCode = audio.error?.code;
        let detail = "当前浏览器未接受音频播放，请点击“打开音频文件”直接播放。";
        if (err.name === "NotAllowedError") {
          detail = "浏览器阻止了播放，请再次点击“播放讲解”或检查页面声音权限。";
        } else if (mediaCode === MediaError.MEDIA_ERR_NETWORK) {
          detail = "音频下载失败，请确认后端仍在运行后重试。";
        } else if (
          mediaCode === MediaError.MEDIA_ERR_DECODE
          || mediaCode === MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED
        ) {
          detail = "浏览器无法解码这段 MP3，请点击“打开音频文件”使用系统播放器。";
        }
        setAudioStatus(
          scope,
          "无法播放音频",
          `${detail}${mediaCode ? `（媒体错误码 ${mediaCode}）` : ""}`
        );
      }
    } else {
      audio.pause();
      reportPlayback("paused", worldState?.playback?.line_id || null);
      setAudioStatus(scope, "音频已暂停", "点击“播放讲解”可继续。");
    }
  }

  function setupAudioPlaybackControls() {
    Object.entries(audioScopeConfig).forEach(([scope, config]) => {
      const audio = $(config.audio);
      const button = $(config.button);
      if (!audio || !button) return;
      button.addEventListener("click", () => toggleScopedAudio(scope));
      audio.addEventListener("play", () => {
        button.textContent = "暂停讲解";
      });
      audio.addEventListener("pause", () => {
        button.textContent = "继续讲解";
      });
      audio.addEventListener("ended", () => {
        button.textContent = "重新播放";
      });
    });
  }

  function renderDeviceMeta(items = []) {
    $("deviceMeta").replaceChildren(...items.map((text) => {
      const chip = document.createElement("span");
      chip.className = "device-chip";
      chip.textContent = text;
      return chip;
    }));
  }

  async function loadPalace() {
    const res = await fetch(`${API_BASE}/api/palace`, { cache: "no-store" });
    if (!res.ok) throw new Error(`palace data failed: ${res.status}`);
    palace = await res.json();
    galleries = palace.galleries;
    charactersById = palace.character_registry?.characters || {};
    worldIntro.configure(palace.world_intro || {});
    worldIntro.setDataReady();
    worldLife.configure(palace.world_life || {});
    setupStackchanConsciousness();
    artifactOrder = galleries.flatMap((gallery) => gallery.artifacts.map((artifact) => artifact.id));
    $("mapTitle").innerText = palace.museum.title;
    $("mapOpening").innerText = palace.museum.opening;
    $("routeNoteText").innerText = palace.museum.route_note;
    renderPins();
    renderRoute();
    updateVisitProgress();
    updatePinVisitedState();
    routeInitialView();
  }

  async function loadPalaceWithRetry(maxAttempts = 4) {
    let lastError = null;
    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      try {
        return await loadPalace();
      } catch (err) {
        lastError = err;
        $("mapOpening").innerText = `后端正在唤醒或加载资料，正在重试 ${attempt}/${maxAttempts}...`;
        await new Promise((resolve) => setTimeout(resolve, attempt * 1200));
      }
    }
    throw lastError;
  }

  function routeInitialView() {
    const params = new URLSearchParams(window.location.search);
    const view = params.get("view");
    const galleryId = params.get("gallery") || galleries[0]?.id;
    const artifactId = params.get("artifact");
    if (view === "device") {
      openDeviceMode();
      return;
    }
    if (view === "map") {
      showScreen("mapScreen");
      return;
    }
    if (view === "gallery") {
      openGallery(galleryId);
      return;
    }
    if (view === "detail") {
      openGallery(galleryId);
      if (artifactId) openDetail(artifactId);
    }
  }

  function renderPins() {
  const layer = $("pinLayer");
  layer.replaceChildren();
  galleries.forEach((gallery) => {
    const pin = document.createElement("button");
    pin.type = "button";
    pin.className = "map-pin";
    pin.setAttribute(
      "aria-label",
      `${gallery.name}，${gallery.zone}${gallery.visit_status ? `，${gallery.visit_status}` : ""}${gallery.route_order === "支" ? "，东侧支线" : `，主线第 ${gallery.route_order} 站`}`
    );
    pin.title = gallery.visit_status || gallery.zone || gallery.name;
    pin.style.setProperty("--x", gallery.x);
    pin.style.setProperty("--y", gallery.y);
    const heat = document.createElement("span");
    heat.className = "pin-heat";
    heat.id = `heat-${gallery.id}`;
    const building = document.createElement("span");
    building.className = "map-building3d";
    building.style.setProperty("--building-scale", String(gallery.route_order === "支" ? .82 : 1));
    const roof = document.createElement("span");
    roof.className = "building-roof";
    const body = document.createElement("span");
    body.className = "building-body";
    const lantern = document.createElement("span");
    lantern.className = "building-lantern";
    building.append(body, roof, lantern);
    const label = document.createElement("span");
    label.className = "pin-label";
    label.append(document.createTextNode(gallery.name || ""));
    const zone = document.createElement("span");
    zone.textContent = gallery.zone || "";
    label.append(zone);
    const order = document.createElement("span");
    order.className = "pin-order";
    order.classList.toggle("branch", gallery.route_order === "支");
    order.textContent = gallery.route_order ?? "";
    pin.append(heat, building, order, label);
    pin.addEventListener("pointerenter", () => showMapPlaceStatus(gallery));
    pin.addEventListener("focus", () => showMapPlaceStatus(gallery));
    pin.addEventListener("pointerleave", () => hideMapPlaceStatus());
    pin.addEventListener("blur", () => hideMapPlaceStatus());
    pin.onclick = () => openGallery(gallery.id);
    layer.appendChild(pin);
  });
  updateHeatLevels();
}

function showMapPlaceStatus(gallery) {
  const card = $("mapPlaceStatus");
  if (!card || !gallery) return;
  $("mapPlaceType").textContent = "展馆 · 同行人物";
  $("mapPlaceName").textContent = gallery.name;
  $("mapPlaceSummary").textContent = gallery.summary || gallery.zone || "";
  const mount = $("mapPlaceCharacters");
  const liveLocation = worldLife.living?.locations?.[gallery.id];
  const present = liveLocation?.actors || [];
  if (!present.length) {
    const empty = document.createElement("p");
    empty.className = "map-status-empty";
    empty.textContent = "此刻没有人物停留，馆内展物仍可参观。";
    mount.replaceChildren(empty);
    card.hidden = false;
    return;
  }
  mount.replaceChildren(...present.slice(0, 3).map((entry) => {
    const person = storyCharacter(entry.character_id);
    const item = document.createElement("div");
    item.className = "map-status-character";
    const image = document.createElement("img");
    image.src = portraitThumbnail(person.portrait);
    image.alt = person.name || "";
    const copy = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = person.name || entry.character_id;
    const status = document.createElement("span");
    status.textContent = `${entry.activity_label || "做着自己的事"} · ${entry.mood || "平静"}`;
    copy.append(name, status);
    item.append(image, copy);
    return item;
  }));
  card.hidden = false;
}

function hideMapPlaceStatus() {
  const card = $("mapPlaceStatus");
  if (card) card.hidden = true;
}

function computeHeatLevel(gallery) {
  const hour = new Date().getHours();
  let baseLevel = 0.55;
  if (hour >= 10 && hour < 12) baseLevel = 0.9;
  else if (hour >= 14 && hour < 16) baseLevel = 0.95;
  else if (hour >= 12 && hour < 14) baseLevel = 0.75;
  else if (hour < 9 || hour >= 17) baseLevel = 0.4;
  const wobble = (Math.sin(Date.now() / 9000 + gallery.x) + 1) / 2 * 0.2;
  return Math.min(1, Math.max(0.35, baseLevel + wobble));
}

function updateHeatLevels() {
  galleries.forEach((gallery) => {
    const el = document.getElementById(`heat-${gallery.id}`);
    if (!el) return;
    const level = computeHeatLevel(gallery);
    el.parentElement.style.setProperty("--heat", level.toFixed(2));
  });
}

setInterval(updateHeatLevels, 4000);

  const routeThemeDescriptions = {
    main: "主线依故宫官网自南向北单向参观说明：午门入宫，先看东西两翼，再进入内廷与东北诸馆，最后神武门出宫。",
    power: "看权力：沿中轴观看外朝、内廷与宁寿宫，把礼仪空间和珍宝收藏放在同一条权力叙事里。",
    craft: "看工艺：从武英殿陶瓷、南大库家具到承乾宫青铜、奉先殿钟表，最后在珍宝馆看多工种协作的成品。",
    daily: "看日常：从文华殿书画与南大库家具进入慈宁宫雕塑、奉先殿钟表，再以原状陈列还原宫廷生活。"
  };

  function routeThemePoints(theme) {
    const main = palace?.museum?.route || [];
    if (theme === "main") return main;
    const stops = {
      power: ["午门", "中轴原状陈列", "宁寿宫", "神武门"],
      craft: ["午门", "武英殿", "南大库", "承乾宫", "奉先殿", "宁寿宫", "神武门"],
      daily: ["午门", "文华殿", "南大库", "慈宁宫", "奉先殿", "中轴原状陈列", "神武门"]
    };
    const byLabel = new Map(main.map((point) => [point.label, point]));
    return (stops[theme] || stops.power).map((label) => byLabel.get(label)).filter(Boolean);
  }

  function renderRoute(theme = activeRouteTheme) {
  const svg = $("routeLayer");
  if (!svg || !galleries.length) return;
  const viewBox = "0 0 100 100";
  svg.setAttribute("viewBox", viewBox);
  svg.setAttribute("preserveAspectRatio", "none");
  const routePoints = routeThemePoints(theme);
  if (!routePoints.length) return;
  const pathFragments = [];

  function appendRoute(points, branch = false) {
    const pointsText = points
      .filter((point) => Number.isFinite(Number(point.x)) && Number.isFinite(Number(point.y)))
      .map((point) => `${Number(point.x)},${Number(point.y)}`)
      .join(" ");
    if (!pointsText) return;
    const glow = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    const route = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    glow.setAttribute("class", `route-path glow${branch ? " branch" : ""}`);
    route.setAttribute("class", `route-path${branch ? " branch" : ""}`);
    glow.setAttribute("points", pointsText);
    route.setAttribute("points", pointsText);
    pathFragments.push(glow, route);
  }

  appendRoute(routePoints);
  if (theme === "main") (palace?.museum?.branch_routes || []).forEach((branch) => {
    appendRoute(branch.points || [], true);
  });

  const markers = routePoints.map((point, index) => {
    const marker = document.createElementNS("http://www.w3.org/2000/svg", "ellipse");
    const isGate = index === 0 || index === routePoints.length - 1;
    marker.setAttribute("cx", String(point.x));
    marker.setAttribute("cy", String(point.y));
    marker.setAttribute("rx", isGate ? "0.85" : "0.48");
    marker.setAttribute("ry", isGate ? "1.5" : "0.85");
    marker.setAttribute("class", index === 0 || index === routePoints.length - 1
      ? "route-marker gate"
      : "route-marker");
    return marker;
  });
  svg.replaceChildren(...pathFragments, ...markers);
}

  function applyRouteTheme(theme, announce = true) {
    activeRouteTheme = routeThemeDescriptions[theme] ? theme : "main";
    document.querySelectorAll("[data-route-theme]").forEach((button) => {
      const active = button.dataset.routeTheme === activeRouteTheme;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    renderRoute(activeRouteTheme);
    if (announce) {
      $("routeNoteText").innerText = routeThemeDescriptions[activeRouteTheme];
      const config = typeof itineraryThemeConfig !== "undefined"
        ? itineraryThemeConfig[activeRouteTheme]
        : null;
      if (config) {
        updateWorldState(
          {
            route_stop: config.galleries.at(-1),
            choice: `选择${config.title}路线`
          },
          {
            type: "route_theme",
            text: `选择${config.title}路线`,
            character_id: "visitor"
          }
        );
      }
    }
  }

  const itineraryThemeConfig = {
    power: {
      title: "看权力",
      summary: "中轴礼仪空间、内廷秩序与东北宁寿宫收藏。",
      galleries: ["original_display", "treasures", "architecture"]
    },
    craft: {
      title: "看工艺",
      summary: "陶瓷、家具、青铜、钟表与珍宝，观察多工种如何协作。",
      galleries: ["ceramics", "furniture", "bronzes", "clocks", "treasures"]
    },
    daily: {
      title: "看日常",
      summary: "书画、家具、雕塑、钟表与宫殿陈设中的日常生活线索。",
      galleries: ["calligraphy", "furniture", "sculpture", "clocks", "original_display"]
    }
  };

  function renderItinerary(theme = activeItineraryTheme) {
    activeItineraryTheme = itineraryThemeConfig[theme] ? theme : "power";
    const config = itineraryThemeConfig[activeItineraryTheme];
    const worldGalleries = new Set(worldState?.gallery_history || []);
    const visitedCount = galleries.filter(
      (gallery) => visitedGalleries[gallery.id] || worldGalleries.has(gallery.id)
    ).length;
    const cardCount = Math.max(
      Object.keys(cardMemory || {}).length,
      worldState?.cards?.length || 0
    );
    $("itineraryStopCount").innerText = `${config.galleries.length} 站`;
    $("itineraryVisitedCount").innerText = `${visitedCount} 馆`;
    $("itineraryCardCount").innerText = `${cardCount} 笺`;
    document.querySelectorAll("[data-itinerary-theme]").forEach((button) => {
      button.classList.toggle("active", button.dataset.itineraryTheme === activeItineraryTheme);
      button.setAttribute("aria-pressed", String(button.dataset.itineraryTheme === activeItineraryTheme));
    });
    const list = $("itineraryRoute");
    list.replaceChildren(...config.galleries.map((galleryId) => {
      const gallery = galleries.find((item) => item.id === galleryId);
      const item = document.createElement("li");
      const name = document.createElement("strong");
      name.textContent = gallery?.name || galleryId;
      const meta = document.createElement("span");
      meta.textContent = gallery?.visit_status
        || (visitedGalleries[galleryId] ? "已走过" : gallery?.zone || "");
      item.append(name, meta);
      return item;
    }));
    const eventLabels = {
      user_question: "提问",
      council_question: "三席追问",
      choice: "选择",
      correction: "纠正",
      story_beat: "剧情推进",
      story_skipped: "跳过剧情",
      story_paused: "暂离剧情",
      chapter_completed: "章节完成",
      route_theme: "路线选择",
      card_collected: "获得凭笺",
      playback_interrupted: "讲解被打断"
    };
    const recentEvents = [...(worldState?.event_log || [])]
      .reverse()
      .filter((event) => eventLabels[event.type] && event.text)
      .slice(0, 5);
    const digest = $("itineraryDigest");
    if (!recentEvents.length) {
      digest.replaceChildren(
        Object.assign(document.createElement("span"), {
          textContent: "还没有形成个人事件记录。进入展馆、追问或选择后，这里会留下真实行迹。"
        })
      );
    } else {
      digest.replaceChildren(...recentEvents.map((event) => {
        const row = document.createElement("span");
        const label = document.createElement("strong");
        label.textContent = `${eventLabels[event.type]}：`;
        row.append(label, document.createTextNode(event.text));
        return row;
      }));
    }
  }

  function openItinerary() {
    renderItinerary(activeItineraryTheme);
    setOverlayActive($("itineraryOverlay"), true);
  }

  function applyItinerary() {
    const routeTheme = activeItineraryTheme;
    applyRouteTheme(routeTheme);
    setOverlayActive($("itineraryOverlay"), false);
    showScreen("mapScreen");
  }

  function storyChapterForGallery(galleryId) {
    const template = palace?.world_story_templates?.scenes?.[galleryId];
    const beats = template?.story_graph;
    if (!template || !beats || !template.actors?.length) return null;
    return {
      sceneId: template.chapter_id,
      galleryId,
      title: template.title,
      eyebrow: template.eyebrow || "Palace Living World",
      objective: template.objective || "",
      startBeat: template.start_beat || Object.keys(beats)[0],
      actors: template.actors,
      artifactId: template.context?.artifact_id || null,
      initiative: template.initiative || null,
      beats
    };
  }

  function storyChapterProgress(chapter) {
    const progress = worldState?.story_progress?.[chapter.sceneId];
    if (progress && chapter.beats[progress]) return progress;
    if (
      worldState?.scene_id === chapter.sceneId
      && worldState?.story_beat
      && chapter.beats[worldState.story_beat]
    ) {
      return worldState.story_beat;
    }
    return null;
  }

  function storyCharacter(characterId) {
    characterId = charactersById[characterId]?.replaced_by || characterId;
    return charactersById[characterId] || {
      character_id: characterId,
      name: characterId,
      portrait: null,
      voice: ""
    };
  }

  function appendStoryLine(characterId, text) {
    const character = storyCharacter(characterId);
    storyDialogue.push({ character_id: characterId, name: character.name, text });
    if (activeStory) storyHistories.set(activeStory.sceneId, storyDialogue);
  }

  function renderStoryDialogue() {
    $("storyDialogue").replaceChildren(...storyDialogue.map((line) => {
      const item = document.createElement("div");
      item.className = `story-line${line.character_id === "visitor" ? " user" : ""}`;
      const speaker = document.createElement("strong");
      speaker.textContent = line.name;
      const text = document.createElement("p");
      text.textContent = line.text;
      item.append(speaker, text);
      return item;
    }));
    const dialogue = $("storyDialogue");
    dialogue.scrollTop = dialogue.scrollHeight;
  }

  function stopStoryInitiative() {
    if (storyInitiativeTimer !== null) {
      window.clearTimeout(storyInitiativeTimer);
      storyInitiativeTimer = null;
    }
  }

  function setStoryArtifact(artifactId) {
    if (!activeGallery || !artifactId) return;
    const artifact = activeGallery.artifacts.find((item) => item.id === artifactId);
    if (!artifact) return;
    activeArtifact = artifact;
    const persona = getArtifactPersona(artifact, activeGallery);
    $("galleryAvatar").innerText = persona.name.slice(0, 1);
    $("galleryPersonaName").innerText = persona.name;
    $("galleryPersonaRole").innerText = personaSummary(persona);
    $("detailQuestion").value = `这件${artifact.title}为什么重要？`;
    updateRelationshipView(persona, artifact);
    if (visitRoom.active && visitRoom.artifact?.id !== artifact.id) visitRoom.setArtifact(artifact);
    document.querySelectorAll(".artifact-tile").forEach((tile, index) => {
      tile.classList.toggle(
        "selected",
        activeGallery.artifacts[index]?.id === artifact.id
      );
    });
  }

  function renderStoryBeat(beatId, choice = null) {
    if (!activeStory) return;
    const chapter = activeStory.beats[beatId] || activeStory.beats[activeStory.startBeat];
    if (choice?.artifact_id) setStoryArtifact(choice.artifact_id);
    stopStoryInitiative();
    $("storyAmbient").innerText = chapter.ambient;
    storyStage.start(chapter.lines, { resetCast: beatId === activeStory.startBeat });
    renderStoryDialogue();
    $("storyChoices").replaceChildren(...chapter.choices.map((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "story-choice";
      button.textContent = item.label;
      button.onclick = () => chooseStoryOption(beatId, item);
      return button;
    }));
    if (beatId === "reply_received" && worldState?.human_book?.draft) showLetterDraft(worldState.human_book.draft);
    updateWorldState(
      {
        scene_id: activeStory.sceneId,
        gallery_id: activeStory.galleryId,
        artifact_id: activeArtifact?.id,
        story_beat: beatId,
        current_speaker: chapter.lines[0]?.character_id || null,
        story_progress: { [activeStory.sceneId]: beatId }
      },
      {
        type: "story_beat",
        text: chapter.ambient,
        character_id: chapter.lines[0]?.character_id || null
      }
    );
  }

  async function chooseStoryOption(currentBeat, choice) {
    stopStoryInitiative();
    if (!activeStory) return;
    const token = ++storyChoiceToken;
    const sourceStory = activeStory;
    const current = () => storyActive && token === storyChoiceToken && activeStory === sourceStory;
    storyStage.stop();
    appendStoryLine("visitor", choice.label);
    renderStoryDialogue();
    const patch = {
      scene_id: activeStory.sceneId,
      gallery_id: activeStory.galleryId,
      artifact_id: choice.artifact_id || activeArtifact?.id,
      choice: choice.label,
      correction: choice.correction || null,
      story_completed: choice.action === "close" ? activeStory.sceneId : null
    };
    if (choice.prompt_id) {
      showStoryReplyForm(choice.prompt_id);
      return;
    }
    if (choice.action === "open_evidence") {
      patch.story_beat = "free_explore";
      patch.story_progress = { [activeStory.sceneId]: "free_explore" };
      await updateWorldState(patch, {
        type: "choice",
        text: choice.label,
        character_id: "visitor"
      });
      if (!current()) return;
      if (visitRoom.active) {
        visitRoom.chapter = false;
        if (!visitRoom.artifact && activeArtifact) visitRoom.setArtifact(activeArtifact);
        visitRoom.mode("talk"); visitRoom.inspect(); return;
      }
      closeStory(true);
      openDetail(activeArtifact.id);
      const reviewer = storyCharacter("evidence_reviewer");
      updateGuide(reviewer, {
        line: "先看画面里直接可见的线索，再核对资料；资料不足的地方保留为待判断。",
        status: "证据核验 · 主动提示"
      });
      reportPlayback("idle", null, "evidence_reviewer");
      return;
    }
    if (choice.action === "ask") {
      patch.story_beat = "free_explore";
      patch.story_progress = { [activeStory.sceneId]: "free_explore" };
      await updateWorldState(patch, {
        type: "user_takeover",
        text: "游客选择直接提问",
        character_id: "visitor"
      });
      if (!current()) return;
      if (visitRoom.active) { visitRoom.chapter = false; visitRoom.talk(); return; }
      closeStory(true);
      $("galleryQuestion").focus();
      return;
    }
    if (choice.action === "close") {
      patch.story_beat = "free_explore";
      patch.story_progress = { [activeStory.sceneId]: "free_explore" };
      await updateWorldState(patch, {
        type: "chapter_completed",
        text: `游客结束${activeStory.title}`,
        character_id: "visitor"
      });
      if (!current()) return;
      if (visitRoom.active) {
        visitRoom.chapter = false;
        if (choice.gift) visitRoom.openGift();
        else visitRoom.browse();
        return;
      }
      closeStory(true);
      return;
    }
    if (choice.next) {
      patch.story_progress = { [activeStory.sceneId]: choice.next };
      await updateWorldState(patch, {
        type: "choice",
        text: choice.label,
        character_id: "visitor"
      });
      if (!current()) return;
      renderStoryBeat(choice.next, choice);
      return;
    }
    renderStoryBeat(currentBeat, choice);
  }

  function openStory(shellOnly = false) {
    storyChoiceToken += 1;
    if (!activeGallery) return;
    const chapter = storyChapterForGallery(activeGallery.id);
    if (!chapter) return;
    if (!shellOnly && chapter.artifactId) {
      setStoryArtifact(chapter.artifactId);
      if (visitRoom.active) { visitRoom.chapter = true; visitRoom.mode("talk"); }
    }
    activeStory = chapter;
    cancelActiveRequest();
    cancelNftReveal();
    if ($("nftOverlay").classList.contains("active")) {
      setOverlayActive($("nftOverlay"), false);
    }
    storyActive = true;
    storyDialogue = storyHistories.get(chapter.sceneId) || (worldState?.event_log || [])
      .filter((event) => event.type === `story_line:${chapter.sceneId}`)
      .map((event) => ({ character_id: event.character_id, name: storyCharacter(event.character_id).name, text: event.text }));
    $("storyHistory").hidden = true;
    $("storyHistoryBtn").setAttribute("aria-expanded", "false");
    $("storyTitle").innerText = chapter.title;
    $("storyObjective").innerText = chapter.objective || "宫廷来客与器物的故事。";
    document.querySelector("#storyOverlay .story-header .eyebrow").innerText = chapter.eyebrow;
    const roomScene = activeGallery.visit_scene;
    const backdrop = $("roomBackdrop");
    backdrop.src = new URL(mobileAsset(roomScene?.image || "/assets/palace-story-room-v1-fast.webp"), document.baseURI).href;
    backdrop.alt = `${activeGallery.name}的艺术化完整场景`;
    const sceneImage = `url("${backdrop.src}")`;
    $("storyScene").style.setProperty("--scene-aspect", roomScene?.aspect_ratio || 2);
    $("storyScene").style.setProperty("--scene-floor", roomScene?.floor_color || "#97a699");
    $("storyScene").style.setProperty("--story-scene-image", sceneImage);
    document.querySelector(".story-shell").style.setProperty("--story-scene-image", sceneImage);
    document.body.classList.add("story-open");
    const savedBeat = storyChapterProgress(chapter);
    const beat = savedBeat || chapter.startBeat;
    if (!shellOnly && (beat === "free_explore" || worldState?.story_completed?.includes(chapter.sceneId))) {
      appendStoryLine("stackchan", "你回来了。之前看过的内容我还记得，这次可以从当前器物继续。");
    }
    setOverlayActive($("storyOverlay"), true);
    if (!shellOnly) renderStoryBeat(beat);
    updateWorldState(
      {
        scene_id: shellOnly ? activeGallery.id : chapter.sceneId,
        gallery_id: chapter.galleryId,
        artifact_id: visitRoom.active ? visitRoom.artifact?.id || null : activeArtifact?.id,
        story_progress: shellOnly ? {} : { [chapter.sceneId]: beat }
      },
      { type: "story_opened", text: `进入${chapter.title}`, character_id: "stackchan" }
    );
  }

  function showStoryReplyForm(promptId, original = "") {
    const prompt = palace.world_story_templates.scenes.ceramics.prompts[promptId];
    if (!prompt || activeGallery?.id !== "ceramics") return;
    const form = document.createElement("form");
    form.className = "human-reply-form";
    const label = document.createElement("label");
    label.htmlFor = "storyVisitorReply";
    label.textContent = prompt.question;
    const input = document.createElement("textarea");
    input.id = label.htmlFor; input.required = true; input.maxLength = 600; input.rows = 2;
    input.value = original;
    const send = document.createElement("button");
    send.type = "submit"; send.className = "story-choice"; send.textContent = "告诉唐先生 →";
    const back = document.createElement("button");
    back.type = "button"; back.className = "story-choice"; back.textContent = "这次暂不分享";
    back.onclick = () => renderStoryBeat("ending");
    form.append(label, input, send, back);
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (!input.value.trim()) { input.focus(); return; }
      send.disabled = true;
      await updateWorldState({ story_progress: { "ceramics-chapter": prompt.beat } });
      if (!form.isConnected || !visitRoom.active) return;
      await visitRoom.ask(input.value.trim(), { target: prompt.speaker_id, ensemble: false, storyPromptId: promptId });
      if (form.isConnected) send.disabled = false;
    };
    $("storyChoices").replaceChildren(form);
    input.focus();
  }

  function showLetterDraft(draft) {
    if (!visitRoom.active || activeGallery?.id !== "ceramics") return;
    worldState ||= {};
    worldState.human_book ||= { entries: [] };
    worldState.human_book.draft = draft;
    visitRoom.chapter = true; visitRoom.mode("talk");
    const panel = document.createElement("div"); panel.className = "human-letter-draft";
    const label = document.createElement("strong"); label.textContent = "留给故人的原话 · 尚未入书";
    const text = document.createElement("p"); text.textContent = draft.text;
    const status = document.createElement("span"); status.setAttribute("role", "status");
    panel.append(label, text);
    for (const [action, title] of [["confirm", "确认留在《人间书》"], ["edit", "修改原话"], ["discard", "不留存，继续"]]) {
      const button = document.createElement("button");
      button.type = "button"; button.className = "story-choice"; button.textContent = title;
      button.onclick = async () => {
        const serial = visitRoom.serial;
        panel.querySelectorAll("button").forEach((item) => { item.disabled = true; });
        try {
          const response = await fetch(`${API_BASE}/api/world/letter`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ session_id: sessionId, draft_id: draft.id, action: action === "edit" ? "discard" : action }),
          });
          if (!response.ok) throw new Error("这一页已变化，请重新打开本章核对。");
          const result = await response.json();
          worldState.human_book = result.book;
          if (!visitRoom.active || serial !== visitRoom.serial) return;
          if (action === "edit") showStoryReplyForm(draft.prompt_id, draft.text);
          else renderStoryBeat("ending");
        } catch (error) {
          status.textContent = error.message;
          panel.querySelectorAll("button").forEach((item) => { item.disabled = false; });
        }
      };
      panel.append(button);
    }
    panel.append(status);
    $("storyChoices").replaceChildren(panel);
  }


  function closeStory(keepBeat = false) {
    if (visitRoom.active) { visitRoom.leave(); return; }
    storyChoiceToken += 1;
    storyStage.stop();
    document.body.classList.remove("story-open");
    if (document.fullscreenElement === $("storyOverlay")) document.exitFullscreen().catch(() => {});
    stopStoryInitiative();
    storyActive = false;
    setOverlayActive($("storyOverlay"), false);
    if (!keepBeat) {
      updateWorldState(
        {
          story_beat: worldState?.story_beat || activeStory?.startBeat || "idle"
        },
        {
          type: "story_paused",
          text: activeStory ? `暂离${activeStory.title}` : "离开小世界",
          character_id: "visitor"
        }
      );
    }
  }

  function skipStory() {
    if (visitRoom.active) { visitRoom.browse(); return; }
    if (!activeStory) return;
    updateWorldState(
      {
        scene_id: activeStory.sceneId,
        gallery_id: activeStory.galleryId,
        artifact_id: activeArtifact?.id,
        story_beat: "free_explore",
        choice: "跳过剧情",
        story_progress: { [activeStory.sceneId]: "free_explore" }
      },
      {
        type: "story_skipped",
        text: `游客跳过${activeStory.title}并进入自由参观`,
        character_id: "visitor"
      }
    );
    closeStory(true);
  }

  function replaceSelectOptions(select, items, valueKey, labelKey) {
    select.replaceChildren(...items.map((item) => {
      const option = document.createElement("option");
      option.value = String(item[valueKey]);
      option.textContent = String(item[labelKey]);
      return option;
    }));
  }

  function renderDeviceOptions() {
    const gallerySelect = $("deviceGallerySelect");
    const artifactSelect = $("deviceArtifactSelect");
    if (!gallerySelect || !artifactSelect || !galleries.length) return;
    replaceSelectOptions(gallerySelect, galleries, "id", "name");
    const gallery = activeGallery || galleries[0];
    gallerySelect.value = gallery.id;
    renderDeviceArtifactOptions(gallery.id, activeArtifact?.id);
  }

  function renderDeviceArtifactOptions(galleryId, preferredArtifactId) {
    const artifactSelect = $("deviceArtifactSelect");
    const gallery = galleries.find((item) => item.id === galleryId) || galleries[0];
    if (!artifactSelect || !gallery) return;
    replaceSelectOptions(artifactSelect, gallery.artifacts, "id", "title");
    const artifact = gallery.artifacts.find((item) => item.id === preferredArtifactId) || gallery.artifacts[0];
    artifactSelect.value = artifact.id;
  }

  function selectedDeviceBundle() {
    const galleryId = $("deviceGallerySelect").value || galleries[0]?.id;
    const gallery = galleries.find((item) => item.id === galleryId) || galleries[0];
    const artifactId = $("deviceArtifactSelect").value || gallery?.artifacts?.[0]?.id;
    const artifact = gallery?.artifacts?.find((item) => item.id === artifactId) || gallery?.artifacts?.[0];
    return { gallery, artifact };
  }

  function syncDeviceToCurrentArtifact() {
    if (!galleries.length) return;
    const gallery = activeGallery || galleries[0];
    const artifact = activeArtifact || gallery.artifacts[0];
    $("deviceGallerySelect").value = gallery.id;
    renderDeviceArtifactOptions(gallery.id, artifact.id);
    $("deviceDisplayTitle").innerText = `${gallery.name} · ${artifact.title}`;
    $("deviceDisplayText").innerText = "已同步网页当前文物。你可以把这里理解成硬件通过二维码、NFC 或按键选中了这件展品。";
    $("stackchanLineBox").classList.remove("active");
  }

  function openDeviceMode() {
    if (!galleries.length) return;
    renderDeviceOptions();
    renderSessionPairing();
    syncDeviceToCurrentArtifact();
    clearSources("device");
    setAudioStatus("device", "", "", false);
    showScreen("deviceScreen");
  }

  function artifactSpriteVars(artifact) {
    const index = Math.max(0, artifactOrder.indexOf(artifact.id));
    const col = index % spriteColumns;
    const row = Math.floor(index / spriteColumns) % spriteRows;
    const x = spriteColumns === 1 ? 0 : (col / (spriteColumns - 1)) * 100;
    const y = spriteRows === 1 ? 0 : (row / (spriteRows - 1)) * 100;
    return `--artifact-x: ${x}%; --artifact-y: ${y}%;`;
  }

  const syntheticArtifactVisuals = {
    landscape_painting_tradition: { glyph: "畫", accent: "#5b4b7a", secondary: "#c49a55", image: "assets/artifacts/calligraphy-jin-tang-song-yuan.jpg", focus: "center" },
    calligraphy_masterworks: { glyph: "書", accent: "#31576e", secondary: "#c49a55", image: "assets/artifacts/calligraphy-ming.jpg", focus: "center" },
    painting_mounting: { glyph: "裱", accent: "#6c5743", secondary: "#d2b27a", image: "assets/artifacts/calligraphy-qing.jpg", focus: "center" },
    han_tang_figurines: { glyph: "俑", accent: "#8a5a3c", secondary: "#cda96d", image: "assets/artifacts/han-tang-figurine.jpg", focus: "center" },
    brick_stone_relief: { glyph: "石", accent: "#665b51", secondary: "#b99761", image: "assets/artifacts/han-stone-relief.jpg", focus: "center" },
    buddhist_sculpture: { glyph: "像", accent: "#806236", secondary: "#d2b77d", image: "assets/artifacts/white-stone-guanyin.jpg", focus: "center" },
    pre_qin_ritual_bronzes: { glyph: "鼎", accent: "#365f54", secondary: "#a88b54", image: "assets/artifacts/shang-bronze-ding.jpg", focus: "center" },
    inscribed_bronzes: { glyph: "銘", accent: "#31576e", secondary: "#b79b63", image: "assets/artifacts/song-ding-inscription.jpg", focus: "center" },
    qing_bronze_catalog: { glyph: "鑑", accent: "#6e5033", secondary: "#d2ad72", image: "assets/artifacts/xiqing-gujian-page.jpg", focus: "center" }
  };

  function artifactVisualTheme(artifact) {
    return syntheticArtifactVisuals[artifact?.id] || null;
  }

  function getArtifactPersona(artifact, gallery = activeGallery) {
    return artifact?.personaTrigger?.persona || gallery?.persona || { name: "讲解者", role: "", voice: "" };
  }

  function personaSummary(persona) {
    return [persona.role, persona.voice].filter(Boolean).join("。");
  }

  function personaAccent(persona) {
    const accentById = {
      qianlong: "#8e2f28",
      neiwufu_manager: "#365f54",
      zaobanchu_officer: "#31576e",
      tang_ying: "#8a6338",
      clockmaker: "#31576e",
      stackchan: "#2e7162",
      visitor: "#4d6e8a",
      yangshi_lei_craftsman: "#9a6a35",
      palace_craftsman: "#8a6338",
      song_ceramic_connoisseur: "#5b4b7a",
      neolithic_potter: "#8a5a3c",
      calligrapher_editor: "#5b4b7a",
      sculptor: "#9a6a35",
      bronze_editor: "#7f6234",
      evidence_reviewer: "#365f54"
    };
    if (accentById[persona?.character_id]) return accentById[persona.character_id];
    return "#365f54";
  }

  function personaIcon(persona) {
  const iconById = {
    qianlong: "璽",
    neiwufu_manager: "府",
    zaobanchu_officer: "钟",
    tang_ying: "陶",
    clockmaker: "钟",
    stackchan: "SC",
    visitor: "客",
    yangshi_lei_craftsman: "匠",
    palace_craftsman: "作",
    song_ceramic_connoisseur: "瓷",
    neolithic_potter: "陶",
    calligrapher_editor: "书",
    sculptor: "像",
    bronze_editor: "鼎",
    evidence_reviewer: "证"
  };
  if (iconById[persona?.character_id]) return iconById[persona.character_id];
  return "宫";
}

  const characterPortraitFiles = {
    qianlong: "assets/characters/qianlong-approved.webp",
    visitor: "assets/characters/visitor-approved.webp",
    stackchan: "assets/characters/stackchan-approved.webp",
    tang_ying: "assets/characters/tangying-approved.webp",
    clockmaker: "assets/characters/clockmaker-q-v1.webp",
    display_officer: "assets/characters/display_officer-q-v1.webp",
    treasure_keeper: "assets/characters/treasure_keeper-q-v1.webp",
    yangshi_lei_craftsman: "assets/characters/yangshi_lei_craftsman-q-v1.webp",
    calligrapher_editor: "assets/characters/calligrapher_editor-q-v1.webp",
    sculptor: "assets/characters/sculptor-q-v1.webp",
    bronze_editor: "assets/characters/bronze_editor-q-v1.webp",
    neiwufu: "assets/characters/neiwufu-manager.svg",
    zaobanchu: "assets/characters/zaobanchu-officer.svg"
  };

  function characterPortraitKey(persona) {
    if (characterPortraitFiles[persona?.character_id]) return persona.character_id;
    if (characterPortraitFiles[persona?.portrait_key]) return persona.portrait_key;
    const portraitById = {
      qianlong: "qianlong",
      neiwufu_manager: "neiwufu",
      zaobanchu_officer: "zaobanchu",
      tang_ying: "zaobanchu",
      clockmaker: "zaobanchu",
      stackchan: "stackchan",
      visitor: "visitor",
      yangshi_lei_craftsman: "zaobanchu",
      palace_craftsman: "zaobanchu",
      song_ceramic_connoisseur: "neiwufu",
      neolithic_potter: "zaobanchu",
      calligrapher_editor: "neiwufu",
      sculptor: "zaobanchu",
      bronze_editor: "neiwufu"
    };
    if (portraitById[persona?.character_id]) return portraitById[persona.character_id];
    return "";
  }

  function applyGuidePortrait(figure, image, persona, state = "idle") {
    if (!figure || !image || !persona) return;
    const portraitKey = characterPortraitKey(persona);
    const source = persona.portrait_states?.[state]
      || persona.portrait
      || (portraitKey ? characterPortraitFiles[portraitKey] : "");
    if (!source) {
      figure.classList.remove("has-portrait");
      image.hidden = true;
      image.removeAttribute("src");
      image.alt = "";
      return;
    }
    figure.classList.remove("has-portrait");
    figure.dataset.characterState = state;
    image.hidden = false;
    image.dataset.characterState = state;
    image.alt = `${persona.name || "讲解人物"}人物像`;
    image.onload = () => figure.classList.add("has-portrait");
    image.onerror = () => {
      figure.classList.remove("has-portrait");
      image.hidden = true;
    };
    image.src = source;
  }

  function clipGuideLine(text, max = 54) {
    if (!text) return "";
    const compact = text.replace(/\s+/g, " ").trim();
    return compact.length > max ? `${compact.slice(0, max)}...` : compact;
  }

  function escapeRegExp(text) {
    return String(text || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function parseDialogueForGuides(sceneText, personas = []) {
    const lines = {};
    personas.forEach((persona) => {
      if (persona?.name) lines[persona.name] = "";
    });
    if (!sceneText || !personas.length) return lines;
    const names = personas.map((persona) => persona?.name).filter(Boolean);
    if (!names.length) return lines;
    const speakerPattern = new RegExp(`^(${names.map(escapeRegExp).join("|")})\\s*[：:]\\s*(.+)$`);
    const boundaryPattern = new RegExp(`\\s+(?=(?:${names.map(escapeRegExp).join("|")})\\s*[：:])`, "g");
    String(sceneText).replace(boundaryPattern, "\n").split(/\n+/).forEach((rawLine) => {
      const line = rawLine.trim();
      const match = line.match(speakerPattern);
      if (match) lines[match[1]] = match[2].trim();
    });
    return lines;
  }

  function updateGuide(persona, options = {}) {
    const guide = $("guideWidget");
    if (!guide || !persona) return;
    const state = options.state || "idle";
    const score = getRelationshipScore(persona, activeArtifact);
    const stage = relationshipStage(score);
    guide.classList.remove("dual", "triple");
    guide.classList.toggle("thinking", state === "thinking");
    guide.classList.toggle("speaking", state === "speaking");
    guide.style.setProperty("--guide-accent", personaAccent(persona));
    applyGuidePortrait(
      document.querySelector(".guide-figure.primary"),
      $("guidePortraitPrimary"),
      persona,
      state
    );
    $("guideInitial").innerText = persona.name.slice(0, 1);
    $("guidePrimaryName").innerText = persona.name;
    $("guidePrimaryLine").innerText = clipGuideLine(options.line || persona.voice || "我会围绕当前文物为你讲解。", 72);
    $("guideSecondaryName").innerText = "";
    $("guideSecondaryLine").innerText = "";
    $("guideTertiaryName").innerText = "";
    $("guideTertiaryLine").innerText = "";
    $("guideName").innerText = persona.name;
    $("guideLine").innerText = clipGuideLine(options.line || persona.voice || "我会围绕当前文物为你讲解。");
    $("guideStatus").innerText = options.status || `${stage} · 第 ${score} 次交流`;
  }

  function updateDualGuide(personas = [], options = {}) {
    const guide = $("guideWidget");
    if (!guide || !personas.length) return;
    const primary = personas[0];
    const partner = personas[1] || personas[0];
    const third = personas[2] || null;
    const isTriple = Boolean(third);
    const state = options.state || "speaking";
    const score = getRelationshipScore(primary, activeArtifact);
    const stage = relationshipStage(score);
    guide.classList.toggle("dual", !isTriple && partner !== primary);
    guide.classList.toggle("triple", isTriple);
    guide.classList.toggle("thinking", state === "thinking");
    guide.classList.toggle("speaking", state === "speaking");
    guide.style.setProperty("--guide-accent", personaAccent(primary));
    guide.style.setProperty("--guide-accent-secondary", personaAccent(partner));
    applyGuidePortrait(
      document.querySelector(".guide-figure.primary"),
      $("guidePortraitPrimary"),
      primary,
      state
    );
    applyGuidePortrait(
      document.querySelector(".guide-figure.secondary"),
      $("guidePortraitSecondary"),
      partner,
      state === "speaking" ? "listening" : state
    );
    if (third) {
      applyGuidePortrait(
        document.querySelector(".guide-figure.tertiary"),
        $("guidePortraitTertiary"),
        third,
        state === "speaking" ? "listening" : state
      );
    } else {
      $("guidePortraitTertiary").hidden = true;
      $("guidePortraitTertiary").removeAttribute("src");
    }
    $("guideInitial").innerText = primary.name.slice(0, 1);
    $("guideInitialSecondary").innerText = partner.name.slice(0, 1);
    if (third) $("guideInitialTertiary").innerText = third.name.slice(0, 1);
    const badgePrimary = $("guideBadgePrimary");
  const badgeSecondary = $("guideBadgeSecondary");
  if (badgePrimary) badgePrimary.innerText = personaIcon(primary);
  if (badgeSecondary) badgeSecondary.innerText = personaIcon(partner);
  if (third) $("guideBadgeTertiary").innerText = personaIcon(third);
    const dialoguePersonas = third ? [primary, partner, third] : [primary, partner];
    const dialogueLines = options.dialogueLines || parseDialogueForGuides(options.sceneText, dialoguePersonas);
    const primaryLine = dialogueLines[primary.name] || primary.voice || "我先从文物主人的视角说起。";
    const partnerLine = dialogueLines[partner.name] || partner.voice || "我补充工艺、制度或陈设角度。";
    $("guidePrimaryName").innerText = primary.name;
    $("guidePrimaryLine").innerText = clipGuideLine(primaryLine, 78);
    $("guideSecondaryName").innerText = partner.name;
    $("guideSecondaryLine").innerText = clipGuideLine(partnerLine, 78);
    if (third) {
      const thirdLine = dialogueLines[third.name] || third.voice || "我补上工艺、制度或证据边界。";
      guide.style.setProperty("--guide-accent-tertiary", personaAccent(third));
      $("guideTertiaryName").innerText = third.name;
      $("guideTertiaryLine").innerText = clipGuideLine(thirdLine, 78);
    } else {
      $("guideTertiaryName").innerText = "";
      $("guideTertiaryLine").innerText = "";
    }
    $("guideName").innerText = dialoguePersonas.map((persona) => persona.name).join(" × ");
    $("guideLine").innerText = clipGuideLine(
      options.line || (third ? "三位讲解者正在从器物、制度与工艺三个方向会审。" : "两位讲解者正在从不同角度说明这件文物。"),
      64
    );
    $("guideStatus").innerText = options.status || `${stage} · ${third ? "三席会审" : "双人讲解"}`;
  }

  function relationshipKey(persona, artifact = activeArtifact) {
    const personaName = persona?.name || "讲解者";
    const artifactId = artifact?.id || "gallery";
    return `${personaName}::${artifactId}`;
  }

  function relationshipStage(score) {
    if (score >= 10) return "熟识观众";
    if (score >= 4) return "多次交流";
    return "初次见面";
  }

  function loadRelationshipState() {
    try {
      relationshipState = JSON.parse(localStorage.getItem(visitStorageKey("palaceAgentRelationship")) || "{}");
    } catch (err) {
      relationshipState = {};
    }
  }

  function saveRelationshipState() {
    try {
      localStorage.setItem(visitStorageKey("palaceAgentRelationship"), JSON.stringify(relationshipState));
    } catch (err) {
      relationshipState = {};
    }
  }

  function getRelationshipScore(persona, artifact = activeArtifact) {
    const localScore = relationshipState[relationshipKey(persona, artifact)] || 1;
    const worldScore = persona?.character_id
      ? worldState?.relationships?.[persona.character_id]?.score
      : null;
    return Math.max(localScore, Number(worldScore) || 1);
  }

  function incrementRelationship(persona, artifact = activeArtifact) {
    const key = relationshipKey(persona, artifact);
    relationshipState[key] = Math.min((relationshipState[key] || 1) + 1, 50);
    saveRelationshipState();
    if (persona?.character_id) {
      updateWorldState(
        {
          relationship_character_id: persona.character_id,
          relationship_delta: 1
        },
        {
          type: "relationship_advanced",
          text: `${persona.name}与游客完成一次交流`,
          character_id: persona.character_id
        }
      );
    }
    return relationshipState[key];
  }

let visitedGalleries = {};

const galleryCardVisuals = {
  architecture: ["assets/arch_beast.jpg", "assets/palace-map-generated.webp"],
  clocks: ["assets/clock_item.jpg", "assets/artifact-sprite-generated.png"],
  treasures: ["assets/gold_cup.jpg", "assets/artifact-sprite-generated.png"],
  ceramics: ["assets/ceramics_main.jpg", "assets/artifact-sprite-generated.png"],
  calligraphy: ["assets/calligraphy-hall.jpg", "assets/original_view.jpg"],
  sculpture: ["assets/sculpture-hall.jpg", "assets/arch_beast.jpg"],
  bronzes: ["assets/bronzes-hall.jpg", "assets/gold_cup.jpg"],
  furniture: ["assets/furniture_01.jpg", "assets/artifact-sprite-generated.png"],
  original_display: ["assets/original_view.jpg", "assets/palace-map-generated.webp"]
};
const cardLenses = ["物证", "工序", "空间", "制度", "观看", "保存"];
const cardPrompts = [
  "先找一个最能说明问题的细节，再追问它为什么如此。",
  "把视线停在器物、人物与空间的交界处。",
  "这次不先记结论，先记下一处可复核的证据。",
  "同一件文物，换一种角色，就会看见另一条线索。",
  "如果只能带走一条线索，你会选材料、工序还是用途？"
];
let nftRevealTimer = null;
let cardMemory = {};
const galleryGiftKey = `palaceAgentGalleryGifts:${sessionId}`;
let galleryGifts = {};
try {
  const stored = JSON.parse(localStorage.getItem(galleryGiftKey) || "{}");
  if (stored && typeof stored === "object" && !Array.isArray(stored)) galleryGifts = stored;
} catch { /* Gifts remain available for this visit if storage is unavailable. */ }

try {
  cardMemory = JSON.parse(localStorage.getItem("palaceAgentCardMemory") || "{}");
} catch (err) {
  cardMemory = {};
}

function secureRandomInt(max) {
  if (!Number.isInteger(max) || max <= 0) return 0;
  if (window.crypto?.getRandomValues) {
    const values = new Uint32Array(1);
    window.crypto.getRandomValues(values);
    return values[0] % max;
  }
  return Math.floor(Math.random() * max);
}

function randomCardItem(items) {
  return items.length ? items[secureRandomInt(items.length)] : null;
}

function compactCardText(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

function rememberCard(galleryId, artifactId, excerpt) {
  cardMemory[galleryId] = { artifactId, excerpt };
  try {
    localStorage.setItem("palaceAgentCardMemory", JSON.stringify(cardMemory));
  } catch (err) {
    // Card randomisation still works for the current page without persistence.
  }
}

function chooseCardArtifact(gallery) {
  const previousId = cardMemory[gallery.id]?.artifactId;
  const fresh = gallery.artifacts.filter((artifact) => artifact.id !== previousId);
  return randomCardItem(fresh.length ? fresh : gallery.artifacts) || gallery.artifacts[0];
}

function buildObservationExcerpt(gallery, artifact) {
  const previous = cardMemory[gallery.id]?.excerpt || "";
  const facts = [
    ...(artifact.content_notes || []),
    artifact.description
  ].map(compactCardText).filter(Boolean);
  const cues = (artifact.observation_cues || []).map(compactCardText).filter(Boolean);
  const beats = (artifact.story_beats || []).map(compactCardText).filter(Boolean);
  const unique = (items) => [...new Set(items.filter(Boolean))];
  const factPool = unique(facts.filter((item) => !previous.includes(item)));
  const fact = randomCardItem(factPool.length ? factPool : unique(facts)) || gallery.summary;
  const cue = randomCardItem(cues);
  const beat = randomCardItem(beats);
  const prompt = randomCardItem(cardPrompts);
  return [
    fact,
    cue ? `观物提示：留意${cue.replace(/^留意/, "")}。` : "",
    beat ? `观看顺序：${beat.replace(/^先/, "先")}。` : "",
    prompt
  ].filter(Boolean).join("\n");
}

function cancelNftReveal() {
  if (nftRevealTimer !== null) {
    window.clearTimeout(nftRevealTimer);
    nftRevealTimer = null;
  }
}

function loadVisitedState() {
  try {
    visitedGalleries = JSON.parse(localStorage.getItem(visitStorageKey("palaceAgentVisited")) || "{}");
  } catch (err) {
    visitedGalleries = {};
  }
}

function hasSavedProgress() {
  const hasEntries = (key) => {
    try {
      const value = JSON.parse(localStorage.getItem(visitStorageKey(key)) || "{}");
      return value && typeof value === "object" && Object.keys(value).length > 0;
    } catch (err) {
      return false;
    }
  };
  return hasEntries("palaceAgentVisited") || hasEntries("palaceAgentRelationship");
}

function updateGateEntryState() {
  const button = $("enterBtn");
  if (!button) return;
  button.textContent = "普通参观";
}

function clearAllProgress() {
  localStorage.removeItem(visitStorageKey("palaceAgentVisited"));
  localStorage.removeItem(visitStorageKey("palaceAgentRelationship"));
  visitedGalleries = {};
  relationshipState = {};
  galleryGifts = {};
  visitRoom.arrivals.reset();
  localStorage.removeItem(galleryGiftKey);
  resetWorldState();
  updateGateEntryState();
}

function showNftPopup(galleryId, artifactId = null) {
  const gallery = galleries.find((item) => item.id === galleryId);
  if (!gallery?.artifacts?.length) return;
  const saved = galleryGifts[gallery.id];
  const existing = saved && gallery.artifacts.some((item) => item.id === saved.artifactId)
    && typeof saved.excerpt === "string" && typeof saved.edition === "string" && typeof saved.date === "string"
    ? saved : null;
  const artifact = gallery.artifacts.find((item) => item.id === (existing?.artifactId || artifactId)) || chooseCardArtifact(gallery);
  const excerpt = existing?.excerpt || buildObservationExcerpt(gallery, artifact);
  const visualTheme = artifactVisualTheme(artifact);
  const tag = existing?.tag || randomCardItem(cardLenses);
  const edition = existing?.edition || `${secureRandomInt(900000) + 100000}`;
  const date = existing?.date || new Date().toLocaleDateString("zh-CN");
  $("nftGlyph").classList.toggle("is-sprite", !visualTheme);
  delete $("nftGlyph").dataset.spriteIndex;

  if (visualTheme) {
    $("nftImg").hidden = false;
    $("nftImg").src = visualTheme.image;
    $("nftImg").alt = artifact.image_note || artifact.title;
    $("nftGlyph").hidden = false;
    $("nftGlyph").innerText = visualTheme.glyph;
    $("nftGlyph").dataset.image = visualTheme.image;
    $("nftGlyph").style.cssText = [
      `--visual-accent: ${visualTheme.accent}`,
      `--visual-secondary: ${visualTheme.secondary}`,
      `--artifact-image: url("${visualTheme.image}")`,
      `--artifact-focus: ${visualTheme.focus}`
    ].join("; ");
  } else {
    $("nftImg").hidden = true;
    $("nftImg").src = "/assets/artifact-sprite-generated.webp";
    $("nftImg").alt = `${artifact.title}的观物视觉`;
    $("nftGlyph").hidden = false;
    $("nftGlyph").innerText = "";
    $("nftGlyph").dataset.spriteIndex = Math.max(0, artifactOrder.indexOf(artifact.id));
    $("nftGlyph").dataset.image = "/assets/artifact-sprite-generated.webp";
    $("nftGlyph").style.cssText = artifactSpriteVars(artifact);
    $("nftGlyph").style.backgroundImage = 'url("/assets/artifact-sprite-generated.webp")';
  }
  $("nftTitle").innerText = artifact.title;
  $("nftGallery").innerText = `${gallery.name} · ${gallery.zone}`;
  $("nftExcerpt").innerText = excerpt;
  $("nftPersona").innerText = "乾隆皇帝 · 赠未来来客";
  $("nftGiftMessage").innerText = `朕以此笺赠未来来客，愿你常记${gallery.name}所见。`;
  $("nftTag").innerText = tag;
  $("nftDate").innerText = date;
  $("nftEdition").innerText = `探索签 #${edition}`;
  if (!existing) {
    galleryGifts[gallery.id] = { artifactId: artifact.id, excerpt, tag, edition, date };
    try { localStorage.setItem(galleryGiftKey, JSON.stringify(galleryGifts)); } catch { /* Keep the gift in memory. */ }
    rememberCard(gallery.id, artifact.id, excerpt);
    updateWorldState(
      { card_id: `${gallery.id}:${artifact.id}:${edition}` },
      { type: "card_collected", text: `乾隆赠予未来来客${gallery.name}参观纪念卡`, character_id: "qianlong" }
    );
  }
  setOverlayActive($("nftOverlay"), true);
}

function markGalleryVisited(galleryId) {
  const firstVisit = !visitedGalleries[galleryId];
  if (firstVisit) {
    visitedGalleries[galleryId] = true;
    try {
      localStorage.setItem(visitStorageKey("palaceAgentVisited"), JSON.stringify(visitedGalleries));
    } catch (err) {
      // 忽略存储异常
    }
    updateVisitProgress();
    updatePinVisitedState();
  }

  cancelNftReveal();
  nftRevealTimer = window.setTimeout(() => {
    nftRevealTimer = null;
    if (activeGallery?.id !== galleryId || activeScreenId() !== "galleryScreen") return;
    if (activeDialog()) return;
    showNftPopup(galleryId);
  }, firstVisit ? 800 : 520);
}

function updateVisitProgress() {
  const bar = $("visitProgressBar");
  const label = $("visitProgressLabel");
  if (!bar || !label || !galleries.length) return;
  const visitedCount = galleries.filter((g) => visitedGalleries[g.id]).length;
  const percent = Math.round((visitedCount / galleries.length) * 100);
  bar.style.width = `${percent}%`;
  label.innerText = `已参观 ${visitedCount}/${galleries.length} 个展馆`;
}

function updatePinVisitedState() {
  galleries.forEach((gallery) => {
    const dot = document.getElementById(`pindot-${gallery.id}`);
    if (dot) dot.classList.toggle("visited", Boolean(visitedGalleries[gallery.id]));
  });
}


  function updateRelationshipView(persona, artifact = activeArtifact) {
    const score = getRelationshipScore(persona, artifact);
    const stage = relationshipStage(score);
    ["galleryRelationship", "detailRelationship"].forEach((id) => {
      const element = $(id);
      if (!element) return;
      const heading = document.createElement("strong");
      const copy = document.createElement("span");
      heading.textContent = stage;
      copy.textContent = `第 ${score} 次交流，角色会据此调整亲疏语气。`;
      element.replaceChildren(heading, copy);
    });
  }

  function openGallery(galleryId, options = {}) {
    prepareGalleryView(galleryId);
    cancelNftReveal();
    visitRoom.enter(activeGallery, options);
    worldLife.livingAction("hover", {
      locationId: galleryId,
      trigger: "gallery_enter",
    });
  }

  function prepareGalleryView(galleryId) {
    activeGallery = galleries.find((gallery) => gallery.id === galleryId) || galleries[0];
    activeArtifact = activeGallery.artifacts[0];
    const persona = getArtifactPersona(activeArtifact, activeGallery);
    $("galleryNavTitle").innerText = activeGallery.name;
    $("galleryZone").innerText = [activeGallery.zone, activeGallery.visit_status]
      .filter(Boolean)
      .join(" · ");
    $("galleryTitle").innerText = activeGallery.name;
    $("gallerySummary").innerText = activeGallery.summary;
    const galleryHero = document.querySelector(".gallery-hero");
    galleryHero.style.setProperty(
      "--gallery-image",
      activeGallery.image
        ? `url("${mobileAsset(activeGallery.image)}")`
        : 'url("/assets/palace-map-generated.webp")'
    );
    $("galleryHeroCredit").innerText = activeGallery.image_credit
      ? `${activeGallery.image_credit} · 展馆示意`
      : "";
    const galleryStory = storyChapterForGallery(activeGallery.id);
    const storyAvailable = Boolean(galleryStory);
    $("storyStartBtn").hidden = !storyAvailable;
    if (storyAvailable) {
      const savedBeat = storyChapterProgress(galleryStory);
      const resumed = savedBeat
        && savedBeat !== galleryStory.startBeat
        && !worldState?.story_completed?.includes(galleryStory.sceneId);
      $("storyStartBtn").innerText = resumed ? "继续本章 · 乾隆小世界" : "进入本章 · 乾隆小世界";
    }
    $("galleryAvatar").innerText = persona.name.slice(0, 1);
    $("galleryPersonaName").innerText = persona.name;
    $("galleryPersonaRole").innerText = personaSummary(persona);
    updateRelationshipView(persona, activeArtifact);
    updateGuide(persona, {
      line: `已进入${activeGallery.name}，我会先带你看${activeArtifact.title}。`,
      status: `${relationshipStage(getRelationshipScore(persona, activeArtifact))} · 等你提问`
    });
    $("galleryQuestion").value = `请介绍${activeGallery.name}最值得看的文物`;
    $("galleryAiOutput").innerText = "可以在展馆内直接提问，例如：这个展馆最值得先看什么？";
    clearSources("gallery");
    $("galleryAudio").removeAttribute("src");
    setAudioPlaybackAvailable("gallery", false);
    setAudioStatus("gallery", "", "", false);
    markGalleryVisited(activeGallery.id);
    renderArtifacts();
    showScreen("galleryScreen");
    lastWorldLocationId = activeGallery.id;
  }

  function renderArtifacts() {
    const carousel = $("artifactCarousel");
    carousel.replaceChildren();
    activeGallery.artifacts.forEach((artifact) => {
      const persona = getArtifactPersona(artifact, activeGallery);
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "artifact-tile";
      const visual = document.createElement("div");
      visual.className = "artifact-visual";
      const visualTheme = artifactVisualTheme(artifact);
      if (visualTheme) {
        visual.classList.add("generative-visual", "has-artifact-image");
        visual.style.cssText = [
          `--visual-accent: ${visualTheme.accent}`,
          `--visual-secondary: ${visualTheme.secondary}`,
          `--artifact-image: url("${visualTheme.image}")`,
          `--artifact-focus: ${visualTheme.focus}`
        ].join("; ");
        const image = document.createElement("img");
        image.className = "artifact-image";
        image.src = visualTheme.image;
        image.alt = artifact.image_note || artifact.title;
        image.loading = "lazy";
        image.decoding = "async";
        const glyph = document.createElement("span");
        glyph.className = "artifact-glyph";
        glyph.textContent = visualTheme.glyph;
        const visualNote = document.createElement("span");
        visualNote.className = "artifact-visual-note";
        visualNote.textContent = artifact.image_note || "展馆资料图";
        visual.append(image, glyph, visualNote);
      } else {
        visual.style.cssText = artifactSpriteVars(artifact);
      }
      visual.setAttribute("role", "img");
      visual.setAttribute("aria-label", `${artifact.title}：${artifact.image_hint}`);
      const copy = document.createElement("div");
      copy.className = "artifact-copy";
      const title = document.createElement("strong");
      title.textContent = artifact.title;
      const period = document.createElement("span");
      period.textContent = artifact.period;
      const pill = document.createElement("div");
      pill.className = "persona-pill";
      pill.textContent = `由${persona.name}讲解`;
      const description = document.createElement("p");
      description.textContent = artifact.description;
      copy.append(title, period, pill, description);
      tile.append(visual, copy);
      tile.onclick = () => openDetail(artifact.id);
      carousel.appendChild(tile);
    });
  }

  function playSealRevealEffect() {
  const wrap = document.querySelector(".detail-visual");
  if (!wrap) return;
  const oldSeal = wrap.querySelector(".artifact-seal");
  if (oldSeal) oldSeal.remove();
  const seal = document.createElement("div");
  seal.className = "artifact-seal";
  wrap.appendChild(seal);
  setTimeout(() => {
    seal.classList.add("torn");
    setTimeout(() => seal.remove(), 1450);
  }, 500);
}

function getRelatedArtifacts(artifact, gallery, limit = 3) {
  const currentTopics = artifact?.personaTrigger?.topics || [];
  const currentKeywords = artifact?.personaTrigger?.keywords || [];
  const scored = [];
  galleries.forEach((g) => {
    g.artifacts.forEach((a) => {
      if (a.id === artifact.id) return;
      const topics = a?.personaTrigger?.topics || [];
      const keywords = a?.personaTrigger?.keywords || [];
      let score = 0;
      topics.forEach((t) => { if (currentTopics.includes(t)) score += 2; });
      keywords.forEach((k) => { if (currentKeywords.includes(k)) score += 1; });
      if (g.id === gallery.id) score += 1;
      if (score > 0) scored.push({ artifact: a, gallery: g, score });
    });
  });
  scored.sort((x, y) => y.score - x.score);
  return scored.slice(0, limit);
}

function renderRelatedArtifacts() {
  const box = $("detailRelated");
  if (!box) return;
  const related = getRelatedArtifacts(activeArtifact, activeGallery);
  if (!related.length) {
    box.replaceChildren();
    return;
  }
  const title = document.createElement("div");
  title.className = "related-title";
  title.textContent = "您可能还感兴趣";
  const list = document.createElement("div");
  list.className = "related-list";
  related.forEach(({ artifact, gallery }) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "related-card";
      const artifactTitle = document.createElement("strong");
      artifactTitle.textContent = artifact.title;
      const meta = document.createElement("span");
      meta.textContent = `${gallery.name} · ${artifact.period}`;
      card.append(artifactTitle, meta);
      card.onclick = () => {
      const galleryId = gallery.id;
      const artifactId = artifact.id;
      if (galleryId !== activeGallery.id) {
        openGallery(galleryId);
      }
      openDetail(artifactId);
    };
      list.append(card);
  });
  box.replaceChildren(title, list);
}

  function selectEvidenceLayer(layer, index = 0) {
    activeEvidenceLayer = evidenceItems[layer]?.length ? layer : "uncertain";
    document.querySelectorAll("[data-evidence-layer]").forEach((button) => {
      const selected = button.dataset.evidenceLayer === activeEvidenceLayer;
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
    const items = evidenceItems[activeEvidenceLayer] || [];
    const item = items[Math.min(index, Math.max(0, items.length - 1))] || {
      title: "证据边界",
      text: "当前资料还不足以作出更细判断。",
      source: activeArtifact?.source || ""
    };
    $("evidenceReadout").replaceChildren(
      Object.assign(document.createElement("strong"), { textContent: item.title }),
      Object.assign(document.createElement("p"), { textContent: item.text }),
      Object.assign(document.createElement("small"), {
        textContent: `${item.source || activeArtifact?.source || ""} · ${activeEvidenceLayer === "visible" ? "先从画面可观察处判断" : activeEvidenceLayer === "documented" ? "与文字资料互相核对" : "保留不能武断解释的部分"}`
      })
    );
    document.querySelectorAll(".evidence-hotspot").forEach((hotspot) => {
      hotspot.classList.toggle(
        "active",
        activeEvidenceLayer === "visible" && Number(hotspot.dataset.index) === index
      );
    });
  }

  function renderEvidenceLens(artifact, gallery) {
    const visible = (artifact.observation_cues || []).map((text, index) => ({
      title: `可见线索 ${String(index + 1).padStart(2, "0")}`,
      text,
      source: `依据：${artifact.title}的画面观察`
    }));
    const documented = [
      ...(artifact.content_notes || []),
      artifact.description
    ].filter(Boolean).map((text, index) => ({
      title: `可互证资料 ${String(index + 1).padStart(2, "0")}`,
      text,
      source: artifact.source
    }));
    const uncertain = (artifact.guardrails || []).map((text, index) => ({
      title: `判断边界 ${String(index + 1).padStart(2, "0")}`,
      text,
      source: `${gallery.name}讲解边界`
    }));
    evidenceItems = { visible, documented, uncertain };
    $("evidenceCount").innerText = `${visible.length + documented.length + uncertain.length} 条线索`;
    const positions = [
      [22, 30],
      [68, 36],
      [42, 68],
      [76, 72]
    ];
    $("evidenceHotspots").replaceChildren(...visible.slice(0, 4).map((item, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "evidence-hotspot";
      button.dataset.index = String(index);
      button.style.setProperty("--hotspot-x", `${positions[index][0]}%`);
      button.style.setProperty("--hotspot-y", `${positions[index][1]}%`);
      button.textContent = String(index + 1);
      button.setAttribute("aria-label", item.text);
      button.onclick = () => selectEvidenceLayer("visible", index);
      return button;
    }));
    selectEvidenceLayer("visible", 0);
  }

  function openDetail(artifactId) {
    if (!activeGallery) return;
    if (!visitRoom.active) openGallery(activeGallery.id);
    visitRoom.select(artifactId);
  }

  function prepareLegacyDetail(artifactId) {
    cancelNftReveal();
    activeArtifact = activeGallery.artifacts.find((artifact) => artifact.id === artifactId) || activeGallery.artifacts[0];
    const artifactChanged = lastWorldArtifactId !== activeArtifact.id;
    const persona = getArtifactPersona(activeArtifact, activeGallery);
    $("detailNavTitle").innerText = activeArtifact.title;
    $("detailGallery").innerText = activeGallery.name;
    $("detailTitle").innerText = activeArtifact.title;
    $("detailPeriod").innerText = activeArtifact.period;
    $("detailDescription").innerText = activeArtifact.description;
    const detailVisual = $("detailVisual");
    const detailVisualTheme = artifactVisualTheme(activeArtifact);
    detailVisual.classList.toggle("generative-visual", Boolean(detailVisualTheme));
    detailVisual.classList.toggle("has-artifact-image", Boolean(detailVisualTheme));
    if (detailVisualTheme) {
      const image = document.createElement("img");
      image.className = "artifact-image";
      image.src = detailVisualTheme.image;
      image.alt = activeArtifact.image_note || activeArtifact.title;
      image.decoding = "async";
      const sealMark = document.createElement("span");
      sealMark.className = "artifact-seal-mark";
      sealMark.textContent = detailVisualTheme.glyph;
      sealMark.setAttribute("aria-hidden", "true");
      detailVisual.replaceChildren(image, sealMark);
      detailVisual.style.cssText = [
        `--visual-accent: ${detailVisualTheme.accent}`,
        `--visual-secondary: ${detailVisualTheme.secondary}`,
        `--artifact-image: url("${detailVisualTheme.image}")`,
        `--artifact-focus: ${detailVisualTheme.focus}`
      ].join("; ");
    } else {
      detailVisual.innerText = "";
      detailVisual.style.cssText = artifactSpriteVars(activeArtifact);
    }
    detailVisual.setAttribute("aria-label", `${activeArtifact.title}：${activeArtifact.image_hint}`);
    detailVisual.setAttribute("role", "img");
    playSealRevealEffect();   // 新增：触发揭封条效果
    const sourceBox = $("detailSource");
    sourceBox.replaceChildren(document.createTextNode(`出处：${activeArtifact.source}`));
    const sourceReference = activeArtifact.source_reference || {};
    if (sourceReference.url) {
      const sourceLink = document.createElement("a");
      sourceLink.href = sourceReference.url;
      sourceLink.target = "_blank";
      sourceLink.rel = "noopener noreferrer";
      sourceLink.textContent = "查看官方来源";
      sourceBox.append(document.createTextNode(" "), sourceLink);
    }
    if (sourceReference.verification_status) {
      sourceBox.append(
        document.createTextNode(`（${sourceReference.verification_status}）`)
      );
    }
    $("detailPersona").innerText = `向${persona.name}提问`;
    $("galleryAvatar").innerText = persona.name.slice(0, 1);
    $("galleryPersonaName").innerText = persona.name;
    $("galleryPersonaRole").innerText = personaSummary(persona);
    updateRelationshipView(persona, activeArtifact);
    updateGuide(persona, {
      line: `现在讲解${activeArtifact.title}。${persona.voice}`,
      status: `${relationshipStage(getRelationshipScore(persona, activeArtifact))} · 可提问`
    });
    $("detailQuestion").value = `这件${activeArtifact.title}为什么重要？`;
    $("detailAiOutput").innerText = "可以问：这件文物为什么重要？它和当时的宫廷生活有什么关系？";
    clearSources("detail");
    $("detailAudio").removeAttribute("src");
    setAudioPlaybackAvailable("detail", false);
    setAudioStatus("detail", "", "", false);
    renderRelatedArtifacts(); 
    renderEvidenceLens(activeArtifact, activeGallery);
    showScreen("detailScreen");
    publishWebState("detail");
    if (artifactChanged) {
      triggerWorldEvent("artifact_select");
    }
    lastWorldArtifactId = activeArtifact.id;
  }

  function applyStackchanState(state) {
    if (!state?.active || !state.event_id || !galleries.length) return;
    if (state.schema_version === 2) {
      if (state.event_id === skippedStackchanEventId) return;
      if (state.event_id === lastStackchanEventId) {
        if (state.scene_action === 'map') return;
        if (state.intro) worldIntro.receiveDevice(state);
        else visitRoom.receivePlayback(state);
        return;
      }
      if (state.intro) {
        lastStackchanEventId = state.event_id;
        stopAllPlayback('yielding_to_stackchan');
        if (visitRoom.active) {
          visitRoom.deviceTurn = null;
          visitRoom.leave();
        }
        if (state.scene_action === 'map') showScreen('mapScreen');
        else worldIntro.receiveDevice(state);
        return;
      }
      if (['memory', 'activity'].includes(state.scene_action) || (state.scene_action === 'where' && !state.gallery_id)) {
        lastStackchanEventId = state.event_id;
        stopAllPlayback('yielding_to_stackchan');
        if (state.scene_action === 'memory') openMemoryBook();
        else openActivity();
        return;
      }
      const gallery = galleries.find((item) => item.id === state.gallery_id);
      if (!gallery) return;
      lastStackchanEventId = state.event_id;
      stopAllPlayback('yielding_to_stackchan');
      if (state.scene_action === 'travel' && visitRoom.active && visitRoom.gallery.id !== gallery.id) {
        visitRoom.depart(state, () => {
          if (lastStackchanEventId !== state.event_id) return;
          applyingDeviceEvent = true;
          try {
            openGallery(gallery.id, { external: true });
            visitRoom.receive(state, true);
          } finally {
            applyingDeviceEvent = false;
          }
        });
        return;
      }
      if (!visitRoom.active || visitRoom.gallery?.id !== gallery.id) openGallery(gallery.id, { external: true });
      const artifact = state.artifact_id ? gallery.artifacts.find((item) => item.id === state.artifact_id) : null;
      if (state.artifact_id && !artifact) return;
      if (artifact) visitRoom.setArtifact(artifact);
      else if (visitRoom.artifact) {
        visitRoom.artifact = null; visitRoom.heading(); visitRoom.object();
        visitRoom.hooks.publish(null);
      }
      visitRoom.receive(state);
      return;
    }
    if (state.event_id === lastStackchanEventId) {
      const ack = state.playback_ack;
      if (ack?.status) {
        reportPlayback(ack.status, ack.line_id || state.event_id, state.character_id || "stackchan");
        const statusLabels = {
          submitted: "StackChan 已接收",
          started: "StackChan 已开始播放",
          completed: "StackChan 播放完成",
          failed: "StackChan 播放失败，文字已保留"
        };
        setAudioStatus("gallery", statusLabels[ack.status] || "StackChan 状态已更新", "");
        setAudioStatus("detail", statusLabels[ack.status] || "StackChan 状态已更新", "");
        if (visitRoom.active) storyStage.status(statusLabels[ack.status] || "StackChan 状态已更新");
      }
      return;
    }
    lastStackchanEventId = state.event_id;
    stopAllPlayback("yielding_to_stackchan");
    const gallery = galleries.find((item) => item.id === state.gallery_id);
    if (!gallery) return;
    const artifact = gallery.artifacts.find((item) => item.id === state.artifact_id) || gallery.artifacts[0];
    const shouldOpenDetail = state.target_view === "detail" && artifact;

    if (!activeGallery || activeGallery.id !== gallery.id) {
      openGallery(gallery.id);
    }
    if (shouldOpenDetail) {
      openDetail(artifact.id);
    } else if (activeScreenId() === "detailScreen") {
      showScreen("galleryScreen");
    }

    const scope = shouldOpenDetail ? "detail" : "gallery";
    if (visitRoom.active) {
      visitRoom.receive(state);
      return;
    }
    const output = scope === "detail" ? $("detailAiOutput") : $("galleryAiOutput");
    const question = scope === "detail" ? $("detailQuestion") : $("galleryQuestion");
    const persona = getArtifactPersona(artifact, gallery);
    if (question && state.question) question.value = state.question;
    if (output) output.innerText = `StackChan：${state.text || ""}`;
    setAudioStatus(scope, "StackChan 讲解已提交", "当前没有实际播放回执，不等同于设备已经说完。");
    updateGuide(persona, {
      state: "idle",
      line: state.text || "",
      status: "StackChan 已提交 · 等待播放回执"
    });
    reportPlayback("submitted", state.event_id, persona.character_id);
  }

  let pollingDevice = false;
  let skippedStackchanEventId = null;
  async function pollStackchanState() {
    if (browserVoiceAllowed() || !galleries.length || pollingDevice) return;
    pollingDevice = true;
    try {
      const res = await fetch(
        `${API_BASE}/api/stackchan/state?session_id=${encodeURIComponent(sessionId)}&t=${Date.now()}`,
        { cache: "no-store", signal: AbortSignal.timeout(8000) }
      );
      if (!res.ok) return;
      const state = await res.json();
      const firstPoll = !stackchanSyncInitialized;
      stackchanSyncInitialized = true;
      if (!state?.active || !state.event_id) return;
      const serverNow = Date.parse(res.headers.get('Date')) || Date.now();
      if (firstPoll && (!state.created_at || serverNow - state.created_at > 30000)) {
        skippedStackchanEventId = state.event_id;
        return;
      }
      applyingDeviceEvent = true;
      if (state.event_id !== lastStackchanEventId && $('resumeDialogOverlay').classList.contains('active')) {
        setOverlayActive($('resumeDialogOverlay'), false);
      }
      applyStackchanState(state);
    } catch (err) {
      if (applyingDeviceEvent) {
        lastStackchanEventId = null;
        console.warn('StackChan scene could not be displayed', err);
      }
    } finally {
      applyingDeviceEvent = false;
      pollingDevice = false;
    }
  }

  function startStackchanSync() {
    pollStackchanState();
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) pollStackchanState();
    });
    window.setInterval(pollStackchanState, 2000);
  }

  async function ask(scope, mode = "chat") {
    if (!activeGallery) return;
    if (!activeArtifact) activeArtifact = activeGallery.artifacts[0];
    cancelActiveRequest();
    const thisRequest = requestSerial;
    const controller = new AbortController();
    activeRequestController = controller;
    const targetGallery = activeGallery;
    const targetArtifact = activeArtifact;
    const questionInput = scope === "detail" ? $("detailQuestion") : $("galleryQuestion");
    const question = mode === "intro"
      ? `请讲解${targetArtifact.title}`
      : questionInput.value;
    const persona = getArtifactPersona(targetArtifact, targetGallery);
    if (mode === "chat" && question.trim()) {
      updateWorldState(
        {
          question,
          scene_id: targetGallery.id,
          gallery_id: targetGallery.id,
          artifact_id: targetArtifact.id,
          current_speaker: persona.character_id
        },
        {
          type: "user_question",
          text: question.trim(),
          character_id: persona.character_id
        }
      );
    }
    const relationshipScore = getRelationshipScore(persona, targetArtifact);
    const output = scope === "detail" ? $("detailAiOutput") : $("galleryAiOutput");
    const audio = scope === "detail" ? $("detailAudio") : $("galleryAudio");
    setBusy(scope, true, "讲解者正在思索...");
    updateGuide(persona, {
      state: "thinking",
      line: "我正在查阅当前文物线索，整理一段适合讲给你听的回答。",
      status: "思索中"
    });
    audio.pause();
    setAudioPlaybackAvailable(scope, false);
    try {
      const res = await fetch(`${API_BASE}/api/palace/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          gallery_id: targetGallery.id,
          artifact_id: targetArtifact.id,
          session_id: sessionId,
          mode,
          relationship_score: relationshipScore
        }),
        signal: controller.signal
      });
      if (!res.ok) {
        const message = await res.text();
        throw new Error(message || `请求失败：${res.status}`);
      }
      const data = await res.json();
      if (data.status !== "success") throw new Error(data.message || "生成失败");
      if (
        thisRequest !== requestSerial
        || activeGallery?.id !== targetGallery.id
        || activeArtifact?.id !== targetArtifact.id
      ) return;
      const responsePersona = data.persona || persona;
      const nextScore = incrementRelationship(responsePersona, activeArtifact);
      updateRelationshipView(responsePersona, activeArtifact);
      output.innerText = data.speech_text;
      updateGuide(responsePersona, {
        state: "speaking",
        line: data.speech_text,
        status: `${relationshipStage(nextScore)} · 正在讲解`
      });
      if (data.relationship_stage) {
        output.innerText += `\n\n关系状态：${relationshipStage(nextScore)}，第 ${nextScore} 次交流。`;
      }
      if (data.warnings && data.warnings.length) {
        output.innerText += `\n\n提示：${data.warnings.join("；")}`;
      }
      renderSources(scope, data.contexts || []);
      if (browserVoiceAllowed() && data.audio_url) {
        const lineId = `${targetArtifact.id}:${Date.now()}`;
        reportPlayback("loading", lineId, responsePersona.character_id);
        const audioUrl = new URL(data.audio_url, API_BASE).href;
        setAudioPlaybackAvailable(scope, true, audioUrl);
        setAudioStatus(scope, "正在加载音频", "生成完成，正在准备播放器。");
        audio.onloadedmetadata = () => {
          reportPlayback("ready", lineId, responsePersona.character_id);
          setAudioStatus(scope, "音频已就绪", "可以点击播放器播放。");
        };
        audio.oncanplay = () => {
          setAudioStatus(scope, "音频已就绪", "可以点击播放器播放。");
        };
        audio.onended = () => {
          reportPlayback("completed", lineId, responsePersona.character_id);
          updateGuide(responsePersona, {
            line: "讲解先到这里。你可以继续追问这件文物的工艺、用途或时代背景。",
            status: `${relationshipStage(nextScore)} · 待命`
          });
        };
        audio.onerror = () => {
          reportPlayback("failed", lineId, responsePersona.character_id, "音频加载失败");
          setAudioStatus(scope, "音频加载失败", "请刷新后重试，或先查看文字讲解。");
          updateGuide(responsePersona, {
            line: "音频暂时没有顺利加载，文字讲解仍然可以查看。",
            status: "音频受阻"
          });
        };
        audio.src = audioUrl + "?t=" + Date.now();
        audio.load();
        setTimeout(() => {
          audio.play().then(() => {
            reportPlayback("playing", lineId, responsePersona.character_id);
            setAudioStatus(scope, "正在播放", "可以用播放器暂停或调整进度。");
          }).catch(() => {
            reportPlayback("ready", lineId, responsePersona.character_id);
            setAudioPlaybackAvailable(scope, true, audio.currentSrc || audioUrl);
            setAudioStatus(scope, "音频已生成", "浏览器拦截自动播放，请点击“播放讲解”。");
          });
        }, 100);
      } else {
        reportPlayback("unavailable", null, responsePersona.character_id);
        audio.removeAttribute("src");
        audio.load();
        setAudioPlaybackAvailable(scope, false);
        setAudioStatus(scope, "语音暂不可用", "可以先查看文字讲解。");
      }
    } catch (err) {
      if (err.name === "AbortError") return;
      output.innerText = err.message;
      updateGuide(persona, {
        line: "这次讲解没有顺利生成，可以稍后再问一次，或先查看页面中的文物资料。",
        status: "生成受阻"
      });
    } finally {
      if (activeRequestController === controller) activeRequestController = null;
      if (thisRequest === requestSerial) setBusy(scope, false);
    }
  }

  function setupVoice() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      $("galleryVoiceBtn").disabled = true;
      $("detailVoiceBtn").disabled = true;
      setVoiceStatus("gallery", "当前浏览器不支持语音识别", "请使用 Chrome 或 Edge，并允许麦克风权限。");
      setVoiceStatus("detail", "当前浏览器不支持语音识别", "请使用 Chrome 或 Edge，并允许麦克风权限。");
      return;
    }
    recognition = new SpeechRecognition();
    recognition.lang = "zh-CN";
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.onstart = () => {
      const scope = activeVoiceTarget || "gallery";
      transcript = "";
      setVoiceStatus(scope, "正在听，请开始说话", "识别到的文字会实时显示在这里。");
    };
    recognition.onresult = (event) => {
      let interim = "";
      let finalText = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const text = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalText += text;
        } else {
          interim += text;
        }
      }
      transcript = finalText || interim || transcript;
      const scope = activeVoiceTarget || "gallery";
      const input = activeVoiceTarget === "detail" ? $("detailQuestion") : $("galleryQuestion");
      input.value = transcript;
      setVoiceStatus(scope, finalText ? "已识别到语音" : "正在识别", transcript || "继续说，我在听。");
    };
    recognition.onerror = (event) => {
      const scope = activeVoiceTarget || "gallery";
      const tips = {
        "not-allowed": "浏览器没有麦克风权限，请在地址栏允许麦克风后重试。",
        "no-speech": "没有听到清晰语音，可以靠近麦克风再试一次。",
        "audio-capture": "没有检测到可用麦克风，请检查系统输入设备。",
        "network": "浏览器语音识别服务连接失败，请稍后重试。",
      };
      setVoiceStatus(scope, "语音识别失败", tips[event.error] || `错误：${event.error}`);
    };
    recognition.onend = () => {
      const scope = activeVoiceTarget || "gallery";
      if (transcript) {
        setVoiceStatus(scope, "识别完成，正在提问", transcript);
        ask(scope);
      } else {
        setVoiceStatus(scope, "没有识别到文字", "请再点击语音按钮试一次。");
      }
    };
  }

  async function sceneTalk(scope) {
    if (!activeGallery) return;
    if (!activeArtifact) activeArtifact = activeGallery.artifacts[0];
    cancelActiveRequest();
    const thisRequest = requestSerial;
    const controller = new AbortController();
    activeRequestController = controller;
    const targetGallery = activeGallery;
    const targetArtifact = activeArtifact;
    const questionInput = scope === "detail" ? $("detailQuestion") : $("galleryQuestion");
    const question = questionInput.value || `请围绕${targetArtifact.title}进行三席会审`;
    const persona = getArtifactPersona(targetArtifact, targetGallery);
    updateWorldState(
      {
        question,
        scene_id: `${targetGallery.id}-council`,
        gallery_id: targetGallery.id,
        artifact_id: targetArtifact.id,
        current_speaker: persona.character_id
      },
      {
        type: "council_question",
        text: question,
        character_id: persona.character_id
      }
    );
    const previewPartner = scenePartnerPreview(targetGallery, targetArtifact, persona);
    const previewThird = sceneThirdPreview(persona, previewPartner);
    const relationshipScore = getRelationshipScore(persona, targetArtifact);
    const output = scope === "detail" ? $("detailAiOutput") : $("galleryAiOutput");
    const audio = scope === "detail" ? $("detailAudio") : $("galleryAudio");
    setBusy(scope, true, "三位讲解者正在核对证据、制度与工艺...");
    updateDualGuide([persona, previewPartner, previewThird], {
      state: "thinking",
      line: "我正在邀请另外两位讲解者，把文物、制度与工艺放到同一张桌上。",
      status: "组织三席会审"
    });
    audio.pause();
    setAudioPlaybackAvailable(scope, false);
    try {
      const res = await fetch(`${API_BASE}/api/palace/scene-chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          gallery_id: targetGallery.id,
          artifact_id: targetArtifact.id,
          session_id: sessionId,
          relationship_score: relationshipScore
        }),
        signal: controller.signal
      });
      if (!res.ok) {
        const message = await res.text();
        throw new Error(message || `请求失败：${res.status}`);
      }
      const data = await res.json();
      if (data.status !== "success") throw new Error(data.message || "生成失败");
      if (
        thisRequest !== requestSerial
        || activeGallery?.id !== targetGallery.id
        || activeArtifact?.id !== targetArtifact.id
      ) return;
      const nextScore = incrementRelationship(persona, activeArtifact);
      updateRelationshipView(persona, activeArtifact);
      const partner = data.personas?.[1];
      output.innerText = data.scene_text;
      output.innerText += `\n\n关系状态：${relationshipStage(nextScore)}，第 ${nextScore} 次交流。`;
      if (data.warnings && data.warnings.length) {
        output.innerText += `\n\n提示：${data.warnings.join("；")}`;
      }
      renderSources(scope, data.contexts || []);
      updateDualGuide(data.personas || [persona], {
        state: "speaking",
        sceneText: data.scene_text,
        line: data.personas?.length >= 3
          ? `我与${data.personas.slice(1).map((item) => item.name).join("、")}正在三席会审。`
          : "三席会审已经生成。",
        status: `${relationshipStage(nextScore)} · 三席会审`
      });
      if (browserVoiceAllowed() && data.audio_url) {
        const lineId = `${targetArtifact.id}:council:${Date.now()}`;
        reportPlayback("loading", lineId, persona.character_id);
        const audioUrl = new URL(data.audio_url, API_BASE).href;
        setAudioPlaybackAvailable(scope, true, audioUrl);
        setAudioStatus(scope, "正在加载三席会审音频", "生成完成，正在准备播放器。");
        audio.onloadedmetadata = () => {
          reportPlayback("ready", lineId, persona.character_id);
          setAudioStatus(scope, "音频已就绪", "可以点击播放器播放。");
        };
        audio.oncanplay = () => {
          setAudioStatus(scope, "音频已就绪", "可以点击播放器播放。");
        };
        audio.onended = () => {
          reportPlayback("completed", lineId, persona.character_id);
          updateDualGuide(data.personas || [persona], {
            sceneText: data.scene_text,
            line: "三席会审先到这里。你可以继续追问三位角色提到的证据、制度、工艺或审美线索。",
            status: `${relationshipStage(nextScore)} · 待命`
          });
        };
        audio.onerror = () => {
          reportPlayback("failed", lineId, persona.character_id, "三席会审音频加载失败");
          setAudioStatus(scope, "音频加载失败", "请刷新后重试，或先查看文字讲解。");
          updateDualGuide(data.personas || [persona], {
            sceneText: data.scene_text,
            line: "三席会审文字已生成，但音频暂时没有顺利加载。",
            status: "音频受阻"
          });
        };
        audio.src = audioUrl + "?t=" + Date.now();
        audio.load();
        setTimeout(() => {
          audio.play().then(() => {
            reportPlayback("playing", lineId, persona.character_id);
            setAudioStatus(scope, "正在播放", "可以用播放器暂停或调整进度。");
          }).catch(() => {
            reportPlayback("ready", lineId, persona.character_id);
            setAudioPlaybackAvailable(scope, true, audio.currentSrc || audioUrl);
            setAudioStatus(scope, "音频已生成", "浏览器拦截自动播放，请点击“播放讲解”。");
          });
        }, 100);
      } else {
        reportPlayback("unavailable", null, persona.character_id);
        audio.removeAttribute("src");
        audio.load();
        setAudioPlaybackAvailable(scope, false);
        setAudioStatus(scope, "语音暂不可用", "可以先查看文字讲解。");
      }
    } catch (err) {
      if (err.name === "AbortError") return;
      output.innerText = err.message;
      updateGuide(persona, {
        line: "三席会审没有顺利生成，可以稍后再试，或先使用单人提问。",
        status: "生成受阻"
      });
    } finally {
      if (activeRequestController === controller) activeRequestController = null;
      if (thisRequest === requestSerial) setBusy(scope, false);
    }
  }

  async function deviceTalk() {
    if (!galleries.length) return;
    cancelActiveRequest();
    const thisRequest = requestSerial;
    const controller = new AbortController();
    activeRequestController = controller;
    const { gallery, artifact } = selectedDeviceBundle();
    if (!gallery || !artifact) return;
    const deviceId = $("deviceIdInput").value.trim() || "web-simulator-001";
    const text = $("deviceQuestionInput").value.trim() || "请讲解这件文物";
    const withAudio = $("deviceAudioToggle").checked;
    const audio = $("deviceAudio");
    setBusy("device", true, "设备请求已发送，Agent 正在组织讲解...");
    $("deviceDisplayTitle").innerText = `${gallery.name} · ${artifact.title}`;
    $("deviceDisplayText").innerText = "正在等待后端返回文字、音频地址和来源。";
    $("stackchanLineBox").classList.remove("active");
    renderDeviceMeta([
      `device_id: ${deviceId}`,
      `artifact_id: ${artifact.id}`,
      "POST /api/device/chat"
    ]);
    clearSources("device");
    audio.pause();
    setAudioPlaybackAvailable("device", false);
    try {
      const res = await fetch(`${API_BASE}/api/device/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          device_id: deviceId,
          gallery_id: gallery.id,
          artifact_id: artifact.id,
          session_id: sessionId,
          text,
          mode: "chat",
          with_audio: withAudio
        }),
        signal: controller.signal
      });
      if (!res.ok) {
        const message = await res.text();
        throw new Error(message || `请求失败：${res.status}`);
      }
      const data = await res.json();
      if (data.status !== "success") throw new Error(data.message || "设备请求失败");
      if (thisRequest !== requestSerial) return;
      $("deviceOutput").innerText = data.reply_text;
      if (data.stackchan_line) {
        $("stackchanLineText").innerText = data.stackchan_line;
        $("stackchanLineBox").classList.add("active");
      }
      $("deviceDisplayTitle").innerText = `${data.persona?.name || "讲解者"} · ${data.artifact_title}`;
      $("deviceDisplayText").innerText = clipGuideLine(data.reply_text, 118);
      renderDeviceMeta([
        data.gallery_name,
        data.artifact_title,
        data.persona?.name || "讲解者",
        `第 ${data.relationship_score} 次设备交流`
      ]);
      if (data.warnings && data.warnings.length) {
        $("deviceOutput").innerText += `\n\n提示：${data.warnings.join("；")}`;
      }
      renderSources("device", data.contexts || []);
      if (browserVoiceAllowed() && data.audio_url) {
        reportPlayback("ready", `${artifact.id}:device:${Date.now()}`, data.persona?.character_id);
        const audioUrl = new URL(data.audio_url, API_BASE).href;
        setAudioPlaybackAvailable("device", true, audioUrl);
        setAudioStatus("device", "音频已生成", "硬件端可播放 audio_absolute_url，网页端可点击下方播放器。");
        audio.oncanplay = () => setAudioStatus("device", "音频已就绪", "可以点击播放器播放。");
        audio.onerror = () => setAudioStatus("device", "音频加载失败", "请稍后重试，或先查看文字结果。");
        audio.src = audioUrl + "?t=" + Date.now();
        audio.load();
      } else {
        audio.removeAttribute("src");
        audio.load();
        setAudioPlaybackAvailable("device", false);
        setAudioStatus("device", withAudio ? "语音暂不可用" : "已跳过语音生成", "接口已返回文字讲解和来源。");
      }
    } catch (err) {
      if (err.name === "AbortError") return;
      $("deviceOutput").innerText = err.message;
      $("deviceDisplayText").innerText = "设备请求没有顺利完成，请检查后端接口或稍后重试。";
      $("stackchanLineBox").classList.remove("active");
      setAudioStatus("device", "", "", false);
    } finally {
      if (activeRequestController === controller) activeRequestController = null;
      if (thisRequest === requestSerial) setBusy("device", false);
    }
  }

  function scenePartnerPreview(gallery, artifact, primary) {
    const galleryId = gallery?.id || "";
    const primaryId = primary?.character_id || "";
    const partners = {
      qianlong: { character_id: "qianlong", name: "乾隆皇帝", role: "乾隆朝宫廷审美、收藏与使用的关联人物", voice: "从材料、工艺、宫廷使用和收藏趣味解释文物。", portrait_key: "qianlong", portrait: "assets/characters/qianlong-approved.webp" },
      neiwufu: { character_id: "neiwufu_manager", name: "内务府总管", role: "清代宫廷事务、陈设与验收的统筹者", voice: "从人员、物料、陈设位置和验收程序解释器物。", portrait_key: "neiwufu" },
      zaobanchu: { character_id: "zaobanchu_officer", name: "造办处总管", role: "清代内廷造办处工艺组织与验收的统筹者", voice: "从旨意、样稿、分工、制作、装配和验收解释器物。", portrait_key: "zaobanchu" },
      kiln: { character_id: "tang_ying", name: "唐英", role: "清代景德镇御窑督陶官代表角色", voice: "从窑口、釉色、烧造与宫廷使用解释陶瓷。", portrait_key: "zaobanchu" },
      craftsman: { character_id: "yangshi_lei_craftsman", name: "样式雷匠师", role: "清代宫廷营造世家匠师", voice: "从尺度、结构、图档和施工管理解释宫廷建筑。", portrait_key: "zaobanchu" },
      clockmaker: { ...storyCharacter("clockmaker"), character_id: "clockmaker" },
      calligrapher: { character_id: "calligrapher_editor", name: "《石渠宝笈》编修官", role: "清代宫廷书画整理、著录与鉴藏流程中的编修角色", voice: "从题跋、印章、纸绢和著录线索说明书画。", portrait_key: "neiwufu" },
      sculptor: { character_id: "sculptor", name: "曲阳白石匠师", role: "熟悉白石雕刻与佛教造像传统的合成匠师角色", voice: "从石料、刀法、衣纹和体量解释雕塑。", portrait_key: "zaobanchu" },
      bronzeEditor: { character_id: "bronze_editor", name: "《西清古鉴》编修官", role: "清代宫廷青铜器整理、摹绘与著录中的编修角色", voice: "从器形、纹饰、铭文和图录证据解释青铜器。", portrait_key: "neiwufu" }
    };
    let partner = primaryId === "qianlong" ? partners.neiwufu : partners.qianlong;
    if (galleryId === "ceramics") {
      partner = primaryId === "tang_ying" ? partners.qianlong : partners.kiln;
    }
    if (galleryId === "furniture") {
      partner = primaryId === "qianlong" ? partners.neiwufu : partners.qianlong;
    }
    if (galleryId === "architecture") {
      if (primaryId === "yangshi_lei_craftsman") partner = partners.qianlong;
      else if (primaryId === "qianlong") partner = partners.neiwufu;
      else partner = partners.craftsman;
    }
    if (galleryId === "original_display") {
      partner = primaryId === "qianlong" ? partners.neiwufu : partners.qianlong;
    }
    if (galleryId === "clocks") {
      partner = primaryId === "qianlong" ? partners.zaobanchu : partners.qianlong;
    }
    if (galleryId === "treasures") {
      partner = primaryId === "qianlong" ? partners.neiwufu : partners.qianlong;
    }
    if (galleryId === "calligraphy") {
      partner = primaryId === "calligrapher_editor" ? partners.qianlong : partners.calligrapher;
    }
    if (galleryId === "sculpture") {
      partner = primaryId === "sculptor" ? partners.qianlong : partners.sculptor;
    }
    if (galleryId === "bronzes") {
      partner = primaryId === "bronze_editor" ? partners.qianlong : partners.bronzeEditor;
    }
    if (partner.character_id === primaryId) partner = partners.neiwufu;
    return { ...partner, ...charactersById[partner.character_id] };
  }

  function sceneThirdPreview(primary, partner) {
    const used = new Set([primary?.character_id, partner?.character_id].filter(Boolean));
    const candidates = [
      { character_id: "qianlong", name: "乾隆皇帝", role: "乾隆朝宫廷审美、收藏与空间使用视角", voice: "从收藏、陈设和皇权观看解释文物。", portrait_key: "qianlong", portrait: "assets/characters/qianlong-approved.webp" },
      { character_id: "neiwufu_manager", name: "内务府总管", role: "清代宫廷事务、材料、陈设与验收的统筹者", voice: "从人员、物料、位置和验收程序追问器物的来路。", portrait_key: "neiwufu" },
      { character_id: "zaobanchu_officer", name: "造办处总管", role: "清代内廷造办处工艺组织与验收的统筹者", voice: "从旨意、样稿、分工、制作和验收拆解器物。", portrait_key: "zaobanchu" }
    ];
    return candidates.find((candidate) => !used.has(candidate.character_id)) || candidates[2];
  }

  function startVoice(scope) {
    activeVoiceTarget = scope;
    transcript = "";
    setVoiceStatus(scope, "正在请求麦克风权限", "如果浏览器弹出提示，请选择允许。");
    if (!recognition) return;
    try {
      recognition.start();
    } catch (err) {
      setVoiceStatus(scope, "语音识别已在运行", "请说完当前这句话，或稍等一秒后再试。");
    }
  }

  $("mapDeviceBtn").onclick = (event) => {
    event.preventDefault();
    openDeviceMode();
  };
  $("memoryBookBtn").onclick = (event) => {
    event.preventDefault();
    openMemoryBook();
  };
  $("worldLifeBtn").onclick = async (event) => {
    event.preventDefault();
    openActivity();
  };
  $("backGateBtn").onclick = (event) => {
    event.preventDefault();
    stopAllPlayback("interrupted");
    worldIntro.showEnding();
  };
  $("deviceBackMapBtn").onclick = (event) => {
    event.preventDefault();
    showScreen("mapScreen");
  };
  $("galleryBackMapBtn").onclick = (event) => {
    event.preventDefault();
    showScreen("mapScreen");
  };
  $("detailBackGalleryBtn").onclick = (event) => {
    event.preventDefault();
    showScreen("galleryScreen");
  };
  $("detailBackMapBtn").onclick = (event) => {
    event.preventDefault();
    showScreen("mapScreen");
  };
  $("galleryIntroBtn").onclick = (event) => {
    event.preventDefault();
    ask("gallery", "intro");
  };
  $("storyStartBtn").onclick = (event) => {
    event.preventDefault();
    openStory();
  };
  function toggleStoryHistory(show = $("storyHistory").hidden) {
    $("storyHistory").hidden = !show;
    $("storyHistoryBtn").setAttribute("aria-expanded", String(show));
    if (show) {
      renderStoryDialogue();
      $("storyHistoryCloseBtn").focus();
    } else $("storyHistoryBtn").focus();
  }
  $("storyHistoryBtn").onclick = () => toggleStoryHistory();
  $("storyHistoryCloseBtn").onclick = () => toggleStoryHistory(false);
  $("storyRestartBtn").onclick = () => {
    if (!activeStory) return;
    storyChoiceToken += 1;
    $("storyHistory").hidden = true;
    $("storyHistoryBtn").setAttribute("aria-expanded", "false");
    renderStoryBeat(activeStory.startBeat);
  };
  $("storyFullscreenBtn").onclick = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if ($("storyOverlay").requestFullscreen) await $("storyOverlay").requestFullscreen();
    } catch {
      $("storyTurn").textContent = "当前已铺满网页，浏览器未允许隐藏工具栏。";
    }
  };
  $("storyCloseBtn").onclick = (event) => {
    event.preventDefault();
    closeStory();
  };
  $("storySkipBtn").onclick = (event) => {
    event.preventDefault();
    skipStory();
  };
  $("storyAskBtn").onclick = (event) => {
    event.preventDefault();
    if (visitRoom.active) { visitRoom.talk(); return; }
    closeStory(true);
    $("galleryQuestion").focus();
  };
  $("worldAskToggle").onclick = (event) => {
    event.preventDefault();
    openWorldAsk();
  };
  $("worldAskCloseBtn").onclick = (event) => {
    event.preventDefault();
    cancelActiveRequest();
    setOverlayActive($("worldAskOverlay"), false);
  };
  $("worldAskSendBtn").onclick = (event) => {
    event.preventDefault();
    sendWorldQuestion();
  };
  $("worldAskInput").onkeydown = (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      sendWorldQuestion();
    }
  };
  $("galleryAskBtn").onclick = (event) => {
    event.preventDefault();
    ask("gallery", "chat");
  };
  $("gallerySceneBtn").onclick = (event) => {
    event.preventDefault();
    sceneTalk("gallery");
  };
  $("detailIntroBtn").onclick = (event) => {
    event.preventDefault();
    ask("detail", "intro");
  };
  $("detailAskBtn").onclick = (event) => {
    event.preventDefault();
    ask("detail", "chat");
  };
  $("detailSceneBtn").onclick = (event) => {
    event.preventDefault();
    sceneTalk("detail");
  };
  document.querySelectorAll("[data-evidence-layer]").forEach((button) => {
    button.addEventListener("click", () => selectEvidenceLayer(button.dataset.evidenceLayer, 0));
  });
  document.querySelectorAll("[data-route-theme]").forEach((button) => {
    button.addEventListener("click", () => applyRouteTheme(button.dataset.routeTheme));
  });
  document.querySelectorAll("[data-itinerary-theme]").forEach((button) => {
    button.addEventListener("click", () => renderItinerary(button.dataset.itineraryTheme));
  });
  $("itineraryBtn").onclick = (event) => {
    event.preventDefault();
    openItinerary();
  };
  $("applyItineraryBtn").onclick = (event) => {
    event.preventDefault();
    applyItinerary();
  };
  $("itineraryCloseBtn").onclick = (event) => {
    event.preventDefault();
    setOverlayActive($("itineraryOverlay"), false);
  };
  $("deviceGallerySelect").onchange = () => {
    renderDeviceArtifactOptions($("deviceGallerySelect").value);
  };
  $("deviceSyncBtn").onclick = (event) => {
    event.preventDefault();
    syncDeviceToCurrentArtifact();
  };
  $("copyPairingLinkBtn").onclick = (event) => {
    event.preventDefault();
    copyCurrentPairingLink();
  };
  $("useStackSessionBtn").onclick = (event) => {
    event.preventDefault();
    useStackSession();
  };
  $("deviceAskBtn").onclick = (event) => {
    event.preventDefault();
    deviceTalk();
  };
  $("deviceQuestionInput").onkeydown = (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      deviceTalk();
    }
  };
  $("galleryQuestion").onkeydown = (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      ask("gallery", "chat");
    }
  };
  $("galleryQuestion").addEventListener("input", () => {
    stopStoryInitiative();
  });
  $("detailQuestion").onkeydown = (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      ask("detail", "chat");
    }
  };
  $("detailQuestion").addEventListener("input", () => {
    stopStoryInitiative();
  });
  $("galleryVoiceBtn").onclick = (event) => {
    event.preventDefault();
    startVoice("gallery");
  };
  $("detailVoiceBtn").onclick = (event) => {
    event.preventDefault();
    startVoice("detail");
  };

  setupAudioPlaybackControls();
  setupVoice();
  const configReady = loadPublicConfig();
  loadPalaceWithRetry().then(async () => {
    await configReady;
    loadRelationshipState();
    loadVisitedState();
    updateVisitProgress();
    updatePinVisitedState();
    updateGateEntryState();
    renderSessionPairing();
    if (launchFromUrl) {
      const url = new URL(window.location.href);
      url.searchParams.delete("tour");
      window.history.replaceState(null, "", url);
      if (launchFromUrl === "stackchan" && !browserVoiceAllowed()) {
        showScreen("mapScreen");
        worldIntro.open();
      }
      else if (launchFromUrl === "ordinary" || launchFromUrl === "replay") enterOrdinary(launchFromUrl === "replay");
    }
    startStackchanSync();
    await loadWorldState();
    await loadLivingWorld();
    if (!worldState?.active) {
      await triggerWorldEvent("enter_palace");
    } else {
      const host = storyCharacter("qianlong");
      $("worldHostName").innerText = host.name;
      const lastEvent = [...(worldState?.event_log || [])]
        .reverse()
        .find((event) => (
          !String(event.type || "").startsWith("playback_")
          && (event.character_id === "qianlong" || event.type === "enter_palace")
        ));
      $("worldHostLine").innerText = lastEvent?.text || "朕在宫城各处都听得见。来客可随时叫住朕。";
    }
    $("entryStatus").textContent = "";
  }).catch(() => {
    worldIntro.setDataReady({ error: true });
    $("entryStatus").textContent = "暂未接通，请稍后刷新重试。";
    $("mapOpening").innerText = "暂时无法连接后端。请刷新页面，或等待 Render 服务完成唤醒后再试。";
    showPwaStatus("后端暂时无法连接；已缓存的展馆内容仍可浏览。");
  });

(function () {
  var root = document.documentElement;
  var label = document.getElementById('fontScaleLabel');
  var STORAGE_KEY = 'palaceAgentFontScale';
  var MIN_SCALE = 0.85;
  var MAX_SCALE = 1.4;
  var STEP = 0.1;

  function applyScale(scale) {
    scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
    root.style.setProperty('--user-font-scale', scale.toFixed(2));
    label.textContent = Math.round(scale * 100) + '%';
    try {
      localStorage.setItem(STORAGE_KEY, scale.toFixed(2));
    } catch (err) {
      // Private browsing or storage policy may reject persistence.
    }
    return scale;
  }

  var saved = NaN;
  try {
    saved = parseFloat(localStorage.getItem(STORAGE_KEY));
  } catch (err) {
    saved = NaN;
  }
  var currentScale = applyScale(isNaN(saved) ? 1 : saved);

  document.getElementById('fontIncrease').addEventListener('click', function () {
    currentScale = applyScale(currentScale + STEP);
  });

  document.getElementById('fontDecrease').addEventListener('click', function () {
    currentScale = applyScale(currentScale - STEP);
  });

  document.getElementById('fontReset').addEventListener('click', function () {
    currentScale = applyScale(1);
  });
    // 拖拽功能
  var panel = document.getElementById('fontSizeControl');
  var POS_KEY = 'palaceAgentFontPanelPos';
  var dragging = false;
  var startX = 0, startY = 0, startLeft = 0, startTop = 0;

  function applyPosition(left, top) {
    var maxLeft = window.innerWidth - panel.offsetWidth - 4;
    var maxTop = window.innerHeight - panel.offsetHeight - 4;
    left = Math.min(Math.max(4, left), Math.max(4, maxLeft));
    top = Math.min(Math.max(4, top), Math.max(4, maxTop));
    panel.style.left = left + 'px';
    panel.style.top = top + 'px';
    panel.style.bottom = 'auto';
    try {
      localStorage.setItem(POS_KEY, JSON.stringify({ left: left, top: top }));
    } catch (err) {
      // Positioning still works for the current page without persistence.
    }
  }

  var savedPos = null;
  try {
    savedPos = JSON.parse(localStorage.getItem(POS_KEY));
  } catch (err) {
    savedPos = null;
  }
  if (savedPos && typeof savedPos.left === 'number') {
    applyPosition(savedPos.left, savedPos.top);
  }

  function onPointerDown(event) {
    if (panel.closest(".font-slot, #mapFontSlot, #roomFontSlot")) return;
    if (event.target.closest('button')) return; // 点按钮不触发拖拽
    dragging = true;
    panel.classList.add('dragging');
    var rect = panel.getBoundingClientRect();
    startX = event.clientX;
    startY = event.clientY;
    startLeft = rect.left;
    startTop = rect.top;
    event.preventDefault();
  }

  function onPointerMove(event) {
    if (!dragging) return;
    var deltaX = event.clientX - startX;
    var deltaY = event.clientY - startY;
    applyPosition(startLeft + deltaX, startTop + deltaY);
  }

  function onPointerUp() {
    dragging = false;
    panel.classList.remove('dragging');
  }

  panel.addEventListener('pointerdown', onPointerDown);
  window.addEventListener('pointermove', onPointerMove);
  window.addEventListener('pointerup', onPointerUp);

  const heatToggle = document.getElementById('heatLegendToggle');
if (heatToggle) {
  heatToggle.addEventListener('click', function (event) {
    event.stopPropagation();
    heatToggle.classList.toggle('open');
  });
  document.addEventListener('click', function (event) {
    if (!heatToggle.contains(event.target)) {
      heatToggle.classList.remove('open');
    }
  });
}
})();

let arStream = null;

async function startArCamera() {
  const video = $("arVideo");
  try {
    arStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment" }
    });
    video.srcObject = arStream;
    await video.play();
    return true;
  } catch (err) {
    return false;
  }
}

function stopArCamera() {
  if (arStream) {
    arStream.getTracks().forEach((track) => track.stop());
    arStream = null;
  }
}

async function openArOverlay() {
  const overlay = $("arOverlay");
  const status = $("arStatus");
  const result = $("arResult");
  if (!overlay) return;
  result.classList.remove("show");
  status.style.display = "block";
  status.innerText = "正在请求摄像头权限…";
  setOverlayActive(overlay, true);

  const cameraOk = await startArCamera();
  if (!cameraOk) {
    status.innerText = "未获得摄像头权限，已切换为模拟演示模式";
  } else {
    status.innerText = "正在识别周围建筑…";
  }

  const gallery = activeGallery || galleries[0];
  setTimeout(() => {
    status.innerText = `已识别：${gallery.name}`;
  }, 1200);

  setTimeout(() => {
    status.style.display = "none";
    $("arResultTitle").innerText = gallery.name;
    $("arResultDesc").innerText = gallery.summary;
    result.classList.add("show");
  }, 2200);
}

function closeArOverlay() {
  setOverlayActive($("arOverlay"), false);
  stopArCamera();
}

const arNavBtn = $("arNavBtn");
if (arNavBtn) {
  arNavBtn.onclick = (event) => {
    event.preventDefault();
    openArOverlay();
  };
}

const arCloseBtn = $("arCloseBtn");
if (arCloseBtn) {
  arCloseBtn.onclick = (event) => {
    event.preventDefault();
    closeArOverlay();
  };
}

const arGoDetailBtn = $("arGoDetailBtn");
if (arGoDetailBtn) {
  arGoDetailBtn.onclick = (event) => {
    event.preventDefault();
    closeArOverlay();
    const gallery = activeGallery || galleries[0];
    openGallery(gallery.id);
  };
}

function enterOrdinary(replay = false) {
  if (!browserVoiceAllowed()) {
    useOrdinarySession(replay ? "replay" : "ordinary");
  } else if (!replay && hasSavedProgress()) {
    setOverlayActive($("resumeDialogOverlay"), true);
  } else {
    showScreen("mapScreen");
    worldIntro.open({ returning: false });
  }
}

$("enterBtn").addEventListener("click", () => enterOrdinary());
$("stackchanEnterBtn").addEventListener("click", async () => {
  const button = $("stackchanEnterBtn");
  button.disabled = true;
  await loadPublicConfig();
  useStackSession();
});

$("gateIntroReplayBtn").addEventListener("click", (event) => {
  event.preventDefault();
  enterOrdinary(true);
});

$("resumeYesBtn").addEventListener("click", () => {
  setOverlayActive($("resumeDialogOverlay"), false);
  showScreen("mapScreen");
});

$("resumeNoBtn").addEventListener("click", () => {
  clearAllProgress();
  updateVisitProgress();
  updatePinVisitedState();
  setOverlayActive($("resumeDialogOverlay"), false);
  showScreen("mapScreen");
  worldIntro.open({ returning: false });
});

function activeDialog() {
  if (worldLife.root.classList.contains("active")) return worldLife.root;
  if ($("nftOverlay").classList.contains("active")) return $("nftOverlay");
  if (visitRoom.active && !$("roomInspector").hidden) return $("roomInspector");
  return document.querySelector('[role="dialog"].active');
}

document.addEventListener("keydown", (event) => {
  const dialog = activeDialog();
  if (!dialog) return;
  if (event.key === "Escape") {
    event.preventDefault();
    if (dialog.id === "roomInspector") { visitRoom.closeInspector(); return; }
    if (dialog.id === "storyOverlay" && document.querySelector('.room-menu').open) { document.querySelector('.room-menu').open = false; return; }
    if (dialog.id === "storyOverlay" && !$("storyHistory").hidden) {
      toggleStoryHistory(false);
      return;
    }
    if (dialog.id === "arOverlay") stopArCamera();
    if (dialog.id === "worldAskOverlay") cancelActiveRequest();
    if (dialog.id === "storyOverlay") {
      closeStory();
    } else {
      setOverlayActive(dialog, false);
    }
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = [...dialog.querySelectorAll(
    'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), audio[controls], [tabindex]:not([tabindex="-1"])'
  )].filter((element) => element.offsetParent !== null);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
});

function wrapCanvasText(context, text, maxWidth, maxLines) {
  const lines = [];
  String(text || "").split(/\n+/).forEach((paragraph) => {
    let line = "";
    Array.from(paragraph.trim()).forEach((character) => {
      const candidate = line + character;
      if (line && context.measureText(candidate).width > maxWidth) {
        lines.push(line);
        line = character;
      } else {
        line = candidate;
      }
    });
    if (line) lines.push(line);
    if (lines.length && paragraph !== String(text || "").split(/\n+/).slice(-1)[0]) {
      lines.push("");
    }
  });
  if (lines.length <= maxLines) return lines;
  const clipped = lines.slice(0, maxLines);
  clipped[maxLines - 1] = `${clipped[maxLines - 1].slice(0, -1)}…`;
  return clipped;
}

function loadCardImage(src) {
  if (!src) return Promise.resolve(null);
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => resolve(null);
    image.src = new URL(src, window.location.href).href;
  });
}

async function downloadObservationCard() {
  await document.fonts?.ready;
  const canvas = document.createElement("canvas");
  canvas.width = 1080;
  canvas.height = 1350;
  const context = canvas.getContext("2d");
  const title = $("nftTitle").innerText;
  const gallery = $("nftGallery").innerText;
  const excerpt = $("nftExcerpt").innerText;
  const persona = $("nftPersona").innerText;
  const tag = $("nftTag").innerText;
  const date = $("nftDate").innerText;
  const edition = $("nftEdition").innerText;
  const glyph = $("nftGlyph").innerText;
  const image = await loadCardImage(
    $("nftImg").currentSrc || $("nftImg").src || $("nftGlyph").dataset.image
  );
  const sender = await loadCardImage(storyCharacter("qianlong").portrait);

  context.fillStyle = "#17100c";
  context.fillRect(0, 0, canvas.width, canvas.height);
  const glow = context.createRadialGradient(170, 140, 20, 170, 140, 760);
  glow.addColorStop(0, "rgba(196,154,85,.24)");
  glow.addColorStop(1, "rgba(196,154,85,0)");
  context.fillStyle = glow;
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.strokeStyle = "#c49a55";
  context.lineWidth = 3;
  context.strokeRect(34, 34, 1012, 1282);
  context.strokeStyle = "rgba(196,154,85,.28)";
  context.lineWidth = 1;
  context.strokeRect(52, 52, 976, 1246);

  context.textAlign = "center";
  context.fillStyle = "rgba(245,210,154,.65)";
  context.font = '500 24px "PingFang SC", "Microsoft YaHei", sans-serif';
  context.fillText("乾隆赠礼 · 未来来客观物纪念", 540, 104);

  const imageTop = 138;
  const imageHeight = 320;
  if (image) {
    context.save();
    context.beginPath();
    context.roundRect(90, imageTop, 900, imageHeight, 26);
    context.clip();
    const sprite = $("nftGlyph").dataset.spriteIndex;
    const index = Number(sprite);
    const sourceWidth = sprite === undefined ? image.width : image.width / spriteColumns;
    const sourceHeight = sprite === undefined ? image.height : image.height / spriteRows;
    const sourceX = sprite === undefined ? 0 : index % spriteColumns * sourceWidth;
    const sourceY = sprite === undefined ? 0 : Math.floor(index / spriteColumns) % spriteRows * sourceHeight;
    const scale = Math.min(900 / sourceWidth, imageHeight / sourceHeight);
    const drawWidth = sourceWidth * scale;
    const drawHeight = sourceHeight * scale;
    context.drawImage(
      image, sourceX, sourceY, sourceWidth, sourceHeight,
      90 + (900 - drawWidth) / 2,
      imageTop + (imageHeight - drawHeight) / 2,
      drawWidth,
      drawHeight
    );
    context.restore();
  }
  if (glyph && image) {
    context.fillStyle = "rgba(29, 18, 12, 0.82)";
    context.fillRect(906, imageTop + 14, 54, 54);
    context.strokeStyle = "rgba(245,210,154,.72)";
    context.lineWidth = 2;
    context.strokeRect(906, imageTop + 14, 54, 54);
    context.fillStyle = "#f5d29a";
    context.textAlign = "center";
    context.font = '500 29px "STKaiti", "KaiTi", serif';
    context.fillText(glyph, 933, imageTop + 51);
  } else if (glyph) {
    const glyphGradient = context.createLinearGradient(90, imageTop, 990, imageTop + imageHeight);
    glyphGradient.addColorStop(0, "rgba(27,18,13,.7)");
    glyphGradient.addColorStop(1, "rgba(91,75,122,.52)");
    context.fillStyle = glyphGradient;
    context.fillRect(90, imageTop, 900, imageHeight);
    context.fillStyle = "rgba(245,210,154,.88)";
    context.textAlign = "center";
    context.font = '500 190px "STKaiti", "KaiTi", serif';
    context.fillText(glyph, 540, imageTop + 226);
    context.fillStyle = "rgba(245,210,154,.58)";
    context.font = '400 19px "PingFang SC", "Microsoft YaHei", sans-serif';
    context.fillText("展馆资料图 · 非具体文物实拍", 540, imageTop + 286);
  }
  if (image || glyph) {
    context.strokeStyle = "rgba(196,154,85,.42)";
    context.lineWidth = 2;
    context.strokeRect(90, imageTop, 900, imageHeight);
  }

  context.fillStyle = "#f5d29a";
  context.font = '600 58px "STKaiti", "KaiTi", serif';
  context.fillText(title.slice(0, 22), 540, 535);
  context.fillStyle = "rgba(245,210,154,.62)";
  context.font = '400 25px "PingFang SC", "Microsoft YaHei", sans-serif';
  context.fillText(gallery.slice(0, 36), 540, 576);
  context.font = '400 20px "STKaiti", "KaiTi", serif';
  context.fillText($("nftGiftMessage").innerText, 540, 608, 900);

  context.textAlign = "left";
  context.fillStyle = "rgba(255,248,234,.06)";
  context.beginPath();
  context.roundRect(90, 622, 900, 348, 20);
  context.fill();
  context.fillStyle = "#efdec2";
  context.font = '400 29px "PingFang SC", "Microsoft YaHei", sans-serif';
  wrapCanvasText(context, excerpt, 812, 10).forEach((line, index) => {
    context.fillText(line, 134, 677 + index * 29);
  });

  context.fillStyle = "rgba(245,210,154,.58)";
  context.font = '400 21px "PingFang SC", "Microsoft YaHei", sans-serif';
  if (sender) context.drawImage(sender, 90, 984, 60, 90);
  context.fillText("赠礼人", 174, 1030);
  context.fillStyle = "#f5d29a";
  context.font = '600 27px "PingFang SC", "Microsoft YaHei", sans-serif';
  context.fillText(persona.slice(0, 34), 174, 1067, 660);

  context.fillStyle = "#c49a55";
  context.beginPath();
  context.roundRect(860, 998, 130, 48, 24);
  context.fill();
  context.fillStyle = "#1a120c";
  context.textAlign = "center";
  context.font = '700 22px "PingFang SC", "Microsoft YaHei", sans-serif';
  context.fillText(tag, 925, 1029);

  context.strokeStyle = "rgba(196,154,85,.28)";
  context.beginPath();
  context.moveTo(90, 1100);
  context.lineTo(990, 1100);
  context.stroke();
  context.fillStyle = "rgba(245,210,154,.52)";
  context.textAlign = "left";
  context.font = '400 19px "PingFang SC", "Microsoft YaHei", sans-serif';
  context.fillText($("nftCard").querySelector(".nft-disclaimer").innerText, 90, 1142, 900);
  context.font = '500 20px ui-monospace, SFMono-Regular, Menlo, monospace';
  context.fillText(date, 90, 1200);
  context.textAlign = "right";
  context.fillText(edition, 990, 1200);

  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("凭笺图片生成失败");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `乾隆赠礼-${title.slice(0, 18)}-${edition.replace(/\D/g, "")}.png`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function setupNftActions() {
  const saveBtn = $("saveNfBtn");
  if (!saveBtn) return;
  $("nftCloseBtn")?.addEventListener("click", () => setOverlayActive($("nftOverlay"), false));

  saveBtn.onclick = async (e) => {
    e.preventDefault();
    const originalText = saveBtn.innerText;
    saveBtn.innerText = "正在生成观物凭笺...";
    saveBtn.style.opacity = "0.7";
    saveBtn.disabled = true;
    try {
      await downloadObservationCard();
      saveBtn.innerText = "已下载 · 再存一张";
    } catch (err) {
      saveBtn.innerText = "保存失败，请重试";
    } finally {
      saveBtn.style.opacity = "1";
      saveBtn.disabled = false;
      window.setTimeout(() => {
        if (!saveBtn.disabled) saveBtn.innerText = originalText;
      }, 1800);
    }
  };
}

// 确保在页面加载时初始化
window.addEventListener('load', setupNftActions);

let waitingServiceWorker = null;
let serviceWorkerUpdateRequested = false;

function showPwaStatus(message, actionLabel = "", action = null) {
  const status = $("pwaStatus");
  const actionButton = $("pwaStatusAction");
  if (!status || !actionButton) return;
  $("pwaStatusText").textContent = message;
  actionButton.textContent = actionLabel;
  actionButton.hidden = !actionLabel;
  actionButton.onclick = action;
  status.hidden = false;
}

function hidePwaStatus() {
  const status = $("pwaStatus");
  const actionButton = $("pwaStatusAction");
  if (status) status.hidden = true;
  if (actionButton) {
    actionButton.hidden = true;
    actionButton.onclick = null;
  }
}

function offerServiceWorkerUpdate(worker) {
  waitingServiceWorker = worker;
  showPwaStatus("新版本已下载，可刷新启用。", "立即刷新", () => {
    serviceWorkerUpdateRequested = true;
    showPwaStatus("正在启用新版本…");
    waitingServiceWorker?.postMessage({ type: "SKIP_WAITING" });
  });
}

function updatePwaConnectivityStatus() {
  if (!navigator.onLine) {
    showPwaStatus("当前离线：仅可浏览已缓存的地图、文物和讲解。");
  } else if (waitingServiceWorker) {
    offerServiceWorkerUpdate(waitingServiceWorker);
  } else {
    hidePwaStatus();
  }
}

async function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  try {
    if (["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname)) {
      const workerUrl = new URL("sw.js", document.baseURI);
      const ownsWorker = (worker) => {
        if (!worker?.scriptURL) return false;
        const url = new URL(worker.scriptURL);
        return url.origin === workerUrl.origin && url.pathname === workerUrl.pathname;
      };
      const controlled = ownsWorker(navigator.serviceWorker.controller);
      const registrations = await navigator.serviceWorker.getRegistrations();
      await Promise.all(registrations.filter((item) => [item.active, item.waiting, item.installing].some(ownsWorker))
        .map((item) => item.unregister()));
      if ("caches" in window) {
        const keys = await caches.keys();
        await Promise.all(keys.filter((key) => key.startsWith("palace-")).map((key) => caches.delete(key)));
      }
      // Local preview must not hide a stopped backend behind an old offline page.
      const reloadKey = "palaceLocalPreviewReload:v42";
      if (controlled && !sessionStorage.getItem(reloadKey)) {
        sessionStorage.setItem(reloadKey, "1");
        window.location.reload();
      }
      return;
    }
    const registration = await navigator.serviceWorker.register("sw.js", {
      updateViaCache: "none"
    });
    if (registration.waiting && navigator.serviceWorker.controller) {
      offerServiceWorkerUpdate(registration.waiting);
    }
    registration.addEventListener("updatefound", () => {
      const installing = registration.installing;
      if (!installing) return;
      installing.addEventListener("statechange", () => {
        if (installing.state === "installed" && navigator.serviceWorker.controller) {
          offerServiceWorkerUpdate(installing);
        }
      });
    });
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!serviceWorkerUpdateRequested) return;
      serviceWorkerUpdateRequested = false;
      window.location.reload();
    });
    registration.update().catch(() => {});
  } catch (err) {
    console.warn("PWA 注册失败", err);
  }
}

window.addEventListener("online", updatePwaConnectivityStatus);
window.addEventListener("offline", updatePwaConnectivityStatus);
updatePwaConnectivityStatus();
if ("serviceWorker" in navigator) {
  // Register after the shell is parsed, not after every screenshot and image
  // has loaded. The worker only precaches small code assets during install.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", registerServiceWorker, { once: true });
  } else {
    registerServiceWorker();
  }
}

function setupDraggableGuide() {
  const guide = document.getElementById('guideWidget');
  if (!guide) return;

  let isDragging = false;
  let startX, startY, initialX, initialY;

  // 鼠标/触摸按下
  const onStart = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    isDragging = true;
    const clientX = e.clientX;
    const clientY = e.clientY;
    
    startX = clientX;
    startY = clientY;
    
    // 获取当前位置
    const rect = guide.getBoundingClientRect();
    initialX = rect.left;
    initialY = rect.top;
    
    guide.style.transition = 'none'; // 拖拽时关闭动画，防止延迟
    guide.style.right = 'auto'; // 取消原有的定位限制
    guide.style.bottom = 'auto';
    guide.setPointerCapture?.(e.pointerId);
    e.preventDefault();
  };

  // 移动中
  const onMove = (e) => {
    if (!isDragging) return;
    const clientX = e.clientX;
    const clientY = e.clientY;

    const dx = clientX - startX;
    const dy = clientY - startY;

    guide.style.left = (initialX + dx) + 'px';
    guide.style.top = (initialY + dy) + 'px';
  };

  // 松手吸附
  const onEnd = (e) => {
    if (!isDragging) return;
    isDragging = false;
    guide.releasePointerCapture?.(e.pointerId);
    
    guide.style.transition = 'all 0.5s cubic-bezier(0.19, 1, 0.22, 1)'; // 开启平滑吸附动画
    
    const centerX = window.innerWidth / 2;
    const rect = guide.getBoundingClientRect();
    const currentX = rect.left + rect.width / 2;

    // 自动吸附到最近的侧边
    if (currentX < centerX) {
      guide.style.left = '14px';
      // 如果吸附到左边，我们把布局反转一下，让气泡在右边
      guide.style.flexDirection = 'row';
    } else {
      guide.style.left = (window.innerWidth - rect.width - 14) + 'px';
      // 如果吸附到右边，保持原样
      guide.style.flexDirection = 'row';
    }
  };

  // Pointer Events 统一处理鼠标、触控笔和触摸，避免同一次手势触发两套事件。
  guide.addEventListener('pointerdown', onStart);
  guide.addEventListener('pointermove', onMove);
  guide.addEventListener('pointerup', onEnd);
  guide.addEventListener('pointercancel', onEnd);
}

// 确保在页面加载后启动
window.addEventListener('load', setupDraggableGuide);
window.addEventListener("load", setupWorldPetInteractions);
