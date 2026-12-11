/* Opinion replies stay optional; showing a suggestion never submits it. */
window.PalaceVisitorReplies = class PalaceVisitorReplies {
  static promptFor(line) {
    if (!line?.text) return null;
    const explicit = line.visitor_prompt;
    if (!explicit && (line.character_id !== 'qianlong' || (line.to && line.to !== 'visitor'))) return null;
    const questions = line.text.match(/[^。！？?\n]+[？?]/g) || [];
    const question = explicit?.question || questions.at(-1)?.trim();
    if (!question) return null;
    let choices = explicit?.choices;
    if (!choices?.length) {
      if (/顺手|实用|用途|好用/.test(question)) choices = [
        { label: '我更看重用起来顺手', text: '我更看重用起来顺手，外观可以放在其次。' },
        { label: '外观和使用感都重要', text: '我希望外观与使用感能够兼顾。' },
      ];
      else if (/手艺|工艺|做成|制作者|工匠/.test(question)) choices = [
        { label: '我更关注器物的外观', text: '我会先被器物的外观吸引，再去了解它的来历。' },
        { label: '我更关注背后的手艺', text: '我更想了解背后的手艺，以及一起做成它的人。' },
      ];
      else if (/好看|美|审美|器形|纹饰|素净|繁饰/.test(question)) choices = [
        { label: '我偏爱简洁的设计', text: '我偏爱简洁的设计，会先看整体的形状和比例。' },
        { label: '我喜欢丰富的细节', text: '我喜欢丰富的细节，愿意慢慢看装饰和变化。' },
      ];
      else choices = [
        { label: '想先多看看再作判断', text: '我现在还没有定论，想先看看具体的器物再谈感受。' },
        { label: '想先听听您的看法', text: '我想先听听您的看法，再和自己的观察比较。' },
      ];
    }
    return { ...explicit, question, character_id: line.character_id, choices: choices.slice(0, 2) };
  }

  constructor({ root, input = null, onReply, onSkip, onChange = () => {} }) {
    Object.assign(this, { root, input, onReply, onSkip, onChange });
    this.clear();
  }

  show(line) {
    const prompt = PalaceVisitorReplies.promptFor(line);
    if (!prompt) { this.clear(); return false; }
    const key = `${prompt.character_id}:${prompt.question}`;
    if (key === this.key && !this.root.hidden) return true;
    this.clear();
    this.key = key;
    this.prompt = prompt;
    this.root.hidden = false;
    const options = document.createElement('div');
    options.className = 'visitor-reply-options';
    prompt.choices.forEach((choice, index) => {
      const button = this.button(`${String.fromCharCode(65 + index)} · ${choice.label}`);
      button.dataset.replyOption = String(index);
      button.onclick = () => this.submit(choice.text, choice);
      options.append(button);
    });
    const custom = this.button('C · 我有别的看法');
    custom.dataset.replyOption = 'custom';
    custom.onclick = () => {
      this.root.dataset.custom = 'true';
      if (this.input) {
        this.input.placeholder = '说说你的看法…';
        this.input.setAttribute('aria-label', '回应人物的问题');
        this.input.focus({ preventScroll: true });
      } else {
        this.compose.hidden = false;
        this.compose.querySelector('input').focus({ preventScroll: true });
      }
      this.onChange();
    };
    options.append(custom);
    this.root.append(options);
    if (!this.input) {
      const form = document.createElement('form');
      form.className = 'visitor-reply-compose';
      form.hidden = true;
      const input = document.createElement('input');
      input.required = true; input.maxLength = 600; input.autocomplete = 'off';
      input.setAttribute('aria-label', '我的看法');
      input.placeholder = '说说你的看法…';
      const send = this.button('回应 →'); send.type = 'submit';
      form.append(input, send);
      form.onsubmit = (event) => { event.preventDefault(); this.submit(input.value); };
      this.compose = form;
      this.root.append(form);
    }
    const skip = this.button('先听下去');
    skip.classList.add('visitor-reply-skip');
    skip.onclick = () => { this.clear(); this.onSkip?.(); };
    this.status = document.createElement('span');
    this.status.className = 'visitor-reply-status';
    this.status.setAttribute('role', 'status');
    this.root.append(skip, this.status);
    const back = this.button('←');
    back.className = 'visitor-reply-back';
    back.setAttribute('aria-label', '返回参考选项'); back.title = '返回参考选项';
    back.onclick = () => {
      delete this.root.dataset.custom;
      if (this.compose) this.compose.hidden = true;
      this.onChange();
    };
    if (this.compose) this.compose.prepend(back);
    else this.root.append(back);
    this.onChange();
    return true;
  }

  button(label) {
    const button = document.createElement('button');
    button.type = 'button'; button.textContent = label;
    return button;
  }

  async submit(value, choice = {}) {
    const text = value.trim();
    if (!text || text.length > 600 || !this.prompt || this.busy) return;
    const key = this.key;
    const revision = this.revision;
    const prompt = { ...this.prompt, next: choice.next || this.prompt.next };
    this.busy = true;
    this.root.querySelectorAll('button, input').forEach((node) => { node.disabled = true; });
    try {
      await this.onReply(text, prompt);
      if (this.key === key && this.revision === revision) this.clear();
    } catch {
      if (this.key !== key || this.revision !== revision) return;
      this.status.textContent = '这次没有接通，你的回答还在，可以再试一次。';
      this.busy = false;
      this.root.querySelectorAll('button, input').forEach((node) => { node.disabled = false; });
    }
  }

  clear() {
    this.revision = (this.revision || 0) + 1;
    this.prompt = null; this.key = null; this.busy = false;
    this.root.hidden = true;
    delete this.root.dataset.custom;
    this.root.replaceChildren();
    if (this.input) {
      this.input.placeholder = '你想了解什么？';
      this.input.setAttribute('aria-label', '围绕当前展馆或文物提问');
    }
    this.onChange();
  }
};
