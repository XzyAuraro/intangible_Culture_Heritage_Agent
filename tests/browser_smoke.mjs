import { spawn } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import net from "node:net";
import { pathToFileURL } from "node:url";
import process from "node:process";

let playwright;
try {
  playwright = await import("playwright");
} catch (error) {
  if (!process.env.PLAYWRIGHT_MODULE_PATH) throw error;
  playwright = await import(pathToFileURL(process.env.PLAYWRIGHT_MODULE_PATH));
}
const { chromium } = playwright;

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

async function waitForServer(url, attempts = 80) {
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    try {
      const response = await fetch(`${url}/api/health`);
      if (response.ok) return;
    } catch {
      // The temporary server may still be starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("Temporary uvicorn server did not become ready");
}

const port = await freePort();
const python = process.env.PYTHON
  || (existsSync(".venv/bin/python") ? ".venv/bin/python" : "python3");
const server = spawn(
  python,
  ["-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", String(port)],
  {
    cwd: process.cwd(),
    env: {
      ...process.env,
      CULTURE_AGENT_DASHSCOPE_API_KEY: "",
      DASHSCOPE_API_KEY: "",
      ENABLE_STACKCHAN_MCP_BRIDGE: "false",
      RATE_LIMIT_PER_MINUTE: "600",
      AI_RATE_LIMIT_PER_MINUTE: "60"
    },
    stdio: ["ignore", "ignore", "pipe"],
  }
);

let serverError = "";
server.stderr.on("data", (chunk) => {
  serverError += chunk.toString();
});

try {
  const baseUrl = `http://127.0.0.1:${port}`;
  await waitForServer(baseUrl);
  const localChrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PLAYWRIGHT_CHROME_PATH
      || (existsSync(localChrome) ? localChrome : undefined),
  });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));

  await page.goto(
    `${baseUrl}/?api=${encodeURIComponent(baseUrl)}&session=browser-test`,
    { waitUntil: "networkidle" }
  );
  await page.evaluate(() => {
    window.__worldSpeechLog = [];
    window.__worldAudioLog = [];
    window.__worldSpeechCancelCount = 0;
    const originalPlay = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function playWithWorldLog() {
      if (this.id === "worldAskAudio") {
        window.__worldAudioLog.push(this.currentSrc || this.src);
        window.setTimeout(() => this.dispatchEvent(new Event("ended")), 0);
        return Promise.resolve();
      }
      return originalPlay.call(this);
    };
    if (!window.speechSynthesis) return;
    window.speechSynthesis.cancel = () => {
      window.__worldSpeechCancelCount += 1;
    };
    window.speechSynthesis.speak = (utterance) => {
      window.__worldSpeechLog.push({
        text: utterance.text,
        lang: utterance.lang,
        pitch: utterance.pitch,
        rate: utterance.rate
      });
      window.setTimeout(() => utterance.onend?.(), 0);
    };
  });
  await page.click("#enterBtn");
  await page.waitForSelector("#mapScreen.active");
  await page.waitForTimeout(1200);
  const pinCount = await page.locator(".map-pin").count();
  if (pinCount === 0) {
    const bodyText = await page.locator("body").innerText();
    throw new Error(
      `Map did not render. Browser errors: ${pageErrors.join(" | ") || "none"}. `
      + `Body: ${bodyText.slice(0, 500)}`
    );
  }
  if (pinCount !== 9) throw new Error(`Expected 9 galleries, got ${pinCount}`);
  const mapBackground = await page.locator("#mapScreen").evaluate(
    (element) => getComputedStyle(element).backgroundImage
  );
  if (!mapBackground.includes("palace-map-generated.webp")) {
    throw new Error(`Original map background was not preserved: ${mapBackground}`);
  }
  const pinCentersInside = await page.evaluate(() => {
    return [...document.querySelectorAll(".map-pin")].every((pin) => {
      const rect = pin.getBoundingClientRect();
      const x = rect.left + rect.width / 2;
      const y = rect.top + rect.height / 2;
      return x >= 28 && x <= window.innerWidth - 28 && y >= 12 && y <= window.innerHeight - 12;
    });
  });
  if (!pinCentersInside) throw new Error("One or more gallery pins are outside the palace map");
  const overlappingPinLabels = await page.evaluate(() => {
    const labels = [...document.querySelectorAll(".pin-label")].map((label) => ({
      text: label.innerText,
      rect: label.getBoundingClientRect()
    }));
    const overlaps = [];
    for (let a = 0; a < labels.length; a += 1) {
      for (let b = a + 1; b < labels.length; b += 1) {
        const ra = labels[a].rect;
        const rb = labels[b].rect;
        const horizontal = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
        const vertical = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (horizontal > 4 && vertical > 4) {
          overlaps.push(`${labels[a].text} / ${labels[b].text}`);
        }
      }
    }
    return overlaps;
  });
  if (overlappingPinLabels.length) {
    throw new Error(`Gallery labels overlap: ${overlappingPinLabels.join(" | ")}`);
  }
  const galleryLabels = await page.locator(".pin-label").allTextContents();
  for (const expected of ["书画馆", "雕塑馆", "青铜器馆"]) {
    if (!galleryLabels.some((label) => label.includes(expected))) {
      throw new Error(`Missing new gallery ${expected}: ${galleryLabels.join(" | ")}`);
    }
  }
  const petBefore = await page.locator("#worldDock").boundingBox();
  if (petBefore.width > 220 || petBefore.height > 110) {
    throw new Error(`World pet still occupies too much space: ${JSON.stringify(petBefore)}`);
  }
  const dragHandle = await page.locator("#worldPetDragHandle").boundingBox();
  await page.mouse.move(
    dragHandle.x + dragHandle.width / 2,
    dragHandle.y + dragHandle.height / 2
  );
  await page.mouse.down();
  await page.mouse.move(
    dragHandle.x + dragHandle.width / 2 - 34,
    dragHandle.y + dragHandle.height / 2 - 22,
    { steps: 5 }
  );
  await page.mouse.up();
  const petAfter = await page.locator("#worldDock").boundingBox();
  if (
    Math.abs(petAfter.x - petBefore.x) < 5
    && Math.abs(petAfter.y - petBefore.y) < 5
  ) {
    throw new Error("World pet did not move after dragging");
  }
  const petPositionStored = await page.evaluate(() => {
    return Boolean(localStorage.getItem("palaceAgentWorldPetPosition"));
  });
  if (!petPositionStored) throw new Error("World pet position was not persisted");
  const petLineBefore = await page.locator("#worldHostLine").innerText();
  await page.click("#worldPetAction");
  const petLineAfter = await page.locator("#worldHostLine").innerText();
  if (petLineAfter === petLineBefore) {
    throw new Error("World pet interaction did not change its reaction");
  }
  const movedHandle = await page.locator("#worldPetDragHandle").boundingBox();
  await page.mouse.move(
    movedHandle.x + movedHandle.width / 2,
    movedHandle.y + movedHandle.height / 2
  );
  await page.mouse.down();
  await page.mouse.move(
    movedHandle.x + movedHandle.width / 2 + 34,
    movedHandle.y + movedHandle.height / 2 + 22,
    { steps: 5 }
  );
  await page.mouse.up();
  await page.click("#worldAskToggle");
  await page.waitForSelector("#worldAskOverlay.active");
  const mapWorldAskStatus = await page.locator("#worldAskStatus").innerText();
  if (!mapWorldAskStatus.includes("宫城总览") || !mapWorldAskStatus.includes("陈设官")) {
    throw new Error("World ask did not identify the map context");
  }
  const worldAskScene = await page.locator(".world-ask-panel").evaluate((element) => ({
    variable: getComputedStyle(element).getPropertyValue("--world-ask-scene-image").trim(),
    rendered: getComputedStyle(element, "::before").backgroundImage
  }));
  if (
    !worldAskScene.variable.includes("/assets/original_view.jpg")
    || !worldAskScene.rendered.includes("/assets/original_view.jpg")
    || worldAskScene.rendered.includes("/web/assets/")
  ) {
    throw new Error(`World ask background is missing: ${JSON.stringify(worldAskScene)}`);
  }
  await page.evaluate(() => {
    window.__worldAssistantTextChanges = 0;
    const history = document.querySelector("#worldAskHistory");
    const observer = new MutationObserver(() => {
      const reply = history.querySelector(".world-ask-message:not(.user) p");
      if (reply?.textContent) window.__worldAssistantTextChanges += 1;
    });
    observer.observe(history, { subtree: true, childList: true, characterData: true });
  });
  await page.fill("#worldAskInput", "乾隆，你怎么看这座宫城？");
  await page.click("#worldAskSendBtn");
  await page.waitForFunction(() => {
    return document.querySelector("#worldAskHistory")?.innerText.includes("乾隆皇帝");
  });
  if ((await page.locator("#worldAskHistory").innerText()).includes("唐英")) {
    throw new Error("Map conversation was still routed to the ceramics guide");
  }
  if (await page.evaluate(() => window.__worldAssistantTextChanges) < 2) {
    throw new Error("World reply did not render incrementally");
  }
  await page.waitForFunction(() => window.__worldAudioLog?.length > 0);
  const spokenWorldReply = await page.evaluate(() => window.__worldAudioLog.at(-1) || "");
  if (!spokenWorldReply.includes("/static/response_")) {
    throw new Error(`World reply did not use the narration TTS audio: ${spokenWorldReply}`);
  }
  await page.fill("#worldAskInput", "这里都有谁？");
  await page.click("#worldAskSendBtn");
  await page.waitForFunction(() => {
    return document.querySelector("#worldAskHistory")?.innerText.includes("陈设官");
  });
  const identityConversation = await page.locator("#worldAskHistory").innerText();
  if (!identityConversation.includes("这里都有谁？") || identityConversation.length < 80) {
    throw new Error(`World conversation did not produce a contextual reply: ${identityConversation}`);
  }
  const worldAskContrast = await page.evaluate(() => {
    const read = (selector) => {
      const element = document.querySelector(selector);
      if (!element) return { selector, missing: true };
      const style = getComputedStyle(element);
      return {
        selector,
        color: style.color,
        background: style.backgroundColor,
        backgroundImage: style.backgroundImage
      };
    };
    return {
      title: read("#worldAskTitle"),
      eyebrow: read(".world-ask-panel .story-header .eyebrow"),
      description: read(".world-ask-panel .story-header p"),
      status: read("#worldAskStatus"),
      reply: read(".world-ask-message:not(.user) p"),
      replySpeaker: read(".world-ask-message:not(.user) strong")
    };
  });
  if (
    worldAskContrast.title.color !== "rgb(107, 15, 20)"
    || worldAskContrast.eyebrow.color !== "rgb(91, 50, 31)"
    || worldAskContrast.description.color !== "rgb(75, 48, 34)"
    || worldAskContrast.status.color !== "rgb(75, 48, 34)"
    || worldAskContrast.reply.color !== "rgb(42, 20, 8)"
    || worldAskContrast.replySpeaker.color !== "rgb(107, 15, 20)"
  ) {
    throw new Error(`World ask dialog contrast regressed: ${JSON.stringify(worldAskContrast)}`);
  }
  await page.click("#worldAskCloseBtn");
  await page.waitForSelector("#worldAskOverlay", { state: "hidden" });
  await page.click("#worldAskToggle");
  await page.waitForSelector("#worldAskOverlay.active");
  if (await page.locator("#worldAskHistory > *").count()) {
    throw new Error("World ask history was not cleared when the dialog reopened");
  }
  await page.click("#worldAskCloseBtn");
  await page.waitForSelector("#worldAskOverlay", { state: "hidden" });
  await page.click('[data-route-theme="craft"]');
  const craftRoutePointCount = await page.locator("#routeLayer .route-path:not(.glow)").first()
    .getAttribute("points")
    .then((points) => points.trim().split(/\s+/).length);
  if (craftRoutePointCount < 4) {
    throw new Error(`Craft route was not redrawn: ${craftRoutePointCount} points`);
  }
  await page.click("#itineraryBtn");
  await page.waitForSelector("#itineraryOverlay.active");
  await page.click('[data-itinerary-theme="craft"]');
  if (await page.locator("#itineraryRoute li").count() !== 5) {
    throw new Error("Craft itinerary did not render five stops");
  }
  await page.click("#itineraryCloseBtn");
  await page.waitForSelector("#itineraryOverlay", { state: "hidden" });
  await page.locator(".map-pin").first().click();
  await page.waitForSelector("#galleryScreen.active");
  await page.waitForTimeout(1100);
  if (await page.locator("#nftOverlay.active").count()) {
    const firstCard = await page.evaluate(() => ({
      title: document.querySelector("#nftTitle").innerText,
      excerpt: document.querySelector("#nftExcerpt").innerText,
      edition: document.querySelector("#nftEdition").innerText
    }));
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.click("#saveNfBtn"),
    ]);
    if (!download.suggestedFilename().endsWith(".png")) {
      throw new Error(`Unexpected card download: ${download.suggestedFilename()}`);
    }
    await page.click("#nftCloseBtn");
    await page.waitForSelector("#nftOverlay", { state: "hidden" });
    await page.click("#galleryBackMapBtn");
    await page.locator(".map-pin").first().click();
    await page.waitForSelector("#nftOverlay.active");
    const secondCard = await page.evaluate(() => ({
      title: document.querySelector("#nftTitle").innerText,
      excerpt: document.querySelector("#nftExcerpt").innerText,
      edition: document.querySelector("#nftEdition").innerText
    }));
    if (firstCard.edition === secondCard.edition) {
      throw new Error(`Card edition did not change: ${firstCard.edition}`);
    }
    if (firstCard.title === secondCard.title && firstCard.excerpt === secondCard.excerpt) {
      throw new Error(`Card content did not change: ${JSON.stringify(firstCard)}`);
    }
    await page.click("#nftCloseBtn");
    await page.waitForSelector("#nftOverlay", { state: "hidden" });
  }
  await page.click("#galleryBackMapBtn");
  await page.locator(".map-pin").filter({ hasText: "书画馆" }).click();
  await page.waitForSelector("#galleryScreen.active");
  await page.waitForSelector("#nftOverlay.active");
  if (await page.locator("#nftOverlay.active").count()) {
    await page.waitForFunction(() => {
      const image = document.querySelector("#nftImg");
      return image && !image.hidden && image.complete && image.naturalWidth > 0;
    });
    const cardImage = await page.locator("#nftImg").evaluate((image) => ({
      src: image.getAttribute("src"),
      width: image.naturalWidth,
      height: image.naturalHeight
    }));
    if (!cardImage.src.includes("assets/artifacts/") || cardImage.width === 0) {
      throw new Error(`Artifact card image did not load: ${JSON.stringify(cardImage)}`);
    }
    await page.keyboard.press("Escape");
    await page.waitForSelector("#nftOverlay", { state: "hidden" });
  }
  if (await page.locator(".artifact-visual.generative-visual").count() !== 3) {
    throw new Error("New calligraphy gallery did not render all synthetic visuals");
  }
  await page.waitForFunction(() => {
    const images = [...document.querySelectorAll(".artifact-visual.has-artifact-image .artifact-image")];
    return images.length === 3 && images.every((image) => image.complete && image.naturalWidth > 0);
  });
  const artifactImages = await page.locator(
    ".artifact-visual.has-artifact-image .artifact-image"
  ).evaluateAll((elements) => elements.map((image) => ({
    src: image.getAttribute("src"),
    width: image.naturalWidth,
    height: image.naturalHeight
  })));
  if (
    new Set(artifactImages.map((image) => image.src)).size !== 3
    || artifactImages.some((image) => image.width === 0 || !image.src.includes("assets/artifacts/"))
  ) {
    throw new Error(`New gallery artifact images are not loaded: ${JSON.stringify(artifactImages)}`);
  }
  const galleryHeroImage = await page.locator(".gallery-hero").evaluate(
    (element) => getComputedStyle(element).backgroundImage
  );
  if (!galleryHeroImage.includes("calligraphy-hall.jpg")) {
    throw new Error(`Calligraphy gallery image not applied: ${galleryHeroImage}`);
  }
  await page.locator(".artifact-tile").first().click();
  await page.waitForSelector("#detailScreen.active");
  if (await page.locator("#detailVisual.generative-visual").count() !== 1) {
    throw new Error("New calligraphy artifact detail did not use its synthetic visual");
  }
  if (await page.locator("#evidenceHotspots .evidence-hotspot").count() === 0) {
    throw new Error("Evidence Lens did not create observation hotspots");
  }
  const visibleEvidence = await page.locator("#evidenceReadout").innerText();
  await page.click('[data-evidence-layer="documented"]');
  const documentedEvidence = await page.locator("#evidenceReadout").innerText();
  if (visibleEvidence === documentedEvidence) {
    throw new Error("Evidence Lens layer switch did not change the evidence readout");
  }
  await page.click("#detailSceneBtn");
  await page.waitForSelector("#guideWidget.triple");
  await page.evaluate(() => cancelActiveRequest());
  await page.waitForSelector("#detailSource a");
  await page.evaluate(() => {
    document.querySelector("#detailPlayBtn").hidden = false;
    document.querySelector("#detailAudioLink").hidden = false;
  });
  const playbackHitTest = {};
  for (const id of ["detailAudio", "detailPlayBtn", "detailAudioLink"]) {
    await page.locator(`#${id}`).scrollIntoViewIfNeeded();
    playbackHitTest[id] = await page.evaluate((selector) => {
      const element = document.querySelector(selector);
      const rect = element.getBoundingClientRect();
      const hit = document.elementFromPoint(
        rect.left + rect.width / 2,
        rect.top + rect.height / 2
      );
      return {
        element: `${hit?.tagName || "none"}#${hit?.id || ""}.${hit?.className || ""}`,
        allowed: hit === element || Boolean(hit?.closest(".audio-player-row"))
      };
    }, `#${id}`);
  }
  if (
    !playbackHitTest.detailAudio.allowed
    || !playbackHitTest.detailPlayBtn.allowed
    || !playbackHitTest.detailAudioLink.allowed
  ) {
    throw new Error(`Audio controls are covered: ${JSON.stringify(playbackHitTest)}`);
  }
  const audioFile = readdirSync("static_audio")
    .filter((name) => name.endsWith(".mp3"))
    .sort()
    .at(-1);
  if (audioFile) {
    await page.evaluate((source) => {
      const audio = document.querySelector("#detailAudio");
      const button = document.querySelector("#detailPlayBtn");
      const link = document.querySelector("#detailAudioLink");
      audio.src = source;
      audio.load();
      button.hidden = false;
      link.hidden = false;
      link.href = source;
    }, `/static/${audioFile}`);
    await page.click("#detailPlayBtn");
    await page.waitForTimeout(500);
    const playbackState = await page.evaluate(() => {
      const audio = document.querySelector("#detailAudio");
      return {
        error: audio.error?.code || null,
        paused: audio.paused,
        currentTime: audio.currentTime,
        currentSrc: audio.currentSrc,
        networkState: audio.networkState,
        readyState: audio.readyState
      };
    });
    if (playbackState.error !== null || playbackState.paused) {
      const sourceInfo = await page.evaluate(async (source) => {
        const response = await fetch(source);
        const bytes = new Uint8Array(await response.arrayBuffer());
        return {
          status: response.status,
          type: response.headers.get("content-type"),
          length: bytes.byteLength,
          prefix: Array.from(bytes.slice(0, 12))
        };
      }, `/static/${audioFile}`);
      throw new Error(
        `Audio playback failed: ${JSON.stringify(playbackState)} `
        + `source=${JSON.stringify(sourceInfo)}`
      );
    }
    await page.evaluate(() => cancelActiveRequest());
    const stoppedAudio = await page.evaluate(() => {
      const audio = document.querySelector("#detailAudio");
      return {
        paused: audio.paused,
        hasSource: Boolean(audio.getAttribute("src"))
      };
    });
    if (!stoppedAudio.paused || stoppedAudio.hasSource) {
      throw new Error(`Interrupted audio was not cleared: ${JSON.stringify(stoppedAudio)}`);
    }
  }
  await page.click("#detailBackMapBtn");
  await page.evaluate(async () => resetWorldState());
  await page.locator(".map-pin").filter({ hasText: "陶瓷馆" }).click();
  await page.waitForSelector("#galleryScreen.active");
  await page.waitForSelector("#nftOverlay.active");
  await page.keyboard.press("Escape");
  await page.waitForSelector("#nftOverlay", { state: "hidden" });
  if (!await page.locator("#storyStartBtn").isVisible()) {
    throw new Error("Ceramics story entry is not visible");
  }
  await page.click("#storyStartBtn");
  await page.waitForSelector("#storyOverlay.active");
  if (await page.locator("#nftOverlay.active").count()) {
    throw new Error("Exploration card blocked the living-world story");
  }
  await page.waitForFunction(() => {
    return [...document.querySelectorAll("#storyActors img")].some(
      (image) => image.complete && image.naturalWidth > 0 && image.src.includes("qianlong-front.webp")
    );
  });
  if (await page.locator("#storyChoices .story-choice").count() < 2) {
    throw new Error("Ceramics story did not render user choices");
  }
  await page.locator("#storyChoices .story-choice").first().click();
  await page.waitForFunction(() => {
    return document.querySelector("#storyDialogue")?.innerText.includes("来者是客");
  });
  const storyWorld = await page.evaluate(async () => {
    const url = new URL(window.location.href);
    const api = url.searchParams.get("api") || window.location.origin;
    const session = localStorage.getItem("palaceAgentSessionId");
    const response = await fetch(`${api}/api/world/state?session_id=${encodeURIComponent(session)}`);
    return response.json();
  });
  if (storyWorld.scene_id !== "ceramics-chapter" || !storyWorld.story_beat) {
    throw new Error(`World state was not persisted: ${JSON.stringify(storyWorld)}`);
  }
  await page.click("#storyAskBtn");
  await page.waitForSelector("#storyOverlay", { state: "hidden" });
  await page.click("#galleryBackMapBtn");
  await page.click("#worldAskToggle");
  await page.waitForSelector("#worldAskOverlay.active");
  if (!(await page.locator("#worldAskStatus").innerText()).includes("宫城总览")) {
    throw new Error("Map conversation inherited the previous ceramics gallery");
  }
  await page.click("#worldAskCloseBtn");
  await page.waitForSelector("#worldAskOverlay", { state: "hidden" });
  await page.locator(".map-pin").filter({ hasText: "钟表馆" }).click();
  await page.waitForSelector("#galleryScreen.active");
  await page.waitForTimeout(1100);
  if (await page.locator("#nftOverlay.active").count()) {
    await page.keyboard.press("Escape");
    await page.waitForSelector("#nftOverlay", { state: "hidden" });
  }
  if (!await page.locator("#storyStartBtn").isVisible()) {
    throw new Error("Clock gallery story entry is not visible");
  }
  await page.click("#storyStartBtn");
  await page.waitForSelector("#storyOverlay.active");
  if (!(await page.locator("#storyTitle").innerText()).includes("机械里的时间")) {
    throw new Error("Clock gallery did not open its own chapter");
  }
  const clockActors = await page.locator("#storyActors img").evaluateAll((images) => (
    images.map((image) => image.getAttribute("src"))
  ));
  if (
    !clockActors.some((source) => source?.includes("qianlong-front.webp"))
    || !clockActors.some((source) => source?.includes("clockmaker.svg"))
  ) {
    throw new Error(`Clock chapter actors are incomplete: ${JSON.stringify(clockActors)}`);
  }
  await page.locator("#storyChoices .story-choice").first().click();
  await page.waitForFunction(() => {
    return document.querySelector("#storyDialogue")?.innerText.includes("钟表可以报时");
  });
  const chapterProgress = await page.evaluate(async () => {
    const url = new URL(window.location.href);
    const api = url.searchParams.get("api") || window.location.origin;
    const session = localStorage.getItem("palaceAgentSessionId");
    const response = await fetch(`${api}/api/world/state?session_id=${encodeURIComponent(session)}`);
    return response.json();
  });
  if (chapterProgress.story_progress?.["clocks-chapter"] !== "briefing") {
    throw new Error(`Clock chapter progress was not persisted: ${JSON.stringify(chapterProgress)}`);
  }
  await page.click("#storyCloseBtn");
  await page.waitForSelector("#storyOverlay", { state: "hidden" });
  if (audioFile) {
    const duplicateGuard = await page.evaluate(async (source) => {
      const audio = document.querySelector("#galleryAudio");
      audio.src = source;
      audio.load();
      applyStackchanState({
        active: true,
        event_id: "stackchan-duplicate-guard",
        gallery_id: "ceramics",
        artifact_id: "qing_imperial_porcelain",
        target_view: "gallery",
        text: "设备讲解已提交。"
      });
      return {
        paused: audio.paused,
        hasSource: Boolean(audio.getAttribute("src"))
      };
    }, `/static/${audioFile}`);
    if (!duplicateGuard.paused || duplicateGuard.hasSource) {
      throw new Error(`StackChan did not yield duplicate web playback: ${JSON.stringify(duplicateGuard)}`);
    }
  }
  await page.click("#galleryBackMapBtn");
  await page.click("#mapDeviceBtn");
  await page.waitForSelector("#deviceScreen.active");

  const pairingText = await page.locator("#sessionPairingText").innerText();
  if (!pairingText.includes("browser-test") || !pairingText.includes("public-demo")) {
    throw new Error(`Unexpected pairing text: ${pairingText}`);
  }
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth
  );
  if (overflow > 1) throw new Error(`Mobile horizontal overflow: ${overflow}px`);
  if (pageErrors.length) throw new Error(`Browser errors: ${pageErrors.join(" | ")}`);

  const desktopPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const desktopErrors = [];
  desktopPage.on("pageerror", (error) => desktopErrors.push(error.message));
  await desktopPage.goto(
    `${baseUrl}/?api=${encodeURIComponent(baseUrl)}&session=browser-desktop`,
    { waitUntil: "networkidle" }
  );
  await desktopPage.click("#enterBtn");
  await desktopPage.waitForSelector("#mapScreen.active");
  const desktopOverlaps = await desktopPage.evaluate(() => {
    const labels = [...document.querySelectorAll(".pin-label")].map((label) => ({
      text: label.innerText,
      rect: label.getBoundingClientRect()
    }));
    const overlaps = [];
    for (let a = 0; a < labels.length; a += 1) {
      for (let b = a + 1; b < labels.length; b += 1) {
        const ra = labels[a].rect;
        const rb = labels[b].rect;
        const horizontal = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
        const vertical = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (horizontal > 4 && vertical > 4) {
          overlaps.push(`${labels[a].text} / ${labels[b].text}`);
        }
      }
    }
    return overlaps;
  });
  if (desktopOverlaps.length || desktopErrors.length) {
    throw new Error(
      `Desktop map regression: overlaps=${desktopOverlaps.join(" | ") || "none"} `
      + `errors=${desktopErrors.join(" | ") || "none"}`
    );
  }

  await browser.close();
  console.log("Browser smoke passed: navigation, session pairing, audio playback, mobile layout");
} catch (error) {
  if (serverError) console.error(serverError);
  throw error;
} finally {
  server.kill("SIGTERM");
}
