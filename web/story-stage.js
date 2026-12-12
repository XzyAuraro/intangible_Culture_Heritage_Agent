/* A cancellable, single-channel scene player. All motion is browser-only. */
window.PalaceStoryStage = class PalaceStoryStage {
  constructor({ character, apiBase, onLine, onPlayback, onComplete, onPresent = () => false, allowVoice = () => true }) {
    Object.assign(this, { character, apiBase, onLine, onPlayback, onComplete, allowVoice });
    this.onPresent = onPresent;
    this.awaitingReply = false;
    this.audio = document.getElementById('storyAudio');
    this.root = document.getElementById('storyActors');
    this.entered = new Set(['stackchan', 'visitor']);
    this.epoch = 0;
    this.lineToken = 0;
    this.voice = true;
    this.paused = false;
    this.lines = [];
    this.index = -1;
    this.timer = null;
    this.walkMode = false;
    this.autoStage = false;
    this.walkActors = new Set();
    this.actorPositions = new Map();
    this.walkTimers = new Map();
    this.speechMotionFrame = 0;
    this.speechResize = new ResizeObserver(() => this.fitSpeech());
    this.speechResize.observe(document.getElementById('storyScene'));
    this.speechFonts = new MutationObserver(() => this.fitSpeech());
    this.speechFonts.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] });
    document.fonts.ready.then(() => this.fitSpeech());
    document.getElementById('storyNextBtn').onclick = () => this.next();
    document.getElementById('storyReplayBtn').onclick = () => this.replay();
    document.getElementById('storyPlayBtn').onclick = () => this.togglePause();
    document.getElementById('storyVoiceBtn').onclick = () => {
      if (!this.allowVoice()) return;
      this.voice = !this.voice;
      const button = document.getElementById('storyVoiceBtn');
      button.setAttribute('aria-pressed', String(this.voice));
      button.textContent = this.voice ? '语音开启' : '语音关闭';
      this.present(this.index, false);
    };
  }

  get voiceEnabled() { return this.voice && this.allowVoice(); }

  stop() {
    this.cancelEntry?.();
    if (!this.finished && this.index >= 0) this.onPlayback('interrupted', this.lines[this.index]);
    this.epoch += 1;
    this.lineToken += 1;
    this.cancelBuffering?.();
    this.controller?.abort();
    clearTimeout(this.timer);
    this.walkTimers.forEach((timer) => clearTimeout(timer));
    this.walkTimers.clear();
    if (this.speechMotionFrame) cancelAnimationFrame(this.speechMotionFrame);
    this.speechMotionFrame = 0;
    this.audio.onended = this.audio.onerror = this.audio.onplay = this.audio.onpause = null;
    this.audio.oncanplay = null;
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
    if (this.audio.dataset) delete this.audio.dataset.playbackToken;
    this.root.querySelectorAll('.story-actor').forEach((actor) => actor.classList.remove('voicing', 'is-walking'));
  }

  currentSpeechBubble() {
    return this.root.querySelector('.speaking .story-speech');
  }

  holdSpeechForVoice() {
    this.currentSpeechBubble()?.classList.add('speech-awaiting-voice');
  }

  revealSpeech() {
    this.currentSpeechBubble()?.classList.remove('speech-awaiting-voice');
  }

  clear() {
    this.stop();
    this.lines = []; this.urls = []; this.index = -1;
    this.finished = true; this.paused = false;
    this.root.replaceChildren();
    delete this.root.dataset.speaker;
  }

  start(lines, { resetCast = false, record = true } = {}) {
    this.stop();
    if (resetCast) this.entered = new Set(['stackchan', 'visitor']);
    this.lines = lines;
    this.index = -1;
    this.urls = [];
    this.urlPromises = [];
    this.paused = false;
    this.finished = false;
    this.voiceRequestDone = false;
    const epoch = this.epoch;
    this.controller = new AbortController();
    this.urlPromises = lines.map((line, index) => (
      this.loadVoiceForLine(line, index, this.controller.signal)
    ));
    Promise.allSettled(this.urlPromises).then(() => {
      if (epoch === this.epoch) this.voiceRequestDone = true;
    });
    this.present(0, record);
  }

  async loadVoiceForLine(line, index, signal) {
    if (!this.allowVoice() || line.character_id === 'visitor') return '';
    const epoch = this.epoch;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        const response = await fetch(`${this.apiBase}/api/world/tts`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
          body: JSON.stringify({
            turns: [{ speaker_id: line.character_id, text: line.text }],
          }),
        });
        if (response.ok) {
          const data = await response.json();
          const url = data.turns?.[0]?.audio_url || '';
          if (url) {
            if (epoch === this.epoch) this.urls[index] = url;
            return url;
          }
        } else if (![429, 500, 502, 503, 504].includes(response.status)) {
          return '';
        }
      } catch {
        if (signal?.aborted) return '';
      }
      if (attempt < 2) {
        await new Promise((resolve) => setTimeout(resolve, 350 * (attempt + 1)));
        if (signal?.aborted || epoch !== this.epoch) return '';
      }
    }
    return '';
  }

  async voiceUrl(index, current) {
    if (this.urls[index]) return this.urls[index];
    const pending = this.urlPromises[index];
    const url = pending ? await pending : '';
    return current() ? url : '';
  }

  pair(line) {
    const speaker = line.character_id;
    const listener = line.to || (speaker === 'stackchan'
      ? (this.entered.has('qianlong') ? 'qianlong' : 'visitor')
      : speaker === 'qianlong' ? 'stackchan' : this.entered.has('qianlong') ? 'qianlong' : 'stackchan');
    this.entered.add(speaker);
    this.entered.add(listener);
    const rank = (id) => id === 'stackchan' ? 0 : id === 'qianlong' ? 10 : 2;
    return [...new Set(line.participants || [speaker, listener])].slice(0, 2)
      .sort((a, b) => rank(a) - rank(b));
  }

  render(line) {
    const ids = [...this.pair(line)];
    if (this.walkMode) {
      this.walkActors.forEach((id) => {
        if (!ids.includes(id)) ids.push(id);
      });
    }
    this.root.dataset.speaker = line.character_id;
    // Keep existing nodes for actors who stay on stage, so entry isn't replayed every line.
    const existing = new Map([...this.root.children].map((node) => [node.dataset.characterId, node]));
    [...existing].forEach(([id, node]) => { if (!ids.includes(id)) node.remove(); });
    ids.forEach((id, index) => {
      const person = this.character(id);
      const speaking = id === line.character_id;
      let actor = existing.get(id) || this.ensureActor(id);
      actor.style.order = index;
      const position = this.autoStage ? this.autoPositionFor(id, line) : this.actorPositions.get(id);
      if (this.autoStage) {
        this.applyActorPosition(actor, position, { animate: true });
        requestAnimationFrame(() => this.clampActorToStage(actor));
      }
      actor.dataset.side = position ? (position.x < 50 ? 'left' : 'right') : index === 0 ? 'left' : 'right';
      actor.dataset.characterState = speaking ? 'speaking' : 'listening';
      actor.dataset.motion = speaking ? line.action || (id === 'tang_ying' && /臣在|遵旨/.test(line.text)
        ? 'bow' : line.text.includes('？') ? 'curious' : id === 'stackchan' ? 'wave' : 'explain') : 'listen';
      actor.classList.toggle('speaking', speaking);
      actor.classList.remove('voicing');
      actor.querySelector('.story-speech').hidden = !speaking;
      actor.querySelector('.story-speech p').textContent = speaking ? line.text : '';
    });
    this.speechPageIndex = 0;
    this.speechText = line.text;
    this.fitSpeech();
  }

  fitSpeech() {
    const actor = this.root.querySelector('.speaking');
    if (!actor || !this.speechText || !this.root.clientHeight) return;
    const bubble = actor.querySelector('.story-speech');
    const text = bubble.querySelector('p');
    const navigation = bubble.querySelector('.story-speech-pages');
    this.root.style.removeProperty('--fitted-portrait-height');
    const portrait = parseFloat(getComputedStyle(actor.querySelector('img')).height) || 0;
    const gap = parseFloat(getComputedStyle(actor).rowGap) || 0;
    const fixed = actor.querySelector('.story-actor-name').getBoundingClientRect().height + gap * 2;
    const clearance = parseFloat(getComputedStyle(bubble).marginBottom) || 0;
    const availableHeight = this.autoStage ? this.root.clientHeight * .88 - 12 - clearance : this.root.clientHeight;
    navigation.hidden = true;
    text.textContent = this.speechText;
    this.speechPages = [this.speechText];
    const fullHeight = bubble.getBoundingClientRect().height;
    const lineHeight = parseFloat(getComputedStyle(text).lineHeight) || 24;
    const readableBubble = Math.min(fullHeight, fullHeight - text.getBoundingClientRect().height + lineHeight * 2 + 40);
    const minimumPortrait = Math.min(portrait, 110, this.root.clientHeight * .25,
      Math.max(0, availableHeight - fixed - readableBubble));
    const budget = availableHeight - fixed - minimumPortrait;
    // Measure actual text at the selected font size; long lines page without scrolling or changing audio.
    if (bubble.getBoundingClientRect().height > budget + 1) {
      navigation.hidden = false;
      const characters = [...new Intl.Segmenter('zh', { granularity: 'grapheme' }).segment(this.speechText)].map((part) => part.segment);
      this.speechPages = [];
      let start = 0;
      while (start < characters.length) {
        let low = 1, high = characters.length - start, fit = 1;
        while (low <= high) {
          const length = Math.floor((low + high) / 2);
          text.textContent = characters.slice(start, start + length).join('');
          if (bubble.getBoundingClientRect().height <= budget + 1) { fit = length; low = length + 1; }
          else high = length - 1;
        }
        let part = characters.slice(start, start + fit).join('');
        const boundary = [...part.matchAll(/[。！？；，、]/g)].at(-1);
        if (start + fit < characters.length && boundary && boundary.index >= part.length * .6) {
          part = part.slice(0, boundary.index + 1);
          fit = [...new Intl.Segmenter('zh', { granularity: 'grapheme' }).segment(part)].length;
        }
        this.speechPages.push(part);
        start += fit;
      }
    }
    this.showSpeechPage(Math.min(this.speechPageIndex || 0, this.speechPages.length - 1));
    const available = availableHeight - fixed - bubble.getBoundingClientRect().height;
    const autoLimit = this.autoStage ? this.root.clientHeight * .46 : available;
    this.root.style.setProperty('--fitted-portrait-height', `${Math.max(0, Math.min(portrait, available, autoLimit))}px`);
    if (this.autoStage) this.positionSpeech();
    if (this.autoStage) requestAnimationFrame(() => this.clampActorToStage(actor));
  }

  showSpeechPage(index) {
    const bubble = this.root.querySelector('.speaking .story-speech');
    if (!bubble || !this.speechPages?.[index]) return;
    this.speechPageIndex = index;
    bubble.querySelector('p').textContent = this.speechPages[index];
    const navigation = bubble.querySelector('.story-speech-pages');
    navigation.hidden = this.speechPages.length < 2;
    navigation.querySelector('span').textContent = `${index + 1}/${this.speechPages.length}`;
    navigation.firstElementChild.disabled = index === 0;
    navigation.lastElementChild.disabled = index === this.speechPages.length - 1;
  }

  positionSpeech() {
    const actor = this.root.querySelector('.speaking');
    if (!actor || !this.autoStage || !this.root.clientWidth) return;
    const bubble = actor.querySelector('.story-speech');
    const root = this.root.getBoundingClientRect();
    const rect = actor.getBoundingClientRect();
    const width = bubble.getBoundingClientRect().width;
    const center = rect.left + rect.width / 2 - root.left;
    const bounded = Math.max(width / 2 + 8, Math.min(root.width - width / 2 - 8, center));
    bubble.style.setProperty('--speech-offset-x', `${bounded - center}px`);
  }

  trackSpeechMotion() {
    if (this.speechMotionFrame) return;
    const tick = () => {
      this.speechMotionFrame = 0;
      this.positionSpeech();
      if (this.walkTimers.size) this.speechMotionFrame = requestAnimationFrame(tick);
    };
    this.speechMotionFrame = requestAnimationFrame(tick);
  }

  ensureActor(characterId) {
    let actor = [...this.root.children].find((node) => node.dataset.characterId === characterId);
    if (actor) return actor;
    const person = this.character(characterId);
    actor = document.createElement('div');
    actor.className = 'story-actor actor-enter';
    actor.dataset.characterId = characterId;
    const bubble = document.createElement('div');
    bubble.className = 'story-speech';
    const name = document.createElement('strong');
    name.textContent = person.name;
    const text = document.createElement('p');
    const pages = document.createElement('div');
    pages.className = 'story-speech-pages';
    pages.hidden = true;
    const previous = document.createElement('button');
    previous.type = 'button';
    previous.className = 'story-tool';
    previous.textContent = '←';
    previous.title = previous.ariaLabel = '上一页台词';
    const count = document.createElement('span');
    count.setAttribute('aria-live', 'polite');
    const next = document.createElement('button');
    next.type = 'button';
    next.className = 'story-tool';
    next.textContent = '→';
    next.title = next.ariaLabel = '下一页台词';
    previous.onclick = () => this.showSpeechPage(this.speechPageIndex - 1);
    next.onclick = () => this.showSpeechPage(this.speechPageIndex + 1);
    pages.append(previous, count, next);
    bubble.append(name, text, pages);
    const image = document.createElement('img');
    image.src = person.portrait || '';
    image.alt = person.name;
    image.onerror = () => { image.hidden = true; actor.classList.add('portrait-missing'); };
    image.onload = () => { if (this.autoStage) requestAnimationFrame(() => this.clampActorToStage(actor)); };
    const label = document.createElement('span');
    label.className = 'story-actor-name';
    label.textContent = person.name;
    actor.append(bubble, image, label);
    this.root.append(actor);
    const position = this.actorPositions.get(characterId);
    if (position) this.applyActorPosition(actor, position);
    return actor;
  }

  enableWalkMode({ visitorId = "visitor", guideId = null, playerStart, guideStart } = {}) {
    if (!guideId) return;
    this.walkMode = true;
    this.walkActors = new Set([visitorId, guideId]);
    this.root.classList.add("is-walkable");
    this.applyActorPosition(this.ensureActor(visitorId), {
      x: Number(playerStart?.x ?? .28) * 100,
      y: Number(playerStart?.y ?? .82) * 100,
    });
    this.applyActorPosition(this.ensureActor(guideId), {
      x: Number(guideStart?.x ?? .68) * 100,
      y: Number(guideStart?.y ?? .8) * 100,
    });
  }

  enableAutoStaging() {
    this.walkMode = true;
    this.autoStage = true;
    this.walkActors.clear();
    this.actorPositions.clear();
    this.root.classList.add("is-walkable");
  }

  autoPositionFor(characterId, line) {
    const speaker = line.character_id;
    const speakerRight = speaker !== "visitor" && speaker !== "stackchan";
    if (characterId === speaker) {
      return {
        x: speaker === "visitor" ? 28 : speaker === "stackchan" ? 22 : 72,
        y: 88,
      };
    }
    return {
      x: speakerRight ? 28 : 72,
      y: 90,
    };
  }

  disableWalkMode() {
    this.walkMode = false;
    this.autoStage = false;
    this.walkActors.clear();
    this.actorPositions.clear();
    this.root.classList.remove("is-walkable");
    this.walkTimers.forEach((timer) => clearTimeout(timer));
    this.walkTimers.clear();
  }

  applyActorPosition(actor, { x, y }, { animate = false } = {}) {
    if (!actor) return;
    const safeX = Math.min(88, Math.max(12, Number(x) || 50));
    const safeY = Math.min(92, Math.max(56, Number(y) || 82));
    const previous = this.actorPositions.get(actor.dataset.characterId);
    if (animate && previous && (Math.abs(previous.x - safeX) > 1 || Math.abs(previous.y - safeY) > 1)) {
      actor.classList.add("is-walking");
      clearTimeout(this.walkTimers.get(actor.dataset.characterId));
      this.walkTimers.set(actor.dataset.characterId, setTimeout(() => {
        actor.classList.remove("is-walking");
        this.walkTimers.delete(actor.dataset.characterId);
      }, 820));
      this.trackSpeechMotion();
    }
    actor.style.setProperty("--actor-x", `${safeX}%`);
    actor.style.setProperty("--actor-y", `${safeY}%`);
    actor.dataset.side = safeX < 50 ? "left" : "right";
    this.actorPositions.set(actor.dataset.characterId, { x: safeX, y: safeY });
  }

  clampActorToStage(actor) {
    if (!actor?.isConnected || !this.autoStage) return;
    const rootRect = this.root.getBoundingClientRect();
    const actorRect = actor.getBoundingClientRect();
    const footerRect = document.querySelector('.story-choice-panel')?.getBoundingClientRect();
    const limit = Math.min(rootRect.bottom, footerRect?.top || rootRect.bottom) - 8;
    const overflow = actorRect.bottom - limit;
    if (overflow <= 0 || !rootRect.height) return;
    const current = this.actorPositions.get(actor.dataset.characterId);
    if (!current) return;
    this.applyActorPosition(actor, {
      x: current.x,
      y: Math.max(40, current.y - overflow / rootRect.height * 100),
    });
  }

  moveActor(characterId, x, y) {
    if (!this.walkMode) return false;
    const actor = this.ensureActor(characterId);
    if (!actor) return false;
    clearTimeout(this.walkTimers.get(characterId));
    actor.classList.add("is-walking");
    this.applyActorPosition(actor, { x, y });
    this.walkTimers.set(characterId, setTimeout(() => {
      actor.classList.remove("is-walking");
      this.walkTimers.delete(characterId);
    }, 820));
    return true;
  }

  status(text) {
    document.getElementById('storyTurn').textContent = text;
    document.getElementById('storyPlayBtn').textContent = this.paused ? '继续播放' : '暂停';
    document.getElementById('storyNextBtn').disabled = this.index >= this.lines.length - 1;
  }

  advanceAfterReading(line, current) {
    if (!line?.notice && !line?.onAdvance) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      if (current() && !this.paused) this.next();
    }, 1700);
  }

  async present(index, record = true) {
    if (index < 0 || index >= this.lines.length) return;
    const epoch = this.epoch;
    const token = ++this.lineToken;
    this.cancelBuffering?.();
    clearTimeout(this.timer);
    this.audio.onended = this.audio.onerror = this.audio.onplay = this.audio.onpause = null;
    this.audio.oncanplay = null;
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
    this.index = index;
    this.paused = false;
    this.finished = false;
    const line = this.lines[index];
    if (line.walkIn && !line.arrived) {
      const current = () => epoch === this.epoch && token === this.lineToken;
      this.cancelEntry?.();
      await line.walkIn(current);
      if (!current()) return;
      line.arrived = true;
    }
    this.render(line);
    this.awaitingReply = Boolean(this.onPresent(line));
    this.onPlayback('displayed', line);
    if (record) this.onLine(line);
    const name = this.character(line.character_id).name;
    const current = () => epoch === this.epoch && token === this.lineToken;
    if (!this.voiceEnabled || line.character_id === 'visitor') {
      this.revealSpeech();
      this.status(`${name} · 文字对话`);
      this.advanceAfterReading(line, current);
      if (!line.onAdvance && index === this.lines.length - 1) this.complete();
      return;
    }
    // Text is always available immediately. Audio requests and media buffering
    // may take longer on a congested connection, but that must never hide the
    // dialogue or stop the visitor from reading and choosing the next action.
    this.revealSpeech();
    this.status(`${name} · 正在准备语音`);
    const url = await this.voiceUrl(index, current);
    if (!current()) return;
    if (!url) {
      this.revealSpeech();
      this.status('本句语音暂不可用，可阅读气泡或继续下一句');
      this.advanceAfterReading(line, current);
      this.onPlayback('failed', line);
      return;
    }
    this.audio.src = new URL(url, this.apiBase).href;
    if (this.audio.dataset) this.audio.dataset.playbackToken = `${epoch}:${token}`;
    this.audio.onplay = () => {
      if (!current()) return;
      this.revealSpeech();
      this.root.querySelector('.speaking')?.classList.add('voicing');
      this.status(`${name} · 正在说话`);
      this.onPlayback('playing', line);
    };
    this.audio.onpause = () => {
      if (current()) this.root.querySelector('.speaking')?.classList.remove('voicing');
    };
    this.audio.onerror = () => {
      if (!current()) return;
      this.revealSpeech();
      this.status('本句语音加载失败，可重听或继续');
      this.advanceAfterReading(line, current);
      this.onPlayback('failed', line);
    };
    this.audio.onended = () => {
      if (!current()) return;
      this.root.querySelector('.speaking')?.classList.remove('voicing');
      this.onPlayback('completed', line);
      if (line.onAdvance) return this.next();
      if (this.awaitingReply) this.status('轮到你接话');
      else if (index < this.lines.length - 1) {
        this.status('对方正在接话……');
        this.timer = setTimeout(() => { if (current() && !this.paused) this.next(); }, 650);
      } else this.complete();
    };
    if (this.paused) this.status('已暂停');
    else {
      const ready = await this.waitUntilPlayable(current);
      if (!current() || this.paused) return;
      if (!ready) {
        this.revealSpeech();
        this.status('本句语音暂时无法加载，可阅读气泡或点击重听');
        this.advanceAfterReading(line, current);
        this.onPlayback('failed', line);
        return;
      }
      try {
        this.audio.currentTime = 0;
      } catch {
        // Some browsers reject a seek before metadata; playback still starts from zero.
      }
      this.playAudio(current);
    }
  }

  async waitUntilPlayable(current = () => true) {
    if (this.audio.readyState >= 2) return current();
    return new Promise((resolve) => {
      let finished = false;
      const finish = (ready) => {
        if (finished) return;
        finished = true;
        this.audio.removeEventListener("canplay", onReady);
        this.audio.removeEventListener("loadeddata", onReady);
        this.audio.removeEventListener("error", onError);
        if (this.cancelBuffering === onError) this.cancelBuffering = null;
        resolve(Boolean(ready) && current());
      };
      const onReady = () => finish(true);
      const onError = () => finish(false);
      this.cancelBuffering = onError;
      this.audio.addEventListener("canplay", onReady, { once: true });
      this.audio.addEventListener("loadeddata", onReady, { once: true });
      this.audio.addEventListener("error", onError, { once: true });
    });
  }

  async playAudio(current) {
    const epoch = this.epoch;
    const token = this.lineToken;
    current ||= () => epoch === this.epoch && token === this.lineToken;
    if (!current() || this.paused || !this.allowVoice()) return;
    try {
      await this.audio.play();
    } catch {
      if (!current()) return;
      this.paused = true;
      this.revealSpeech();
      if (this.lines[this.index]?.onAdvance) {
        this.paused = false;
        this.status('文字对话');
        this.advanceAfterReading(this.lines[this.index], current);
        return;
      }
      this.status('点击“继续播放”开启本句语音');
    }
  }

  complete() {
    if (this.awaitingReply) { this.status('轮到你接话'); return; }
    this.finished = true;
    this.status('轮到来客作选择');
    this.onComplete();
  }

  next() {
    if (!this.voiceEnabled && this.index >= 0) this.onPlayback('completed', this.lines[this.index]);
    const advance = this.lines[this.index]?.onAdvance;
    if (advance) {
      clearTimeout(this.timer);
      return advance();
    }
    if (this.index + 1 < this.lines.length) this.present(this.index + 1);
  }

  append(line) {
    if (!line?.text) return;
    const index = this.lines.length;
    this.lines.push(line);
    this.urlPromises[index] = this.loadVoiceForLine(line, index, this.controller?.signal);
    if (this.finished) {
      this.present(index);
    } else {
      this.status(this.lines[this.index]?.character_id === line.character_id
        ? '这段话后还有一句补充'
        : '对方准备接一句');
    }
  }

  replay() {
    if (this.voiceEnabled && (!this.urls[this.index] || this.audio.error)) {
      const epoch = this.epoch;
      this.voiceRequestDone = false;
      this.urlPromises[this.index] = this.loadVoiceForLine(
        this.lines[this.index],
        this.index,
        this.controller?.signal,
      );
      this.urlPromises[this.index].then(() => {
        if (epoch === this.epoch) this.voiceRequestDone = true;
      });
    }
    this.present(this.index, false);
  }

  togglePause() {
    this.paused = !this.paused;
    clearTimeout(this.timer);
    if (this.paused) {
      this.audio.pause();
      this.revealSpeech();
      this.status('已暂停');
      this.onPlayback('paused', this.lines[this.index]);
    } else if (this.audio.ended && !this.finished) this.next();
    else if (this.audio.getAttribute('src')) this.playAudio();
    else {
      this.status(this.voiceEnabled ? '正在准备语音' : '文字对话');
      const token = this.lineToken;
      this.advanceAfterReading(this.lines[this.index], () => token === this.lineToken);
    }
  }
};
