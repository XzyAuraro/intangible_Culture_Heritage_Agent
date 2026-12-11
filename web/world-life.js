/* Residences, station, character stories and the visible visitor memory book. */
window.PalaceWorldLife = class PalaceWorldLife {
  constructor({ character, apiBase, galleryName, onClose } = {}) {
    this.character = character || ((id) => ({ name: id, portrait: "" }));
    this.apiBase = apiBase || "";
    this.galleryName = galleryName || ((id) => id);
    this.onClose = onClose || (() => {});
    this.root = document.getElementById("worldLifeOverlay");
    this.title = document.getElementById("worldLifeTitle");
    this.subtitle = document.getElementById("worldLifeSubtitle");
    this.eyebrow = document.getElementById("worldLifeEyebrow");
    this.backBtn = document.getElementById("worldLifeBackBtn");
    this.closeBtn = document.getElementById("worldLifeCloseBtn");
    this.views = {
      hub: document.getElementById("worldLifeHubView"),
      story: document.getElementById("worldLifeStoryView"),
      station: document.getElementById("worldLifeStationView"),
      memory: document.getElementById("worldLifeMemoryView"),
    };
    this.data = null;
    this.worldState = null;
    this.story = null;
    this.storyBeat = "";
    this.storyLineIndex = 0;
    this.audioToken = 0;
    this.audioController = null;
    this.bind();
  }

  $(id) {
    return document.getElementById(id);
  }

  bind() {
    this.backBtn.onclick = () => this.openHub();
    this.closeBtn.onclick = () => this.close();
    this.$("hubMemoryBtn").onclick = () => this.openMemory(this.worldState);
    this.$("stationMemoryBtn").onclick = () => this.openMemory(this.worldState);
    this.$("stationStoryBtn").onclick = () => this.startStory("station_letters");
    this.$("worldLifeNextBtn").onclick = () => this.nextStory();
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.root?.classList.contains("active")) {
        event.preventDefault();
        this.close();
      }
    });
  }

  configure(data = {}) {
    this.data = data;
    if (data.hub?.background) this.$("worldLifeBackdrop").src = data.hub.background;
    this.renderResidences(data.residences || []);
  }

  setOverlay(active) {
    this.root?.classList.toggle("active", active);
    this.root?.setAttribute("aria-hidden", String(!active));
    if (active) document.body.dataset.worldLifeOpen = "true";
    else delete document.body.dataset.worldLifeOpen;
  }

  showView(name) {
    Object.entries(this.views).forEach(([id, view]) => {
      if (view) view.hidden = id !== name;
    });
    this.backBtn.hidden = name === "hub";
    this.stopAudio();
  }

  openHub({ worldState = this.worldState } = {}) {
    this.worldState = worldState || this.worldState;
    this.setOverlay(true);
    this.eyebrow.textContent = "留光境 · 故人居所";
    this.title.textContent = this.data?.hub?.title || "故人小院";
    this.subtitle.textContent = this.data?.hub?.subtitle || "这里显示故人的日常生活，与展馆讲解分开。";
    this.updateMemoryCount();
    this.showView("hub");
    window.requestAnimationFrame(() => document.querySelector(".residence-card")?.focus({ preventScroll: true }));
  }

  openStation({ worldState = this.worldState } = {}) {
    this.worldState = worldState || this.worldState;
    this.setOverlay(true);
    this.eyebrow.textContent = "留光境 · 两界驿站";
    this.title.textContent = "留光驿";
    this.subtitle.textContent = "StackChan 的居所，保存故人的来信与今客的参观记录。";
    this.renderLetters();
    this.showView("station");
    window.requestAnimationFrame(() => this.$("stationStoryBtn")?.focus({ preventScroll: true }));
  }

  openMemory(worldState = this.worldState) {
    this.worldState = worldState || {};
    this.setOverlay(true);
    this.eyebrow.textContent = "当前会话 · 可追溯";
    this.title.textContent = "《人间书》";
    this.subtitle.textContent = "记录真实发生的参观、提问与回答，不跨游客共享。";
    this.renderMemory();
    this.showView("memory");
    window.requestAnimationFrame(() => this.$("worldLifeMemoryView")?.focus({ preventScroll: true }));
  }

  renderResidences(residences) {
    const mount = this.$("residenceGrid");
    mount.replaceChildren(...residences.map((residence) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "residence-card";
      button.dataset.tone = residence.tone || "jade";
      const person = this.character(residence.character_id);
      const kicker = document.createElement("span");
      kicker.className = "residence-kicker";
      kicker.textContent = residence.open_condition || "可以拜访";
      const name = document.createElement("strong");
      name.textContent = residence.name;
      const status = document.createElement("p");
      status.textContent = residence.status;
      const summary = document.createElement("small");
      summary.textContent = residence.summary;
      const image = document.createElement("img");
      image.src = person.portrait || "";
      image.alt = person.name || "";
      button.append(kicker, name, status, summary, image);
      button.onclick = () => {
        if (residence.id === "liuguang_yi") this.openStation();
        else this.startStory(residence.story_id);
      };
      return button;
    }));
  }

  startStory(storyId) {
    const story = this.data?.stories?.[storyId];
    if (!story) return;
    this.story = story;
    this.storyBeat = story.start || Object.keys(story.beats)[0];
    this.storyLineIndex = 0;
    this.setOverlay(true);
    this.eyebrow.textContent = `${story.residence} · 人物专属剧情`;
    this.title.textContent = story.title;
    this.subtitle.textContent = "居所中的生活故事，与展馆知识讲解分开发生。";
    this.$("worldLifeStoryPlace").textContent = story.residence;
    this.showView("story");
    this.renderStoryLine();
  }

  currentBeat() {
    return this.story?.beats?.[this.storyBeat];
  }

  renderStoryLine() {
    const beat = this.currentBeat();
    if (!beat) return;
    const lines = beat.lines || [];
    const line = lines[this.storyLineIndex];
    if (!line) {
      this.$("worldLifeNextBtn").hidden = true;
      this.renderStoryChoices(beat.choices || []);
      return;
    }
    const person = this.character(line.character_id);
    this.$("worldLifeAmbient").textContent = beat.ambient || "";
    this.$("worldLifeLine").textContent = line.text || "";
    this.$("worldLifeStorySpeaker").textContent = person.name || line.character_id;
    const portrait = this.$("worldLifeStoryPortrait");
    portrait.src = person.portrait || "";
    portrait.alt = person.name || "";
    this.$("worldLifeStoryProgress").textContent = `${this.storyLineIndex + 1} / ${lines.length}`;
    this.$("worldLifeNextBtn").hidden = false;
    this.$("worldLifeNextBtn").textContent = this.storyLineIndex + 1 < lines.length ? "下一句" : "继续";
    this.$("worldLifeStoryChoices").replaceChildren();
    this.playAudio(line);
  }

  nextStory() {
    const beat = this.currentBeat();
    if (!beat) return;
    if (this.storyLineIndex + 1 < (beat.lines || []).length) {
      this.storyLineIndex += 1;
      this.renderStoryLine();
      return;
    }
    const choices = beat.choices || [];
    if (choices.length) {
      this.$("worldLifeNextBtn").hidden = true;
      this.renderStoryChoices(choices);
      return;
    }
    this.openHub();
  }

  renderStoryChoices(choices) {
    const mount = this.$("worldLifeStoryChoices");
    mount.replaceChildren(...choices.map((choice) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = choice.label;
      button.onclick = () => {
        if (choice.next) {
          this.storyBeat = choice.next;
          this.storyLineIndex = 0;
          this.renderStoryLine();
        }
      };
      return button;
    }));
  }

  async playAudio(line) {
    this.stopAudio();
    if (!line?.text || line.character_id === "visitor") return;
    const token = ++this.audioToken;
    const controller = new AbortController();
    this.audioController = controller;
    try {
      const response = await fetch(`${this.apiBase}/api/world/tts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ turns: [{ speaker_id: line.character_id, text: line.text }] }),
      });
      if (!response.ok || token !== this.audioToken) return;
      const data = await response.json();
      const url = data.turns?.[0]?.audio_url;
      const audio = this.$("worldLifeAudio");
      if (!url || !audio || token !== this.audioToken) return;
      audio.src = new URL(url, this.apiBase).href;
      audio.load();
      const ready = await new Promise((resolve) => {
        if (audio.readyState >= 2) return resolve(true);
        const finish = (value) => {
          clearTimeout(timer);
          audio.removeEventListener("canplay", ready);
          audio.removeEventListener("error", failed);
          resolve(value);
        };
        const ready = () => finish(true);
        const failed = () => finish(false);
        const timer = setTimeout(() => finish(false), 5000);
        audio.addEventListener("canplay", ready, { once: true });
        audio.addEventListener("error", failed, { once: true });
      });
      if (ready && token === this.audioToken) {
        audio.currentTime = 0;
        audio.play().catch(() => {});
      }
    } catch {
      // Text remains usable when voice synthesis is unavailable.
    }
  }

  stopAudio() {
    this.audioToken += 1;
    this.audioController?.abort();
    this.audioController = null;
    const audio = this.$("worldLifeAudio");
    if (!audio) return;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }

  renderLetters() {
    const mount = this.$("stationLetters");
    mount.replaceChildren(...(this.data?.letters || []).map((letter) => {
      const item = document.createElement("article");
      item.className = "station-letter";
      const from = document.createElement("span");
      from.textContent = `来自 ${letter.from}`;
      const title = document.createElement("strong");
      title.textContent = letter.title;
      const text = document.createElement("p");
      text.textContent = letter.text;
      item.append(from, title, text);
      return item;
    }));
  }

  memoryEvents() {
    const allowed = new Set([
      "visitor_question",
      "answer_given",
      "visitor_correction",
      "understanding_need",
    ]);
    return (this.worldState?.memory_events || [])
      .filter((event) => allowed.has(event.type) && event.text)
      .slice(-30)
      .reverse();
  }

  updateMemoryCount() {
    const count = this.memoryEvents().length;
    this.$("hubMemoryCount").textContent = count ? `已保存 ${count} 条真实交流记录` : "还没有记录";
  }

  renderMemory() {
    const mount = this.$("worldLifeMemoryList");
    const entries = this.memoryEvents();
    if (!entries.length) {
      const empty = document.createElement("div");
      empty.className = "memory-empty";
      empty.textContent = "还没有形成《人间书》。进入展馆提出问题后，真实问答会记录在这里。";
      mount.replaceChildren(empty);
      return;
    }
    const labels = {
      visitor_question: "今客曾问",
      answer_given: "实际回答",
      visitor_correction: "今客纠正",
      understanding_need: "理解需求",
    };
    mount.replaceChildren(...entries.map((event) => {
      const item = document.createElement("article");
      item.className = "memory-entry";
      const meta = document.createElement("span");
      meta.textContent = `${this.galleryName(event.gallery_id)} · ${labels[event.type] || event.type}`;
      const body = document.createElement("div");
      const actor = this.character(event.actor_id);
      const speaker = document.createElement("strong");
      speaker.textContent = event.actor_id === "visitor" ? "今客" : actor.name;
      const text = document.createElement("p");
      text.textContent = event.text;
      body.append(speaker, text);
      item.append(meta, body);
      return item;
    }));
  }

  close() {
    this.stopAudio();
    this.setOverlay(false);
    this.onClose();
  }
};
