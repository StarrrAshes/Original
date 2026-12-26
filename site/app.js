import { Engine, ORDER, PROTECTED, LOW } from "./engine.js";
import { wornGear, rate, bestTeams } from "./roster.js";

const IMAGES = "https://static-pubcomm.onstove.com/event/live/epic7/guide/";
const ELEMENTS = [["fire", "Fire"], ["ice", "Ice"], ["wind", "Earth"], ["light", "Light"], ["dark", "Dark"]];
const SETS = {
  set_acc: "Hit", set_att: "Attack", set_coop: "Unity", set_counter: "Counter", set_cri_dmg: "Destruction", set_cri: "Critical",
  set_def: "Defense", set_immune: "Immunity", set_max_hp: "Health", set_penetrate: "Penetration", set_rage: "Rage", set_res: "Resist",
  set_revenge: "Revenge", set_scar: "Injury", set_speed: "Speed", set_vampire: "Lifesteal", set_shield: "Protection", set_torrent: "Torrent",
  set_revenant: "Reversal", set_riposte: "Riposte", set_chase: "Pursuit", set_opener: "Warfare", set_weak: "Weakening", set_might: "Fervor",
};
const FOUNDRY = "world_steam";
const SERVERS = { [FOUNDRY]: "Foundry", world_global: "Global", world_kor: "Korea", world_asia: "Asia", world_jpn: "Japan", world_eu: "Europe" };
// Kit tags, the most telling first. Data is in kits.json.
const KIT = {
  stops_counter: "Stops counterattacks", stops_revive: "Blocks revives", extinction: "Its kills can't be revived", stops_push: "Stops turn boosts", blocks_buffs: "Blocks buffs",
  counters: "Counterattacks", revives: "Revives", nullifier: "Blocks a hit for allies", immunity: "Gives immunity", cleanses_team: "Cleanses allies", heals_team: "Heals allies",
  barrier_team: "Team barrier", shields_team: "Takes hits for allies", pushes_team: "Boosts allies' turns", strips: "Strips buffs", slows: "Pushes enemy turns back",
  controls: "Disables enemies", def_break: "Breaks defense", stealth: "Stealth", hits_all: "Hits all enemies",
};
// [what stops it, what is stopped, how to say it]
const CLASHES = [["stops_counter", "counters", "counterattacks"], ["stops_revive", "revives", "revives"]];
const PREBANS = [["me", 0], ["me", 1], ["foe", 0], ["foe", 1]];

const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "style") node.style.cssText = v;
    else if (v !== undefined && v !== false) node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...kids.filter(k => k !== null && k !== undefined));
  return node;
};
const pct = x => x > 0 && x < 0.005 ? "<1%" : Math.round(100 * x) + "%";
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem("e7." + k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem("e7." + k, JSON.stringify(v)); } catch { /* private mode: lasts until the tab closes */ } },
};

let heroes, byCode, engine, gear, tiers, meta, kits, bench;
let server = store.get("server", FOUNDRY);
if (!SERVERS[server]) server = FOUNDRY;
// Each server is its own account, so each has its own list of heroes I don't have.
const loadMissing = () => new Set(store.get("missing." + server, store.get("missing", [])));
const saveMissing = () => store.set("missing." + server, [...missing]);
let missing = loadMissing();
// What my heroes wear on this server: { code: { gs: gear score of six pieces, spd } }.
const loadWorn = () => store.get("worn." + server, {});
let worn = loadWorn();
let element = null;
let draft = store.get("draft", null) || fresh();

function fresh(first = store.get("first", 0)) {
  // first: 0 when I pick first. picks/bans hold hero codes; steps is the undo history.
  return { first, picks: { me: Array(5).fill(null), foe: Array(5).fill(null) }, bans: { me: [null, null], foe: [null, null] }, skip: false, active: null, steps: [], post: {} };
}
const has = code => !missing.has(code);
const onServer = code => engine.m.keep[code] !== 0;
const nameOf = code => byCode.get(code)?.name ?? code;
const sideOf = who => (who === "me") === (draft.first === 0) ? 0 : 1;
const whoIs = side => sideOf("me") === side ? "me" : "foe";
const other = who => who === "me" ? "foe" : "me";
const used = () => [...draft.picks.me, ...draft.picks.foe, ...draft.bans.me, ...draft.bans.foe].filter(Boolean);
// Both sides preban at the same time, so both may ban the same hero. One side can't ban it twice.
const blocked = slot => slot?.kind === "bans" ? [...draft.picks.me, ...draft.picks.foe, ...draft.bans[slot.who]].filter(Boolean) : used();
const banned = () => [...draft.bans.me, ...draft.bans.foe].filter(Boolean);
const team = who => draft.picks[who].filter(Boolean);
const color = code => `--c:var(--${byCode.get(code)?.attribute_cd ?? "line"})`;

function face(code) {
  const img = el("img", { src: `${IMAGES}images/hero/${code}_s.png`, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer", style: color(code) });
  img.addEventListener("error", () => img.replaceWith(el("span", { class: "noface", style: color(code) }, nameOf(code).slice(0, 2))));
  return img;
}

// ---- whose turn it is
function openSlot() {
  if (draft.active) return draft.active;
  if (!draft.skip && !team("me").length && !team("foe").length)
    for (const [who, i] of PREBANS) if (!draft.bans[who][i]) return { kind: "bans", who, i };
  for (const [side, i] of ORDER) if (!draft.picks[whoIs(side)][i]) return { kind: "picks", who: whoIs(side), i };
  return null;
}
const nextFor = who => { const i = draft.picks[who].indexOf(null); return i < 0 ? null : i; };

function place(code) {
  const slot = openSlot();
  if (!slot || blocked(slot).includes(code)) return;
  draft[slot.kind][slot.who][slot.i] = code;
  draft.steps.push(slot);
  draft.active = null;
  $("search").value = "";
  $("grid").scrollLeft = 0;
  render();
}
function clear(kind, who, i) {
  draft[kind][who][i] = null;
  draft.post = {};
  draft.steps = draft.steps.filter(s => !(s.kind === kind && s.who === who && s.i === i));
  draft.active = { kind, who, i };
  render();
}
function undo() {
  const last = draft.steps.pop();
  if (last) { draft[last.kind][last.who][last.i] = null; draft.active = null; draft.post = {}; }
  else draft.skip = false;
  render();
}
function lack(code) {
  missing.add(code);
  saveMissing();
  render();
}

// ---- draft page
function slotButton(kind, who, i, active, target) {
  const code = draft[kind][who][i], what = `${who === "me" ? "My" : "Enemy"} ${kind === "bans" ? "preban" : "pick"} ${i + 1}`;
  const on = active && active.kind === kind && active.who === who && active.i === i;
  return el("button", {
    class: `slot${on ? " active" : ""}${target === code && code ? " bannable" : ""}`, title: code ? `${nameOf(code)}: click to remove` : what,
    "aria-label": code ? `${what}: ${nameOf(code)}. Remove` : what,
    onclick: () => code ? clear(kind, who, i) : (draft.active = { kind, who, i }, render()),
  }, code ? face(code) : kind === "bans" ? "×" : String(i + 1));
}

const lowBadge = n => n < LOW ? el("span", { class: "low" }, "low data") : null;
const setName = s => SETS[s] ?? s.replace(/^set_/, "").replace(/_/g, " ");

const setNames = use => [...new Set(use)].map(u => setName(u) + (use.filter(x => x === u).length > 1 ? " ×2" : "")).join(" + ");

function gearLine(code) {
  const g = gear[code], row = el("div", { class: "gear" });
  if (!g || !g.sets.length && !g.artifacts.length) return row;
  for (const s of g.sets) row.append(el("span", {}, ...s.use.map(u => el("img", { src: `${IMAGES}wearingStatus/images/sets/${u}.png`, alt: "", referrerpolicy: "no-referrer" })), setNames(s.use)));
  if (g.artifacts[0]) row.append(el("span", {}, "Artifact: " + g.artifacts[0].use));
  return row;
}

const can = (code, tag) => !!kits.heroes[code]?.includes(tag);
const kitText = code => Object.keys(KIT).filter(t => can(code, t)).slice(0, 4).map(t => KIT[t] + (t.startsWith("stops_") && kits.both.includes(code) ? " (both teams)" : "")).join(" · ");
const list = codes => codes.map(nameOf).join(" and ");

// Kits that switch each other off, seen from one hero. Some (Mort) also switch off their own team.
function clashes(code, mine, foes) {
  const notes = [], both = c => kits.both.includes(c);
  for (const [stop, need, word] of CLASHES) {
    const needs = team => team.filter(c => c !== code && can(c, need) && !can(c, stop)), stops = team => team.filter(c => c !== code && can(c, stop));
    if (can(code, stop)) {
      if (needs(foes).length) notes.push([false, `Stops ${word} from ${list(needs(foes))}.`]);
      if (both(code) && needs(mine).length) notes.push([true, `Also stops ${word} from your ${list(needs(mine))}.`]);
    } else if (can(code, need)) {
      if (stops(foes).length) notes.push([true, `Enemy ${list(stops(foes))} stops its ${word}.`]);
      if (stops(mine).some(both)) notes.push([true, `Your ${list(stops(mine).filter(both))} stops its ${word}.`]);
    }
  }
  return notes;
}
// Named patterns with heroes I already picked: the best one, and the worst one if any.
function patterns(code, mine) {
  const found = mine.filter(c => c !== code).map(c => [c, engine.pair(code, c)]).filter(x => x[1]).sort((a, b) => b[1].bonus - a[1].bonus), notes = [];
  const say = ([c, p], word, way) => `${word} your ${nameOf(c)}: ${pct(p.w / p.n)} wins together (${p.n.toLocaleString()} games), about ${Math.round(100 * Math.abs(p.bonus))} points ${way} than you would expect.`;
  if (found[0]?.[1].bonus > 0) notes.push([false, say(found[0], "Great with", "better")]);
  if (found.at(-1)?.[1].bonus < 0) notes.push([true, say(found.at(-1), "Works badly with", "worse")]);
  return notes;
}
const buildNote = code => worn[code] ? `Your build: ${worn[code].gs} gear score${worn[code].spd ? `, ${worn[code].spd} speed` : ""}.` : null;
const noteLines = notes => notes.map(([bad, text]) => el("p", { class: bad ? "clash bad" : "clash" }, text));

function pickCard(p, takable) {
  const why = p.reason.replace(/\{(\w+)\}/g, (_, c) => nameOf(c));
  return el("div", { class: "pick" },
    el("button", { class: "face", "aria-label": nameOf(p.code), title: nameOf(p.code), onclick: () => place(p.code) }, face(p.code)),
    el("div", {}, el("p", { class: "name" }, nameOf(p.code), lowBadge(p.n)), el("p", { class: "why" }, why), ...noteLines([...patterns(p.code, team("me")), ...clashes(p.code, team("me"), team("foe"))]),
      buildNote(p.code) ? el("p", { class: worn[p.code].gs < 300 ? "clash bad" : "kit" }, buildNote(p.code) + (worn[p.code].gs < 300 ? " That is weak for RTA." : "")) : null,
      kitText(p.code) ? el("p", { class: "kit" }, kitText(p.code)) : null),
    el("div", { class: "rate" }, el("b", {}, p.n ? pct(p.w / p.n) : "–"), el("span", {}, `${p.n.toLocaleString()} games`)),
    el("div", { class: "foot" }, gearLine(p.code), el("div", { class: "acts" },
      takable ? el("button", { class: "take", onclick: () => place(p.code) }, "Pick") : null,
      el("button", { onclick: () => lack(p.code) }, "I don't have this"))));
}

function tile(code, lines) {
  return el("button", { onclick: () => place(code) }, face(code), nameOf(code), ...lines.map(t => el("span", { class: "sub" }, t)));
}

// ---- after the draft: goal, whom to attack, whom to protect
function tipCard(label, code, why) {
  return el("div", { class: "pick tip" }, el("span", { class: "face" }, face(code)),
    el("div", {}, el("p", { class: "label" }, label), el("p", { class: "name" }, nameOf(code)), el("p", { class: "why" }, why)));
}

function gamePlan(guess) {
  const box = el("section", {}, el("h2", {}, "Game plan"));
  if (!engine.m.plan) {
    box.append(el("p", { class: "note" }, `No fight results for ${SERVERS[server]} yet. They build up with the daily updates.`));
    return box;
  }
  const post = { me: draft.post?.me ?? guess.me, foe: draft.post?.foe ?? guess.foe };
  const left = who => draft.picks[who].filter((_, i) => i !== post[who]);
  const row = who => el("div", { class: `left ${who}`, role: "group", "aria-label": who === "me" ? "My banned hero" : "Enemy's banned hero" },
    el("span", {}, who === "me" ? "Me" : "Enemy"), ...draft.picks[who].map((code, i) => el("button", {
      class: post[who] === i ? "out" : "", "aria-pressed": String(post[who] === i), disabled: i === PROTECTED, title: nameOf(code), "aria-label": `${nameOf(code)} banned`,
      onclick: () => { draft.post = { ...post, [who]: i }; render(); },
    }, face(code))));
  const H = engine.m.plan.heroes, p = engine.plan(left("me"), left("foe")), of = ([n, w]) => pct(w / n);
  const lose = ([n, w]) => pct(1 - w / n), fights = h => `${(h.hit[0] + h.rest[0]).toLocaleString()} fights`;
  const team = p.team === "mine" ? "Your" : "Their", numbers = `${team} heroes win ${of(p.short)} of short fights and ${of(p.long)} of long ones.`;
  const goal = { fast: ["Win fast", numbers + " Press early and don't let it drag on."], slow: ["Outlast them", numbers + " Stay alive and let it go long."],
    even: [p.target ? `Take down ${nameOf(p.target)}` : "No clear plan", "Short or long makes no clear difference here."] }[p.goal];
  box.append(el("p", { class: "note" }, "Greyed out means banned. Tap the hero that really got banned."), row("me"), row("foe"),
    el("div", { class: "goal" }, el("p", { class: "label" }, "Goal"), el("p", { class: "name" }, goal[0]), el("p", { class: "why" }, goal[1])));
  const mine = left("me"), foes = left("foe"), clash = [];
  for (const [stop, need, word] of CLASHES) {
    const from = (who, codes) => codes.length ? `${word} from ${who}${list(codes)}` : null, needs = codes => codes.filter(c => can(c, need) && !can(c, stop));
    for (const c of foes) if (can(c, stop) && needs(mine).length) clash.push([true, `Enemy ${nameOf(c)} stops ${from("your ", needs(mine))}.`]);
    for (const c of mine) if (can(c, stop)) {
      if (needs(foes).length) clash.push([false, `Your ${nameOf(c)} stops ${from("", needs(foes))}.`]);
      if (kits.both.includes(c) && needs(mine).length) clash.push([true, `Your ${nameOf(c)} also stops ${from("your own ", needs(mine))}.`]);
    }
  }
  box.append(...noteLines(clash));
  if (p.target) {
    const h = H[p.target];
    box.append(tipCard("Attack first", p.target, p.sure ? `Teams that focused ${nameOf(p.target)} won ${of(h.hit)}, the others ${of(h.rest)} (${fights(h)}).`
      : `No clear target in past fights. This one deals ${pct(h.dealt)} of its team's damage.`));
  }
  if (p.last) box.append(tipCard("Leave for last", p.last, `Teams that focused ${nameOf(p.last)} won only ${of(H[p.last].hit)}, the others ${of(H[p.last].rest)} (${fights(H[p.last])}).`));
  if (p.protect) box.append(tipCard("Protect", p.protect, `Its team wins ${lose(H[p.protect].hit)} when it takes more hits than usual, ${lose(H[p.protect].rest)} when not (${fights(H[p.protect])}).`));
  return box;
}

function advice(slot) {
  const box = $("advice"), parts = [], mine = team("me"), foes = team("foe"), out = banned();
  if (slot?.kind === "bans") {
    const mineToBan = slot.who === "me";
    parts.push(el("section", {}, el("h2", {}, mineToBan ? "Preban these" : "Enemy will likely preban"),
      el("div", { class: "likely" }, ...(mineToBan ? engine.prebans(sideOf("foe"), out).map(p => tile(p.code, [`${pct(p.w / p.n)} wins`, `picked ${pct(p.presence)} when open`]))
        : engine.usualBans(blocked(slot)).map(p => tile(p.code, [`banned in ${pct(p.rate)} of drafts`])))),
      el("div", { class: "controls", style: "margin:10px 0 0" }, el("button", { onclick: () => { draft.skip = true; draft.active = null; render(); } }, "Skip prebans"))));
  }
  if (!slot && foes.length === 5) {
    const [best] = engine.postban(sideOf("foe"), draft.picks.foe, mine), risk = engine.banTarget(draft.picks.me);
    if (best) {
      const why = best.worst ? `It wins ${pct(best.worst.w / best.worst.n)} against your ${nameOf(best.worst.code)} (${best.worst.n} games).`
        : best.n ? `It wins ${pct(best.w / best.n)} of ${best.n} games and fits their team best.` : "";
      parts.push(el("section", {}, el("h2", {}, "Post-ban"),
        el("div", { class: "pick" }, el("span", { class: "face" }, face(best.code)), el("div", {}, el("p", { class: "name" }, `Ban ${nameOf(best.code)}`, lowBadge(best.n)), el("p", { class: "why" }, why))),
        risk ? el("p", { class: "note" }, `They will most likely ban your ${nameOf(risk.code)} (banned ${pct(risk.risk)} of the time). Third picks can't be banned.`) : null));
    }
    if (mine.length === 5) parts.push(gamePlan({ me: risk?.slot, foe: best?.slot }));
  }
  const mySlot = slot?.kind === "picks" && slot.who === "me" ? slot.i : nextFor("me");
  const foeSlot = slot?.kind === "picks" && slot.who === "foe" ? slot.i : nextFor("foe");
  const myTurn = slot?.kind === "picks" && slot.who === "me";
  const picks = mySlot === null ? null : engine.picks(sideOf("me"), mySlot, mine, foes, out, has);
  const picksBox = picks && el("section", {}, el("h2", {}, myTurn ? "Best picks for you" : "Best picks for your next turn"),
    ...(picks.length ? picks.map(p => pickCard(p, myTurn)) : [el("p", { class: "note" }, "No heroes left to suggest. Check the My heroes page.")]));
  const nextBox = foeSlot === null ? null : el("section", {}, el("h2", {}, "Enemy will likely pick"),
    el("div", { class: "likely" }, ...engine.next(sideOf("foe"), foeSlot, foes, mine, out).map(p => {
      const t = tile(p.code, [pct(p.chance) + " chance"]);
      if (!(slot?.kind === "picks" && slot.who === "foe")) t.setAttribute("disabled", "");
      return t;
    })));
  parts.push(...(myTurn ? [picksBox, nextBox] : slot?.kind === "bans" ? [picksBox] : [nextBox, picksBox]).filter(Boolean));
  box.replaceChildren(...parts);
}

function render() {
  store.set("draft", draft);
  const slot = openSlot();
  document.querySelectorAll("[data-first]").forEach(b => b.setAttribute("aria-pressed", String(+b.dataset.first === draft.first)));
  const target = !slot && team("foe").length === 5 ? engine.postban(sideOf("foe"), draft.picks.foe, team("me"))[0]?.code : null;
  ["me", "foe"].forEach((who, n) => {
    $("bans-" + n).replaceChildren(...[0, 1].map(i => slotButton("bans", who, i, slot)));
    $("slots-" + n).replaceChildren(...[0, 1, 2, 3, 4].map(i => slotButton("picks", who, i, slot, who === "foe" ? target : null)));
  });
  $("turn").textContent = !slot ? "Draft done. Time to post-ban." :
    slot.kind === "bans" ? (slot.who === "me" ? "Your preban: click a hero" : "Enemy preban: click the hero they banned") :
    slot.who === "me" ? `Your pick ${slot.i + 1} of 5${slot.i === PROTECTED ? " (can't be post-banned)" : ""}` : `Enemy pick ${slot.i + 1} of 5: click what they took`;
  advice(slot);
  paintGrid();
}

const plain = s => s.toLowerCase().normalize("NFD").replace(/[^\p{L}\p{N}]/gu, "");
let gridButtons;
function buildGrid() {
  const sorted = [...heroes].sort((a, b) => games(b.code) - games(a.code) || a.name.localeCompare(b.name));
  gridButtons = sorted.map(h => {
    const b = el("button", { class: "hero", style: color(h.code), title: [h.name, kitText(h.code)].filter(Boolean).join(": "), onclick: () => place(h.code) }, face(h.code), el("span", { class: "label" }, h.name));
    return { h, b, key: plain(h.name) };
  });
  $("grid").replaceChildren(...gridButtons.map(x => x.b));
}
function paintGrid() {
  const q = plain($("search").value), gone = new Set(blocked(openSlot()));
  for (const { h, b, key } of gridButtons) {
    // A hero this server does not have stays reachable by name, in case an enemy turns up with it.
    b.hidden = !(key.includes(q) && (!element || h.attribute_cd === element) && (q || onServer(h.code)));
    b.classList.toggle("gone", gone.has(h.code));
  }
}

// ---- tier list
function renderTiers() {
  const server = $("f-server").value, season = $("f-season").value, side = $("f-side").value;
  const total = new Map();
  let n = 0;
  for (const g of tiers.groups) {
    if (server && g.server !== server || season && g.season !== season || side && g.side !== side) continue;
    n += g.n;
    for (const [code, v] of Object.entries(g.heroes)) {
      const t = total.get(code) ?? [0, 0, 0, 0];
      v.forEach((x, i) => t[i] += x);
      total.set(code, t);
    }
  }
  const rows = [...total].filter(([, v]) => v[1] > 0).map(([code, [picked, played, won, pre]]) => ({
    code, picked, played, won, rate: won / played, score: (won + 25) / (played + 50), pick: picked / n, pre: pre / n, ban: 1 - played / picked,
  })).sort((a, b) => b.score - a.score);
  const showLow = $("f-low").checked, low = rows.filter(r => r.played < LOW), solid = rows.filter(r => r.played >= LOW);
  const cuts = [["S", 0.55, "55%+"], ["A", 0.52, "52–55%"], ["B", 0.49, "49–52%"], ["C", 0.46, "46–49%"], ["D", 0, "under 46%"]];
  const groups = cuts.map(([t, min, text], i) => [t, text, solid.filter(r => r.score >= min && (i === 0 || r.score < cuts[i - 1][1]))]);
  if (showLow) groups.push(["?", "low data", low]);
  $("tier-note").textContent = n ? `${n.toLocaleString()} drafts. Tiers use win rate, pulled toward 50% when games are few. Win rate counts games where the hero was not post-banned.${showLow ? "" : ` ${low.length} heroes under ${LOW} games are hidden.`}`
    : "No drafts match these filters.";
  $("tier-list").replaceChildren(...groups.filter(g => g[2].length).map(([t, text, list]) => el("section", { class: "tier" },
    el("h2", {}, t, el("small", {}, text)),
    el("div", { class: "tier-row" }, ...list.map(r => el("div", { class: "entry" }, face(r.code),
      el("div", {}, el("b", {}, nameOf(r.code)), el("span", {}, `${(100 * r.rate).toFixed(1)}% wins, ${r.played.toLocaleString()} games`, lowBadge(r.played)),
        el("span", { class: "sub" }, `pick ${pct(r.pick)}, preban ${pct(r.pre)}, ban ${pct(r.ban)}`))))))));
}

// ---- my heroes
const verdict = ({ overall: r, usable }) => usable < 8 ? `Too few built heroes for RTA yet (${usable})` : r >= 85 ? "Top 100 level on paper" : r >= 70 ? "Close to the top 100 on paper" : r >= 50 ? "Behind the top 100, but you can win games" : r >= 30 ? "Well behind the top 100" : "Not ready for top-100 teams yet";

function part(name, value, text) {
  return el("div", { class: "part" }, el("div", {}, el("span", {}, name), el("span", {}, value === null ? "–" : `${Math.round(value)}/100`)),
    el("div", { class: "bar" }, el("i", { style: `width:${Math.round(value ?? 0)}%` })), el("p", {}, text));
}

function renderRating() {
  const box = $("rating"), r = rate(engine, has, worn, bench), place = server === FOUNDRY ? "the Foundry top 100" : "the top 100";
  if (!r.built.length) {
    box.replaceChildren(el("h2", {}, "My RTA rating"), el("p", { class: "note" }, "Import gear.txt or add gear by hand to see how your roster compares with top teams."));
    return;
  }
  const level = engine.m.speed, f = r.fastest, list = r.missing.map(h => nameOf(h.code)).join(", ");
  const gearText = `${r.ready} hero${r.ready === 1 ? "" : "es"} with ${bench.gearMin}+ gear score, the least that counts as a strong build. Usual among the best builds in the world: ${bench.gearBest}. Counts your ten best; empty places count as zero.`;
  const speedText = !f ? "No speeds known yet." : !level ? `Your fastest is ${nameOf(f.code)} with ${f.spd}. No turn order data for this server yet.`
    : `Your fastest is ${nameOf(f.code)} with ${f.spd}. In a typical top-100 fight the fastest hero has roughly ${level.half}, estimated from who moved first and by how much.`;
  const weak = r.built.filter(h => h.typical || h.gs < bench.gearMin).slice().sort((a, b) => games(b.code) - games(a.code)).find(h => h.gs < bench.gearMin);
  box.replaceChildren(el("h2", {}, "My RTA rating"),
    el("div", { class: "score" }, el("b", {}, String(Math.round(r.overall))), el("span", {}, verdict(r))),
    el("p", { class: "note" }, `Out of 100, compared with ${place}. This is the site's own scale, not an official rank, and it can't see skill. The game doesn't publish top players' gear, so yours is compared with the best builds in Fribbels' library.`),
    el("div", { class: "parts" },
      part("Heroes", r.heroes, `You own the heroes behind ${pct(r.heroes / 100)} of the picks in top-100 fights.${list ? ` Most useful ones you lack: ${list}.` : ""}`),
      part("Gear", r.gear, gearText), part("Speed", r.speed, speedText)),
    weak ? el("p", {}, `Fix first: ${nameOf(weak.code)}. It is one of the most picked heroes you own, but its gear score is only ${weak.gs}.`) : null,
    r.ready < 13 ? el("p", {}, `Aim for 13 built heroes: up to 8 can be banned or taken before your last pick.`) : null,
    el("table", { class: "builds" }, el("tr", {}, ...["Hero", "Gear score", "Speed", "Usual speed"].map(t => el("th", {}, t))),
      ...r.built.slice(0, 20).map(h => el("tr", {}, el("td", {}, face(h.code), nameOf(h.code)), el("td", { class: h.gs < bench.gearMin ? "clash bad" : "" }, String(h.gs)), el("td", {}, String(h.spd ?? "–")), el("td", {}, String(h.typical ?? "–"))))));
}

function renderTeams() {
  const strong = Object.values(worn).filter(g => g.gs >= 300).length >= 8, ok = c => has(c) && onServer(c) && (!strong || worn[c]?.gs >= 300);
  const best = bestTeams(engine, ok), often = engine.m.codes.filter((c, i) => engine.m.prebanRate[i] >= 0.5 && has(c));
  const duo = engine.m.pairs.filter(([a, b, , , , bonus]) => bonus > 0 && ok(a) && ok(b)).slice(0, 8);
  const good = team => team.flatMap((a, i) => team.slice(i + 1).map(b => [a, b, engine.pair(a, b)])).filter(x => x[2]?.bonus > 0).sort((x, y) => y[2].bonus - x[2].bonus).slice(0, 3);
  $("teams").replaceChildren(el("h2", {}, "Best teams for my roster"),
    el("p", { class: "note" }, `${strong ? "Only heroes with 300+ gear score. " : ""}Built from how strong each hero is and how well every pair works together.${often.length ? ` Left out because they are banned before most drafts: ${often.map(nameOf).join(", ")}.` : ""}`),
    ...(best.length ? best.map(team => el("div", { class: "lineup-box" },
      el("div", { class: "lineup" }, ...team.map(c => el("figure", {}, face(c), nameOf(c)))),
      ...good(team).map(([a, b, p]) => el("p", { class: "clash" }, `${nameOf(a)} + ${nameOf(b)}: ${pct(p.w / p.n)} wins together (${p.n.toLocaleString()} games)`)))) : [el("p", { class: "note" }, "Not enough heroes with match data. Switch more heroes on below.")]),
    ...(duo.length ? [el("h2", { style: "margin-top:16px" }, "Pairs that work really well"), ...duo.map(([a, b, n, w, expected]) => el("p", {}, `${nameOf(a)} + ${nameOf(b)}: ${pct(w / n)} wins together (${n.toLocaleString()} games), ${pct(expected)} expected`))] : []));
}

const games = c => { const i = engine.index.get(c); return i === undefined ? 0 : engine.m.picked[0][i] + engine.m.picked[1][i]; };
function saveWorn() { store.set("worn." + server, worn); }

function addGear(e) {
  e.preventDefault();
  const name = plain($("gear-hero").value), h = heroes.find(x => plain(x.name) === name), gs = Math.round(+$("gear-gs").value), spd = Math.round(+$("gear-spd").value);
  if (!h) { $("gear-note").textContent = "I don't know that hero. Pick a name from the list."; return; }
  worn[h.code] = { gs, spd };
  missing.delete(h.code);
  saveWorn(); saveMissing();
  $("gear-note").textContent = `Saved ${h.name}.`;
  $("gear-form").reset();
  renderRoster();
}

function renderRoster() {
  renderRating();
  renderTeams();
  const q = plain($("roster-search").value);
  const pool = heroes.filter(h => onServer(h.code));
  $("roster-title").textContent = `Heroes I have on ${SERVERS[server]} (${pool.filter(h => has(h.code)).length} of ${pool.length})`;
  $("roster-grid").replaceChildren(...pool.filter(h => plain(h.name).includes(q)).map(h => el("button", {
    class: `hero${has(h.code) ? "" : " off"}`, style: color(h.code), "aria-pressed": String(has(h.code)), title: h.name,
    onclick: () => { has(h.code) ? missing.add(h.code) : missing.delete(h.code); saveMissing(); renderRoster(); },
  }, face(h.code), el("span", { class: "label" }, h.name))));
}

export function readGear(text, list) {
  const rows = JSON.parse(text.replace(/^\uFEFF/, "")).heroes;
  if (!Array.isArray(rows) || !rows.length) throw new Error("no heroes");
  const names = new Map(list.map(h => [plain(h.name), h.code])), codes = new Set(list.map(h => h.code));
  const owned = new Set(), unknown = new Set();
  for (const r of rows) {
    const code = codes.has(r?.code) ? r.code : names.get(plain(String(r?.name ?? "")));
    if (code) owned.add(code); else unknown.add(String(r?.name ?? "unnamed"));
  }
  const codeOf = r => codes.has(r?.code) ? r.code : names.get(plain(String(r?.name ?? "")));
  return { owned, unknown, codeOf };
}

async function importGear(file) {
  const note = $("import-note");
  try {
    const text = await file.text(), { owned, unknown, codeOf } = readGear(text, heroes);
    if (!owned.size) throw new Error("no match");
    missing = new Set(heroes.map(h => h.code).filter(c => !owned.has(c)));
    saveMissing();
    worn = wornGear(JSON.parse(text.replace(/^\uFEFF/, "")), codeOf, bench.base);
    saveWorn();
    const dressed = Object.keys(worn).length;
    note.textContent = `Imported ${owned.size} heroes, ${dressed ? `${dressed} of them with gear` : "but no gear they wear. Export again with gear equipped, or add it by hand"}.` + (unknown.size ? ` Not recognised: ${[...unknown].slice(0, 8).join(", ")}${unknown.size > 8 ? "…" : ""}.` : "");
    renderRoster();
  } catch {
    note.textContent = "Couldn't read heroes from that file. Export gear.txt from Fribbels again with heroes included; your list was not changed.";
  }
}

// ---- page
function show(tab) {
  for (const id of ["draft", "tiers", "roster"]) $(id).hidden = id !== tab;
  document.querySelectorAll("[data-tab]").forEach(b => b.dataset.tab === tab ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"));
  if (tab === "draft") render(); else if (tab === "tiers") renderTiers(); else renderRoster();
  if (location.hash.slice(1) !== tab) history.replaceState(null, "", "#" + tab);
}

function about() {
  const when = new Date(meta.updated), days = Math.floor((Date.now() - when) / 864e5);
  const text = when.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  $("updated").textContent = `Last updated ${text}` + (days >= 2 ? ` (${days} days ago)` : "");
  $("updated").classList.toggle("old", days >= 2);
  const here = meta[server === FOUNDRY ? "foundry" : "main"], t = here.test, line = (n, r) => `${n}: ${pct(r.top5.win_rate)} wins when players took one of its top 5 (${r.top5.picks_matched.toLocaleString()} picks), names the winner ${(100 * r.winner_accuracy).toFixed(1)}% of the time.`;
  $("about").replaceChildren(
    el("p", {}, server === FOUNDRY
      ? `Foundry: built from ${here.matches.toLocaleString()} matches of its top 100 players, ${here.oldest.slice(0, 10)} to ${here.newest.slice(0, 10)}. Heroes nobody there has are hidden until one is picked in a match; search still finds them. Limited heroes count for less the more rarely Foundry players pick them, and so do heroes with under 30 games there.`
      : `Built from ${here.matches.toLocaleString()} matches of the top 100 players on Global, Korea, Asia, Japan and Europe, ${here.oldest.slice(0, 10)} to ${here.newest.slice(0, 10)}. These servers play each other, so they share the same advice.`),
    t.engine.top5.win_rate !== null && t.simple.top5.win_rate !== null ? el("p", {}, `Tested on the newest ${t.test.toLocaleString()} matches. ${line("This engine", t.engine)} ${line("Highest win rate only", t.simple)}`) : null,
    here.plan ? el("p", {}, `Attack target tested on the newest ${here.plan.test.toLocaleString()} fights: teams that focused it won ${pct(here.plan.focused.win_rate)}, the others ${pct(here.plan.not.win_rate)}.`) : null,
    here.pairs?.good.win_rate ? el("p", {}, `Pairs it calls great won ${pct(here.pairs.good.win_rate)} of newer games it hadn't seen, where ${pct(here.pairs.good.expected)} was expected. Groups of three were left out: their good results turned out to be luck.`) : null,
    el("p", {}, "Kit notes cover the heroes picked on Foundry. They explain picks and warn you, but don't change the order: in tests they made it no better, because match results already show what kits do."),
    el("p", {}, "It only recommends picks and never touches the game. Not affiliated with Smilegate. Images belong to Smilegate and load from the official site."));
}

async function load(name) {
  const r = await fetch(`data/${name}.json`, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${name}: ${r.status}`);
  return r.json();
}

const ready = {}; // engine and gear per data set, kept after the first load
async function advisor(id) {
  const prefix = id === FOUNDRY ? "foundry-" : "";
  const [model, sets] = ready[prefix] ?? await Promise.all([load(prefix + "model"), load(prefix + "gear")]);
  ready[prefix] = [model instanceof Engine ? model : new Engine(model), sets];
  return ready[prefix];
}

async function changeServer(id) {
  $("server").disabled = true;
  try {
    [engine, gear] = await advisor(id);
    server = id;
    store.set("server", id);
    missing = loadMissing();
    worn = loadWorn();
    $("f-server").value = id;
    $("gear-note").textContent = "";
    $("import-note").textContent = "";
    about();
    buildGrid();
    show(["draft", "tiers", "roster"].find(tab => !$(tab).hidden));
  } catch (e) {
    console.error(e);
    $("server").value = server;
    $("turn").textContent = `The ${SERVERS[id]} data didn't load. Check your connection and try again.`;
  }
  $("server").disabled = false;
}

async function start() {
  try { [heroes, tiers, meta, kits, bench, [engine, gear]] = await Promise.all([...["heroes", "tiers", "meta", "kits", "benchmarks"].map(load), advisor(server)]); }
  catch (e) {
    console.error(e);
    document.querySelectorAll(".page").forEach(p => p.hidden = true);
    $("about").replaceChildren(el("p", { class: "fail" }, "The draft data didn't load. Check your connection and refresh the page."));
    return;
  }
  // A hero that is already in matches but not yet in the official list still shows up, by code.
  const listed = new Set(heroes.map(h => h.code));
  for (const code of new Set([...meta.unnamed, ...engine.m.codes])) if (!listed.has(code)) heroes.push({ code, name: code });
  byCode = new Map(heroes.map(h => [h.code, h]));
  for (const kind of ["picks", "bans"]) for (const who of ["me", "foe"]) draft[kind][who] = draft[kind][who].map(c => byCode.has(c) ? c : null);

  $("f-server").append(el("option", { value: "" }, "All"), ...[...new Set(tiers.groups.map(g => g.server))].map(s => el("option", { value: s }, SERVERS[s] ?? s)));
  $("f-server").value = server;
  $("server").append(...Object.entries(SERVERS).map(([id, name]) => el("option", { value: id }, name)));
  $("server").value = server;
  $("server").addEventListener("change", e => changeServer(e.target.value));
  $("f-season").append(el("option", { value: "" }, "All"), ...tiers.seasons.map(s => el("option", { value: s.code }, s.name)));
  if (tiers.seasons[0]) $("f-season").value = tiers.seasons[0].code;
  $("elements").replaceChildren(...ELEMENTS.map(([id, label]) => el("button", {
    "aria-label": label, title: label, "aria-pressed": "false",
    onclick: e => { element = element === id ? null : id; [...$("elements").children].forEach(b => b.setAttribute("aria-pressed", String(b === e.currentTarget && !!element))); paintGrid(); },
  }, el("span", { class: "dot", style: `--c:var(--${id})` }))));

  document.querySelectorAll("[data-tab]").forEach(b => b.addEventListener("click", () => show(b.dataset.tab)));
  document.querySelectorAll("[data-first]").forEach(b => b.addEventListener("click", () => { draft.first = +b.dataset.first; draft.active = null; store.set("first", draft.first); render(); }));
  $("undo").addEventListener("click", undo);
  $("reset").addEventListener("click", () => { draft = fresh(draft.first); render(); });
  $("search").addEventListener("input", paintGrid);
  $("search").addEventListener("keydown", e => {
    if (e.key !== "Enter" || !e.target.value) return;
    const hit = gridButtons.find(x => !x.b.hidden && !x.b.classList.contains("gone"));
    if (hit) place(hit.h.code);
  });
  for (const id of ["f-server", "f-season", "f-side", "f-low"]) $(id).addEventListener("change", renderTiers);
  $("roster-search").addEventListener("input", renderRoster);
  $("gear-form").addEventListener("submit", addGear);
  $("hero-names").append(...heroes.map(h => el("option", { value: h.name })));
  $("all-on").addEventListener("click", () => { missing.clear(); saveMissing(); renderRoster(); });
  $("gearfile").addEventListener("change", e => { const f = e.target.files[0]; if (f) importGear(f); e.target.value = ""; });

  addEventListener("hashchange", () => { const tab = location.hash.slice(1); if (["draft", "tiers", "roster"].includes(tab) && $(tab).hidden) show(tab); });

  about();
  buildGrid();
  show(["draft", "tiers", "roster"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "draft");
}
if ($("grid")) start();
