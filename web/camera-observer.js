window.PalaceCameraObserver = class PalaceCameraObserver {
  constructor({ apiBase, sessionId, context, publish, answer }) {
    Object.assign(this, { apiBase, sessionId, context, publish, answer });
    this.$ = (id) => document.getElementById(id);
    this.serial = 0;
    this.$('roomCameraBtn').onclick = () => this.open();
    this.$('cameraCloseBtn').onclick = () => { this.cancel(); this.hide(); };
    this.$('cameraCancelBtn').onclick = () => this.cancel();
    this.$('cameraPhoto').onchange = () => this.preview();
    this.$('cameraForm').onsubmit = (event) => { event.preventDefault(); this.upload(); };
    this.timer = setInterval(() => { if (this.context()) this.poll(); }, 2500);
  }

  key() { return JSON.stringify(this.context()); }
  setBusy(value) {
    this.busy = value;
    for (const id of ['cameraSubmitBtn', 'cameraPhoto', 'cameraQuestion', 'cameraConsent']) this.$(id).disabled = value;
  }
  status(text) { this.$('cameraStatus').textContent = text; }
  open() {
    document.querySelector('.room-menu').open = false;
    this.$('roomCameraPanel').hidden = false;
    this.$('cameraQuestion').value = this.$('roomQuestion').value.trim() || '请看看这个实物，讲讲能观察到的细节。';
    this.$('cameraCloseBtn').focus();
    this.poll();
  }
  hide() {
    this.$('roomCameraPanel').hidden = true;
    this.$('roomCameraBtn').focus({ preventScroll: true });
  }
  reset() {
    if (this.state?.active && this.state.request_id) {
      this.json('/api/world/camera/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: this.sessionId, request_id: this.state.request_id, approved: false }) }).catch(() => {});
    }
    this.serial += 1;
    this.controller?.abort();
    this.$('roomCameraPanel').hidden = true;
    this.$('cameraForm').reset();
    this.setBusy(false);
    this.clearPreview();
    this.state = null;
    this.status('等待本次观察');
  }
  clearPreview() {
    if (this.photoUrl) URL.revokeObjectURL(this.photoUrl);
    this.photoUrl = null;
    this.$('cameraPreview').removeAttribute('src');
    this.$('cameraPreview').hidden = true;
  }
  preview() {
    this.clearPreview();
    const file = this.$('cameraPhoto').files[0];
    if (!file) return;
    if (file.size > 2 * 1024 * 1024 || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      this.$('cameraPhoto').value = '';
      this.status('照片须为 JPEG、PNG 或 WebP，且不超过 2 MB。');
      return;
    }
    this.photoUrl = URL.createObjectURL(file);
    this.$('cameraPreview').src = this.photoUrl;
    this.$('cameraPreview').hidden = false;
  }
  async json(path, options = {}) {
    const response = await fetch(`${this.apiBase}${path}`, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const messages = { 403: '本次照片尚未获得授权。', 409: '观察已过期、仍有请求待处理或展馆已变化。', 422: '照片格式、尺寸或识别结果不符合要求。', 503: '视觉模型暂不可用，未生成观察结论。' };
      throw new Error(messages[response.status] || '观察服务暂未接通，请稍后重试。');
    }
    return data;
  }
  async poll() {
    const key = this.key();
    try {
      const state = await this.json(`/api/world/camera/state?session_id=${encodeURIComponent(this.sessionId)}`, { cache: 'no-store' });
      if (key !== this.key()) return;
      const context = this.context();
      if (state.active && (state.gallery_id !== context?.gallery || (state.artifact_id || null) !== context?.artifact)) return;
      this.state = state;
      const labels = { awaiting_consent: '等待单次拍照授权', ready_to_capture: '已授权，等待设备上传照片', processing: '正在分析照片', ready: '云端已分析本次照片', reported: '仅收到设备转述，未收到原图', failed: '观察失败，未生成结论', idle: '暂无有效观察' };
      if (!this.busy) this.status(labels[state.status] || '等待本次观察');
      this.$('cameraCancelBtn').disabled = !state.active;
    } catch { if (!this.busy) this.status('观察服务暂未接通'); }
  }
  async cancel() {
    this.serial += 1;
    this.controller?.abort();
    this.setBusy(false);
    if (this.state?.request_id) {
      await this.json('/api/world/camera/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: this.sessionId, request_id: this.state.request_id, approved: false }) }).catch(() => {});
    }
    this.status('本次观察已取消');
    this.clearPreview();
  }
  async upload() {
    const file = this.$('cameraPhoto').files[0];
    if (!file || !this.$('cameraConsent').checked || this.busy || !this.context()) return;
    const question = this.$('cameraQuestion').value.trim();
    if (!question) return;
    const key = this.key(), serial = ++this.serial;
    this.setBusy(true);
    this.controller = new AbortController();
    this.status('正在提交本次照片');
    try {
      await this.publish();
      if (serial !== this.serial || key !== this.key()) return;
      const issued = await this.json('/api/world/camera/request', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: this.controller.signal,
        body: JSON.stringify({ session_id: this.sessionId, question, source: 'browser_upload' }) });
      this.state = issued;
      const query = new URLSearchParams({ session_id: this.sessionId, request_id: issued.request_id });
      const state = await this.json(`/api/world/camera/upload?${query}`, { method: 'POST', headers: { 'Content-Type': file.type, 'X-Camera-Consent': 'single-photo' }, body: file, signal: this.controller.signal });
      if (serial !== this.serial || key !== this.key()) return;
      this.state = state;
      this.status('云端已分析本次照片');
      this.hide();
      this.clearPreview();
      this.$('cameraForm').reset();
      await this.answer(question, state.observation.id);
    } catch (error) {
      if (serial === this.serial && error.name !== 'AbortError') this.status(error.message);
    } finally {
      if (serial === this.serial) this.setBusy(false);
    }
  }
};
