/* A cancellable, single-channel scene player. All motion is browser-only. */
window.PalaceStoryStage = class PalaceStoryStage {
  constructor({ character, apiBase, onLine, onPlayback, onComplete }) {
    Object.assign(this, { character, apiBase, onLine, onPlayback, onComplete });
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
    this.speechResize = new ResizeObserver(() => this.fitSpeech());
    this.speechResize.observe(document.getElementById('storyScene'));
    this.speechFonts = new MutationObserver(() => this.fitSpeech());
    this.speechFonts.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] });
    document.fonts.ready.then(() => this.fitSpeech());
    document.getElementById('storyNextBtn').onclick = () => this.next();
    document.getElementById('storyReplayBtn').onclick = () => this.replay();
    document.getElementById('storyPlayBtn').onclick = () => this.togglePause();
    document.getElementById('storyVoiceBtn').onclick = () => {
      this.voice = !this.voice;
      const button = document.getElementById('storyVoiceBtn');
      button.setAttribute('aria-pressed', String(this.voice));
      button.textContent = this.voice ? '语音开启' : '语音关闭';
      this.present(this.index, false);
    };
  }

  stop() {
    if (!this.finished && this.index >= 0) this.onPlayback('interrupted', this.lines[this.index]);
    this.epoch += 1;
    this.lineToken += 1;
    this.controller?.abort();
    clearTimeout(this.timer);
    this.audio.onended = this.audio.onerror = this.audio.onplay = this.audio.onpause = null;
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
    this.root.querySelectorAll('.story-actor').forEach((actor) => actor.classList.remove('voicing'));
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
    if (line.character_id === 'visitor') return '';
    const epoch = this.epoch;
    try {
      const response = await fetch(`${this.apiBase}/api/world/tts`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
        body: JSON.stringify({
          turns: [{ speaker_id: line.character_id, text: line.text }],
        }),
      });
      if (!response.ok) return '';
      const data = await response.json();
      const url = data.turns?.[0]?.audio_url || '';
      if (epoch === this.epoch) this.urls[index] = url;
      return url;
    } catch {
      return '';
    }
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
    const ids = this.pair(line);
    this.root.dataset.speaker = line.character_id;
    // Keep existing nodes for actors who stay on stage, so entry isn't replayed every line.
    const existing = new Map([...this.root.children].map((node) => [node.dataset.characterId, node]));
    [...existing].forEach(([id, node]) => { if (!ids.includes(id)) node.remove(); });
    ids.forEach((id, index) => {
      const person = this.character(id);
      const speaking = id === line.character_id;
      let actor = existing.get(id);
      if (!actor) {
        actor = document.createElement('div');
        actor.className = 'story-actor actor-enter';
        actor.dataset.characterId = id;
        const bubble = document.createElement('div');
        bubble.className = 'story-speech';
        const name = document.createElement('strong');
        name.textContent = person.name;
        const text = document.createElement('p');
        const pages = document.createElement('div'); pages.className = 'story-speech-pages'; pages.hidden = true;
        const previous = document.createElement('button'); previous.type = 'button'; previous.className = 'story-tool';
        previous.textContent = '←'; previous.title = previous.ariaLabel = '上一页台词';
        const count = document.createElement('span'); count.setAttribute('aria-live', 'polite');
        const next = document.createElement('button'); next.type = 'button'; next.className = 'story-tool';
        next.textContent = '→'; next.title = next.ariaLabel = '下一页台词';
        previous.onclick = () => this.showSpeechPage(this.speechPageIndex - 1);
        next.onclick = () => this.showSpeechPage(this.speechPageIndex + 1);
        pages.append(previous, count, next);
        bubble.append(name, text, pages);
        const image = document.createElement('img');
        image.src = person.portrait || '';
        image.alt = person.name;
        image.onerror = () => { image.hidden = true; actor.classList.add('portrait-missing'); };
        const label = document.createElement('span');
        label.className = 'story-actor-name';
        label.textContent = person.name;
        actor.append(bubble, image, label);
        this.root.append(actor);
      }
      actor.style.order = index;
      actor.dataset.side = index === 0 ? 'left' : 'right';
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
    const minimumPortrait = Math.min(portrait, 110, this.root.clientHeight * .25);
    const budget = this.root.clientHeight - fixed - minimumPortrait;
    navigation.hidden = true;
    text.textContent = this.speechText;
    this.speechPages = [this.speechText];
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
    const available = this.root.clientHeight - fixed - bubble.getBoundingClientRect().height;
    this.root.style.setProperty('--fitted-portrait-height', `${Math.max(0, Math.min(portrait, available))}px`);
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

  status(text) {
    document.getElementById('storyTurn').textContent = text;
    document.getElementById('storyPlayBtn').textContent = this.paused ? '继续播放' : '暂停';
    document.getElementById('storyNextBtn').disabled = this.index >= this.lines.length - 1;
  }

  async present(index, record = true) {
    if (index < 0 || index >= this.lines.length) return;
    const epoch = this.epoch;
    const token = ++this.lineToken;
    clearTimeout(this.timer);
    this.audio.onended = this.audio.onerror = this.audio.onplay = this.audio.onpause = null;
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
    this.index = index;
    this.paused = false;
    this.finished = false;
    const line = this.lines[index];
    this.render(line);
    this.onPlayback('displayed', line);
    if (record) this.onLine(line);
    const name = this.character(line.character_id).name;
    const current = () => epoch === this.epoch && token === this.lineToken;
    if (!this.voice || line.character_id === 'visitor') {
      this.status(`${name} · 文字对话`);
      if (index === this.lines.length - 1) this.complete();
      return;
    }
    this.status(`${name} · 正在准备语音`);
    const url = await this.voiceUrl(index, current);
    if (!current()) return;
    if (!url) {
      this.status('本句语音暂不可用，可阅读气泡或继续下一句');
      this.onPlayback('failed', line);
      return;
    }
    this.audio.src = new URL(url, this.apiBase).href;
    this.audio.onplay = () => {
      if (!current()) return;
      this.root.querySelector('.speaking')?.classList.add('voicing');
      this.status(`${name} · 正在说话`);
      this.onPlayback('playing', line);
    };
    this.audio.onpause = () => {
      if (current()) this.root.querySelector('.speaking')?.classList.remove('voicing');
    };
    this.audio.onerror = () => {
      if (!current()) return;
      this.status('本句语音加载失败，可重听或继续');
      this.onPlayback('failed', line);
    };
    this.audio.onended = () => {
      if (!current()) return;
      this.root.querySelector('.speaking')?.classList.remove('voicing');
      this.onPlayback('completed', line);
      if (index < this.lines.length - 1) {
        this.status('对方正在接话……');
        this.timer = setTimeout(() => { if (current() && !this.paused) this.next(); }, 650);
      } else this.complete();
    };
    if (this.paused) this.status('已暂停');
    else this.playAudio(current);
  }

  async playAudio(current) {
    const epoch = this.epoch;
    const token = this.lineToken;
    current ||= () => epoch === this.epoch && token === this.lineToken;
    try {
      await this.audio.play();
    } catch {
      if (!current()) return;
      this.paused = true;
      this.status('点击“继续播放”开启本句语音');
    }
  }

  complete() {
    this.finished = true;
    this.status('轮到来客作选择');
    this.onComplete();
  }

  next() {
    if (!this.voice && this.index >= 0) this.onPlayback('completed', this.lines[this.index]);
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
    if (this.voice && (!this.urls[this.index] || this.audio.error)) {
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
      this.status('已暂停');
      this.onPlayback('paused', this.lines[this.index]);
    } else if (this.audio.ended && !this.finished) this.next();
    else if (this.audio.getAttribute('src')) this.playAudio();
    else this.status(this.voice ? '正在准备语音' : '文字对话');
  }
};
