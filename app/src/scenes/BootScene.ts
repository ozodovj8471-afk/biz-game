import Phaser from 'phaser';

// Loads LimeZu Modern Interiors (free) tiles/furniture + animated characters,
// plus the soft vignette overlay. Frames: characters are 16x32, direction order
// in the sheets is [left, up, right, down].
export const LZ_CHARS = ['Adam', 'Alex', 'Amelia', 'Bob'] as const;
export const LZ_DOGS = ['debt', 'stock', 'analytics', 'wake'] as const;

export class BootScene extends Phaser.Scene {
  constructor() {
    super('Boot');
  }

  preload() {
    // абсолютный base от origin (без логина/пароля в URL) — fetch/загрузки не ломаются,
    // даже если страницу открыли по ссылке вида office:pass@host/office/
    this.load.setBaseURL(location.origin + import.meta.env.BASE_URL);
    const T = 'assets/tilesets/';
    const tiles = [
      'lz_floor', 'lz_wall', 'lz_wall_cap', 'lz_sofa', 'lz_plant_tall', 'lz_palm', 'lz_plant', 'lz_desk',
      'lz_window', 'lz_cabinet', 'lz_server', 'lz_globe',
      'rug_big', 'sign_board', 'poster_pink', 'hanging_plant', 'vignette', 'lz_shelf_cosmetics', 'lz_table_plain', 'lz_dog_bed',
    ];
    for (const t of tiles) this.load.image(t, `${T}${t}.png`);

    // собачки-агенты (2 кадра трусцой)
    for (const d of LZ_DOGS) this.load.spritesheet(`lz_dog_${d}`, `${T}lz_dog_${d}.png`, { frameWidth: 16, frameHeight: 16 });

    const LZ = 'assets/limezu/Characters_free/';
    for (const n of LZ_CHARS) {
      this.load.spritesheet(`lz_${n}_idle`, `${LZ}${n}_idle_16x16.png`, { frameWidth: 16, frameHeight: 32 });
      this.load.spritesheet(`lz_${n}_run`, `${LZ}${n}_run_16x16.png`, { frameWidth: 16, frameHeight: 32 });
      this.load.spritesheet(`lz_${n}_sit`, `${LZ}${n}_sit_16x16.png`, { frameWidth: 16, frameHeight: 32 });
    }
  }

  create() {
    // LimeZu-персонажи не входят в репозиторий (лицензия). Если их нет — рисуем простые
    // пиксельные заглушки того же формата, чтобы офис работал «из коробки».
    LZ_CHARS.forEach((n, i) => {
      if (!this.textures.exists(`lz_${n}_run`)) makeFallbackSheet(this, `lz_${n}_run`, i, 24);
      if (!this.textures.exists(`lz_${n}_idle`)) makeFallbackSheet(this, `lz_${n}_idle`, i, 4);
    });
    this.scene.start('Office');
  }
}

// ── запасные спрайты 16×32: run — 24 кадра (вправо, вверх, влево, вниз по 6), idle — 4 кадра (те же направления)
const FALLBACK_PAL = [
  { shirt: '#4f7fd0', hair: '#3a2a1a', skin: '#e7b48f', pants: '#2b3346' },
  { shirt: '#c45a7a', hair: '#1a1a1a', skin: '#d9a988', pants: '#3a3046' },
  { shirt: '#5aa06a', hair: '#6b3a1a', skin: '#e7b48f', pants: '#2b3a32' },
  { shirt: '#d09a3a', hair: '#2a1a0a', skin: '#caa07c', pants: '#3a3226' },
];
function makeFallbackSheet(scene: Phaser.Scene, key: string, palIdx: number, frames: number) {
  const pal = FALLBACK_PAL[palIdx % FALLBACK_PAL.length];
  const per = frames / 4;
  const cv = document.createElement('canvas');
  cv.width = 16 * frames; cv.height = 32;
  const g = cv.getContext('2d')!;
  const r = (c: string, x: number, y: number, w: number, h: number) => { g.fillStyle = c; g.fillRect(x, y, w, h); };
  for (let f = 0; f < frames; f++) {
    const dir = Math.floor(f / per); // 0 вправо, 1 вверх, 2 влево, 3 вниз
    const step = per > 1 ? f % per : 0;
    const ox = f * 16;
    const bob = step % 3 === 1 ? 1 : 0;
    const legA = per > 1 ? [0, 2, 0, -2, 0, 2][step] : 0;
    r('rgba(0,0,0,0.25)', ox + 4, 30, 8, 2);
    // ноги
    r(pal.pants, ox + 5, 23 - bob, 3, 7 + (legA > 0 ? 0 : legA / 2));
    r(pal.pants, ox + 8, 23 - bob, 3, 7 - (legA > 0 ? legA / 2 : 0));
    // туловище
    r(pal.shirt, ox + 4, 15 - bob, 8, 9);
    r(pal.skin, ox + (dir === 2 ? 3 : dir === 0 ? 11 : 3), 16 - bob, 2, 6);
    if (dir === 1 || dir === 3) r(pal.skin, ox + 11, 16 - bob, 2, 6);
    // голова
    r(pal.skin, ox + 4, 6 - bob, 8, 9);
    r(pal.hair, ox + 4, 5 - bob, 8, dir === 1 ? 9 : 3);
    if (dir === 0) r(pal.hair, ox + 4, 5 - bob, 3, 7);
    if (dir === 2) r(pal.hair, ox + 9, 5 - bob, 3, 7);
    if (dir === 3) { r('#1a1a1a', ox + 6, 10 - bob, 1, 2); r('#1a1a1a', ox + 9, 10 - bob, 1, 2); }
    if (dir === 0) r('#1a1a1a', ox + 10, 10 - bob, 1, 2);
    if (dir === 2) r('#1a1a1a', ox + 5, 10 - bob, 1, 2);
  }
  const tex = scene.textures.addCanvas(key, cv)!;
  for (let i = 0; i < frames; i++) tex.add(i, 0, i * 16, 0, 16, 32);
}
