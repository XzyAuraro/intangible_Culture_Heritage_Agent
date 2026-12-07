/* Package original generated rooms without cropping or repainting them. */
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const sharp = require(process.env.SHARP_MODULE_PATH || 'sharp');
const root = path.resolve(__dirname, '..');
const sourceDir = process.argv[2];
const spec = JSON.parse(fs.readFileSync(path.join(root, 'data/gallery_scene_sources.json'), 'utf8'));
const out = path.join(root, 'assets/scenes');
const originals = path.join(out, 'sources');
const hash = (bytes) => crypto.createHash('sha256').update(bytes).digest('hex');
function saveVersion(file, bytes) {
  if (fs.existsSync(file)) assert.equal(hash(fs.readFileSync(file)), hash(bytes), `Existing version differs: ${file}`);
  else fs.writeFileSync(file, bytes);
}
(async () => {
  fs.mkdirSync(originals, { recursive: true });
  const scenes = {};
  for (const scene of spec.scenes) {
    const sourceFile = scene.existing ? path.join(root, scene.source)
      : sourceDir ? path.join(sourceDir, scene.source) : path.join(originals, `${scene.id}-room-v1.png`);
    const bytes = fs.readFileSync(sourceFile);
    const meta = await sharp(bytes).metadata();
    assert(meta.width >= 1400 && meta.height >= 700, `${scene.id}: source is too small`);
    const original = scene.existing ? scene.source : `assets/scenes/sources/${scene.id}-room-v1.png`;
    if (!scene.existing) saveVersion(path.join(root, original), bytes);
    const image = scene.existing ? scene.source : `assets/scenes/${scene.id}-room-v1.webp`;
    if (!scene.existing) saveVersion(path.join(root, image), await sharp(bytes).webp({ quality: 91, effort: 5 }).toBuffer());
    const floor = await sharp(bytes).extract({ left: Math.floor(meta.width * .1), top: Math.floor(meta.height * .94),
      width: Math.floor(meta.width * .8), height: Math.max(1, Math.floor(meta.height * .06)) })
      .resize(1, 1).removeAlpha().raw().toBuffer();
    const floorColor = '#' + [...floor].slice(0, 3).map((value) => value.toString(16).padStart(2, '0')).join('');
    scenes[scene.id] = { name: scene.name, caption: scene.caption, topic: scene.topic, guide_name: scene.guide_name,
      image, original, width: meta.width, height: meta.height, aspect_ratio: meta.width / meta.height,
      fit: 'contain', floor_color: floorColor, source_sha256: hash(bytes), arrival: scene.arrival };
  }
  assert.equal(new Set(Object.values(scenes).map((scene) => scene.image)).size, 9);
  assert.equal(new Set(Object.values(scenes).map((scene) => scene.source_sha256)).size, 9);
  fs.writeFileSync(path.join(root, 'data/gallery_experience.json'), JSON.stringify({ version: 1, scenes }, null, 2) + '\n');
  console.log(JSON.stringify(Object.entries(scenes).map(([id, scene]) => ({ id, image: scene.image, aspect: scene.aspect_ratio, floor: scene.floor_color }))));
})().catch((error) => { console.error(error); process.exitCode = 1; });
