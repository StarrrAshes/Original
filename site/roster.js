// Reads gear from a Fribbels gear.txt, rates it, and builds the best team from a roster.
const WEIGHT = { // Fribbels' gear score: what one point of each substat is worth
  AttackPercent: 1, DefensePercent: 1, HealthPercent: 1, EffectivenessPercent: 1, EffectResistancePercent: 1,
  Attack: 3.46 / 39, Health: 3.09 / 174, Defense: 4.99 / 31, CriticalHitDamagePercent: 8 / 7, CriticalHitChancePercent: 8 / 5, Speed: 2,
};
const SPEED_SETS = { SpeedSet: 0.25, RevengeSet: 0.12, ReversalSet: 0.15, WarfareSet: 0.15 };
const POOL = 10; // heroes the gear part of the rating looks at
const USABLE = 300; // below this gear score a hero is not really built
const SHARE = { heroes: 0.3, gear: 0.5, speed: 0.2 };

// { hero code: { gs, spd, pieces } } for every hero that wears something. codeOf turns a hero row into a code.
export function wornGear(file, codeOf, base) {
  const owner = new Map();
  for (const h of file.heroes ?? []) if (h?.id !== undefined && codeOf(h)) owner.set(String(h.id), codeOf(h));
  const worn = new Map(); // by copy of the hero, since a hero can be owned twice
  for (const item of Array.isArray(file.items) ? file.items : []) {
    const id = [item?.ingameEquippedId, item?.equippedById].map(String).find(x => owner.has(x));
    if (!id || !Array.isArray(item.substats) || !item.main) continue;
    if (!worn.has(id)) worn.set(id, []);
    worn.get(id).push(item);
  }
  const out = {};
  for (const [id, items] of worn) {
    const code = owner.get(id), sets = {};
    let gs = 0, flat = 0;
    for (const item of items) {
      sets[item.set] = (sets[item.set] ?? 0) + 1;
      for (const s of item.substats) { gs += (WEIGHT[s.type] ?? 0) * (+s.value || 0); if (s.type === "Speed") flat += +s.value || 0; }
      if (item.main.type === "Speed") flat += +item.main.value || 0;
    }
    const bonus = Object.entries(SPEED_SETS).reduce((b, [set, share]) => b + (sets[set] >= 4 ? share : 0), 0);
    const row = { gs: Math.round(gs), spd: base[code] ? Math.floor(base[code] * (1 + bonus) + flat) : null, pieces: items.length };
    if (!out[code] || row.gs > out[code].gs) out[code] = row;
  }
  return out;
}

const clamp = x => Math.max(0, Math.min(100, x));

// Three parts, each 0 to 100. Gear counts most, and one good part cannot hide a bad one. gear: { code: { gs, spd } }.
export function rate(engine, owned, gear, bench) {
  const m = engine.m, total = m.codes.map((c, i) => m.picked[0][i] + m.picked[1][i]), all = total.reduce((a, b) => a + b, 0);
  const heroes = 100 * m.codes.reduce((s, c, i) => s + (owned(c) ? total[i] : 0), 0) / all;
  const missing = m.codes.map((c, i) => ({ code: c, share: total[i] / all, strength: m.strength[i] })).filter(h => !owned(h.code) && engine.keep[engine.index.get(h.code)] >= 1)
    .sort((a, b) => b.share * (b.strength - 0.4) - a.share * (a.strength - 0.4)).slice(0, 5);
  const built = Object.entries(gear).filter(([c]) => owned(c)).map(([code, g]) => ({ code, ...g, typical: bench.typical[code] ?? null })).sort((a, b) => b.gs - a.gs);
  // 350 (the least Fribbels' library of strong builds accepts) is 50 points, 430 (usual among its best) is 100.
  const points = gs => clamp(50 + 50 * (gs - bench.gearMin) / (bench.gearBest - bench.gearMin));
  const ten = built.slice(0, POOL), gearPart = ten.reduce((s, h) => s + points(h.gs), 0) / POOL;
  const fastest = built.filter(h => h.spd).sort((a, b) => b.spd - a.spd)[0] ?? null;
  // As fast as the fastest hero of a typical top fight is 100 points, of the slowest quarter of fights 50.
  const speed = m.speed && fastest ? clamp(50 + 50 * (fastest.spd - m.speed.quarter) / (m.speed.half - m.speed.quarter)) : null;
  const parts = Object.entries({ heroes, gear: gearPart, speed }).filter(([, v]) => v !== null), weight = parts.reduce((s, [k]) => s + SHARE[k], 0);
  const average = parts.reduce((s, [k, v]) => s + SHARE[k] * v, 0) / weight;
  return { heroes, missing, built, ready: built.filter(h => h.gs >= bench.gearMin).length, gear: gearPart, middle: ten.length ? ten[ten.length >> 1].gs : null,
    fastest, speed, usable: built.filter(h => h.gs >= USABLE).length,
    overall: built.length ? Math.min(average, Math.min(heroes, gearPart) + 20) : null };
}

// The strongest five from a roster: every hero's own strength plus how well each pair works together.
export function bestTeams(engine, allowed, count = 3) {
  const { m, H, synergy } = engine;
  const pool = [];
  for (let h = 0; h < H; h++) {
    if (engine.keep[h] < 1 || engine.games(h).n < 100 || m.prebanRate[h] >= 0.5 || !allowed(m.codes[h])) continue;
    let own = 0;
    for (const side of [0, 1]) for (const stage of [0, 1, 2]) own += m.base[side][stage][h] / 6;
    pool.push({ h, own });
  }
  let beam = [{ team: [], score: 0 }];
  for (let size = 0; size < 5; size++) {
    const next = new Map();
    for (const b of beam) for (const { h, own } of pool) {
      if (b.team.includes(h)) continue;
      const team = [...b.team, h].sort((x, y) => x - y), key = team.join();
      if (!next.has(key)) next.set(key, { team, score: b.team.reduce((s, x) => s + synergy[x * H + h], b.score + own) });
    }
    beam = [...next.values()].sort((a, b) => b.score - a.score).slice(0, 400);
  }
  const out = [];
  for (const b of beam) {
    if (b.team.length < 5 || out.length === count) break;
    if (out.every(o => o.team.filter(h => b.team.includes(h)).length <= 3)) out.push(b);
  }
  return out.map(b => b.team.map(h => m.codes[h]));
}
