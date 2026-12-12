/* One visitor context and one speech queue for browsing, stories and questions. */
window.PalaceVisitRoom = class PalaceVisitRoom {
  // Atlas rows follow the artwork, independently of which room invited the speaker.
  static walks = {
    tang_ying: ['arrival', 0, 2], qianlong: ['arrival', 1, 2],
    clockmaker: ['arrival-court', 0, 4], display_officer: ['arrival-court', 1, 4],
    treasure_keeper: ['arrival-court', 2, 4], yangshi_lei_craftsman: ['arrival-court', 3, 4],
    bronze_editor: ['arrival-arts', 0, 3], calligrapher_editor: ['arrival-arts', 1, 3],
    sculptor: ['arrival-arts', 2, 3],
  };

  static entrances = {
    ceramics: { x: .97, depth: 15 },
    clocks: { x: .97, depth: 9 },
    architecture: { x: .56, depth: 32 },
    treasures: { x: .95, depth: 7 },
    calligraphy: { x: .97, depth: 6 },
    sculpture: { x: .94, depth: 11 },
    bronzes: { x: .98, depth: 8 },
    furniture: { x: .96, depth: 12 },
    original_display: { x: .91, depth: 21 },
  };

  constructor(hooks) {
    this.hooks = hooks;
    this.$ = (id) => document.getElementById(id);
    this.stage = hooks.stage;
    this.active = false;
    this.serial = 0;
    this.scene = this.$('storyScene');
    this.arrivals = new window.PalaceArrivals({ sessionId: hooks.sessionId, gallery: hooks.gallery });
    this.replies = new window.PalaceVisitorReplies({
      root: this.$('roomVisitorReplies'), input: this.$('roomQuestion'),
      onReply: (text, prompt) => this.reply(text, prompt),
      onSkip: () => {
        this.stage.awaitingReply = false;
        if (this.stage.index + 1 < this.stage.lines.length) this.stage.next();
        else this.stage.complete();
      },
      onChange: () => {
        this.$('storyOverlay').dataset.awaitingReply = String(Boolean(this.replies?.prompt));
      },
    });
    this.$('roomBrowseBtn').onclick = () => this.browse();
    this.$('roomTalkBtn').onclick = () => this.talk();
    this.$('roomInfoBtn').onclick = () => this.inspect();
    this.$('roomExplainBtn').onclick = () => this.explain();
    this.$('roomObject').onclick = () => this.inspect();
    this.$('roomInspectorClose').onclick = () => this.closeInspector();
    this.$('roomQuestionForm').onsubmit = (event) => {
      event.preventDefault();
      if (!this.composing) {
        if (this.replies.prompt) this.replies.submit(this.$('roomQuestion').value);
        else this.ask();
      }
    };
    this.$('roomQuestion').oncompositionstart = () => { this.composing = true; };
    this.$('roomQuestion').oncompositionend = () => { this.composing = false; };
    this.$('roomIntroBtn').onclick = () => this.welcome({ replay: true });
    this.$('roomCouncilBtn').onclick = () => this.council();
    this.$('roomStoryBtn').onclick = () => {
      this.cancel(); this.chapter = true; this.mode('talk'); hooks.story(); this.heading(); this.menuClose();
    };
    this.$('roomCardBtn').onclick = () => { this.menuClose(); this.gift(); };
    this.$('roomGiftBtn').onclick = () => this.gift();
    this.$('roomDevicePrevBtn').onclick = () => this.renderDevicePage(this.devicePageIndex - 1);
    this.$('roomDeviceNextBtn').onclick = () => this.renderDevicePage(this.devicePageIndex + 1);
    this.$('roomSimpleBtn').onclick = () => this.ask(
      '我没听懂，请用更简单、更通俗的话解释当前选中的文物，不要增加资料中没有的细节。',
      { target: 'stackchan', ensemble: false },
    );
    this.$('roomSoloBtn').onclick = () => this.ask(
      `我只听${this.hooks.character(this.hooks.localActor(this.gallery.id)).name}回答。请继续解释当前文物，不要让乾隆插话。`,
      { target: this.hooks.localActor(this.gallery.id), ensemble: false },
    );
    this.$('roomUnresolvedBtn').onclick = () => this.resumeUnresolved();
    this.$('roomBuildingHistoryBtn').onclick = () => this.askBuildingHistory();
    this.$('roomHistoryBtn').onclick = () => this.askBuildingHistory();
    this.$('roomMemoryBookBtn').onclick = () => this.hooks.openMemory?.();
    this.$('roomStationBtn').onclick = () => this.hooks.openStation?.();
    this.cluesByGallery = this.loadGameProgress();
    this.setupSceneDepth();
    this.setupMicrophone();
    this.camera = new window.PalaceCameraObserver({
      apiBase: hooks.apiBase, sessionId: hooks.sessionId,
      context: () => this.active ? { gallery: this.gallery.id, artifact: this.artifact?.id || null } : null,
      publish: () => hooks.publish(this.artifact),
      answer: (question, id) => { this.observationId = id; return this.ask(question, { ensemble: false }); },
    });
  }

  menuClose() { document.querySelector('.room-menu').open = false; }

  gameProgressKey() {
    return `palaceAgentGameProgress:${this.hooks.sessionId}`;
  }

  loadGameProgress() {
    try {
      const saved = JSON.parse(localStorage.getItem(this.gameProgressKey()) || "{}");
      return saved && typeof saved === "object" ? saved : {};
    } catch {
      return {};
    }
  }

  saveGameProgress() {
    try {
      localStorage.setItem(this.gameProgressKey(), JSON.stringify(this.cluesByGallery));
    } catch {
      // Exploration remains usable when storage is unavailable.
    }
  }

  currentGame() {
    return this.hooks.gameplay?.(this.gallery?.id) || {};
  }

  setupGame() {
    const game = this.currentGame();
    const galleryOrder = this.gallery.route_order === "支"
      ? "东侧支线"
      : `主线第 ${this.gallery.route_order || "?"} 馆`;
    this.$("roomChapterNumber").textContent = `${galleryOrder} · 留光境`;
    this.$("roomChapterTitle").textContent = game.chapter || this.gallery.name;
    this.$("roomMission").textContent = game.mission || `探索${this.gallery.name}，找到可以继续追问的文物线索。`;
    this.scene.style.setProperty("--room-accent", game.accent || "#9b6c39");
    const progress = this.cluesByGallery[this.gallery.id] ||= { artifacts: [], asked: false };
    progress.artifacts = Array.isArray(progress.artifacts) ? progress.artifacts : [];
    this.renderClueProgress();
    this.renderHotspots(game.hotspots || []);
    this.$('roomGameHud').hidden = false;
    this.stage.enableAutoStaging();
  }

  renderClueProgress() {
    const game = this.currentGame();
    const total = game.hotspots?.length || this.gallery.artifacts.length;
    const foundIds = new Set(this.cluesByGallery[this.gallery.id]?.artifacts || []);
    const mount = this.$("roomClueProgress");
    const dots = Array.from({ length: total }, (_, index) => {
      const dot = document.createElement("i");
      dot.classList.toggle("found", index < foundIds.size);
      return dot;
    });
    const label = document.createElement("span");
    const asked = this.cluesByGallery[this.gallery.id]?.asked;
    label.textContent = `${foundIds.size}/${total} 线索${asked ? " · 已交谈" : ""}`;
    mount.replaceChildren(...dots, label);
  }

  renderHotspots(hotspots) {
    const mount = this.$("roomHotspots");
    const found = new Set(this.cluesByGallery[this.gallery.id]?.artifacts || []);
    mount.replaceChildren(...hotspots.map((hotspot, index) => {
      const artifact = this.gallery.artifacts.find((item) => item.id === hotspot.artifact_id);
      if (!artifact) return null;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "room-hotspot";
      button.dataset.artifactId = artifact.id;
      button.dataset.index = String(index + 1);
      button.style.setProperty("--hotspot-x", hotspot.x);
      button.style.setProperty("--hotspot-y", hotspot.y);
      button.style.setProperty("--hotspot-w", hotspot.width);
      button.style.setProperty("--hotspot-h", hotspot.height);
      button.style.setProperty("--hotspot-depth", `${hotspot.depth || 20}px`);
      button.setAttribute("aria-label", `查看${hotspot.label || artifact.title}`);
      button.setAttribute("aria-pressed", String(found.has(artifact.id)));
      const label = document.createElement("span");
      label.textContent = hotspot.label || artifact.title;
      button.append(label);
      button.onclick = () => {
        this.inspectorReturnMode = this.view;
        this.select(artifact.id);
        window.requestAnimationFrame(() => this.inspect());
      };
      return button;
    }).filter(Boolean));
  }

  markArtifactFound(artifactId) {
    if (!this.gallery || !artifactId) return;
    const progress = this.cluesByGallery[this.gallery.id] ||= { artifacts: [], asked: false };
    if (!progress.artifacts.includes(artifactId)) progress.artifacts.push(artifactId);
    this.saveGameProgress();
    this.renderClueProgress();
    this.$("roomHotspots").querySelectorAll(".room-hotspot").forEach((button) => {
      button.setAttribute("aria-pressed", String(progress.artifacts.includes(button.dataset.artifactId)));
    });
    const total = this.currentGame().hotspots?.length || this.gallery.artifacts.length;
    if (progress.artifacts.length === total) {
      this.$("roomMission").textContent = `线索已经找齐：${this.currentGame().mission || "选择一个问题继续追问本馆人物。"}`;
    }
  }

  markConversation() {
    if (!this.gallery) return;
    const progress = this.cluesByGallery[this.gallery.id] ||= { artifacts: [], asked: false };
    progress.asked = true;
    this.saveGameProgress();
    this.renderClueProgress();
  }

  askBuildingHistory() {
    if (!this.active) return;
    const building = this.hooks.building?.(this.gallery.id) || {};
    const name = building.building_name || this.gallery.zone || this.gallery.name;
    const question = `请结合展馆资料，说明${name}在古代的主要用途、后来发生了什么变化，以及它和今天这个展览空间有什么区别。`;
    return this.ask(question, {
      target: this.hooks.localActor(this.gallery.id),
      ensemble: false,
    });
  }

  setupSceneDepth() {
    if (!this.scene) return;
    let frame = 0;
    let point = { x: 0, y: 0 };
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    const render = () => {
      frame = 0;
      if (reduced) return;
      const rect = this.scene.getBoundingClientRect();
      const nx = point.x / Math.max(1, rect.width) - .5;
      const ny = point.y / Math.max(1, rect.height) - .5;
      this.scene.style.setProperty("--room-pan-x", `${(-nx * 11).toFixed(2)}px`);
      this.scene.style.setProperty("--room-pan-y", `${(-ny * 7).toFixed(2)}px`);
      this.scene.style.setProperty("--room-look-x", `${(nx * 34).toFixed(2)}px`);
    };
    this.scene.addEventListener("pointermove", (event) => {
      point = { x: event.clientX - this.scene.getBoundingClientRect().left, y: event.clientY - this.scene.getBoundingClientRect().top };
      if (!frame) frame = window.requestAnimationFrame(render);
    }, { passive: true });
    this.scene.addEventListener("pointerleave", () => {
      this.scene.style.setProperty("--room-pan-x", "0px");
      this.scene.style.setProperty("--room-pan-y", "0px");
      this.scene.style.setProperty("--room-look-x", "0px");
    });
  }

  setupMotes() {
    const mount = this.$("roomDepthMotes");
    if (!mount || mount.childElementCount) return;
    mount.replaceChildren(...Array.from({ length: 22 }, (_, index) => {
      const mote = document.createElement("span");
      mote.style.setProperty("--mote-x", `${(index * 29 + 13) % 96}%`);
      mote.style.setProperty("--mote-y", `${(index * 17 + 21) % 73 + 13}%`);
      mote.style.setProperty("--mote-size", `${1 + index % 3}px`);
      mote.style.setProperty("--mote-duration", `${5.5 + index % 6}s`);
      mote.style.setProperty("--mote-delay", `${-index * .37}s`);
      mote.style.setProperty("--mote-drift", `${index % 2 ? 16 : -18}px`);
      return mote;
    }));
  }

  enter(gallery, { external = false } = {}) {
    this.hosts = new Set();
    this.observationId = null; this.camera.reset();
    this.arrival = this.arrivals.arrive(gallery, this.hooks.world());
    this.cancel(); this.gallery = gallery; this.artifact = null; this.contexts = [];
    this.stage.clear();
    this.stage.disableWalkMode();
    this.active = true; this.chapter = false;
    this.hooks.open();
    this.historyStart = this.hooks.history().length;
    this.$('storyOverlay').classList.add('visit-room');
    document.body.classList.add('room-open');
    this.$('roomFontSlot').append(this.$('fontSizeControl'));
    this.$('roomQuestion').value = '';
    this.$('roomVoiceStatus').textContent = '';
    this.$('roomSceneActions').replaceChildren();
    this.$('roomInspector').hidden = true;
    this.$('roomTarget').replaceChildren(...[
      ['', '按问题安排'], ['qianlong', '乾隆'], [this.hooks.localActor(gallery.id), this.hooks.character(this.hooks.localActor(gallery.id)).name], ['stackchan', 'StackChan'],
    ].map(([value, text]) => { const o = document.createElement('option'); o.value = value; o.textContent = text; return o; }));
    this.heading(); this.collection(); this.object(); this.setupGame(); this.mode('browse');
    this.$('storyChoices').replaceChildren();
    if (!external) this.hooks.publish(null);
    this.hooks.recordArrival(gallery.id, this.arrival.previous?.id || null);
    if (!external && !this.arrival.consecutive) this.welcome();
    else this.stage.status('继续看本馆，或向人物提问');
  }

  cancel() {
    clearTimeout(this.deviceTimer);
    this.deviceDeparture = null;
    this.incoming = null;
    this.stage.cancelEntry?.();
    this.replies.clear();
    this.stage.awaitingReply = false;
    this.devicePages = [];
    this.devicePageIndex = 0;
    this.$('roomDevicePages').hidden = true;
    this.serial += 1;
    this.pendingGift = null;
    this.controller?.abort();
    this.micCancelled = true;
    this.recognition?.abort();
    this.$('roomMicBtn').setAttribute('aria-pressed', 'false');
    this.busy = false;
    this.$('roomSendBtn').textContent = '提问 →';
    if (this.gallery) this.giftLabel();
  }

  leave() {
    this.observationId = null; this.camera.reset();
    if (this.deviceTurn && this.$('storyOverlay').dataset.roomSource === 'stackchan') this.hooks.interruptDevice();
    this.cancel(); this.stage.stop(); this.active = false; this.chapter = false;
    this.$('roomInspector').hidden = true;
    this.$('roomSceneActions').replaceChildren();
    this.$('storyOverlay').classList.remove('visit-room');
    document.body.classList.remove('room-open');
    this.hooks.leave();
  }

  heading() {
    this.$('roomLocation').textContent = `${this.gallery.zone || '故宫'} · 会客厅`;
    this.$('storyTitle').textContent = this.gallery.name;
    this.$('storyObjective').textContent = this.artifact ? `${this.artifact.title} · ${this.artifact.period}` : '馆藏总览';
    this.$('storyAmbient').textContent = this.artifact ? this.artifact.title : this.gallery.visit_scene?.caption || this.gallery.name;
    this.$('roomInfoBtn').disabled = !this.artifact;
    this.$('roomExplainBtn').textContent = this.artifact ? '听本件' : '听本馆';
    this.giftLabel();
  }

  giftLabel() {
    this.$('roomGiftBtn').textContent = this.hooks.giftReceived(this.gallery.id) ? '查看赠礼' : '本馆留念';
  }

  gift() {
    if (!this.active) return;
    if (this.pendingGift || this.hooks.giftReceived(this.gallery.id)) { this.openGift(); return; }
    this.cancel(); this.stage.stop(); this.chapter = false; this.mode('talk');
    this.$('storyChoices').replaceChildren();
    this.$('storyOverlay').dataset.roomSource = 'web';
    this.pendingGift = { galleryId: this.gallery.id, artifactId: this.artifact?.id || null };
    this.$('roomGiftBtn').textContent = '收下赠礼';
    this.stage.start([{ character_id: 'qianlong', to: 'visitor', action: 'nod',
      text: `今日${this.gallery.name}所见，可有所得？这张观物凭笺，赠你这位未来来客，留作纪念。` }]);
  }

  openGift() {
    const gift = this.pendingGift || { galleryId: this.gallery.id, artifactId: this.artifact?.id || null };
    this.cancel(); this.stage.stop();
    this.hooks.card(gift.galleryId, gift.artifactId);
    this.giftLabel();
  }

  completedSpeech() {
    if (this.active && this.pendingGift?.galleryId === this.gallery.id) { this.openGift(); return; }
    if (this.active && !this.chapter) this.stage.status('可以继续提问，或换一件文物');
  }

  mode(value) {
    this.view = value;
    this.$('storyOverlay').dataset.roomMode = value;
    this.$('storyOverlay').dataset.roomFocus = this.artifact ? 'artifact' : 'gallery';
    this.$('storyOverlay').dataset.chapter = String(this.chapter);
    this.$('roomBrowseBtn').setAttribute('aria-pressed', String(value === 'browse'));
    this.$('roomTalkBtn').setAttribute('aria-pressed', String(value === 'talk'));
    this.menuClose();
  }

  browse() {
    this.cancel(); this.stage.stop(); this.chapter = false;
    this.$('storyChoices').replaceChildren();
    this.mode('browse');
    this.stage.status(this.artifact ? this.artifact.title : '馆藏总览');
  }

  explore() {
    this.cancel(); this.stage.stop(); this.chapter = false;
    this.$('storyChoices').replaceChildren();
    this.mode('explore');
    this.stage.status('点击场景文物热点，继续查看和交谈');
  }

  talk() {
    this.mode('talk');
    if (!this.stage.lines.length) {
      if (this.artifact) this.explain();
      else this.welcome({ replay: true });
    } else if (!this.stage.audio.getAttribute('src')) {
      const index = Math.max(0, this.stage.index);
      this.stage.start(this.stage.lines.slice(index), { record: false });
    }
    this.$('roomQuestion').focus({ preventScroll: true });
  }

  explain() {
    return this.ask(this.artifact ? `请介绍当前选中的${this.artifact.title}值得看的一个重点。` : '这个展馆最值得先看什么？');
  }

  absent(id) {
    const actor = this.hooks.living()?.actors?.[id];
    return !!actor && id !== 'stackchan' && !this.hosts.has(id) && actor.location_id !== this.gallery.id;
  }

  host(id) {
    const living = this.hooks.living();
    const actor = living?.actors?.[id];
    if (id === 'stackchan' || !actor) return;
    this.hosts.add(id);
    if (actor.location_id === this.gallery.id && actor.activity_id === 'hosting' &&
        actor.activity_until_minute - living.sim_minute > 2) return;
    this.hooks.host(id, this.gallery.id);
  }

  renewHosts() {
    if (!this.active || this.$('storyOverlay').dataset.roomMode !== 'talk') return;
    const living = this.hooks.living();
    for (const id of this.hosts) {
      const actor = living?.actors[id];
      if (actor && (actor.activity_id !== 'hosting' || actor.activity_until_minute - living.sim_minute <= 2))
        this.host(id);
    }
  }

  invite(id) {
    this.cancel(); this.chapter = false; this.mode('talk');
    this.$('storyOverlay').dataset.roomSource = 'web';
    const target = this.$('roomTarget');
    if (![...target.options].some(option => option.value === id))
      target.add(new Option(this.hooks.character(id).name, id));
    target.value = id;
    this.startVisit([{ character_id: id, to: 'visitor',
      text: id === 'qianlong' ? '朕来了。哪件器物引你驻足？' : '让您久等了。想一起看看哪件藏品？' }]);
  }

  startVisit(lines, options) {
    const living = this.hooks.living();
    const cast = [...new Set(lines.flatMap(line => [line.character_id, line.to]))]
      .filter(id => id !== 'stackchan' && living?.actors[id]);
    const missing = cast.filter(id => this.absent(id));
    for (const id of cast) if (!missing.includes(id)) this.host(id);
    if (!missing.length) {
      this.stage.start(lines, options);
      return;
    }
    const place = missing.length === 1 && living.locations[living.actors[missing[0]].location_id]?.name;
    const name = missing.map(id => id === 'tang_ying' ? '唐先生' : living.actors[id].name).join('和');
    this.incoming = missing;
    const notice = { character_id: 'stackchan', to: 'visitor', notice: true,
      text: (options?.context || '') + name + '暂时不在馆里' + (place ? '，这会儿在' + place : '') + '。稍等，我这就请' +
        (missing.length > 1 ? '他们' : '他') + '过来！' };
    const serial = this.serial;
    const walkIn = async current => {
      for (const id of missing) {
        if (!current() || serial !== this.serial) return;
        await this.walkIn(id, current);
        if (!current() || serial !== this.serial) return;
        this.host(id);
      }
      this.incoming = null;
    };
    this.stage.start([notice, { ...lines[0], walkIn }, ...lines.slice(1)], options);
  }

  async walkIn(id, current) {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const sprite = document.createElement('div');
    sprite.className = 'visitor-arrival';
    sprite.dataset.actor = id;
    const [atlas, row, rows] = this.constructor.walks[id] || [];
    if (!atlas) return;
    const route = this.constructor.entrances[this.gallery.id] || this.constructor.entrances.ceramics;
    const fromLeft = route.x < .72;
    const frames = new Image();
    frames.src = '/assets/characters/' + atlas + '.png';
    await Promise.race([frames.decode().catch(() => {}), new Promise(resolve => setTimeout(resolve, 3000))]);
    if (!current() || !frames.naturalWidth) return;
    const stage = this.stage.root;
    const visitor = stage.querySelector('[data-character-id="visitor"]');
    const messenger = stage.querySelector('[data-character-id="stackchan"]');
    const visitorHeight = visitor?.querySelector('img')?.clientHeight;
    if (visitorHeight && stage.clientHeight < 300) {
      sprite.style.height = visitorHeight + 'px';
      sprite.style.bottom = 'calc(12% + 24px)';
    }
    const compact = stage.clientWidth < 500;
    if (compact && messenger) this.stage.applyActorPosition(messenger, { x: 17, y: 88 }, { animate: true });
    if (visitor) this.stage.applyActorPosition(visitor, { x: compact ? 43 : fromLeft ? 39 : 45, y: 90 }, { animate: true });
    sprite.style.backgroundImage = 'url("' + frames.src + '")';
    const cellHeight = frames.naturalHeight / rows;
    const cellWidth = frames.naturalWidth / 4;
    sprite.style.aspectRatio = cellWidth / cellHeight;
    sprite.style.backgroundSize = '400% ' + rows * 100 + '%';
    sprite.style.backgroundPositionY = (id === 'qianlong' ? 95 : row * 100 / (rows - 1)) + '%';
    // The arts sheet has a wider leading margin and a 343px (not 362px) stride.
    if (atlas === 'arrival-arts') {
      sprite.style.setProperty('--frame-start', '4%');
      sprite.style.setProperty('--frame-end', '130.34%');
    }
    const backdrop = this.$('roomBackdrop');
    const roomWidth = Math.min(backdrop.clientWidth, backdrop.clientHeight *
      (backdrop.naturalWidth / backdrop.naturalHeight || 2));
    const entrance = compact && fromLeft ? .61 : route.x;
    const startX = stage.clientWidth / 2 + roomWidth * (entrance - .5);
    const endX = stage.clientWidth * .72;
    const direction = fromLeft ? -1 : 1;
    const scale = 1 - route.depth / 70;
    sprite.style.left = startX + 'px';
    stage.append(sprite);
    const motion = sprite.animate([
      { transform: `translate(-50%,-${route.depth}%) scale(${direction * scale},${scale})`, opacity: 0 },
      { opacity: 1, offset: .14 },
      { transform: `translate(-50%,0) scale(${direction},1)`, left: endX + 'px', opacity: 1 },
    ], { duration: 1550, easing: 'ease-in-out', fill: 'both' });
    const cancel = () => { motion.cancel(); sprite.remove(); };
    this.stage.cancelEntry = cancel;
    try { await motion.finished; } catch { /* Interrupted by navigation or another turn. */ }
    finally {
      sprite.remove();
      if (this.stage.cancelEntry === cancel) this.stage.cancelEntry = null;
    }
  }

  welcome({ replay = false } = {}) {
    this.$('storyOverlay').dataset.roomSource = 'web';
    this.cancel(); this.chapter = false; this.mode('talk');
    const lines = this.arrivals.lines(this.gallery, { replay, giftReceived: this.hooks.giftReceived(this.gallery.id),
      guideId: this.hooks.localActor(this.gallery.id) });
    this.$('storyChoices').replaceChildren();
    const id = this.hooks.localActor(this.gallery.id);
    const topic = this.gallery.visit_scene?.topic || '这几件藏品';
    const greeting = this.absent(id) ? '让您久等了。' : '来得正好。';
    const line = this.gallery.greeting;
    const welcome = { character_id: id, to: 'visitor',
      text: greeting + (line || '咱们先看' + topic + '，您对哪一件最感兴趣？') };
    const context = this.arrival.revisit ? '回到' + this.gallery.name + '了。'
      : this.arrival.previous ? '从' + this.arrival.previous.name + '转到' + this.gallery.name + '了。' : '';
    if (this.absent(id)) this.startVisit([welcome], { resetCast: true, context });
    else {
      this.host(id);
      this.stage.start([lines[0], welcome], { resetCast: true });
    }
  }

  collection() {
    this.$('roomCollection').replaceChildren(...this.gallery.artifacts.map((artifact) => {
      const card = document.createElement('button'); card.type = 'button'; card.className = 'room-exhibit';
      card.dataset.artifactId = artifact.id;
      card.setAttribute('aria-pressed', String(artifact.id === this.artifact?.id));
      const img = document.createElement('div'); img.className = 'room-media'; img.setAttribute('role', 'img'); this.hooks.applyVisual(img, artifact);
      const title = document.createElement('strong'); title.textContent = artifact.title;
      const period = document.createElement('span'); period.textContent = artifact.period;
      const visual = document.createElement('div'); visual.className = 'room-exhibit-visual'; visual.append(img);
      card.append(visual, title, period); card.onclick = () => this.select(artifact.id);
      return card;
    }));
  }

  object() {
    const artifact = this.artifact;
    this.$('roomObject').hidden = !artifact;
    if (!artifact) return;
    this.hooks.applyVisual(this.$('roomObjectImage'), artifact);
    this.$('roomObjectTitle').textContent = artifact.title;
  }

  setArtifact(artifact) {
    if (this.artifact?.id !== artifact.id) {
      this.observationId = null; this.camera.reset();
      this.cancel(); this.stage.clear();
      this.historyStart = this.hooks.history().length;
    }
    this.artifact = artifact; this.contexts = [];
    this.markArtifactFound(artifact.id);
    this.heading(); this.collection(); this.object();
    this.$('storyOverlay').dataset.roomFocus = 'artifact';
    this.hooks.publish(artifact);
  }

  select(id) {
    const artifact = this.gallery.artifacts.find((item) => item.id === id);
    if (!artifact) return;
    this.cancel(); this.stage.stop(); this.chapter = false;
    this.setArtifact(artifact); this.mode('browse');
    this.$('storyChoices').replaceChildren();
    this.stage.status(`${artifact.title} · ${artifact.period}`);
  }

  inspect() {
    if (!this.artifact) return;
    this.menuClose();
    if (!this.stage.audio.paused) this.stage.togglePause();
    const a = this.artifact;
    this.$('roomInspectorTitle').textContent = a.title;
    this.$('roomInspectorPeriod').textContent = a.period;
    this.$('roomInspectorDescription').textContent = a.description;
    this.hooks.applyVisual(this.$('roomInspectorImage'), a);
    this.$('roomImageNote').textContent = a.image_note || '展品类别示意图，非单件实物鉴定图';
    this.hooks.evidence(a);
    const box = this.$('roomInspectorSources'); box.replaceChildren();
    const source = document.createElement('p'); source.textContent = `资料来源：${a.source}`; box.append(source);
    const sources = [a.source_reference, ...this.contexts].filter(Boolean);
    const urls = new Set();
    sources.forEach((item) => {
      const url = item.url || item.source_url;
      if (!url || !/^https?:\/\//.test(url) || urls.has(url)) return;
      urls.add(url); const link = document.createElement('a'); link.href = url;
      link.target = '_blank'; link.rel = 'noopener noreferrer'; link.textContent = item.title || item.source || '查看资料原文'; box.append(link);
    });
    this.$('roomInspector').hidden = false; this.$('roomInspectorClose').focus();
  }

  closeInspector() {
    this.$('roomInspector').hidden = true;
    const returnMode = this.inspectorReturnMode;
    this.inspectorReturnMode = null;
    if (returnMode === 'explore') this.mode('explore');
    this.$('roomInfoBtn').focus();
  }

  resumeUnresolved() {
    const threads = (this.hooks.world()?.unresolved_threads || []).filter(
      (item) => item.status === 'open' && item.gallery_id === this.gallery.id
        && item.artifact_id === (this.artifact?.id || null),
    );
    const thread = threads.at(-1);
    const question = thread?.text
      ? `继续上次没解决的问题。上次我说：${thread.text}`
      : '继续上次没解决的问题，如果当前没有未解决问题，就指出当前文物最值得继续观察的一处。';
    return this.ask(question, {
      target: 'stackchan',
      ensemble: false,
    });
  }

  renderSceneActions(actions = []) {
    const mount = this.$('roomSceneActions');
    const existing = new Set([...this.$('roomDirectives').querySelectorAll('button')].map((button) => button.textContent.trim()));
    mount.replaceChildren(...actions.filter((item) => !existing.has(item.label.trim())).map((item) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'story-tool';
      button.textContent = item.label;
      button.onclick = () => {
        const target = item.target || this.$('roomTarget').value || this.hooks.localActor(this.gallery.id);
        this.$('roomTarget').value = target;
        const questions = {
          clarify: '我没听懂，请换一种更简单的方式解释当前文物，不要增加资料中没有的细节。',
          answer: '请继续说明当前文物，只保留一个最值得追问的重点。',
          invite_observe: '请只指出当前资料中能够观察的一处细节，不要补充未提供的结论。',
          invite_compare: '请从你自己的身份立场出发，比较当前文物和同馆另一类器物的观看重点。',
        };
        this.ask(questions[item.action] || item.label, { target, ensemble: false });
      };
      return button;
    }));
  }

  history() {
    return this.hooks.history().slice(this.historyStart || 0).slice(-12).map((line) => ({ role: line.character_id === 'visitor' ? 'user' : 'assistant',
      speaker_id: line.character_id, text: line.text.slice(0, 1200) }));
  }

  async response(text, target, signal, onToken = null, options = {}) {
    const history = this.history();
    if (history.at(-1)?.role === 'user' && history.at(-1)?.text === text) history.pop();
    const response = await fetch(`${this.hooks.apiBase}/api/world/chat/stream`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' }, signal,
      body: JSON.stringify({ session_id: this.hooks.sessionId, gallery_id: this.gallery.id,
        artifact_id: this.artifact?.id || null, text, target_character_id: target || null, history,
        reply_style: options.perspective ? 'perspective' : 'answer', record_question: options.record !== false,
        ensemble: options.ensemble !== false, observation_id: this.observationId || null,
        story_prompt_id: options.storyPromptId || null, visitor_reply_to: options.replyTo || null }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      const failure = new Error(typeof error.detail === 'string' ? error.detail : response.status === 429 ? '请求较多，请稍后再问。' : '暂时无法回答，请稍后重试。');
      failure.status = response.status;
      if (typeof error.detail === 'string' && error.detail.startsWith('camera_')) {
        this.observationId = null;
        failure.message = '这次观察已过期或场景已变化，请重新选择照片。';
      }
      throw failure;
    }
    let result = { text: '', speaker_id: target || this.hooks.localActor(this.gallery.id) };
    let done = false;
    let resolveDone;
    let rejectDone;
    const completed = new Promise((resolve, reject) => {
      resolveDone = resolve;
      rejectDone = reject;
    });
    this.hooks.consume(response, (event, data) => {
      if (signal.aborted) return;
      if (event === 'meta') result = { ...result, ...data };
      if (event === 'token') { result.text = data.replace ? data.text || '' : result.text + (data.text || ''); onToken?.(result); }
      if (event === 'actor_line' && data.turn) options.onActorLine?.(data.turn);
      if (event === 'done') {
        result = { ...result, ...data };
        done = true;
        resolveDone({ ...result });
      }
    }).then(() => {
      if (!done) rejectDone(new Error('回答中断了，问题已保留，请重试。'));
    }).catch((error) => {
      if (!done) rejectDone(error);
    });
    result = await completed;
    if (!result.text.trim()) throw new Error('回答中断了，问题已保留，请重试。');
    return result;
  }

  destination(question) {
    // Match a whole request, not mentions in comparisons, negations or visit recall.
    const text = question.replace(/[\s，,。？！?!、～~]/g, '');
    const request = text.replace(/^(乾隆皇帝|乾隆|皇上|陛下|唐英|唐先生|StackChan)/i, '')
      .replace(/^(好啊|好的|好|那|接下来|下一站)/, '')
      .replace(/^(我们|咱们|我)/, '')
      .replace(/^(能不能|可以|能|想要|想|要|请|麻烦)(您|你)?/, '')
      .replace(/^(带我们|带我|陪我|一起)/, '')
      .replace(/(可以吗|好不好|好吗|行吗|吧|啊|吗|了)$/, '');
    const match = request.match(/^(?:再|先)?(?:去|到|前往|转到|换到|切换到|回到|返回|参观|进入|逛逛)(?:参观一下|参观|看看|逛逛)?(.+?)(?:去看看|去逛逛|看看|逛逛|走走|参观一下|参观)?$/);
    if (!match) return null;
    return this.hooks.galleries().find(g => g.name === match[1] || (g.id === 'original_display' && match[1] === '原状陈列馆'));
  }

  async ask(question = this.$('roomQuestion').value.trim(), options = {}) {
    if (!question || !this.active) return;
    this.$('storyOverlay').dataset.roomSource = 'web';
    if (this.busy) this.cancel();
    this.cancel(); this.stage.stop(); this.chapter = false; this.mode('talk');
    const token = this.serial;
    this.controller = new AbortController(); this.busy = true;
    const target = options.target || this.$('roomTarget').value;
    if (options.target) this.$('roomTarget').value = options.target;
    this.hooks.record('visitor', question); this.$('roomQuestion').value = '';
    this.$('roomSceneActions').replaceChildren();
    this.$('storyChoices').replaceChildren(); this.$('roomSendBtn').textContent = '接话中…';
    this.stage.status('正在核对资料');
    try {
      const destination = this.destination(question);
      if (destination) {
        const current = this.stage.root.dataset.speaker;
        const speaker = /^(乾隆|皇上|陛下)/.test(question) ? 'qianlong'
          : target || (current && current !== 'visitor' ? current : this.hooks.localActor(this.gallery.id));
        const here = destination.id === this.gallery.id;
        this.$('roomVoiceStatus').textContent = '';
        this.stage.start([{
          character_id: speaker, to: 'visitor', action: 'nod',
          text: here ? `我们已经在${destination.name}了。` : `好，我们去${destination.name}。`,
          onAdvance: here ? null : () => {
            if (this.active && token === this.serial) this.hooks.openGallery(destination.id);
          },
        }]);
        return { navigation: true };
      }
      await this.hooks.publish(this.artifact);
      if (token !== this.serial || !this.active) return;
      const pendingActorLines = [];
      let stageReady = false;
      const appendActorLine = (turn) => {
        if (token !== this.serial || !this.active) return;
        const line = {
          character_id: turn.speaker_id,
          to: turn.to || 'visitor',
          text: turn.text,
          action: turn.action,
          delivery_id: turn.delivery_id,
        };
        if (stageReady) this.stage.append(line);
        else pendingActorLines.push(line);
      };
      const result = await this.response(question, target, this.controller.signal, (partial) => {
        if (token !== this.serial || partial.delegation || this.absent(partial.speaker_id)) return;
        this.stage.render({ character_id: partial.speaker_id, to: 'visitor', text: partial.text });
      }, {
        ensemble: options.ensemble ?? true,
        storyPromptId: options.storyPromptId,
        replyTo: options.replyTo,
        onActorLine: appendActorLine,
      });
      if (token !== this.serial || !this.active) return;
      if (result.speaker_switch) this.selectSpeaker(result.speaker_switch);
      this.contexts = result.contexts || [];
      this.markConversation();
      const lines = result.turns?.length ? result.turns.map((turn) => ({
        character_id: turn.speaker_id, to: turn.to || 'visitor', text: turn.text, action: turn.action,
        delivery_id: turn.delivery_id,
      })) : [
        ...(result.delegation ? [{ character_id: result.delegation.speaker_id, to: result.speaker_id, text: result.delegation.text, action: 'nod' }] : []),
        { character_id: result.speaker_id, to: result.delegation ? 'qianlong' : 'visitor', text: result.text },
      ];
      this.startVisit(lines);
      stageReady = true;
      pendingActorLines.splice(0).forEach((line) => this.stage.append(line));
      this.renderSceneActions(result.scene_actions || []);
      if (result.letter_draft) this.hooks.storyReply?.(result.letter_draft);
      this.hooks.refreshWorld?.().catch(() => {});
      const verification = {
        verified: '事实核验：已与单件事实卡核对',
        source_scoped: '事实核验：馆级来源约束通过',
        corrected: '事实核验：已纠正一处超出馆藏资料的表述',
        unscoped: '事实核验：本题暂无单件事实卡，只按馆藏说明回答',
      }[result.verification];
      const resolved = result.resolved_thread_count
        ? ` · 已解决 ${result.resolved_thread_count} 个未解决问题`
        : '';
      const voiceStatus = this.$('roomVoiceStatus');
      if (result.source === 'fallback') {
        voiceStatus.dataset.tone = 'warning';
        voiceStatus.textContent = result.ai_status?.message || '模型暂不可用，本次使用馆藏资料回答。';
      } else {
        voiceStatus.dataset.tone = result.verification || 'verified';
        voiceStatus.textContent = `${verification || ''}${resolved}`.trim();
      }
      return result;
    } catch (error) {
      if (token !== this.serial || this.controller.signal.aborted) return;
      this.stage.status(error.message); this.$('roomQuestion').value = question;
      this.stage.render({ character_id: 'stackchan', to: 'visitor', text: error.status === 409
        ? '这次人物接入没有完成。你的问题保留着，可以重新点名。'
        : '这次回答没有完成。你的问题保留着，可以再试一次。' });
      if (options.storyPromptId) this.hooks.retryStoryReply?.(options.storyPromptId, question);
      if (options.replyPrompt) this.showVisitorReply({ character_id: options.replyPrompt.character_id,
        text: options.replyPrompt.question, visitor_prompt: options.replyPrompt });
    } finally {
      if (token === this.serial) { this.busy = false; this.$('roomSendBtn').textContent = '提问 →'; }
    }
  }

  async council() {
    if (!this.active) return;
    this.$('storyOverlay').dataset.roomSource = 'web';
    this.menuClose(); this.cancel(); this.stage.stop(); this.chapter = false; this.mode('talk');
    const token = this.serial; this.controller = new AbortController();
    const text = this.$('roomQuestion').value.trim() || `请谈谈${this.artifact?.title || this.gallery.name}值得看的地方。`;
    this.hooks.record('visitor', text); this.$('roomQuestion').value = ''; this.stage.status('正在邀请两位人物接话');
    try {
      const local = await this.response(text, this.hooks.localActor(this.gallery.id), this.controller.signal, null, { ensemble: false });
      if (token !== this.serial) return;
      const emperor = await this.response(text, 'qianlong', this.controller.signal, null, { perspective: true, record: false });
      if (token !== this.serial) return;
      this.startVisit([{ character_id: local.speaker_id, to: 'qianlong', text: local.text }, { character_id: 'qianlong', to: local.speaker_id, text: emperor.text }]);
      this.contexts = local.contexts || [];
    } catch (error) { if (token === this.serial) this.stage.status(error.message); }
  }

  showVisitorReply(line) {
    if (!this.active || this.pendingGift || this.view !== 'talk' || (this.chapter && !line?.visitor_prompt)) {
      this.replies.clear(); return false;
    }
    return this.replies.show(line);
  }

  async reply(text, prompt) {
    const gallery = this.gallery.id;
    if (this.$('storyOverlay').dataset.roomSource === 'stackchan') this.hooks.interruptDevice();
    const result = await this.ask(text, { target: prompt.character_id, ensemble: false,
      replyTo: prompt.question, replyPrompt: prompt });
    if (!result) throw new Error('reply_not_completed');
    if (result.navigation) return;
    if (!this.active || this.gallery.id !== gallery || !prompt.next || this.replies.prompt) return;
    this.chapter = true;
    this.mode('talk');
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'story-choice story-resume-choice'; button.textContent = '继续参观 →';
    button.onclick = () => { this.cancel(); this.hooks.resumeStory(prompt.next); };
    this.$('storyChoices').replaceChildren(button);
  }

  depart(state, arrive) {
    this.mode('talk');
    this.$('storyOverlay').dataset.roomSource = 'stackchan';
    this.deviceTurn = state;
    const line = state.turns[0];
    this.stage.render({ character_id: line.speaker_id, to: 'visitor', text: line.text });
    this.deviceDeparture = arrive;
    this.deviceTimer = setTimeout(arrive, 1700);
    this.receivePlayback(state);
  }

  selectSpeaker(id) {
    const select = this.$('roomTarget');
    if (id && ![...select.options].some(option => option.value === id)) {
      select.add(new Option(this.hooks.character(id).name, id));
    }
    select.value = id || '';
  }

  receive(state, departed = false) {
    this.cancel(); this.stage.stop(); this.chapter = false; this.mode('talk');
    this.$('storyOverlay').dataset.roomSource = 'stackchan';
    if (state.schema_version === 2) {
      this.deviceTurn = state;
      this.deviceReceipt = null;
      if (state.role_selection !== 'live_context') this.selectSpeaker(state.active_role_id);
      this.stage.clear();
      for (const turn of state.turns || []) {
        if (departed && turn.kind === 'departure') continue;
        const last = this.devicePages.at(-1);
        if (last && !last.walk_in && last.kind !== 'departure' && last.speaker_id === turn.speaker_id && last.to === turn.to) {
          last.text += turn.text;
          last.lines.push(turn);
        } else {
          this.devicePages.push({ ...turn, lines: [turn] });
        }
      }
      if (!this.devicePages.length && state.text) this.devicePages.push({ speaker_id: state.character_id || 'stackchan', text: state.text, lines: [] });
      if (state.question) this.hooks.record('visitor', state.question);
      this.renderDevicePage(0, true);
      if (state.scene_action === 'gift') {
        this.pendingGift = { galleryId: this.gallery.id, artifactId: this.artifact?.id || null };
        this.$('roomGiftBtn').textContent = '收下赠礼';
        this.deviceTimer = setTimeout(() => this.completedSpeech(), Math.max(1800, state.text.length * 210));
      }
      this.stage.status('台词已交给 StackChan，尚无实际播放回执');
      this.$('roomVoiceStatus').textContent = '实体设备发声，网页不重复播放';
      if (state.playback_ack) this.receivePlayback(state);
      return;
    }
    const id = state.character_id || state.persona?.character_id;
    const character = id && this.hooks.character(id);
    const speaker = character?.can_speak ? id : 'stackchan';
    const text = state.text || state.speech_text || '';
    if (!text) return;
    this.stage.render({ character_id: speaker, to: 'visitor', text });
    this.showVisitorReply({ character_id: speaker, to: 'visitor', text });
    this.hooks.record(speaker, text);
    this.stage.status('StackChan 台词已提交，等待实际播放回执');
  }

  receivePlayback(state) {
    if (this.deviceDeparture && this.deviceTurn?.event_id === state.event_id) {
      const ack = state.playback_ack;
      if (!ack || ack.status === 'submitted') return;
      clearTimeout(this.deviceTimer);
      if (ack.status === 'interrupted') this.cancel();
      else if (ack.status !== 'started' || ack.line_id !== state.turns[0].delivery_id) this.deviceDeparture();
      return;
    }
    if (!this.active || !this.devicePages?.length || this.deviceTurn?.event_id !== state.event_id) return;
    const ack = state.playback_ack;
    if (!ack || ack.status === 'submitted') return;
    const receipt = `${ack.line_id}:${ack.status}:${ack.acknowledged_at}`;
    if (receipt === this.deviceReceipt) return;
    this.deviceReceipt = receipt;
    clearTimeout(this.deviceTimer);
    this.stage.cancelEntry?.();
    const line = state.turns?.find((item) => item.delivery_id === ack.line_id);
    if (line && this.$('storyOverlay').dataset.roomSource === 'stackchan') {
      const page = this.devicePages.findIndex((item) => item.lines.some((turn) => turn.delivery_id === ack.line_id));
      if (page < 0) return;
      this.renderDevicePage(page);
      if (ack.status === 'started' && line.walk_in) this.deviceWalk(page, false);
      this.stage.render({ character_id: line.speaker_id, to: line.to || 'visitor', text: line.text });
      if (ack.status === 'started') this.hooks.record(line.speaker_id, line.text);
      if (ack.status === 'completed' && this.pendingGift) this.completedSpeech();
      const labels = { started: 'StackChan 正在播放', completed: '该句设备播放完成', failed: '设备播放失败，台词已保留', interrupted: '设备播放已打断' };
      this.stage.status(labels[ack.status] || '设备状态已更新');
    }
  }

  async deviceWalk(index, advance) {
    const serial = this.serial;
    const current = () => this.active && this.serial === serial && this.devicePageIndex === index;
    for (const id of this.devicePages[index].walk_in || []) {
      await this.walkIn(id, current);
      if (!current()) return;
      this.host(id);
    }
    if (advance && current() && !this.deviceReceipt) this.renderDevicePage(index + 1, true);
  }

  renderDevicePage(index, advance = false) {
    const page = this.devicePages?.[index];
    if (!page) return;
    clearTimeout(this.deviceTimer);
    this.stage.cancelEntry?.();
    this.devicePageIndex = index;
    this.host(page.speaker_id);
    this.stage.render({ character_id: page.speaker_id, to: page.to || 'visitor', text: page.text });
    this.showVisitorReply({ character_id: page.speaker_id, to: page.to || 'visitor', text: page.text });
    this.$('roomDevicePages').hidden = this.devicePages.length < 2;
    this.$('roomDevicePrevBtn').disabled = index === 0;
    this.$('roomDeviceNextBtn').disabled = index === this.devicePages.length - 1;
    this.$('roomDevicePageLabel').textContent = `${this.hooks.character(page.speaker_id).name} · 台词 ${index + 1}/${this.devicePages.length}`;
    // Text-only firmware has no playback clock. Advance the picture, never issue a receipt.
    if (advance && index + 1 < this.devicePages.length) {
      const delay = page.walk_in ? 1300 : Math.max(1700, page.text.length * 210);
      this.deviceTimer = setTimeout(() => this.deviceWalk(index, true), delay);
    }
  }

  setupMicrophone() {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const button = this.$('roomMicBtn');
    if (!Recognition) { button.disabled = true; button.title = '当前浏览器不支持语音输入，可直接打字'; return; }
    this.recognition = new Recognition(); this.recognition.lang = 'zh-CN'; this.recognition.interimResults = true;
    this.recognition.onresult = (event) => {
      if (!this.active) return;
      const text = Array.from(event.results).map((result) => result[0].transcript).join('');
      this.$('roomQuestion').value = text.slice(0, 600); this.$('roomVoiceStatus').textContent = text;
    };
    this.recognition.onend = () => {
      button.setAttribute('aria-pressed', 'false');
      if (this.micCancelled || this.micError) return;
      if (this.active) this.$('roomVoiceStatus').textContent = this.$('roomQuestion').value ? '已识别，可确认文字后提问。' : '未识别到语音，可再试一次。';
    };
    this.recognition.onerror = (event) => { this.micError = true; if (this.active) this.$('roomVoiceStatus').textContent = event.error === 'not-allowed' ? '没有麦克风权限，可在地址栏允许或直接打字。' : '语音识别暂不可用，可以直接打字。'; };
    button.onclick = () => {
      if (button.getAttribute('aria-pressed') === 'true') { this.recognition.stop(); return; }
      this.stage.stop();
      this.micCancelled = false; this.micError = false;
      try { this.recognition.start(); button.setAttribute('aria-pressed', 'true'); this.$('roomVoiceStatus').textContent = '正在听……'; }
      catch { this.$('roomVoiceStatus').textContent = '麦克风正在使用，请稍后再试。'; }
    };
  }
};
