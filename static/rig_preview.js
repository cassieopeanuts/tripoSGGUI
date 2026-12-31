// Compact color-coded 2D SVG blueprint preview for all 14 skeleton presets.
// Colors match static/rig_guide.js: gold=spine, cyan=left, coral=right, lime=extra (tail/wings/thumb/sockets).

const COL = {
  spine: '#fbbf24',
  left: '#38bdf8',
  right: '#fb7185',
  extra: '#a3e635',
  muted: '#64748b',
};

const _BIPED_LINES = [
  ['spine', 50, 74, 50, 14], // Hips->Head
  ['left', 50, 32, 66, 36], ['left', 66, 36, 76, 56], // L Arm
  ['right', 50, 32, 34, 36], ['right', 34, 36, 24, 56], // R Arm
  ['left', 50, 74, 59, 76], ['left', 59, 76, 61, 93], // L Leg
  ['right', 50, 74, 41, 76], ['right', 41, 76, 39, 93], // R Leg
];
const _BIPED_DOTS = [
  ['spine', 50, 74], ['spine', 50, 56], ['spine', 50, 38], ['spine', 50, 26], ['spine', 50, 14],
  ['left', 66, 36], ['left', 72, 46], ['left', 76, 56],
  ['right', 34, 36], ['right', 28, 46], ['right', 24, 56],
  ['left', 59, 76], ['left', 60, 85], ['left', 61, 93],
  ['right', 41, 76], ['right', 40, 85], ['right', 39, 93],
];

const _TAIL_LINES = [
  ['extra', 50, 72, 68, 76], ['extra', 68, 76, 82, 68], ['extra', 82, 68, 89, 58],
];
const _TAIL_DOTS = [
  ['extra', 68, 76], ['extra', 82, 68], ['extra', 89, 58],
];

const _WING_LINES = [
  ['extra', 50, 34, 70, 22], ['extra', 70, 22, 92, 16], ['extra', 92, 16, 95, 34],
  ['extra', 50, 34, 30, 22], ['extra', 30, 22, 8, 16], ['extra', 8, 16, 5, 34],
];
const _WING_DOTS = [
  ['extra', 70, 22], ['extra', 92, 16], ['extra', 95, 34],
  ['extra', 30, 22], ['extra', 8, 16], ['extra', 5, 34],
];

export const RIG_BLUEPRINTS = {
  biped: {
    bones: 21,
    hint: 'Humanoid • front-facing character',
    lines: _BIPED_LINES,
    dots: _BIPED_DOTS,
  },
  creature_tail: {
    bones: 25,
    hint: 'Humanoid + 4-bone tail (cats, lizards)',
    lines: [..._BIPED_LINES, ..._TAIL_LINES],
    dots: [..._BIPED_DOTS, ..._TAIL_DOTS],
  },
  humanoid_wings: {
    bones: 27,
    hint: 'Humanoid + dual 3-bone wings',
    lines: [..._BIPED_LINES, ..._WING_LINES],
    dots: [..._BIPED_DOTS, ..._WING_DOTS],
  },
  quadruped: {
    bones: 21,
    hint: '4-leg beast / animal + 4-bone tail',
    lines: [
      ['spine', 30, 48, 72, 46], ['spine', 72, 46, 84, 32],
      ['left', 66, 47, 68, 72], ['left', 68, 72, 70, 90],
      ['right', 58, 47, 56, 72], ['right', 56, 72, 54, 90],
      ['left', 36, 48, 34, 72], ['left', 34, 72, 32, 90],
      ['right', 28, 48, 25, 72], ['right', 25, 72, 22, 90],
      ['extra', 30, 48, 15, 38], ['extra', 15, 38, 8, 26],
    ],
    dots: [
      ['spine', 30, 48], ['spine', 50, 47], ['spine', 72, 46], ['spine', 84, 32],
      ['left', 68, 72], ['left', 70, 90], ['right', 56, 72], ['right', 54, 90],
      ['left', 34, 72], ['left', 32, 90], ['right', 25, 72], ['right', 22, 90],
      ['extra', 15, 38], ['extra', 8, 26],
    ],
  },
  avian: {
    bones: 19,
    hint: 'Bird / wyvern • 2 legs + wide wings + tail',
    lines: [
      ['spine', 46, 58, 54, 24],
      ['left', 48, 58, 56, 76], ['left', 56, 76, 58, 92],
      ['right', 44, 58, 38, 76], ['right', 38, 76, 36, 92],
      ..._WING_LINES,
      ['extra', 46, 58, 32, 70],
    ],
    dots: [
      ['spine', 46, 58], ['spine', 50, 42], ['spine', 54, 24],
      ['left', 56, 76], ['left', 58, 92], ['right', 38, 76], ['right', 36, 92],
      ..._WING_DOTS, ['extra', 32, 70],
    ],
  },
  arachnid: {
    bones: 29,
    hint: 'Spider / crab • 8 radial legs + abdomen',
    lines: [
      ['spine', 50, 34, 50, 58], ['extra', 50, 58, 50, 84],
      ['left', 50, 38, 74, 24], ['left', 74, 24, 90, 34],
      ['left', 50, 44, 78, 40], ['left', 78, 40, 92, 52],
      ['left', 50, 50, 76, 58], ['left', 76, 58, 90, 72],
      ['left', 50, 56, 70, 74], ['left', 70, 74, 82, 88],
      ['right', 50, 38, 26, 24], ['right', 26, 24, 10, 34],
      ['right', 50, 44, 22, 40], ['right', 22, 40, 8, 52],
      ['right', 50, 50, 24, 58], ['right', 24, 58, 10, 72],
      ['right', 50, 56, 30, 74], ['right', 30, 74, 18, 88],
    ],
    dots: [
      ['spine', 50, 34], ['spine', 50, 48], ['spine', 50, 58], ['extra', 50, 84],
      ['left', 74, 24], ['left', 90, 34], ['left', 78, 40], ['left', 92, 52],
      ['left', 76, 58], ['left', 90, 72], ['left', 70, 74], ['left', 82, 88],
      ['right', 26, 24], ['right', 10, 34], ['right', 22, 40], ['right', 8, 52],
      ['right', 24, 58], ['right', 10, 72], ['right', 30, 74], ['right', 18, 88],
    ],
  },
  serpent: {
    bones: 10,
    hint: 'Snake / worm / tentacle chain (10b)',
    lines: [
      ['spine', 16, 62, 32, 38], ['spine', 32, 38, 50, 62],
      ['spine', 50, 62, 68, 38], ['spine', 68, 38, 86, 58],
    ],
    dots: [
      ['spine', 16, 62], ['spine', 32, 38], ['spine', 50, 62], ['spine', 68, 38], ['spine', 86, 58],
    ],
  },
  hand_right: {
    bones: 19,
    hint: 'FPS right hand • 5 fingers + GripSocket',
    lines: [
      ['spine', 52, 90, 52, 60],
      ['extra', 52, 72, 26, 58], ['extra', 26, 58, 18, 44], // Thumb on inner side
      ['left', 40, 60, 36, 20], ['left', 50, 58, 50, 12],
      ['right', 60, 60, 63, 20], ['right', 68, 64, 74, 34],
    ],
    dots: [
      ['spine', 52, 90], ['spine', 52, 72], ['spine', 52, 60],
      ['extra', 26, 58], ['extra', 18, 44],
      ['left', 36, 20], ['left', 50, 12], ['right', 63, 20], ['right', 74, 34],
    ],
  },
  hand_left: {
    bones: 19,
    hint: 'FPS left hand • 5 fingers + GripSocket',
    lines: [
      ['spine', 48, 90, 48, 60],
      ['extra', 48, 72, 74, 58], ['extra', 74, 58, 82, 44], // Thumb mirrored
      ['left', 60, 60, 64, 20], ['left', 50, 58, 50, 12],
      ['right', 40, 60, 37, 20], ['right', 32, 64, 26, 34],
    ],
    dots: [
      ['spine', 48, 90], ['spine', 48, 72], ['spine', 48, 60],
      ['extra', 74, 58], ['extra', 82, 44],
      ['left', 64, 20], ['left', 50, 12], ['right', 37, 20], ['right', 26, 34],
    ],
  },
  head_bust: {
    bones: 5,
    hint: 'Head / bust • neck, jaw & eyes',
    lines: [
      ['spine', 50, 88, 50, 16],
      ['extra', 50, 62, 50, 74],
      ['left', 64, 42, 64, 36], ['right', 36, 42, 36, 36],
    ],
    dots: [
      ['spine', 50, 88], ['spine', 50, 60], ['spine', 50, 16],
      ['extra', 50, 74], ['left', 64, 40], ['right', 36, 40],
    ],
  },
  prop_sockets: {
    bones: 3,
    hint: 'Weapon / tool • Root, Grip & Tip sockets',
    lines: [['spine', 50, 86, 50, 16], ['extra', 50, 68, 68, 68], ['left', 50, 20, 68, 20]],
    dots: [['spine', 50, 86], ['extra', 68, 68], ['left', 68, 20]],
  },
  prop_hinge: {
    bones: 2,
    hint: 'Chest / door • Base + hinged Lid',
    lines: [['spine', 50, 82, 50, 50], ['extra', 30, 50, 70, 26]],
    dots: [['spine', 50, 82], ['spine', 50, 50], ['extra', 70, 26]],
  },
  prop_root: {
    bones: 1,
    hint: 'Simple movable prop (1 Root bone)',
    lines: [['spine', 50, 82, 50, 42]],
    dots: [['spine', 50, 82], ['spine', 50, 42]],
  },
  prop: {
    bones: 0,
    hint: 'Static mesh — no skeleton baked',
    lines: [],
    dots: [],
  },
};

export function renderRigBlueprintSvg(basePreset) {
  const bp = RIG_BLUEPRINTS[basePreset] || RIG_BLUEPRINTS.biped;
  if (!bp.lines.length) {
    return `<svg viewBox="0 0 100 100" class="rbp-svg" aria-hidden="true">
      <rect x="24" y="28" width="52" height="44" rx="5" fill="none" stroke="${COL.muted}" stroke-width="2" stroke-dasharray="5 4"/>
      <line x1="24" y1="28" x2="76" y2="72" stroke="${COL.muted}" stroke-width="1.5" stroke-opacity="0.45"/>
      <text x="50" y="54" text-anchor="middle" fill="${COL.muted}" font-size="11" font-family="monospace">NO RIG</text>
    </svg>`;
  }
  const segs = bp.lines.map(([g, x1, y1, x2, y2]) =>
    `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${COL[g]}" stroke-width="2.6" stroke-linecap="round"/>`
  ).join('');
  const pts = bp.dots.map(([g, x, y]) =>
    `<circle cx="${x}" cy="${y}" r="3.4" fill="${COL[g]}" stroke="#0a0e16" stroke-width="1.2"/>`
  ).join('');
  return `<svg viewBox="0 0 100 100" class="rbp-svg" aria-hidden="true">${segs}${pts}</svg>`;
}
