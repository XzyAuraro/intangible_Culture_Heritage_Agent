/* A cancellable, data-driven transition between the palace and Liu Guang Realm. */
window.PalaceWorldIntro = class PalaceWorldIntro {
  constructor({ onEnter, onExit } = {}) {
    this.onEnter = onEnter || (() => {});
    this.onExit = onExit || (() => {});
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
    this.renderParticles();
    this.bind();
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
    this.$("wiReturnBtn").onclick = () => this.close({ enter: true, replayReturn: true });
    this.$("wiEndingCloseBtn").onclick = () => this.close({ enter: false });
    this.$("wiEndingReturnBtn").onclick = () => this.close({ enter: true, replayReturn: true });
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !this.isOpen()) return;
      event.preventDefault();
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
    this.setText("wiSpeakerRole", opening.speaker_role);
    this.setText("wiSpeakerName", opening.speaker);
    this.setImage("wiPalaceImage", transition.palace_image);
    this.setImage("wiRealmImage", transition.realm_image);
    this.setImage("wiPassageImage", transition.passage_image);
    this.renderRules(data.rules || []);
    this.renderDialogue("wiDialogue", opening.lines || []);
    this.renderPlaces(data.places || []);
    const quest = data.main_quest || {};
    this.setText("wiQuestTitle", quest.title);
    this.setText("wiQuestSummary", quest.summary);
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

  renderPlaces(places) {
    const mount = this.$("wiPlaces");
    if (!mount || !places.length) return;
    mount.replaceChildren(...places.map((place) => {
      const item = document.createElement("div");
      item.className = "wi-place";
      item.dataset.tone = place.tone || "jade";
      const name = document.createElement("strong");
      name.textContent = place.name || "";
      const status = document.createElement("span");
      status.textContent = place.status || "";
      item.append(name, status);
      return item;
    }));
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

  open({ returning = false } = {}) {
    this.serial += 1;
    this.returning = returning;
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
      window.requestAnimationFrame(() => this.$("wiEnterBtn")?.focus({ preventScroll: true }));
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
    this.serial += 1;
    this.setPhase("ending");
    this.root.classList.add("active");
    this.root.setAttribute("aria-hidden", "false");
    document.body.dataset.introOpen = "true";
    window.requestAnimationFrame(() => this.$("wiEndingCloseBtn")?.focus({ preventScroll: true }));
  }

  dismiss() {
    this.serial += 1;
    if (!this.root) return;
    this.root.classList.remove("active");
    this.root.setAttribute("aria-hidden", "true");
    delete document.body.dataset.introOpen;
  }

  close({ enter = false, replayReturn = false } = {}) {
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
