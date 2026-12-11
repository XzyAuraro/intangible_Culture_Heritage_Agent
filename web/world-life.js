/* One visit record view and a cancellable voice channel for the shared opening. */
window.PalaceWorldLife = class PalaceWorldLife {
  constructor({ character, apiBase, galleryName, onOpen, onClose } = {}) {
    this.character = character;
    this.apiBase = apiBase || '';
    this.galleryName = galleryName;
    this.onOpen = onOpen || (() => {});
    this.onClose = onClose || (() => {});
    this.root = document.getElementById('worldLifeOverlay');
    this.audioToken = 0;
    this.audioController = null;
    document.getElementById('worldLifeCloseBtn').onclick = () => this.close();
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && this.root.classList.contains('active')) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.close();
      }
    });
  }

  openMemory(worldState = this.worldState) {
    this.worldState = worldState || {};
    this.onOpen();
    this.renderMemory();
    this.root.classList.add('active');
    this.root.setAttribute('aria-hidden', 'false');
    document.body.dataset.worldLifeOpen = 'true';
    requestAnimationFrame(() => document.getElementById('worldLifeCloseBtn').focus({ preventScroll: true }));
  }

  async playAudio(line) {
    this.stopAudio();
    if (!line?.text || line.character_id === 'visitor') return;
    const token = this.audioToken;
    const controller = new AbortController();
    this.audioController = controller;
    try {
      const response = await fetch(`${this.apiBase}/api/world/tts`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify({ turns: [{ speaker_id: line.character_id, text: line.text }] }),
      });
      if (!response.ok || token !== this.audioToken) return;
      const data = await response.json();
      const url = data.turns?.[0]?.audio_url;
      const audio = document.getElementById('worldLifeAudio');
      if (!url || token !== this.audioToken) return;
      audio.src = new URL(url, this.apiBase || location.origin).href;
      audio.load();
      const ready = await new Promise((resolve) => {
        if (audio.readyState >= 2) return resolve(true);
        const finish = (value) => {
          clearTimeout(timer);
          audio.removeEventListener('canplay', ready);
          audio.removeEventListener('error', failed);
          controller.signal.removeEventListener('abort', failed);
          resolve(value);
        };
        const ready = () => finish(true);
        const failed = () => finish(false);
        const timer = setTimeout(failed, 5000);
        audio.addEventListener('canplay', ready, { once: true });
        audio.addEventListener('error', failed, { once: true });
        controller.signal.addEventListener('abort', failed, { once: true });
        if (controller.signal.aborted) failed();
      });
      if (ready && token === this.audioToken) await audio.play();
    } catch {
      // The current line remains readable if voice synthesis or playback fails.
    }
  }

  stopAudio() {
    this.audioToken += 1;
    this.audioController?.abort();
    this.audioController = null;
    const audio = document.getElementById('worldLifeAudio');
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
  }

  renderMemory() {
    const allowed = new Set(['visitor_question', 'answer_given', 'visitor_correction', 'understanding_need']);
    const letters = (this.worldState.human_book?.entries || []).map((entry) => ({ ...entry, type: 'human_letter', actor_id: 'visitor' }));
    const opening = (this.worldState.event_log || []).filter((event) => event.type === 'opening_visitor_reply' && event.text).slice(-10).reverse()
      .map((event) => ({ ...event, type: 'visitor_question', actor_id: 'visitor', topic: '游客回应', context_name: '入宫相遇' }));
    const entries = [...letters, ...opening, ...(this.worldState.memory_events || []).filter((event) => allowed.has(event.type) && event.text).slice(-30).reverse()];
    const mount = document.getElementById('worldLifeMemoryList');
    if (!entries.length) {
      const empty = document.createElement('p');
      empty.className = 'memory-empty';
      empty.textContent = '这一页还空着。先去馆里走走，和故人聊聊吧。';
      mount.replaceChildren(empty);
      return;
    }
    const labels = { human_letter: '你确认留下的回信', visitor_question: '你曾问', answer_given: '故人答', visitor_correction: '你的补充', understanding_need: '继续聊聊' };
    mount.replaceChildren(...entries.map((event) => {
      const item = document.createElement('article');
      item.className = 'memory-entry';
      item.dataset.type = event.type;
      const meta = document.createElement('span');
      meta.textContent = `${event.context_name || this.galleryName(event.gallery_id || 'ceramics')} · ${event.topic === '游客回应' ? '你的看法' : labels[event.type]}`;
      const body = document.createElement('div');
      const speaker = document.createElement('strong');
      speaker.textContent = event.actor_id === 'visitor' ? '你' : this.character(event.actor_id).name;
      const text = document.createElement('p');
      text.textContent = event.text;
      body.append(speaker, text);
      item.append(meta, body);
      return item;
    }));
  }

  close() {
    this.stopAudio();
    this.root.classList.remove('active');
    this.root.setAttribute('aria-hidden', 'true');
    delete document.body.dataset.worldLifeOpen;
    this.onClose();
  }
};
