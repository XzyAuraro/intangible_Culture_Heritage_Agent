/* A cancellable, data-driven transition between the palace and Liu Guang Realm. */
window.PalaceWorldIntro = class PalaceWorldIntro {
  constructor({ onEnter, onExit, character, onOpen, onLine, onStop, onVisitorReply } = {}) {
    this.onEnter = onEnter || (() => {});
    this.onExit = onExit || (() => {});
    this.character = character;
    this.onOpen = onOpen || (() => {});
    this.onLine = onLine || (() => {});
    this.onStop = onStop || (() => {});
    this.onVisitorReply = onVisitorReply || (() => {});
    this.visitorAnswers = new Map();
    this.lineIndex = 0;
    this.meeting = false;
    this.root = document.getElementById("worldIntroOverlay");
    this.arrival = document.getElementById("wiArrival");
    this.transition = document.getElementById("wiTransition");
    this.welcome = document.getElementById("wiWelcome");
    this.ending = document.getElementById("wiEnding");
    this.phase = "arrival";
    this.serial = 0;
    this.returning = false;
    this.dataReady = false;
    this.dataError = false;
    this.catalogReady = false;
    this.dataWaiters = [];
    this.data = null;
    this.replies = new window.PalaceVisitorReplies({
      root: this.$("wiVisitorReplies"),
      onReply: async (text, prompt) => {
        const serial = this.serial, index = this.lineIndex;
        await this.onVisitorReply(text, prompt);
        if (this.serial !== serial || this.lineIndex !== index || !this.isOpen()) return;
        this.visitorAnswers.set(index, text);
        this.renderLine();
      },
      onSkip: () => this.nextLine(),
      onChange: () => this.positionTail(),
    });
    this.renderParticles();
    this.bind();
    this.layoutObserver = new ResizeObserver(() => this.positionTail());
    this.layoutObserver.observe(this.welcome);
    this.setPhase("arrival");
  }

  $(id) {
    return document.getElementById(id);
  }

  bind() {
    this.$("wiBeginBtn").onclick = () => this.beginTransition();
    this.$("wiArrivalSkipBtn").onclick = () => this.close({ enter: true });
    this.$("wiSkipBtn").onclick = () => this.close({ enter: true });
    this.$("wiEnterBtn").onclick = () => this.close({ enter: true });
    this.$("wiNextBtn").onclick = () => this.nextLine();
    this.$("wiPrevBtn").onclick = () => this.previousLine();
    this.$("wiReturnBtn").onclick = () => this.close({ enter: true, replayReturn: true });
    this.$("wiEndingCloseBtn").onclick = () => this.close({ enter: false });
    this.$("wiEndingReturnBtn").onclick = () => this.close({ enter: true, replayReturn: true });
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !this.isOpen()) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      this.close({ enter: true });
    });
  }

  isOpen() {
    return this.root?.classList.contains("active");
  }

  configure(data = {}) {
    this.data = data;
    const transition = data.transition || {};
    const opening = data.opening || {};
    this.setText("wiTitle", data.title);
    this.setText("wiTagline", data.tagline);
    this.setText("wiLead", data.lead);
    this.setText("wiTransitionLabel", transition.label);
    this.setText("wiTransitionText", transition.loading_text);
    this.setText("wiSpeakerName", opening.speaker);
    // Large backdrop images are requested only when the visitor opens the
    // introduction, keeping the first connection focused on the gate image.
    this.renderRules(data.rules || []);
    const ending = data.ending || {};
    this.setText("wiEndingTitle", ending.title);
    this.renderDialogue("wiEndingDialogue", ending.lines || []);
    const lead = this.$("gateLead");
    if (lead && data.lead) lead.textContent = data.lead;
  }

  setText(id, text) {
    const element = this.$(id);
    if (element && text) element.textContent = text;
  }

  setImage(id, source) {
    const image = this.$(id);
    if (!image || !source) return;
    if (window.innerWidth <= 760 && source.endsWith("-fast.webp")) {
      source = source.replace("-fast.webp", "-mobile.webp");
    }
    if (image.getAttribute("src") !== source) image.src = source;
  }

  renderRules(rules) {
    const mount = this.$("wiRules");
    if (!mount || !rules.length) return;
    mount.replaceChildren(...rules.map((rule) => {
      const item = document.createElement("div");
      item.className = "wi-rule";
      const title = document.createElement("strong");
      title.textContent = rule.title || "";
      const text = document.createElement("span");
      text.textContent = rule.text || "";
      item.append(title, text);
      return item;
    }));
  }

  renderDialogue(id, lines) {
    const mount = this.$(id);
    if (!mount || !lines.length) return;
    mount.replaceChildren(...lines.map((line) => {
      const text = document.createElement("p");
      text.textContent = line;
      return text;
    }));
  }

  lines() {
    return this.meeting ? this.data?.encounter?.lines || []
      : (this.data?.opening?.lines || []).map((text) => ({ character_id: "stackchan", text }));
  }

  renderLine(device = false) {
    clearTimeout(this.deviceTimer);
    const lines = this.lines();
    let line = lines[this.lineIndex];
    if (!line) return;
    const deviceLine = device && this.deviceLines?.[this.deviceIndex];
    if (deviceLine) line = { ...line, text: deviceLine.text, visitor_prompt: null };
    if (this.meeting && this.visitorAnswers.has(this.lineIndex) && line.visitor_prompt) {
      line = { ...line, text: line.visitor_prompt.acknowledgement, visitor_prompt: null };
    }
    this.root.dataset.encounter = String(this.meeting);
    const person = this.character(line.character_id);
    this.setText("wiSpeakerName", person.name);
    this.setText("wiDialogue", line.text);
    this.setText("wiLineProgress", `${this.lineIndex + 1} / ${lines.length}`);
    this.$("wiAmbient").textContent = this.meeting ? this.data.encounter.ambient : "";
    const cast = this.meeting ? this.data.encounter.cast : [{ id: "stackchan", activity: "与你同行" }];
    this.$("wiCast").replaceChildren(...cast.map((actor) => {
      const item = document.createElement("figure");
      item.className = "wi-character";
      item.dataset.character = actor.id;
      item.classList.toggle("speaking", actor.id === line.character_id);
      const definition = this.character(actor.id);
      const image = document.createElement("img");
      image.src = definition.portrait;
      image.alt = definition.name;
      const caption = document.createElement("figcaption");
      const name = document.createElement("strong");
      name.textContent = actor.name || definition.name;
      const activity = document.createElement("span");
      activity.textContent = actor.activity;
      caption.append(name, activity);
      item.append(image, caption);
      return item;
    }));
    const finished = this.meeting && this.lineIndex === lines.length - 1;
    this.$("wiNextBtn").hidden = finished;
    this.$("wiEnterBtn").hidden = !finished;
    this.$("wiPrevBtn").disabled = !this.meeting && this.lineIndex === 0;
    this.$("wiNextBtn").textContent = !this.meeting && this.lineIndex === lines.length - 1 ? "去打个招呼 →" : "继续 →";
    if (!device) this.onLine(line);
    this.replies.show(line);
    if (this.replies.prompt) this.$("wiNextBtn").textContent = "先听下去 →";
    this.positionTail();
    requestAnimationFrame(() => this.$(finished ? "wiEnterBtn" : "wiNextBtn").focus({ preventScroll: true }));
  }

  positionTail() {
    const actor = this.$("wiCast").querySelector(".speaking");
    if (!actor || this.phase !== "welcome") return;
    const rect = actor.getBoundingClientRect();
    const bubble = this.$("wiSpeech").getBoundingClientRect();
    const x = Math.max(24, Math.min(bubble.width - 36, rect.left + rect.width / 2 - bubble.left - 10));
    this.$("wiSpeech").style.setProperty("--speech-tail-x", `${x}px`);
  }

  nextLine() {
    if (this.deviceLines?.[this.deviceIndex + 1]) {
      this.deviceIndex++;
      this.renderDeviceLine();
      return;
    }
    if (this.lineIndex + 1 < this.lines().length) this.lineIndex += 1;
    else if (!this.meeting) {
      this.meeting = true;
      this.lineIndex = 0;
      this.setImage("wiRealmImage", this.data.encounter.background);
    }
    this.renderLine();
  }

  previousLine() {
    if (this.deviceLines) {
      if (this.deviceIndex > 0) this.deviceIndex--;
      this.renderDeviceLine();
      return;
    }
    if (this.lineIndex > 0) this.lineIndex -= 1;
    else if (this.meeting) {
      this.meeting = false;
      this.lineIndex = this.lines().length - 1;
      this.setImage("wiRealmImage", this.data.transition.realm_image);
    }
    this.renderLine();
  }

  renderParticles() {
    const mount = this.$("wiParticles");
    if (!mount) return;
    const particles = [];
    for (let index = 0; index < 28; index += 1) {
      const dot = document.createElement("span");
      const x = (index * 37 + 11) % 97;
      const y = (index * 23 + 17) % 78 + 8;
      dot.style.setProperty("--x", `${x}%`);
      dot.style.setProperty("--y", `${y}%`);
      dot.style.setProperty("--size", `${1 + (index % 4)}px`);
      dot.style.setProperty("--duration", `${5.8 + (index % 7) * .7}s`);
      dot.style.setProperty("--delay", `${(index % 11) * -.53}s`);
      dot.style.setProperty("--drift", `${-20 + (index % 9) * 5}px`);
      particles.push(dot);
    }
    mount.replaceChildren(...particles);
  }

  setPhase(phase) {
    this.phase = phase;
    if (this.root) this.root.dataset.phase = phase;
    if (this.arrival) this.arrival.hidden = phase !== "arrival";
    if (this.transition) this.transition.hidden = phase !== "transition";
    if (this.welcome) this.welcome.hidden = phase !== "welcome";
    if (this.ending) this.ending.hidden = phase !== "ending";
  }

  receiveDevice(state) {
    if (this.deviceEvent !== state.event_id) {
      this.deviceEvent = state.event_id;
      this.open({ device: true });
      this.deviceLines = state.turns;
      this.deviceIndex = 0;
      this.deviceEncounter = state.scene_action !== 'opening';
      this.meeting = this.deviceEncounter;
      if (!this.meeting) this.beginTransition();
      else {
        this.setImage("wiRealmImage", this.data.encounter.background);
        this.setPhase("welcome");
        this.renderDeviceLine();
      }
    }
    const ack = state.playback_ack;
    if (!this.deviceLines || !ack || ack.status === 'submitted') return;
    const index = this.deviceLines.findIndex(t => t.delivery_id === ack.line_id);
    if (index < 0 || this.deviceAck === ack.line_id + ack.status) return;
    this.deviceAck = ack.line_id + ack.status;
    clearTimeout(this.deviceTimer);
    this.deviceIndex = index;
    if (this.phase === 'welcome') this.renderDeviceLine();
  }

  renderDeviceLine() {
    const line = this.deviceLines[this.deviceIndex];
    const meeting = line.intro_encounter ?? this.deviceEncounter;
    if (this.meeting !== meeting) {
      this.meeting = meeting;
      this.setImage("wiRealmImage", meeting ? this.data.encounter.background : this.data.transition.realm_image);
    }
    this.lineIndex = line.intro_index;
    if (line.acknowledgement) this.visitorAnswers.set(this.lineIndex, true);
    this.renderLine(true);
    if (!this.deviceAck && this.deviceIndex + 1 < this.deviceLines.length) {
      this.deviceTimer = setTimeout(() => {
        this.deviceIndex++;
        this.renderDeviceLine();
      }, Math.max(1600, line.text.length * 210));
    }
  }

  stopDevice() {
    clearTimeout(this.deviceTimer);
    this.deviceLines = null;
    this.deviceAck = null;
  }

  open({ returning = false, device = false } = {}) {
    this.stopDevice();
    if (!device) this.onOpen();
    this.onStop();
    this.replies.clear();
    this.visitorAnswers.clear();
    this.serial += 1;
    this.returning = returning;
    this.meeting = false;
    this.lineIndex = 0;
    this.root.dataset.encounter = "false";
    this.setImage("wiPalaceImage", this.data?.transition?.palace_image);
    this.setPhase("arrival");
    this.root.classList.add("active");
    this.root.setAttribute("aria-hidden", "false");
    document.body.dataset.introOpen = "true";
    this.dataReady = this.catalogReady;
    this.dataError = false;
    window.requestAnimationFrame(() => this.$("wiBeginBtn")?.focus({ preventScroll: true }));
  }

  beginTransition() {
    if (this.phase === "transition") return;
    const token = ++this.serial;
    const transition = this.data?.transition || {};
    const duration = Math.max(1800, Number(transition.duration_ms) || 2800);
    const started = performance.now();
    this.setImage("wiRealmImage", transition.realm_image);
    this.setImage("wiPassageImage", transition.passage_image);
    this.setPhase("transition");
    this.setText("wiTransitionText", transition.loading_text);
    const loadingBar = this.$("wiLoadingBar");
    loadingBar.style.transition = "none";
    loadingBar.style.width = "0";
    void loadingBar.offsetWidth;
    loadingBar.style.transition = `width ${duration}ms cubic-bezier(.2,.72,.2,1)`;
    loadingBar.style.width = "100%";
    Promise.all([
      this.waitForData(7000),
      new Promise((resolve) => window.setTimeout(resolve, duration)),
    ]).then(() => {
      if (token !== this.serial || this.phase !== "transition") return;
      if (this.dataError) {
        this.$("wiTransitionText").textContent = "宫门已经打开，资料仍在路上。你可以先进入地图，稍后重新加载。";
      }
      const elapsed = Math.round(performance.now() - started);
      this.root.dataset.loadingDuration = String(elapsed);
      this.setPhase("welcome");
      if (this.deviceLines) this.renderDeviceLine();
      else this.renderLine();
    });
  }

  waitForData(timeoutMs) {
    if (this.dataReady) return Promise.resolve();
    return new Promise((resolve) => {
      let finished = false;
      const finish = () => {
        if (finished) return;
        finished = true;
        window.clearTimeout(timer);
        resolve();
      };
      const timer = window.setTimeout(finish, timeoutMs);
      this.dataWaiters.push(finish);
    });
  }

  setDataReady({ error = false } = {}) {
    this.catalogReady = true;
    this.dataReady = true;
    this.dataError = error;
    const waiters = this.dataWaiters.splice(0);
    waiters.forEach((finish) => finish());
  }

  showEnding() {
    this.onStop();
    this.replies.clear();
    this.root.dataset.encounter = "false";
    this.setImage("wiRealmImage", this.data?.transition?.realm_image);
    this.serial += 1;
    this.setPhase("ending");
    this.root.classList.add("active");
    this.root.setAttribute("aria-hidden", "false");
    document.body.dataset.introOpen = "true";
    window.requestAnimationFrame(() => this.$("wiEndingCloseBtn")?.focus({ preventScroll: true }));
  }

  dismiss() {
    this.stopDevice();
    this.onStop();
    this.replies.clear();
    this.serial += 1;
    if (!this.root) return;
    this.root.classList.remove("active");
    this.root.setAttribute("aria-hidden", "true");
    delete document.body.dataset.introOpen;
  }

  close({ enter = false, replayReturn = false } = {}) {
    this.stopDevice();
    this.onStop();
    this.replies.clear();
    this.serial += 1;
    if (!this.root) return;
    this.root.classList.remove("active");
    this.root.setAttribute("aria-hidden", "true");
    delete document.body.dataset.introOpen;
    if (enter) {
      this.onEnter({
        returning: replayReturn ? false : this.returning,
      });
    } else {
      this.onExit();
    }
  }

  skip() {
    if (this.phase === "ending") this.close({ enter: false });
    else this.close({ enter: true, replayReturn: true });
  }
};
