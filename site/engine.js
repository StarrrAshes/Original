// Scores heroes from data/model.json. Mirrors scripts/engine.py; tests/parity.html checks that both agree.
export const ORDER = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 2], [1, 2], [1, 3], [0, 3], [0, 4], [1, 4]];
export const PROTECTED = 2; // the third pick cannot be post-banned
export const LOW = 30; // fewer games than this is "low data"
const STAGE = [0, 0, 1, 2, 2];

function unpack(text, scale) {
  const raw = atob(text), bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  if (scale === 1) return new Int32Array(bytes.buffer);
  const whole = new Int16Array(bytes.buffer);
  const out = new Float32Array(whole.length);
  for (let i = 0; i < whole.length; i++) out[i] = whole[i] / scale;
  return out;
}

export class Engine {
  constructor(m) {
    this.m = m;
    this.H = m.codes.length;
    this.index = new Map(m.codes.map((c, i) => [c, i]));
    // Below 1: rarely owned or rarely played on this server. 0: nobody there has the hero.
    this.keep = m.codes.map(c => m.keep?.[c] ?? 1);
    for (const k of ["synergy", "matchup"]) this[k] = unpack(m[k], 10000);
    for (const k of ["withLift", "vsLift"]) this[k] = unpack(m[k], 5000);
    for (const k of ["withN", "withW", "vsN", "vsW"]) this[k] = unpack(m[k], 1);
  }

  // A named pattern between two heroes: { n, w, expected, bonus }, or undefined.
  pair(a, b) {
    this.pairMap ??= new Map(this.m.pairs.map(([x, y, n, w, expected, bonus]) => [x < y ? x + y : y + x, { n, w, expected, bonus }]));
    return this.pairMap.get(a < b ? a + b : b + a);
  }

  ids(codes) { return codes.map(c => this.index.get(c)).filter(i => i !== undefined); }

  games(i, side) {
    const { played, wins } = this.m;
    if (side === undefined) return { n: played[0][i] + played[1][i], w: wins[0][i] + wins[1][i] };
    return { n: played[side][i], w: wins[side][i] };
  }

  // Best picks for one side. mine/foes/out are hero codes; allowed(code) filters by the player's roster.
  picks(side, slot, mine, foes, out, allowed = () => true, count = 5) {
    const { m, H } = this, a = this.ids(mine), b = this.ids(foes);
    const taken = new Set([...mine, ...foes, ...out]);
    const rows = [];
    for (let h = 0; h < H; h++) {
      const code = m.codes[h];
      if (taken.has(code) || !allowed(code) || !this.keep[h]) continue;
      const risk = slot === PROTECTED ? 0 : m.risk[h];
      let fight = m.base[side][STAGE[slot]][h];
      for (const x of a) fight += this.synergy[x * H + h];
      for (const x of b) fight -= this.matchup[x * H + h];
      rows.push({ code, h, risk, score: (1 - risk) * fight + risk * m.banned[h] });
    }
    // Heroes with keep below 1 hold on to only part of their lead over the middle one of the others.
    const usual = rows.filter(r => this.keep[r.h] >= 1).map(r => r.score).sort((x, y) => y - x), middle = usual[usual.length >> 1];
    for (const r of rows) if (this.keep[r.h] < 1 && r.score > middle) r.score = middle + this.keep[r.h] * (r.score - middle);
    rows.sort((x, y) => y.score - x.score || x.h - y.h);
    return rows.slice(0, count).map(r => ({ ...r, ...this.games(r.h), reason: this.reason(r.h, side, slot, a, b) }));
  }

  // The strongest fact behind a pick, always with the games it rests on.
  reason(h, side, slot, a, b) {
    const { H, m } = this, facts = [];
    const pct = (w, n) => Math.round(100 * w / n) + "%";
    for (const x of a) {
      const i = h * H + x, n = this.withN[i];
      if (n >= LOW && this.synergy[i] > 0.005 && this.withW[i] / n >= 0.52)
        facts.push({ v: this.synergy[i], kind: "with", x, text: `wins ${pct(this.withW[i], n)} with {${m.codes[x]}} (${n.toLocaleString()} games)` });
    }
    for (const x of b) {
      const i = h * H + x, n = this.vsN[i];
      if (n >= LOW && this.matchup[i] > 0.005 && this.vsW[i] / n >= 0.52)
        facts.push({ v: this.matchup[i], kind: "vs", x, text: `wins ${pct(this.vsW[i], n)} against {${m.codes[x]}} (${n.toLocaleString()} games)` });
    }
    facts.sort((p, q) => q.v - p.v);
    const chosen = facts.slice(0, 1).map(f => f.text);
    if (!chosen.length) {
      const g = this.games(h, side), where = side === 0 ? "first pick" : "second pick";
      if (g.n >= LOW) chosen.push(`${pct(g.w, g.n)} win rate on ${where} side (${g.n.toLocaleString()} games)`);
      else {
        const all = this.games(h);
        chosen.push(all.n >= LOW ? `${pct(all.w, all.n)} win rate overall (${all.n.toLocaleString()} games)` : "few games so far, treat this as a guess");
      }
    }
    const risk = Math.round(100 * m.risk[h]);
    if (slot === PROTECTED && risk >= 40) chosen.push(`safe from its ${risk}% ban rate here`);
    const line = chosen.join(", ");
    return line[0].toUpperCase() + line.slice(1);
  }

  // The enemy's most likely next picks.
  next(side, slot, own, other, out, count = 3) {
    const { m, H } = this, a = this.ids(own), b = this.ids(other);
    const taken = new Set([...own, ...other, ...out]);
    const rows = [];
    let total = 0;
    for (let h = 0; h < H; h++) {
      if (taken.has(m.codes[h]) || !this.keep[h]) continue;
      let s = m.prior[side][slot][h];
      for (const x of a) s += this.withLift[x * H + h];
      for (const x of b) s += this.vsLift[x * H + h];
      total += Math.exp(s);
      rows.push({ code: m.codes[h], h, s });
    }
    rows.sort((x, y) => y.s - x.s || x.h - y.h);
    return rows.slice(0, count).map(r => ({ ...r, chance: Math.exp(r.s) / total }));
  }

  // Heroes that cost me most when left open: how often that side picks them, times how much they win.
  prebans(foeSide, out, count = 4) {
    const { m } = this, gone = new Set(out), rows = [];
    for (let h = 0; h < this.H; h++) {
      const g = this.games(h);
      if (gone.has(m.codes[h]) || g.n < LOW) continue;
      const presence = m.presence[foeSide][h];
      rows.push({ code: m.codes[h], h, presence, ...g, prebanRate: m.prebanRate[h], v: presence * (m.strength[h] - 0.5) });
    }
    return rows.filter(r => r.v > 0).sort((x, y) => y.v - x.v).slice(0, count);
  }

  // Heroes most often prebanned, by either side.
  usualBans(out, count = 4) {
    return this.m.codes.map((code, h) => ({ code, rate: this.m.prebanRate[h] })).filter(r => r.rate > 0 && !out.includes(r.code)).sort((x, y) => y.rate - x.rate).slice(0, count);
  }

  // Which of the enemy's five to ban after the draft.
  postban(foeSide, foes, mine) {
    const { m, H } = this, a = foes.map(c => this.index.get(c)), b = this.ids(mine);
    const rows = [];
    a.forEach((h, slot) => {
      if (slot === PROTECTED || h === undefined) return;
      let v = m.base[foeSide][STAGE[slot]][h] - m.banned[h];
      let worst = null;
      for (const x of a) if (x !== undefined && x !== h) v += this.synergy[h * H + x];
      for (const x of b) {
        const e = this.matchup[h * H + x], n = this.vsN[h * H + x];
        v += e;
        if (n >= LOW && this.vsW[h * H + x] / n > 0.5 && (!worst || e > worst.e)) worst = { e, code: m.codes[x], n, w: this.vsW[h * H + x] };
      }
      rows.push({ code: foes[slot], slot, h, v, worst, ...this.games(h) });
    });
    return rows.sort((x, y) => y.v - x.v || x.slot - y.slot);
  }

  // Game plan from past fights, for the heroes left after the bans. Mirrors advise() in scripts/plan.py.
  plan(mine, foes) {
    const p = this.m.plan;
    if (!p) return null;
    const H = p.heroes, CLEAR = 0.02, AVOID = 0.05;
    const ranked = l => l.filter(c => H[c]).sort((a, b) => H[b].focus - H[a].focus);
    const lean = l => l.reduce((s, c) => s + (H[c]?.lean ?? 0), 0);
    const order = ranked(foes), own = ranked(mine), sure = order.length > 0 && H[order[0]].focus >= CLEAR;
    const target = !order.length ? null : sure ? order[0] : order.reduce((a, b) => H[b].dealt > H[a].dealt ? b : a);
    const end = order.at(-1), edge = lean(mine) - lean(foes), goal = edge > p.clear ? "fast" : edge < -p.clear ? "slow" : "even";
    // Name the team that leans the most, with its heroes' own results.
    const team = Math.abs(lean(mine)) >= Math.abs(lean(foes)) ? "mine" : "foes";
    const sum = k => (team === "mine" ? mine : foes).filter(c => H[c]).reduce(([n, w], c) => [n + H[c][k][0], w + H[c][k][1]], [0, 0]);
    return { target, sure, last: end && H[end].focus <= -AVOID && end !== target ? end : null,
      protect: own.length && H[own[0]].focus >= CLEAR ? own[0] : null, goal, team, short: sum("short"), long: sum("long") };
  }

  // Which of my heroes the enemy usually bans.
  banTarget(mine) {
    return mine.map((code, slot) => ({ code, slot, risk: this.m.risk[this.index.get(code)] ?? 0 }))
      .filter(r => r.slot !== PROTECTED).sort((x, y) => y.risk - x.risk)[0];
  }
}
