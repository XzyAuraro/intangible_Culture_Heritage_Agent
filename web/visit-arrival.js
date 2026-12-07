/* Session-scoped visit order, not a random greeting on every room change. */
window.PalaceArrivals = class PalaceArrivals {
  constructor({ sessionId, gallery, storage }) {
    this.gallery = gallery;
    this.key = `palaceAgentVisitTrail:${sessionId}`;
    this.trail = []; this.replays = {}; this.context = null;
    try {
      this.storage = storage || window.localStorage;
      const saved = JSON.parse(this.storage.getItem(this.key) || '{}');
      if (Array.isArray(saved.trail)) this.trail = saved.trail.filter((item) => item && typeof item.gallery_id === 'string').slice(-100);
    } catch { /* This page still remembers visits if storage is unavailable. */ }
  }

  save() {
    try { this.storage?.setItem(this.key, JSON.stringify({ trail: this.trail })); } catch { /* Keep page memory. */ }
  }

  reset() {
    this.trail = []; this.replays = {}; this.context = null;
    try { this.storage?.removeItem(this.key); } catch { /* Keep page memory. */ }
  }

  arrive(gallery, world = {}) {
    const events = (world?.event_log || []).map((event) => {
      const match = /^room_(?:arrival|welcome):(.+)$/.exec(event.type || '');
      return match ? { gallery_id: match[1], at: event.at } : null;
    }).filter(Boolean);
    const known = new Set([...(world?.gallery_history || []), ...events.map((item) => item.gallery_id), ...this.trail.map((item) => item.gallery_id)]);
    const previous = this.trail.at(-1) || events.at(-1)
      || { gallery_id: (world?.gallery_history || []).at(-1) };
    const previousGallery = this.gallery(previous.gallery_id);
    const visits = Math.max(this.trail.filter((item) => item.gallery_id === gallery.id).length,
      events.filter((item) => item.gallery_id === gallery.id).length);
    const questions = (world?.question_log || []).filter((item) => item?.text);
    const galleryQuestions = questions.filter((item) => item.gallery_id === gallery.id);
    this.context = { galleryId: gallery.id, first: known.size === 0, revisit: known.has(gallery.id), visits,
      previous: previousGallery?.id !== gallery.id ? previousGallery : null,
      consecutive: previousGallery?.id === gallery.id,
      questionCount: questions.length,
      lastQuestion: questions.at(-1)?.text || '',
      galleryQuestion: galleryQuestions.at(-1)?.text || '' };
    this.trail.push({ gallery_id: gallery.id, at: Date.now() }); this.trail = this.trail.slice(-100); this.save();
    this.replays[gallery.id] = 0;
    return this.context;
  }

  lines(gallery, { replay = false, giftReceived = false, guideId = null } = {}) {
    const context = this.context || { first: true, revisit: false, visits: 0 };
    const scene = gallery.visit_scene || {};
    const arrival = scene.arrival || {};
    const index = this.replays[gallery.id] || 0; this.replays[gallery.id] = index + 1;
    const previous = context.previous?.name || '前一馆';
    const guide = scene.guide_name || '本馆的讲解人';
    const topic = scene.topic || '这里的细节';
    let stack, emperor;
    const choose = (values, fallback) => values?.length ? values[(index + (context.visits || 0)) % values.length] : fallback;
    if (replay) {
      stack = `我再接一下话。${gallery.name}可以从${topic}看起。`;
      emperor = index % 2 ? `这馆先看${topic}。${guide}在，想到什么便问。` : `这里不急着讲长篇。${guide}，先陪来客看一处细节。`;
    } else if (context.revisit) {
      const recall = String(context.galleryQuestion || '').trim().slice(0, 32);
      stack = recall
        ? `回到${gallery.name}了。上次你问“${recall}”，这回可以接着聊。`
        : `回到${gallery.name}了。${arrival.stack || '可以接着看刚才留下的细节。'}`;
      emperor = giftReceived ? `这馆的凭笺你已收好，回来再看，可有新发现？${guide}，陪来客接着看。`
        : choose(arrival.revisit, `又回到${gallery.name}了？先前没问尽的，这次接着问。`);
    } else if (context.previous) {
      stack = `从${previous}转到${gallery.name}。${arrival.stack || ''}`;
      emperor = choose(arrival.transition, `从{previous}转来，这回看看${topic}。{guide}，接着讲。`);
      if (/工艺|制作|烧造|烧制|材料|榫卯|齿轮|釉/.test(context.lastQuestion) && emperor.length < 67) emperor += '你先前提到工艺，这回也可追着细处问。';
      else if (context.questionCount > 1 && emperor.length < 65) emperor += '前面已聊过，这里便直看细处。';
    } else {
      stack = `我们到${gallery.name}了。${arrival.stack || ''}`;
      emperor = choose(arrival.first, `先看${topic}？好，{guide}陪来客慢慢挑。`);
    }
    emperor = emperor.replaceAll('{previous}', previous).replaceAll('{guide}', guide);
    return [
      { character_id: 'stackchan', to: 'visitor', action: context.first && !replay ? 'wave' : 'nod', text: stack },
      { character_id: 'qianlong', to: guideId || 'stackchan', action: context.revisit ? 'nod' : 'curious', text: emperor },
      ...(guideId ? [{ character_id: guideId, to: 'qianlong', action: 'bow',
        text: context.revisit && !replay ? `是。来客这回想再看${topic}中的哪一处？`
          : `是。先从${topic}看起。来客可挑一件，再细问其中的门道。` }] : []),
    ];
  }
};
