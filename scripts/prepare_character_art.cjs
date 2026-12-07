/* Deterministic asset packaging only: preserve the generated art and alpha. */
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const sharp = require(process.env.SHARP_MODULE_PATH || 'sharp');
const root = path.resolve(__dirname, '..');
const specs = JSON.parse(fs.readFileSync(path.join(root, 'data/character_art_sources.json'), 'utf8'));
const sourceDirectory = process.argv[2];
const out = path.join(root, 'assets/characters');
const designs = path.join(out, 'designs');
const hash = (bytes) => crypto.createHash('sha256').update(bytes).digest('hex');
function writeAsset(file, bytes) {
  if (fs.existsSync(file)) {
    assert.equal(hash(fs.readFileSync(file)), hash(bytes), `Existing version differs: ${file}`);
  } else fs.writeFileSync(file, bytes);
}
async function bounds(bytes) {
  const { data, info } = await sharp(bytes).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  let left = info.width, top = info.height, right = -1, bottom = -1, transparent = 0;
  for (let y = 0; y < info.height; y += 1) for (let x = 0; x < info.width; x += 1) {
    const alpha = data[(y * info.width + x) * 4 + 3];
    if (!alpha) transparent += 1;
    if (alpha > 10) { left = Math.min(left, x); top = Math.min(top, y); right = Math.max(right, x); bottom = Math.max(bottom, y); }
  }
  assert(right > left && bottom > top, 'Empty character image');
  assert(transparent > info.width * info.height * .15, 'Image needs a genuine transparent background');
  return { left, top, width: right - left + 1, height: bottom - top + 1, transparent };
}
(async () => {
  fs.mkdirSync(designs, { recursive: true });
  const results = [];
  for (const spec of specs.characters) {
    const sheetPath = path.join(designs, `${spec.id}-turnaround-v1.png`);
    const original = fs.readFileSync(sourceDirectory ? path.join(sourceDirectory, spec.source) : sheetPath);
    const metadata = await sharp(original).metadata();
    assert(metadata.hasAlpha, `${spec.id}: missing alpha`);
    writeAsset(sheetPath, original);
    const views = {};
    for (const [index, view] of ['front', 'side', 'back'].entries()) {
      const left = Math.round(metadata.width * index / 3);
      const right = Math.round(metadata.width * (index + 1) / 3);
      const column = await sharp(original).extract({ left, top: 0, width: right - left, height: metadata.height }).png().toBuffer();
      const box = await bounds(column);
      // The three orthographic silhouettes are separated by transparent gutters.
      assert(box.left > 0 && box.left + box.width < right - left, `${spec.id}.${view}: figure crosses a column boundary`);
      const figure = await sharp(column).extract({ left: box.left, top: box.top, width: box.width, height: box.height })
        .resize({ width: 464, height: 728, fit: 'inside', kernel: 'lanczos3' }).png().toBuffer();
      const dimensions = await sharp(figure).metadata();
      const normalized = await sharp({ create: { width: 512, height: 768, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } })
        .composite([{ input: figure, left: Math.round((512 - dimensions.width) / 2), top: 748 - dimensions.height }])
        .webp({ quality: 94, alphaQuality: 100, effort: 6 }).toBuffer();
      const fileName = view === 'front' ? `${spec.id}-q-v1.webp` : `${spec.id}-${view}-q-v1.webp`;
      writeAsset(path.join(out, fileName), normalized);
      const normalizedBounds = await bounds(normalized);
      assert(normalizedBounds.top >= 16 && normalizedBounds.top + normalizedBounds.height <= 750);
      views[view] = { file: `assets/characters/${fileName}`, width: 512, height: 768,
        bytes: normalized.length, bounds: normalizedBounds };
    }
    results.push({ id: spec.id, name: spec.name, gallery: spec.gallery,
      sheet: `assets/characters/designs/${spec.id}-turnaround-v1.png`, source_sha256: hash(original), views });
  }
  fs.writeFileSync(path.join(designs, 'asset-manifest.json'), JSON.stringify({ version: 1, characters: results }, null, 2) + '\n');
  console.log(JSON.stringify(results.map(({ id, views }) => ({ id, frontBytes: views.front.bytes, bounds: views.front.bounds }))));
})().catch((error) => { console.error(error); process.exitCode = 1; });
