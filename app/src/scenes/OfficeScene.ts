import Phaser from 'phaser';
import { LZ_CHARS } from './BootScene';
import { GameUI } from '../ui/GameUI';
import { buildModel, firstName, isDoer, type DashModel, type BizEvent, type StaffStat } from '../data/Dashboard';
import { BUSINESS } from '../config/business';
import { kmoney } from '../data/format';

const PANEL_W = 340;

// Офис бухгалтерской компании (LimeZu Modern Interiors). Статичная комната + «жизнь» по событиям:
// бухгалтер сдал отчёт → идёт в архив, несёт папку на стол «Отчёты»; клиент приносит первичку на ресепшн;
// новый договор → праздник. События берутся из real.json (или демо-набора).
const TILE = 16;
const COLS = 28;
const ROWS = 18;
const ROOM_W = COLS * TILE;
const ROOM_H = ROWS * TILE;

// направления ходьбы в листах LimeZu: 0-5 — вправо, 6-11 — вверх, 12-17 — влево, 18-23 — вниз
const DIR = { right: [0, 5], up: [6, 11], left: [12, 17], down: [18, 23] } as const;
// 10 рабочих мест: 2 ряда × 5 столов (ноги персонажа = y)
const DESK_X = [78, 134, 190, 246, 302];
const DESK_Y = [88, 166];
const DESKS = DESK_Y.flatMap((y) => DESK_X.map((x) => ({ x, y })));
const BOSS_POS = { x: 372, y: 96 };       // руководитель (справа вверху, с глобусом)
const RECEPTION = { x: 340, y: 250 };     // офис-менеджер у входа
const CLIENT_SPOT = { x: 306, y: 262 };   // где стоит пришедший клиент
const REPORTS_POS = { x: 262, y: 224 };   // стол «Отчёты» (папки копятся → отправка)
const ENTRANCE = { x: 224, y: 270 };      // вход (низ по центру)
const AISLE = 198;                        // коридор под вторым рядом столов
// шкафы архива вдоль правой стены, точки «взять папку» — слева перед шкафом
const CABINETS = [136, 184];
const ARCHIVE_PICK = [{ x: 384, y: 186 }, { x: 384, y: 234 }];

// ИИ-агенты-собачки: роль + лежанка + «рабочая зона», куда они бегают
const AGENTS = [
  { key: 'debt', name: 'Контроль сроков', dog: 'Геннадий', emoji: '📅', bed: { x: 96, y: 268 }, zone: { x: 162, y: 130 } },
  { key: 'stock', name: 'Дебиторка', dog: 'Алёша', emoji: '💰', bed: { x: 130, y: 268 }, zone: { x: 300, y: 266 } },
  { key: 'analytics', name: 'Финансы и план', dog: 'Жорик', emoji: '📈', bed: { x: 164, y: 268 }, zone: { x: 350, y: 116 } },
  { key: 'wake', name: 'Удержание клиентов', dog: 'Степаныч', emoji: '🤝', bed: { x: 198, y: 268 }, zone: { x: 250, y: 200 } },
] as const;
const DOG_SCALE = 1.6;
const LABEL_BG = '#5a4733e0';
// короткое имя для таблички над столом: «Инна Анатольевна» → «Инна А.»
const deskName = (full: string) => {
  const n = firstName(full);
  const t = n.split(/\s+/);
  return n.length > 10 && t.length > 1 ? `${t[0]} ${t[1][0]}.` : n;
};

type Seat = { idx: number; x: number; y: number; char: string; img: Phaser.GameObjects.Image };

export class OfficeScene extends Phaser.Scene {
  private ui!: GameUI;
  private model?: DashModel;
  private eventIdx = 0;
  private lifeTimer?: Phaser.Time.TimerEvent;
  private statObjs: Phaser.GameObjects.GameObject[] = [];
  private statTweens: Phaser.Tweens.Tween[] = [];
  private moodTint?: Phaser.GameObjects.Rectangle;
  private seats: Seat[] = [];                                     // все сидящие сотрудники
  private seatOf: Record<number, Seat> = {};                      // индекс сотрудника → место
  private nameObjs: Record<number, Phaser.GameObjects.Text> = {}; // таблички имён по индексу сотрудника
  private folders: Phaser.GameObjects.GameObject[] = [];          // папки на столе «Отчёты»
  private busy = new Set<number>();                               // кто сейчас ходит
  private courierBusy = false;
  private visitorBusy = false;
  private followers: { s: Phaser.GameObjects.Sprite; t: Phaser.GameObjects.Text }[] = [];
  private dogs: { cfg: typeof AGENTS[number]; s: Phaser.GameObjects.Sprite; t: Phaser.GameObjects.Text; resting: boolean }[] = [];
  private orb?: { label: Phaser.GameObjects.Text; parts: Phaser.GameObjects.Shape[] };
  private builtFor = '';

  constructor() {
    super('Office');
  }

  create() {
    this.registerAnims();
    this.buildRoom();
    this.spawnAgents();
    this.spawnIntegration();
    this.add.image(0, 0, 'vignette').setOrigin(0).setDepth(900000);
    this.setupCamera();

    this.ui = new GameUI((i) => this.highlightStaff(i), () => this.nextEvent());
    this.loadSnapshot();
    const poll = this.time.addEvent({ delay: 300000, loop: true, callback: () => this.loadSnapshot() });
    this.time.delayedCall(3000, () => this.nextEvent());
    this.lifeTimer = this.time.addEvent({ delay: 9000, loop: true, callback: () => this.nextEvent() });
    this.events.once(Phaser.Scenes.Events.SHUTDOWN, () => {
      poll.remove();
      this.lifeTimer?.remove();
      this.ui?.destroy();
    });
  }

  update() {
    for (const f of this.followers) f.t.setPosition(f.s.x, f.s.y - 34).setDepth(f.s.y + 1000);
    for (const d of this.dogs) d.t.setPosition(d.s.x, d.s.y - 26);
  }

  private loadSnapshot() {
    fetch(location.origin + import.meta.env.BASE_URL + 'assets/data/real.json', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : {}))
      .catch(() => ({}))
      .then((snap) => {
        const model = buildModel(snap || {});
        this.model = model;
        this.ui.setModel(model);
        // рассадка зависит от состава команды — пересобираем только если он поменялся
        const sig = model.staff.list.map((s) => s.name + s.role).join('|');
        if (sig !== this.builtFor) { this.spawnPeople(model.staff.list); this.builtFor = sig; }
        this.renderStaffStats(model.staff.list);
        this.updateMood(model);
        this.updateOrb(model.live);
      });
  }

  // клик «Показать» в панели → стрелка над столом сотрудника
  private highlightStaff(idx: number) {
    const seat = this.seatOf[idx];
    if (!seat) return;
    const y = seat.y - 44;
    const arrow = this.add.text(seat.x, y, '▼', { fontFamily: 'monospace', fontSize: '18px', color: '#ffd84d' })
      .setOrigin(0.5, 1).setDepth(999999).setResolution(4);
    this.tweens.add({ targets: arrow, y: y - 6, duration: 320, yoyo: true, repeat: 9, ease: 'Sine.inOut' });
    this.time.delayedCall(3800, () => arrow.destroy());
    this.cameras.main.flash(220, 255, 244, 180, false);
  }

  private label(x: number, y: number, text: string, size = 7, color = '#fff') {
    return this.add.text(x, y, text, { fontFamily: 'monospace', fontSize: `${size}px`, color, backgroundColor: LABEL_BG, padding: { x: 2, y: 1 } })
      .setResolution(4);
  }

  // ── рассадка команды ────────────────────────────────────────────────────────
  private spawnPeople(staff: StaffStat[]) {
    this.seats.forEach((s) => s.img.destroy());
    Object.values(this.nameObjs).forEach((t) => t.destroy());
    this.seats = []; this.seatOf = {}; this.nameObjs = {};
    let desk = 0;
    staff.forEach((s, idx) => {
      let pos: { x: number; y: number } | undefined;
      if (s.role === 'director' && !this.seats.some((x) => x.x === BOSS_POS.x)) pos = BOSS_POS;
      else if (s.role === 'reception' && !this.seats.some((x) => x.x === RECEPTION.x)) pos = RECEPTION;
      else if (desk < DESKS.length) pos = DESKS[desk++];
      // столы закончились — занимаем свободное место у входа
      else if (!this.seats.some((x) => x.x === RECEPTION.x) && !staff.some((o) => o.role === 'reception')) pos = RECEPTION;
      if (!pos) return; // мест больше нет — сотрудник есть в панели, но не в офисе
      const char = LZ_CHARS[idx % LZ_CHARS.length];
      const img = this.add.image(pos.x, pos.y, `lz_${char}_idle`, 3).setOrigin(0.5, 1).setDepth(pos.y);
      const seat = { idx, x: pos.x, y: pos.y, char, img };
      this.seats.push(seat);
      this.seatOf[idx] = seat;
      const nm = this.label(pos.x, pos.y - 34, deskName(s.name)).setOrigin(0.5, 1).setDepth(pos.y + 1000);
      this.nameObjs[idx] = nm;
    });
  }

  // подписи под столами: клиенты и сданные отчёты; корона — лучшему, 🔥 — у кого просрочка
  private renderStaffStats(staff: StaffStat[]) {
    this.statTweens.forEach((t) => t.remove());
    this.statTweens = [];
    this.statObjs.forEach((o) => o.destroy());
    this.statObjs = [];
    const doers = staff.map((s, i) => ({ s, i })).filter(({ s, i }) => isDoer(s.role) && this.seatOf[i]);
    const ready = (s: StaffStat) => (s.reportsDue ? s.reportsDone / s.reportsDue : 0);
    const best = [...doers].filter(({ s }) => s.overdue === 0).sort((a, b) => ready(b.s) - ready(a.s))[0];
    staff.forEach((s, i) => {
      const seat = this.seatOf[i];
      if (!seat) return;
      if (isDoer(s.role)) this.statObjs.push(this.label(seat.x, seat.y + 14, `${s.clients}кл ${s.reportsDone}/${s.reportsDue}`, 6, '#e7edf6').setOrigin(0.5, 0).setDepth(seat.y + 600));
      if (best && best.i === i) {
        const crown = this.add.text(seat.x + 22, seat.y - 34, '👑', { fontFamily: 'sans-serif', fontSize: '12px' }).setOrigin(0.5, 1).setResolution(4).setDepth(999990);
        this.statObjs.push(crown);
        this.statTweens.push(this.tweens.add({ targets: crown, y: crown.y - 4, duration: 900, yoyo: true, repeat: -1, ease: 'Sine.inOut' }));
      } else if (s.overdue > 0) {
        const fire = this.add.text(seat.x + 22, seat.y - 34, '🔥', { fontFamily: 'sans-serif', fontSize: '10px' }).setOrigin(0.5, 1).setResolution(4).setDepth(999990);
        this.statObjs.push(fire);
        this.statTweens.push(this.tweens.add({ targets: fire, scale: 1.2, duration: 500, yoyo: true, repeat: -1 }));
      }
    });
  }

  // настроение офиса: план абонплаты взят — теплее; есть просрочки — прохладнее
  private updateMood(m: DashModel) {
    if (!this.moodTint) this.moodTint = this.add.rectangle(0, 0, ROOM_W, ROOM_H, 0xffffff, 0).setOrigin(0).setDepth(1);
    const { billed, plan } = m.money;
    if (billed != null && plan != null && plan > 0 && billed >= plan) { this.moodTint.setFillStyle(0xffd86a).setAlpha(0.07); }
    else if ((m.reports.overdue ?? 0) > 3) { this.moodTint.setFillStyle(0x4a78c0).setAlpha(0.06); }
    else this.moodTint.setAlpha(0);
  }

  // 🎉 праздник: большой баннер + конфетти + все пританцовывают
  private celebrate(text: string) {
    this.ui?.saleBanner(text);
    const COLORS = [0xff5a8a, 0xffd84d, 0x5ec46a, 0x49c5e0, 0xa06ae0, 0xff8a3d, 0xffffff, 0xff4d4d];
    for (let i = 0; i < 100; i++) {
      const x = 8 + Math.random() * (ROOM_W - 16);
      const c = this.add.rectangle(x, -8 - Math.random() * 70, 3 + Math.random() * 4, 5 + Math.random() * 5, COLORS[i % COLORS.length])
        .setDepth(999997).setAngle(Math.random() * 360);
      this.tweens.add({
        targets: c, y: ROOM_H * (0.97 + Math.random() * 0.06), x: x + (Math.random() - 0.5) * 100,
        angle: c.angle + (Math.random() - 0.5) * 900, delay: Math.random() * 1800, duration: 3400 + Math.random() * 2400, ease: 'Sine.in',
        onComplete: () => this.tweens.add({ targets: c, alpha: 0, duration: 400, onComplete: () => c.destroy() }),
      });
    }
    for (let i = 0; i < 14; i++) {
      const e = this.add.text(ROOM_W / 2 + (Math.random() - 0.5) * 280, 60, ['🎉', '🎊', '📄', '✨', '🪙'][i % 5], { fontSize: '14px' }).setOrigin(0.5).setDepth(999998);
      this.tweens.add({ targets: e, y: e.y - 24 - Math.random() * 40, x: e.x + (Math.random() - 0.5) * 70, alpha: 0, scale: 1.7, delay: Math.random() * 1500, duration: 3000 + Math.random() * 1500, ease: 'Quad.out', onComplete: () => e.destroy() });
    }
    for (const seat of this.seats) {
      const s = seat.img;
      if (!s.visible || this.tweens.isTweening(s)) continue;
      const baseY = s.y;
      s.angle = -6;
      this.tweens.add({ targets: s, angle: 6, y: baseY - 5, duration: 165, yoyo: true, repeat: 11, ease: 'Sine.inOut', onComplete: () => { s.angle = 0; s.y = baseY; } });
    }
    for (const d of this.dogs) {
      if (!d.resting || this.tweens.isTweening(d.s)) continue;
      const s = d.s, baseY = s.y;
      s.angle = -8;
      this.tweens.add({ targets: s, angle: 8, y: baseY - 7 * DOG_SCALE, duration: 150, yoyo: true, repeat: 13, ease: 'Sine.inOut', onComplete: () => { s.angle = 0; s.y = baseY; } });
    }
    this.cameras.main.flash(220, 255, 220, 160, false);
  }

  private registerAnims() {
    for (const n of LZ_CHARS)
      for (const [dir, [a, b]] of Object.entries(DIR)) {
        const key = `lz_${n}-walk-${dir}`;
        if (this.anims.exists(key)) continue;
        this.anims.create({ key, frames: this.anims.generateFrameNumbers(`lz_${n}_run`, { start: a, end: b }), frameRate: 8, repeat: -1 });
      }
  }

  // ── комната ────────────────────────────────────────────────────────────────
  private buildRoom() {
    for (let ty = 0; ty < ROWS; ty++)
      for (let tx = 0; tx < COLS; tx++) this.add.image(tx * TILE, ty * TILE, 'lz_floor').setOrigin(0).setDepth(0);
    for (let tx = 0; tx < COLS; tx++) {
      this.add.image(tx * TILE, 0, 'lz_wall_cap').setOrigin(0).setDepth(2);
      this.add.image(tx * TILE, TILE, 'lz_wall').setOrigin(0).setDepth(2);
      if (tx !== 13 && tx !== 14) this.add.image(tx * TILE, (ROWS - 1) * TILE, 'lz_wall').setOrigin(0).setDepth(2);
    }
    for (let ty = 2; ty < ROWS - 1; ty++) {
      this.add.image(0, ty * TILE, 'lz_wall').setOrigin(0).setDepth(2);
      this.add.image((COLS - 1) * TILE, ty * TILE, 'lz_wall').setOrigin(0).setDepth(2);
    }
    // стена: окна, вывеска компании, плакат, растения
    this.add.image(40, 0, 'lz_window').setOrigin(0).setDepth(3);
    this.add.image(360, 0, 'lz_window').setOrigin(0).setDepth(3);
    const signText = this.add.text(216, 17, BUSINESS.sign, { fontFamily: 'monospace', fontSize: '10px', color: '#ffe6a0', fontStyle: 'bold' }).setOrigin(0.5).setResolution(4).setDepth(6);
    const sw = Math.max(76, Math.ceil(signText.width) + 14);
    const sg = this.add.graphics().setDepth(5);
    sg.fillStyle(0x3a2a1a, 1).fillRoundedRect(216 - sw / 2, 5, sw, 24, 3);
    sg.lineStyle(1, 0xcaa15a, 1).strokeRoundedRect(216 - sw / 2 + 1.5, 6.5, sw - 3, 21, 3);
    this.add.image(96, 6, 'poster_pink').setOrigin(0).setDepth(5).setTint(0xb8d4ff);
    this.add.text(118, 22, BUSINESS.poster, { fontFamily: 'monospace', fontSize: '6px', color: '#f2f6ff', align: 'center', lineSpacing: 1 }).setOrigin(0.5).setResolution(4).setDepth(6);
    this.add.image(146, 4, 'hanging_plant').setOrigin(0).setDepth(6);
    this.add.image(300, 4, 'hanging_plant').setOrigin(0).setDepth(6);

    // уголок отдыха
    this.add.image(10, 198, 'rug_big').setOrigin(0).setDepth(1);
    this.add.image(18, 200, 'lz_sofa').setOrigin(0).setDepth(200 + 32);
    this.add.image(74, 196, 'lz_palm').setOrigin(0).setDepth(196 + 32);
    this.add.image(36, 240, 'lz_plant').setOrigin(0).setDepth(240 + 16);
    // рабочие столы (сами сотрудники садятся в spawnPeople)
    for (const d of DESKS) this.add.image(d.x, d.y + 12, 'lz_desk').setOrigin(0.5, 1).setDepth(d.y + 12);
    // руководитель + глобус
    this.add.image(BOSS_POS.x, BOSS_POS.y + 12, 'lz_desk').setOrigin(0.5, 1).setDepth(BOSS_POS.y + 12);
    this.add.image(BOSS_POS.x + 16, BOSS_POS.y - 4, 'lz_globe').setOrigin(0.5, 1).setDepth(BOSS_POS.y + 13);
    // ресепшн
    this.add.image(RECEPTION.x, RECEPTION.y + 12, 'lz_desk').setOrigin(0.5, 1).setDepth(RECEPTION.y + 12);
    // архив — шкафы с папками вдоль правой стены
    for (const cy of CABINETS) this.add.image(400, cy, 'lz_cabinet').setOrigin(0).setDepth(cy + 48);
    this.label(416, CABINETS[0] - 2, 'АРХИВ', 6, '#e7d3a8').setOrigin(0.5, 1).setDepth(999960);
    // стол «Отчёты» — сюда кладут готовые отчёты, потом их отправляют
    this.add.image(REPORTS_POS.x, REPORTS_POS.y, 'lz_table_plain').setOrigin(0.5, 1).setDepth(REPORTS_POS.y);
    this.label(REPORTS_POS.x, REPORTS_POS.y - 22, 'ОТЧЁТЫ', 6, '#e7d3a8').setOrigin(0.5, 1).setDepth(REPORTS_POS.y + 1000);
  }

  // ── собачки-агенты ─────────────────────────────────────────────────────────
  private spawnAgents() {
    for (const cfg of AGENTS) {
      const walk = `dog-${cfg.key}`, rest = `dogrest-${cfg.key}`;
      if (!this.anims.exists(walk)) this.anims.create({ key: walk, frames: this.anims.generateFrameNumbers(`lz_dog_${cfg.key}`, { start: 0, end: 1 }), frameRate: 6, repeat: -1 });
      if (!this.anims.exists(rest)) this.anims.create({ key: rest, frames: this.anims.generateFrameNumbers(`lz_dog_${cfg.key}`, { start: 2, end: 3 }), frameRate: 2.5, repeat: -1 });
      this.add.image(cfg.bed.x, cfg.bed.y, 'lz_dog_bed').setOrigin(0.5, 1).setDepth(cfg.bed.y - 1);
      const s = this.add.sprite(cfg.bed.x, cfg.bed.y, `lz_dog_${cfg.key}`, 2).setOrigin(0.5, 1).setScale(DOG_SCALE).setDepth(cfg.bed.y);
      const t = this.label(cfg.bed.x, cfg.bed.y - 26, cfg.dog, 6, '#e7d3a8').setOrigin(0.5, 1).setDepth(999990);
      const dog = { cfg, s, t, resting: true };
      this.dogs.push(dog);
      this.enterRest(dog);
      this.scheduleAgentTrip(dog);
      this.scheduleIdle(dog);
    }
  }

  private enterRest(dog: OfficeScene['dogs'][number]) {
    dog.resting = true;
    dog.s.setAngle(0);
    dog.s.play(`dogrest-${dog.cfg.key}`, true);
  }

  private scheduleAgentTrip(dog: OfficeScene['dogs'][number]) {
    this.time.delayedCall(9000 + Math.random() * 16000, () => this.agentTrip(dog));
  }

  private scheduleIdle(dog: OfficeScene['dogs'][number]) {
    this.time.delayedCall(3500 + Math.random() * 6000, () => {
      if (dog.s.active && dog.resting && !this.tweens.isTweening(dog.s)) {
        if (Math.random() < 0.5) this.tweens.add({ targets: dog.s, angle: -10, duration: 70, yoyo: true, repeat: 3, onComplete: () => dog.s.setAngle(0) });
        else this.tweens.add({ targets: dog.s, y: dog.cfg.bed.y - 4, duration: 130, yoyo: true, repeat: 1, ease: 'Quad.out' });
      }
      if (dog.s.active) this.scheduleIdle(dog);
    });
  }

  private agentTrip(dog: OfficeScene['dogs'][number]) {
    if (!dog.s.active) return;
    dog.resting = false;
    dog.s.setAngle(0);
    const go = (tx: number, ty: number, after: () => void) => {
      dog.s.setFlipX(tx < dog.s.x);
      dog.s.play(`dog-${dog.cfg.key}`, true);
      const dur = Math.max(500, (Math.hypot(tx - dog.s.x, ty - dog.s.y) / 42) * 1000);
      this.tweens.add({ targets: dog.s, x: tx, y: ty, duration: dur, onUpdate: () => dog.s.setDepth(dog.s.y), onComplete: after });
    };
    go(dog.cfg.zone.x, dog.cfg.zone.y, () => {
      dog.s.anims.stop(); dog.s.setFrame(0);
      const b = this.add.text(dog.s.x, dog.s.y - 24, dog.cfg.emoji, { fontSize: '12px' }).setOrigin(0.5, 1).setDepth(999995);
      this.tweens.add({ targets: b, y: b.y - 8, alpha: { from: 1, to: 0 }, duration: 1700, ease: 'Quad.out', onComplete: () => b.destroy() });
      this.time.delayedCall(1800, () => go(dog.cfg.bed.x, dog.cfg.bed.y, () => { this.enterRest(dog); this.scheduleAgentTrip(dog); }));
    });
  }

  // светящееся «ядро» источника данных: зелёное — данные есть, красное — демо-режим
  private spawnIntegration() {
    if (!this.textures.exists('spark')) {
      const g = this.make.graphics({ x: 0, y: 0 }, false);
      g.fillStyle(0xffffff, 1); g.fillCircle(4, 4, 4); g.generateTexture('spark', 8, 8); g.destroy();
    }
    const x = 30, y = 66;
    const label = this.label(x, y - 14, `… ${BUSINESS.dataSourceLabel}`).setOrigin(0.5, 1).setDepth(999973);
    this.add.ellipse(x, y + 10, 20, 6, 0x141a20, 0.5).setDepth(999967);
    const halo = this.add.circle(x, y, 12, 0x5fd06a, 0.3).setBlendMode(Phaser.BlendModes.ADD).setDepth(999970);
    const mid = this.add.circle(x, y, 7, 0x5fd06a, 0.55).setBlendMode(Phaser.BlendModes.ADD).setDepth(999971);
    this.add.circle(x, y, 3.5, 0xffffff, 0.95).setBlendMode(Phaser.BlendModes.ADD).setDepth(999972);
    this.tweens.add({ targets: halo, scale: { from: 1, to: 1.5 }, alpha: { from: 0.34, to: 0.08 }, duration: 1300, yoyo: true, repeat: -1, ease: 'Sine.inOut' });
    this.tweens.add({ targets: mid, scale: { from: 0.9, to: 1.15 }, duration: 1000, yoyo: true, repeat: -1, ease: 'Sine.inOut' });
    this.orb = { label, parts: [halo, mid] };
  }

  private updateOrb(live: boolean) {
    if (!this.orb) return;
    const c = live ? 0x5fd06a : 0xff6b6b;
    this.orb.parts.forEach((p) => p.setFillStyle(c, p.fillAlpha));
    this.orb.label.setText(`${live ? '🟢' : '🔴'} ${live ? BUSINESS.dataSourceLabel : 'демо'}`);
  }

  // ── жизнь офиса: проигрываем события из модели по кругу ───────────────────
  private nextEvent() {
    const list = this.model?.events ?? [];
    if (!list.length) return;
    const e = list[this.eventIdx % list.length];
    this.eventIdx++;
    this.playEvent(e);
  }

  private staffIdx(name?: string) {
    if (!name || !this.model) return -1;
    return this.model.staff.list.findIndex((s) => s.name === name);
  }

  private playEvent(e: BizEvent) {
    const amt = e.amount ? ` · <b>${kmoney(e.amount)}</b>` : '';
    switch (e.type) {
      case 'report': {
        const i = this.staffIdx(e.staff);
        this.ui.pushEvent(`📄 ${e.text}${e.staff ? ` · ${firstName(e.staff)}` : ''}`, 'order');
        this.fileReport(i);
        break;
      }
      case 'payment':
        this.ui.pushEvent(`💵 ${e.text}${amt}`, 'order');
        this.toast(RECEPTION.x, RECEPTION.y - 40, `+${e.amount ? kmoney(e.amount) : ''} 🪙`, '#ffe6a0');
        break;
      case 'docs':
        this.ui.pushEvent(`📁 ${e.text}`, 'info');
        this.visitor('📁');
        break;
      case 'request': {
        this.ui.pushEvent(`✉️ ${e.text}${e.staff ? ` · ${firstName(e.staff)}` : ''}`, 'courier');
        const seat = this.seatOf[this.staffIdx(e.staff)];
        if (seat) this.toast(seat.x, seat.y - 44, '✉️✓', '#cfe6c4');
        break;
      }
      case 'client_new':
        this.ui.pushEvent(`🤝 ${e.text}${amt ? amt + '/мес' : ''}`, 'order');
        this.visitor('🤝');
        this.celebrate('НОВЫЙ КЛИЕНТ');
        break;
    }
  }

  private walkAnim(s: Phaser.GameObjects.Sprite, char: string, dx: number, dy: number) {
    const dir = Math.abs(dx) >= Math.abs(dy) ? (dx < 0 ? 'left' : 'right') : (dy < 0 ? 'up' : 'down');
    s.play(`lz_${char}-walk-${dir}`, true);
  }

  private walkPath(
    s: Phaser.GameObjects.Sprite,
    char: string,
    steps: ({ to: { x: number; y: number } } | { pause: number; onStart?: () => void })[],
    onComplete: () => void,
  ) {
    const dep = () => s.setDepth(s.y);
    dep();
    let cx = s.x, cy = s.y;
    const tweens: Phaser.Types.Tweens.TweenBuilderConfig[] = [];
    for (const st of steps) {
      if ('pause' in st) {
        tweens.push({ targets: s, x: cx, y: cy, duration: st.pause, onStart: st.onStart });
      } else {
        const { x, y } = st.to;
        const dx = x - cx, dy = y - cy;
        const d = Math.max(200, (Math.hypot(dx, dy) / 46) * 1000);
        tweens.push({ targets: s, x, y, duration: d, onStart: () => this.walkAnim(s, char, dx, dy), onUpdate: dep });
        cx = x; cy = y;
      }
    }
    this.tweens.chain({ targets: s, tweens, onComplete });
  }

  // бухгалтер сдал отчёт: встаёт → проход между столами → архив (взять папку) → стол «Отчёты» → обратно
  private fileReport(staffIdx: number) {
    let seat = this.seatOf[staffIdx];
    if (!seat || this.busy.has(seat.idx) || !DESKS.some((d) => d.x === seat!.x && d.y === seat!.y)) {
      // автор не за рабочим столом/занят → отчёт несёт любой свободный бухгалтер
      const free = this.seats.filter((s) => !this.busy.has(s.idx) && DESKS.some((d) => d.x === s.x && d.y === s.y));
      if (!free.length) return;
      seat = free[Math.floor(Math.random() * free.length)];
    }
    const sIdx = seat.idx;
    this.busy.add(sIdx);
    const { x, y, char, img } = seat;
    const gx = x + 28; // проход между столами
    const pick = ARCHIVE_PICK[Math.floor(Math.random() * ARCHIVE_PICK.length)];
    img.setVisible(false);
    this.nameObjs[sIdx]?.setVisible(false);
    const p = this.add.sprite(gx, y + 4, `lz_${char}_run`, 18).setOrigin(0.5, 1).setDepth(y + 4);
    const tag = this.label(gx, y - 30, deskName(this.model?.staff.list[sIdx]?.name ?? '')).setOrigin(0.5, 1).setDepth(y + 1000);
    const follower = { s: p, t: tag };
    this.followers.push(follower);
    const fy = REPORTS_POS.y + 8;
    this.walkPath(p, char, [
      { to: { x: gx, y: AISLE } },
      { to: { x: pick.x, y: AISLE } },
      { to: { x: pick.x, y: pick.y } },
      { pause: 700, onStart: () => { p.anims.stop(); p.setFrame(2); this.toast(pick.x, pick.y - 40, '🗂️', '#cfe6c4'); } },
      { to: { x: REPORTS_POS.x, y: pick.y } },
      { to: { x: REPORTS_POS.x, y: fy } },
      { pause: 500, onStart: () => { p.anims.stop(); p.setFrame(6); this.dropFolder(); } },
      { to: { x: REPORTS_POS.x, y: AISLE } },
      { to: { x: gx, y: AISLE } },
      { to: { x: gx, y: y + 4 } },
    ], () => {
      p.destroy(); tag.destroy();
      this.followers = this.followers.filter((f) => f !== follower);
      img.setVisible(true);
      this.nameObjs[sIdx]?.setVisible(true);
      this.busy.delete(sIdx);
    });
  }

  private dropFolder() {
    const n = this.folders.length;
    const COLORS = [0x5a8ae0, 0xe0b56a, 0x7fd18a, 0xe05a5a];
    const fx = REPORTS_POS.x - 10 + (n % 3) * 9;
    const fy = REPORTS_POS.y - 15 - Math.floor(n / 3) * 4;
    const f = this.add.rectangle(fx, fy, 8, 6, COLORS[n % COLORS.length]).setStrokeStyle(1, 0x2a2014).setDepth(REPORTS_POS.y + 2);
    this.folders.push(f);
    this.tweens.add({ targets: f, scale: { from: 0, to: 1 }, duration: 250, ease: 'Back.out' });
    if (this.folders.length >= 3 && !this.courierBusy) this.sendReports();
  }

  // накопилось 3 отчёта → курьер забирает пачку и уходит (отправка в налоговую / клиентам)
  private sendReports() {
    this.courierBusy = true;
    const taken = this.folders.length;
    const fy = REPORTS_POS.y + 8;
    const c = this.add.sprite(ENTRANCE.x, ROOM_H - 4, 'lz_Bob_run', 6).setOrigin(0.5, 1);
    this.walkPath(c, 'Bob', [
      { to: { x: ENTRANCE.x, y: fy } },
      { to: { x: REPORTS_POS.x - 18, y: fy } },
      {
        pause: 600, onStart: () => {
          c.anims.stop(); c.setFrame(6);
          this.folders.forEach((b, k) => this.tweens.add({ targets: b, x: REPORTS_POS.x - 18, y: fy - 10, alpha: 0, scale: 0, delay: k * 60, duration: 300, onComplete: () => b.destroy() }));
          this.folders = [];
          this.ui.pushEvent(`📤 Отправлено отчётов: <b>${taken}</b>`, 'courier');
        },
      },
      { to: { x: ENTRANCE.x, y: fy } },
      { to: { x: ENTRANCE.x, y: ROOM_H - 4 } },
    ], () => { c.destroy(); this.courierBusy = false; });
  }

  // клиент заходит на ресепшн (принёс документы / подписать договор) и уходит
  private visitor(icon: string) {
    if (this.visitorBusy) return;
    this.visitorBusy = true;
    const char = LZ_CHARS[1 + Math.floor(Math.random() * (LZ_CHARS.length - 1))];
    const v = this.add.sprite(ENTRANCE.x, ROOM_H - 4, `lz_${char}_run`, 6).setOrigin(0.5, 1).setAlpha(0.95);
    this.walkPath(v, char, [
      { to: { x: ENTRANCE.x, y: CLIENT_SPOT.y } },
      { to: { x: CLIENT_SPOT.x, y: CLIENT_SPOT.y } },
      { pause: 1600, onStart: () => { v.anims.stop(); v.setFrame(2); this.toast(CLIENT_SPOT.x, CLIENT_SPOT.y - 40, icon, '#cfe6c4'); } },
      { to: { x: ENTRANCE.x, y: CLIENT_SPOT.y } },
      { to: { x: ENTRANCE.x, y: ROOM_H - 4 } },
    ], () => { v.destroy(); this.visitorBusy = false; });
  }

  private toast(x: number, y: number, text: string, color: string) {
    const t = this.add.text(x, y, text, { fontFamily: 'monospace', fontSize: '10px', color, backgroundColor: LABEL_BG, padding: { x: 3, y: 1 } }).setOrigin(0.5).setResolution(4).setDepth(99999);
    this.tweens.add({ targets: t, y: y - 16, alpha: 0, duration: 1600, ease: 'Quad.out', onComplete: () => t.destroy() });
  }

  private setupCamera() {
    const cam = this.cameras.main;
    const fit = () => {
      const W = this.scale.width, H = this.scale.height;
      let vw: number, vh: number;
      if (W < 760) { vw = W; vh = Math.max(120, H - Math.round(H * 0.58)); }
      else { vw = Math.max(120, W - PANEL_W); vh = H; }
      cam.setViewport(0, 0, vw, vh);
      cam.setZoom(Math.min((vw / ROOM_W) * 0.98, (vh / ROOM_H) * 0.98));
      cam.centerOn(ROOM_W / 2, ROOM_H / 2);
    };
    fit();
    this.scale.on('resize', fit);
  }
}
