/* A continuously advancing living world, its records, and a cancellable voice channel. */
window.PalaceWorldLife = class PalaceWorldLife {
  constructor({ character, apiBase, sessionId, galleryName, onOpen, onClose } = {}) {
    this.character = character;
    this.apiBase = apiBase || '';
    this.sessionId = sessionId;
    this.galleryName = galleryName;
    this.onOpen = onOpen || (() => {});
    this.onClose = onClose || (() => {});
    this.root = document.getElementById('worldLifeOverlay');
    this.title = document.getElementById('worldLifeTitle');
    this.subtitle = document.getElementById('worldLifeSubtitle');
    this.eyebrow = document.getElementById('worldLifeEyebrow');
    this.backBtn = document.getElementById('worldLifeBackBtn');
    this.views = {
      hub: document.getElementById('worldLifeHubView'),
      story: document.getElementById('worldLifeStoryView'),
      station: document.getElementById('worldLifeStationView'),
      memory: document.getElementById('worldLifeMemoryView'),
      history: document.getElementById('worldLifeHistoryView'),
    };
    this.data = null;
    this.living = null;
    this.activeLocationId = null;
    this.activeActorId = null;
    this.lastRenderedEventId = null;
    this.historyWindowMinutes = 1440;
    this.askingLiving = false;
    this.actionEpoch = 0;
    this.actionControllers = new Set();
    this.audioToken = 0;
    this.audioController = null;
    document.getElementById('worldLifeCloseBtn').onclick = () => this.close();
    this.backBtn.onclick = () => this.openHub();
    document.getElementById('hubMemoryBtn').onclick = () => this.openMemory(this.worldState);
    document.getElementById('stationMemoryBtn').onclick = () => this.openMemory(this.worldState);
    document.getElementById('stationStoryBtn').onclick = () => this.observeStation();
    document.getElementById('stationWaitBtn').onclick = () => this.advanceLiving(15);
    document.getElementById('worldLifeNextBtn').onclick = () => this.advanceLiving(15);
    document.getElementById('worldLifeHistoryBtn').onclick = () => this.openHistory();
    document.getElementById('worldLifeTalkForm').onsubmit = (event) => {
      event.preventDefault();
      this.askLiving(false);
    };
    document.getElementById('worldLifeRelayBtn').onclick = () => this.askLiving(true);
    document.getElementById('worldLifeHistoryWindows').onclick = (event) => {
      const button = event.target.closest('[data-history-minutes]');
      if (!button) return;
      this.historyWindowMinutes = Number(button.dataset.historyMinutes) || 1440;
      this.$('worldLifeHistoryWindows').querySelectorAll('button').forEach((item) => {
        item.classList.toggle('active', item === button);
      });
      this.renderHistory();
    };
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && this.root.classList.contains('active')) {
        event.preventDefault();
        event.stopImmediatePropagation();
        this.close();
      }
    });
  }

  $(id) {
    return document.getElementById(id);
  }

  configure(data = {}) {
    this.data = data;
    if (data.hub?.background) this.$('worldLifeBackdrop').src = data.hub.background;
    this.renderResidences(data.residences || []);
  }

  updateLiving(snapshot) {
    if (!snapshot) return;
    this.living = snapshot;
    this.updateClock();
    this.renderResidences(this.data?.residences || []);
    this.renderFeed();
    if (!this.$('worldLifeStationView').hidden) {
      this.renderLetters();
      this.renderStationTimeline();
    }
    if (this.activeLocationId && !this.$('worldLifeStoryView').hidden) {
      this.$('worldLifeStoryProgress').textContent = this.living?.clock?.label || '留光历';
      this.renderConversation();
      const latestEventId = this.living?.recent_events?.[0]?.id || null;
      if (latestEventId && latestEventId !== this.lastRenderedEventId) {
        this.lastRenderedEventId = latestEventId;
        this.renderLiveMoment(false);
      }
    }
    if (!this.$('worldLifeHistoryView').hidden) this.renderHistory();
  }

  updateClock() {
    const clock = this.living?.clock;
    const label = this.$('worldLifeClock');
    if (label) label.textContent = clock ? `${clock.label} · ${clock.phase}` : '留光历 · 时间尚未接通';
    const note = this.$('worldLifeClockNote');
    if (note && clock) note.textContent = '现实约 4 秒推进留光境 1 分钟 · 保存过去 24 小时生活记录';
  }

  async refreshLiving() {
    const query = new URLSearchParams({ session_id: this.sessionId });
    try {
      const response = await fetch(`${this.apiBase}/api/world/living?${query}`, { cache: 'no-store' });
      if (!response.ok) return this.living;
      this.updateLiving(await response.json());
    } catch {
      // Keep the last known moment; direct gallery browsing remains available.
    }
    return this.living;
  }

  async livingAction(action, options = {}) {
    const epoch = this.actionEpoch;
    const controller = new AbortController();
    this.actionControllers.add(controller);
    try {
      const response = await fetch(`${this.apiBase}/api/world/living/action`, {
        method: 'POST',
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: this.sessionId,
          action,
          location_id: options.locationId || null,
          character_id: options.characterId || null,
          text: options.text || '',
          trigger: options.trigger || 'visitor_action',
          letter_id: options.letterId || null,
          via_stackchan: Boolean(options.viaStackchan),
        }),
      });
      if (!response.ok) return null;
      const result = await response.json();
      if (epoch !== this.actionEpoch || controller.signal.aborted) return null;
      this.updateLiving(result.living);
      return result;
    } catch {
      return null;
    } finally {
      this.actionControllers.delete(controller);
    }
  }

  cancelPendingActions() {
    this.actionEpoch += 1;
    this.actionControllers.forEach((controller) => controller.abort());
    this.actionControllers.clear();
    this.askingLiving = false;
    this.$('worldLifeTalkBtn').disabled = false;
    this.$('worldLifeTalkBtn').textContent = '直接问 TA';
    this.$('worldLifeRelayBtn').disabled = false;
  }

  showView(name) {
    this.cancelPendingActions();
    Object.entries(this.views).forEach(([id, view]) => {
      if (view) view.hidden = id !== name;
    });
    this.backBtn.hidden = name === 'hub';
    this.stopAudio();
  }

  setOverlay(active) {
    this.root.classList.toggle('active', active);
    this.root.setAttribute('aria-hidden', String(!active));
    if (active) document.body.dataset.worldLifeOpen = 'true';
    else delete document.body.dataset.worldLifeOpen;
  }

  openHub({ worldState = this.worldState } = {}) {
    this.worldState = worldState || this.worldState;
    this.onOpen();
    this.setOverlay(true);
    this.eyebrow.textContent = '留光境 · 故人居所';
    this.title.textContent = this.data?.hub?.title || '故人小院';
    this.subtitle.textContent = '这里没有固定剧情。人物按自己的需求和手头的事生活，时间会继续往前走。';
    this.updateMemoryCount();
    this.updateClock();
    this.renderResidences(this.data?.residences || []);
    this.renderFeed();
    this.showView('hub');
    requestAnimationFrame(() => this.$('residenceGrid').querySelector('.residence-card')?.focus({ preventScroll: true }));
  }

  openStation({ worldState = this.worldState } = {}) {
    this.worldState = worldState || this.worldState;
    this.onOpen();
    this.setOverlay(true);
    this.eyebrow.textContent = '留光境 · 两界驿站';
    this.title.textContent = '留光驿';
    this.subtitle.textContent = 'StackChan 的居所。信件与观察来自真实发生的状态变化，不是预先排好的剧情。';
    this.renderLetters();
    this.renderStationTimeline();
    this.updateClock();
    this.showView('station');
    requestAnimationFrame(() => this.$('stationStoryBtn')?.focus({ preventScroll: true }));
  }

  openMemory(worldState = this.worldState) {
    this.worldState = worldState || {};
    this.onOpen();
    this.setOverlay(true);
    this.eyebrow.textContent = '当前会话 · 可追溯';
    this.title.textContent = '《人间书》';
    this.subtitle.textContent = '与故人说过的话、真实回答和确认留信，都留在这一页。';
    this.renderMemory();
    this.showView('memory');
    requestAnimationFrame(() => this.$('worldLifeMemoryView').focus({ preventScroll: true }));
  }

  openHistory() {
    this.onOpen();
    this.setOverlay(true);
    this.eyebrow.textContent = '留光境 · 生活档案';
    this.title.textContent = '过去发生了什么';
    this.subtitle.textContent = '按人物、地点和停留时间回看数字生命的生活轨迹。';
    this.historyWindowMinutes = 1440;
    this.$('worldLifeHistoryWindows').querySelectorAll('button').forEach((item) => {
      item.classList.toggle('active', Number(item.dataset.historyMinutes) === 1440);
    });
    this.renderHistory();
    this.showView('history');
    requestAnimationFrame(() => this.$('worldLifeHistoryView').focus({ preventScroll: true }));
  }

  historyTimeLabel(absoluteMinute) {
    const minute = Number(absoluteMinute) || 0;
    const day = Math.floor(minute / 1440) + 1;
    const minuteOfDay = ((minute % 1440) + 1440) % 1440;
    const hour = Math.floor(minuteOfDay / 60);
    return `第 ${day} 日 ${String(hour).padStart(2, '0')}:${String(minuteOfDay % 60).padStart(2, '0')}`;
  }

  renderHistory() {
    const living = this.living;
    if (!living) return;
    const now = Number(living.sim_minute ?? (Number(living.clock?.day || 1) * 1440 - 1440
      + Number(living.clock?.minute_of_day || 0)));
    const cutoff = now - this.historyWindowMinutes;
    const hours = this.historyWindowMinutes / 60;
    this.$('worldLifeHistoryRange').textContent = `过去 ${Number.isInteger(hours) ? hours : hours.toFixed(1)} 小时`;
    const records = (living.history?.activity_segments || [])
      .map((record) => {
        const rawEnd = record.end_minute == null ? now : Number(record.end_minute);
        return { ...record, _start: Number(record.start_minute), _end: rawEnd };
      })
      .filter((record) => record._end >= cutoff)
      .sort((left, right) => right._start - left._start);
    const grouped = new Map();
    records.forEach((record) => {
      if (!grouped.has(record.actor_id)) grouped.set(record.actor_id, []);
      grouped.get(record.actor_id).push(record);
    });
    const mount = this.$('worldLifeHistoryList');
    if (!grouped.size) {
      const empty = document.createElement('p');
      empty.className = 'world-life-history-empty';
      empty.textContent = '这个时间范围内还没有人物活动记录。';
      mount.replaceChildren(empty);
    } else {
      mount.replaceChildren(...[...grouped.entries()].map(([actorId, entries]) => {
        const person = this.character(actorId);
        const card = document.createElement('article');
        card.className = 'world-life-history-actor';
        const head = document.createElement('header');
        const portrait = document.createElement('img');
        portrait.src = person.portrait || '';
        portrait.alt = '';
        const copy = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = person.name || actorId;
        const count = document.createElement('span');
        count.textContent = `${entries.length} 段活动`;
        copy.append(name, count);
        head.append(portrait, copy);
        const list = document.createElement('ol');
        entries.forEach((record) => {
          const item = document.createElement('li');
          const time = document.createElement('time');
          const start = Math.max(cutoff, record._start);
          time.textContent = `${this.historyTimeLabel(start)} — ${record.end_minute == null ? '至今' : this.historyTimeLabel(record._end)}`;
          const detail = document.createElement('div');
          const place = document.createElement('strong');
          place.textContent = record.location_name || this.galleryName(record.location_id || '');
          const activity = document.createElement('p');
          activity.textContent = record.activity_label || '做着自己的事';
          const duration = document.createElement('small');
          duration.textContent = `停留约 ${Math.max(1, record._end - start)} 分钟 · ${record.mood || '平静'}`;
          detail.append(place, activity, duration);
          item.append(time, detail);
          list.append(item);
        });
        card.append(head, list);
        return card;
      }));
    }
    const events = (living.history?.events || []).filter((event) => Number(event.at_minute) >= cutoff);
    const eventMount = this.$('worldLifeHistoryEvents');
    if (!events.length) {
      eventMount.textContent = '这个时间范围内还没有共同事件。';
    } else {
      eventMount.replaceChildren(...events.map((event) => {
        const item = document.createElement('div');
        item.className = 'world-life-archive-event';
        const time = document.createElement('span');
        time.textContent = this.historyTimeLabel(event.at_minute);
        const text = document.createElement('p');
        text.textContent = event.label;
        item.append(time, text);
        return item;
      }));
    }
  }

  renderResidences(residences) {
    const mount = this.$('residenceGrid');
    mount.replaceChildren(...residences.map((residence) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'residence-card';
      button.dataset.tone = residence.tone || 'jade';
      const location = this.living?.locations?.[residence.id];
      const people = location?.actors || [];
      const lead = people[0] || null;
      const person = this.character(lead?.character_id || residence.character_id);
      const kicker = document.createElement('span');
      kicker.className = 'residence-kicker';
      kicker.textContent = people.length ? `${people.length} 人在此 · 此刻可见` : '此刻无人停留';
      const name = document.createElement('strong');
      name.textContent = residence.name;
      const status = document.createElement('p');
      status.textContent = people.length
        ? people.map((actor) => `${actor.name}正${actor.activity_label || '做着自己的事'}`).join('；')
        : '门开着，人物可能去了别处。稍后再来会看到不同状态。';
      const summary = document.createElement('small');
      summary.textContent = lead ? `心情：${lead.mood || '平静'} · 点开只观察此刻，不进入固定剧情` : residence.summary;
      const image = document.createElement('img');
      image.src = person.portrait || '';
      image.alt = person.name || '';
      button.append(kicker, name, status, summary, image);
      button.onclick = () => {
        if (residence.id === 'liuguang_yi') this.openStation();
        else this.openLivingPlace(residence.id);
      };
      return button;
    }));
  }

  renderFeed() {
    const mount = this.$('worldLifeFeed');
    if (!mount) return;
    const events = (this.living?.recent_events || []).slice(0, 5);
    mount.replaceChildren(...events.map((event) => {
      const item = document.createElement('div');
      item.className = 'world-life-feed-item';
      const time = document.createElement('span');
      time.textContent = event.at_minute != null ? this.minuteLabel(event.at_minute) : '此刻';
      const text = document.createElement('p');
      text.textContent = event.label || '留光境中发生了一件小事';
      item.append(time, text);
      return item;
    }));
  }

  minuteLabel(absoluteMinute) {
    const minute = ((Number(absoluteMinute) || 0) % 1440 + 1440) % 1440;
    const hour = Math.floor(minute / 60);
    return `${String(hour).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`;
  }

  async openLivingPlace(locationId) {
    this.activeLocationId = locationId;
    const location = this.living?.locations?.[locationId];
    const people = location?.actors || [];
    const residentProfileId = this.data?.residences?.find((item) => item.id === locationId)?.character_id;
    this.activeActorId = people[0]?.character_id || null;
    this.onOpen();
    this.setOverlay(true);
    this.eyebrow.textContent = '留光境 · 此刻正在发生';
    this.title.textContent = location?.name || '留光境';
    this.subtitle.textContent = '没有固定台词。你看到的是这个数字世界推进到现在的一刻。';
    this.$('worldLifeStoryPlace').textContent = location?.name || '留光境';
    this.$('worldLifeStoryProgress').textContent = this.living?.clock?.label || '留光历';
    this.$('worldLifeTalkInput').value = '';
    this.$('worldLifeNextBtn').hidden = false;
    this.$('worldLifeNextBtn').textContent = '继续观察';
    this.showView('story');
    this.renderLiveMoment(false);
    this.renderConversation();
    const result = people.length ? await this.livingAction('observe', {
      locationId,
      characterId: this.activeActorId,
      trigger: 'observation_room',
    }) : null;
    if (result?.utterance) this.showUtterance(result.utterance);
    if (!people.length) this.renderLiveMoment(false, residentProfileId);
  }

  renderLiveMoment(playVoice = true, emptyPortraitId = null) {
    const location = this.living?.locations?.[this.activeLocationId];
    const people = location?.actors || [];
    const actor = people.find((item) => item.character_id === this.activeActorId) || people[0];
    if (!actor) {
      const profile = this.character(this.activeActorId || emptyPortraitId || 'display_officer');
      this.$('worldLifeStoryPortrait').src = profile.portrait || '';
      this.$('worldLifeStoryPortrait').alt = profile.name || '';
      this.$('worldLifeStorySpeaker').textContent = profile.name || '留光境';
      this.$('worldLifeLine').textContent = '这里此刻没有人停留。门没有关，人物也许稍后会回来。';
      this.$('worldLifeAmbient').textContent = location?.summary || '';
      this.$('worldLifeRoomCast').replaceChildren();
      return;
    }
    this.activeActorId = actor.character_id;
    const person = this.character(actor.character_id);
    this.$('worldLifeStoryPortrait').src = person.portrait || '';
    this.$('worldLifeStoryPortrait').alt = person.name || '';
    this.$('worldLifeStorySpeaker').textContent = person.name || actor.character_id;
    this.$('worldLifeStoryProgress').textContent = this.living?.clock?.label || '留光历';
    this.$('worldLifeAmbient').textContent = `${location.name} · ${actor.period_label || '时代边界'} · ${actor.mood || '平静'}`;
    const line = actor.activity_label || '正在做自己的事。';
    this.$('worldLifeLine').textContent = `${person.name}${line}。`;
    this.$('worldLifeRoomCast').replaceChildren(...people.map((resident, index) => {
      const residentPerson = this.character(resident.character_id);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'world-life-room-person';
      button.classList.toggle('active', resident.character_id === actor.character_id);
      button.style.setProperty('--cast-index', String(index));
      const avatar = document.createElement('img');
      avatar.src = residentPerson.portrait || '';
      avatar.alt = '';
      const copy = document.createElement('span');
      copy.textContent = `${resident.name} · ${resident.activity_label || '做着自己的事'}`;
      button.append(avatar, copy);
      button.onclick = () => this.focusResident(resident.character_id);
      return button;
    }));
    if (playVoice) this.playAudio({ character_id: actor.character_id, text: line });
  }

  async focusResident(characterId) {
    this.cancelPendingActions();
    this.stopAudio();
    this.activeActorId = characterId;
    this.renderLiveMoment(false);
    const result = await this.livingAction('observe', {
      locationId: this.activeLocationId,
      characterId,
      trigger: 'observation_focus',
    });
    if (result?.utterance) {
      this.showUtterance(result.utterance);
    }
  }

  showUtterance(utterance) {
    if (!utterance?.text) return;
    const person = this.character(utterance.actor_id);
    this.$('worldLifeStoryPortrait').src = person.portrait || '';
    this.$('worldLifeStoryPortrait').alt = person.name || '';
    this.$('worldLifeStorySpeaker').textContent = utterance.name || person.name || utterance.actor_id;
    this.$('worldLifeLine').textContent = utterance.text;
    this.$('worldLifeStoryProgress').textContent = this.living?.clock?.label || '留光历';
    this.playAudio({ character_id: utterance.actor_id, text: utterance.text });
  }

  renderConversation() {
    const mount = this.$('worldLifeConversation');
    if (!mount) return;
    const messages = (this.living?.conversation || []).filter((item) => (
      !item.location_id || item.location_id === this.activeLocationId
    ));
    if (!messages.length) {
      mount.replaceChildren();
      mount.hidden = true;
      return;
    }
    mount.hidden = false;
    mount.replaceChildren(...messages.slice(-16).map((message) => {
      const item = document.createElement('div');
      item.className = 'world-life-conversation-line';
      item.classList.toggle('is-visitor', message.speaker_id === 'visitor');
      item.classList.toggle('is-stackchan', message.speaker_id === 'stackchan');
      const speaker = document.createElement('strong');
      speaker.textContent = message.speaker_id === 'visitor'
        ? (message.via_stackchan ? '你 · 经 StackChan 转达' : '你')
        : this.character(message.speaker_id).name;
      const text = document.createElement('p');
      text.textContent = message.text;
      item.append(speaker, text);
      return item;
    }));
    requestAnimationFrame(() => {
      mount.scrollTop = mount.scrollHeight;
    });
  }

  async askLiving(viaStackchan = false) {
    if (this.askingLiving) return;
    const input = this.$('worldLifeTalkInput');
    const text = String(input.value || '').trim();
    if (!text || !this.activeActorId) return;
    this.cancelPendingActions();
    this.stopAudio();
    const epoch = this.actionEpoch;
    this.askingLiving = true;
    const direct = this.$('worldLifeTalkBtn');
    const relay = this.$('worldLifeRelayBtn');
    direct.disabled = true;
    relay.disabled = true;
    const label = direct.textContent;
    direct.textContent = viaStackchan ? '直接问 TA' : '等待回应…';
    const result = await this.livingAction('ask', {
      locationId: this.activeLocationId,
      characterId: this.activeActorId,
      text,
      trigger: viaStackchan ? 'stackchan_relay' : 'free_dialogue',
      viaStackchan,
    });
    if (epoch !== this.actionEpoch) return;
    this.askingLiving = false;
    direct.disabled = false;
    relay.disabled = false;
    direct.textContent = label;
    if (!result) return;
    input.value = '';
    this.renderConversation();
    const turns = result.turns || [];
    if (turns.length) this.showUtterance(turns.at(-1));
  }

  async advanceLiving(minutes = 15) {
    const result = await this.livingAction('wait', {
      locationId: this.activeLocationId,
      characterId: this.activeActorId,
      trigger: 'visitor_wait',
    });
    if (!result) return;
    this.renderLiveMoment(false);
    const events = this.living?.recent_events || [];
    if (events[0]?.label) this.$('worldLifeLine').textContent = events[0].label;
  }

  renderLetters() {
    const mount = this.$('stationLetters');
    const letters = this.living?.letters?.length ? this.living.letters : [];
    if (!letters.length) {
      const empty = document.createElement('p');
      empty.className = 'station-empty';
      empty.textContent = '驿站暂时没有新的来信。人物之间发生值得留下的事以后，信会自己到这里。';
      mount.replaceChildren(empty);
      return;
    }
    mount.replaceChildren(...letters.slice(0, 6).map((letter) => {
      const item = document.createElement('article');
      item.className = 'station-letter';
      item.classList.toggle('is-unread', !letter.read);
      const from = document.createElement('span');
      from.textContent = `来自 ${letter.from_name || this.character(letter.from_id).name} · ${letter.read ? '已读' : '未读'}`;
      const title = document.createElement('strong');
      title.textContent = letter.title;
      const text = document.createElement('p');
      text.textContent = letter.text;
      const actions = document.createElement('div');
      actions.className = 'station-letter-actions';
      const read = document.createElement('button');
      read.type = 'button';
      read.className = 'text-btn';
      read.textContent = letter.read ? '再读一遍' : '拆阅';
      read.onclick = async () => {
        const result = await this.livingAction('read_letter', { letterId: letter.id });
        if (result?.living) {
          this.renderLetters();
          this.renderStationTimeline();
        }
      };
      actions.append(read);
      item.append(from, title, text, actions);
      return item;
    }));
  }

  renderStationTimeline() {
    const mount = this.$('stationTimeline');
    if (!mount) return;
    const events = (this.living?.recent_events || []).slice(0, 8);
    if (!events.length) {
      const empty = document.createElement('p');
      empty.className = 'station-empty';
      empty.textContent = '还没有可记录的动静。留光境的钟刚开始走。';
      mount.replaceChildren(empty);
      return;
    }
    mount.replaceChildren(...events.map((event) => {
      const row = document.createElement('div');
      row.className = 'station-timeline-row';
      const time = document.createElement('span');
      time.textContent = this.minuteLabel(event.at_minute);
      const text = document.createElement('p');
      text.textContent = event.label;
      row.append(time, text);
      return row;
    }));
  }

  async observeStation() {
    const button = this.$('stationStoryBtn');
    button.disabled = true;
    button.textContent = '正在看小院动静…';
    const result = await this.livingAction('companion', {
      locationId: 'liuguang_yi',
      characterId: 'stackchan',
      trigger: 'station_observation',
    });
    button.disabled = false;
    button.textContent = '问问 StackChan 刚才发生了什么';
    if (result?.utterance) {
      this.$('stationGreeting').textContent = result.utterance.text;
      this.playAudio({ character_id: 'stackchan', text: result.utterance.text });
    }
  }

  updateMemoryCount() {
    const count = (this.worldState?.memory_events || []).length + (this.worldState?.human_book?.entries || []).length;
    this.$('hubMemoryCount').textContent = count ? `已保存 ${count} 条当前会话记录` : '还没有记录';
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
    this.cancelPendingActions();
    this.stopAudio();
    this.setOverlay(false);
    this.onClose();
  }
};
