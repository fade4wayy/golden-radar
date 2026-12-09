// Golden Radar: the manager's screen. Vanilla JS, no dependencies, no build step.
// Every piece of API text reaches the DOM through textContent (see build()), never through innerHTML.

const MINUS = '−';
const SVG_NS = 'http://www.w3.org/2000/svg';
const MONTHS = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
const TABS = ['overview', 'feed', 'check', 'quality'];
const CATS = [['eco', 'ЭК', 'Экономический'], ['pol', 'ПОЛ', 'Политический'], ['soc', 'СОЦ', 'Социальный'],
  ['tech', 'ТЕХ', 'Технологический'], ['nat', 'ПРИР', 'Природный']];
const SOURCES = { '24.kg': '24.kg', azattyk: 'Азаттык', kabar: 'Кабар', kaktus: 'Kaktus.media', sputnik: 'Sputnik Кыргызстан',
  tazabek: 'Tazabek', gold: 'Цена золота', fx: 'Курс доллара к сому', weather: 'Погода', quake: 'Землетрясения' };
const SAMPLES = ['Перевал Отмок закрыт из-за снегопада', 'Цена золота обновила максимум',
  'Кабмин предложил повысить роялти для золотодобывающих компаний', 'На руднике Джеруй обрушение, погиб рабочий',
  'Сборная выиграла матч', 'Веерные отключения электроэнергии зимой'];
const EVENTS = ['событие', 'события', 'событий'];
const NEWS = ['новость', 'новости', 'новостей'];
/** The highlight of an event: critical, serious, or the strongest of a quiet period. */
const flagText = ev => ev.critical ? 'Критическое событие' : ev.serious ? 'Серьёзное событие' : ev.top ? 'Главное за период' : '';
const flag = ev => flagText(ev) && h('span', { class: 'flag', 'data-testid': 'flag', text: flagText(ev) });
const DAYS = ['день', 'дня', 'дней'];
const FILTER_DEFAULTS = { days: '7', department: '', category: '', chain: '', q: '' };
const REFRESH_MS = 60000;

// ------------------------------------------------------------------------------------------- helpers

const $ = id => document.getElementById(id);

function build(el, attrs, kids) {
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value == null || value === false) continue;
    if (key === 'text') el.textContent = value;
    else if (key === 'style') for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, v);
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...kids.flat(Infinity).filter(kid => kid != null && kid !== false));
  return el;
}
const h = (tag, attrs, ...kids) => build(document.createElement(tag), attrs, kids);
const s = (tag, attrs, ...kids) => build(document.createElementNS(SVG_NS, tag), attrs, kids);
const fill = (el, ...kids) => { el.replaceChildren(...kids.flat(Infinity).filter(kid => kid != null && kid !== false)); return el; };

/** Russian number: decimal comma, real minus, explicit plus for positive values. */
function fmt(value, digits = 1, signed = true) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  const rounded = Number(Number(value).toFixed(digits));
  const body = Math.abs(rounded).toLocaleString('ru-RU', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return (rounded < 0 ? MINUS : rounded > 0 && signed ? '+' : '') + body;
}
const plain = value => (typeof value === 'number'
  ? value.toLocaleString('ru-RU', { maximumFractionDigits: 2 }).replace('-', MINUS) : String(value ?? '—'));
const whole = value => fmt(value, Number.isInteger(value) ? 0 : 1);
/** Sign class of a value as it is shown with `digits` decimals: neg | pos | zero. */
function tone(value, digits = 2) {
  const rounded = Number(Number(value || 0).toFixed(digits));
  return rounded < 0 ? 'neg' : rounded > 0 ? 'pos' : 'zero';
}
function plural(n, [one, few, many]) {
  const a = Math.abs(n) % 100, b = a % 10;
  return a > 10 && a < 20 ? many : b === 1 ? one : b > 1 && b < 5 ? few : many;
}
const count = (n, forms) => `${fmt(n, 0, false)} ${plural(n, forms)}`;
const pad = n => String(n).padStart(2, '0');
const dayLabel = iso => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
/** "9 дек, 14:05" in Bishkek time (UTC+6 all year). */
function timeLabel(iso) {
  const stamp = new Date(iso).getTime();
  if (!iso || Number.isNaN(stamp)) return '—';
  const d = new Date(stamp + 6 * 3600e3);
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}, ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
const catName = key => CATS.find(c => c[0] === key)?.[2] || key;
const safeUrl = url => (/^https?:\/\//i.test(url || '') ? url : null);
function sourceName(source, origin) {
  if (origin === 'manual') return source && source !== 'ручной ввод' ? `${source}, добавлено вручную` : 'Добавлено вручную';
  return SOURCES[source] || source || 'Источник не указан';
}

async function api(path, method = 'GET', body) {
  const res = await fetch(`/api${path}`, { method, headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined });
  if (!res.ok) throw Object.assign(new Error(`HTTP ${res.status}`), { status: res.status });
  return res.json();
}

// The four states of a data block: loading, empty, error with retry, data.
const loading = (lines = 4) => h('div', { class: 'state-loading', 'data-testid': 'state-loading', role: 'status', 'aria-label': 'Загрузка данных' },
  Array.from({ length: lines }, () => h('i', { class: 'bone' })));
const empty = text => h('p', { class: 'state-empty', 'data-testid': 'state-empty', text });
const failure = (text, retry) => h('div', { class: 'state-error', 'data-testid': 'state-error', role: 'alert' },
  h('p', { text }), h('button', { class: 'btn btn-small btn-dark', type: 'button', text: 'Повторить', onclick: retry }));

// ------------------------------------------------------------------------------- shared components

const badge = (impact, extra = '', testid) => h('span', { class: `badge ${tone(impact, 0)} ${extra}`, 'data-testid': testid,
  title: `Влияние на компанию по шкале от ${MINUS}5 до +5: ${fmt(impact, 0)}`, text: fmt(impact, 0) });

/** Horizontal diverging bar: negative grows to the left, positive to the right. */
function divBar(value, max, digits = 2) {
  const share = max ? Math.min(100, (Math.abs(value) / max) * 100) : 0;
  return h('span', { class: `dbar ${tone(value, digits)}`, 'aria-hidden': 'true' }, h('i', { style: { width: `${share / 2}%` } }));
}

/** Five risk categories, 0..5 each. `full` shows whole names instead of abbreviations. */
function meters(categories, full = false) {
  return h('div', { class: `meters${full ? ' full' : ''}` }, CATS.map(([key, short, name]) => {
    const level = categories?.[key] || 0, label = `${name}: ${level} из 5`;
    return h('span', { class: `meter${level ? '' : ' off'}`, role: 'img', title: label, 'aria-label': label },
      h('b', { text: full ? name : short }), h('span', { class: 'segs' }, [1, 2, 3, 4, 5].map(n => h('i', { class: n <= level ? 'on' : null }))),
      full && h('em', { text: level }));
  }));
}

const pills = names => h('ul', { class: 'pills' }, names.map(name => h('li', { text: name })));
const block = (title, ...kids) => h('section', { class: 'block' }, h('h3', { class: 'sub', text: title }), kids);
const arrowIcon = () => s('svg', { class: 'icon', viewBox: '0 0 20 20', width: 20, height: 20, 'aria-hidden': 'true' },
  s('path', { d: 'M3 10h14M12 5l5 5-5 5', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));

/** "база 1 + близость 2 + сила 2 = уровень 5, знак −" for one fired driver. */
function formula(f) {
  const sum = f.base + f.closeness + f.strength + (f.shift || 0);
  let text = `база ${f.base} + близость ${f.closeness} + сила ${f.strength}`;
  if (f.shift) text += ` ${f.shift < 0 ? MINUS : '+'} сдвиг ${Math.abs(f.shift)}`;
  text += ` = уровень ${f.level}`;
  if (sum !== f.level) text += ` (сумма ${fmt(sum, 0, false)}, ограничена пределом фактора)`;
  return `${text}, знак ${f.sign > 0 ? '+' : f.sign < 0 ? MINUS : 'не определён'}`;
}

/** The rule trace: which drivers fired and how each level was assembled. */
function traceBlock(trace) {
  const chips = (label, words) => (words?.length
    ? h('p', { class: 'chips' }, h('span', { class: 'chips-label', text: label }), words.map(w => h('span', { class: 'chip', text: w }))) : null);
  const model = trace.model;
  return h('div', { class: 'trace' },
    trace.tier_label && h('p', { class: 'muted', text: `География события: ${trace.tier_label}.` }),
    chips('Места', trace.geo), chips('Отрасль', trace.industry), chips('Посторонняя тема', trace.noise),
    (trace.fired || []).map(f => h('article', { class: 'fired' },
      h('header', null, h('h4', { text: f.name }), h('span', { class: 'tag', text: catName(f.category) }),
        h('strong', { class: `mark ${tone(f.value, 1)}`, text: whole(f.value) })),
      h('p', { class: 'formula', text: formula(f) }),
      f.scale != null && f.scale !== 1 && h('p', { class: 'muted', text: `Вес направления ${plain(f.scale)}: оценка фактора ${whole(f.value)}.` }),
      chips('Тема', f.topic), chips('Близость', f.closeness_why), chips('Сила', f.strength_why), chips('Сдвиг', f.shift_why),
      f.sign_from === 'default' ? h('p', { class: 'muted', text: 'Знак: обычное направление для этого фактора.' })
        : chips({ denial: 'Не случилось', mixed: 'Две части с разным знаком', lifted: 'Плохое снято', harm: 'Названы потери', mitigation: 'Попытка снять риск' }[f.sign_from] || 'Знак', f.sign_why),
      h('p', { class: 'muted', text: [f.why && `${f.why[0].toUpperCase()}${f.why.slice(1)}.`,
        f.half_life && `Влияние слабеет вдвое за ${plain(f.half_life)} ${plural(Math.ceil(f.half_life), DAYS)}.`].filter(Boolean).join(' ') }))),
    model && h('p', { class: 'muted', text: `Собственная модель: значимость ${fmt((model.p_relevant || 0) * 100, 0, false)}%, оценка ${fmt(model.impact, 1)}.`
      + (trace.model_disagrees ? ' Модель оценивает новость иначе, уверенность снижена.' : '') }));
}

/** What the core read in the item: the kind of material, the facts, who confirms it. */
function readingBlock(reading) {
  if (!reading) return null;
  const fact = (label, value) => value && h('li', null, h('span', { class: 'fact-label', text: label }), h('span', { text: value }));
  const kind = reading.kind, weaker = kind.weight > 0 && kind.weight < 1;
  const confirmation = reading.official.length ? `названо ведомство: ${reading.official.join(', ')}`
    : reading.confirmed ? 'сообщили несколько изданий'
      : reading.article_read ? 'ведомство не названо, издание одно: вес в индексе вдвое ниже' : 'оценён только заголовок, подтверждение не проверялось';
  return block('Что прочитано', h('ul', { class: 'facts', 'data-testid': 'reading' },
    fact('Тип материала', kind.label + (kind.why ? ` (${kind.why})` : '') + (weaker ? `, учитывается ${plain(kind.weight)} от силы` : '')),
    fact('Срок', reading.duration), fact('Масштаб', reading.percent), fact('Подтверждение', confirmation)));
}

/** Score and wording per department: who is hit, how hard, what changes and what to check first. */
function effectsBlock(score) {
  const effects = (score.effects || []).filter(e => e.score || e.note || e.text);
  if (!effects.length) return score.departments?.length ? block('Кого касается', pills(score.departments.map(d => d.name))) : null;
  return block('Кого и как затрагивает',
    score.mechanism && h('p', { class: 'muted', text: score.mechanism }),
    h('ul', { class: 'effects', 'data-testid': 'effects' }, effects.map(e => h('li', { class: `effect${e.score ? '' : ' quiet'}`, 'data-testid': 'effect' },
      h('strong', { class: `effect-score ${tone(e.score, 0)}`, title: `Влияние на подразделение: ${fmt(e.score, 0)}`, text: fmt(e.score, 0) }),
      h('div', { class: 'effect-body' }, h('h4', { text: e.name }),
        e.text && h('p', { text: e.text }), e.note && h('p', { class: 'muted', text: e.note }),
        e.check && h('p', { class: 'muted', text: `Первый шаг: ${e.check[0].toLowerCase()}${e.check.slice(1)}` }))))));
}

/** Reading, departments, explanation, rule trace, categories. Shared by the event drawer and the check result. */
function scoreBody(score, explanationTestid) {
  const trace = score.trace || {};
  return [
    readingBlock(score.reading),
    effectsBlock(score),
    block('Почему такая оценка', h('p', { class: 'why', 'data-testid': 'summary', text: score.summary || score.explanation || 'Объяснение не сформировано.' }),
      h('details', { class: 'steps' }, h('summary', { text: 'Как получена оценка, по шагам' }),
        h('p', { 'data-testid': explanationTestid, text: score.explanation || 'Объяснение не сформировано.' }))),
    (trace.fired?.length || trace.model || trace.noise?.length) && block('Разбор по правилам', traceBlock(trace)),
    block('Категории риска', meters(score.categories, true)),
    score.chain?.length && block('Звенья производственной цепочки', pills(score.chain.map(c => c.label))),
    h('p', { class: 'muted', text: `Уверенность оценки: ${fmt((score.confidence || 0) * 100, 0, false)}%.${score.by_model ? ' Оценка поставлена по модели.' : ''}` }),
  ];
}

// ---------------------------------------------------------------------------------------- overview

let overview = null;
let reference = null;
let chartWidth = 0;
const OVERVIEW_BLOCKS = { hero: 6, brief: 4, chart: 8, contributions: 8, breakdown: 6, chain: 4, departments: 6, indicators: 4 };

async function loadOverview(silent = false) {
  if (!overview && !silent) {
    fill($('overview-error'));
    $('overview-grid').hidden = false;
    for (const [id, lines] of Object.entries(OVERVIEW_BLOCKS)) fill($(id), loading(lines));
  }
  try {
    overview = await api('/overview');
    $('notice').hidden = true;
    $('overview-grid').hidden = false;
    fill($('overview-error'));
    renderOverview();
  } catch {
    if (overview) {  // keep the data on screen, show a small non-blocking message
      $('notice-text').textContent = `Не удалось обновить данные. На экране данные на ${timeLabel(overview.generated_at)}.`;
      $('notice').hidden = false;
    } else {
      $('overview-grid').hidden = true;
      $('updated').textContent = 'Нет связи с сервисом';
      fill($('overview-error'), h('div', { class: 'card' }, failure('Не удалось загрузить картину дня. Проверьте, что сервис запущен.', () => loadOverview())));
    }
  }
}

function renderOverview() {
  const focusKey = document.activeElement?.dataset?.fk;  // an auto-refresh must not drop keyboard focus
  renderHeader(overview);
  renderHero(overview);
  renderBrief(overview);
  renderChart();
  renderContributions(overview);
  renderChain(overview);
  renderDepartments(overview);
  renderIndicators(overview);
  if (!reference) fillSelects();
  if (focusKey) document.querySelector(`[data-fk="${CSS.escape(focusKey)}"]`)?.focus({ preventScroll: true });
}

function renderHeader(data) {
  $('updated').textContent = `Обновлено ${timeLabel(data.generated_at)}`;
  const sources = data.sources || [], failed = sources.filter(src => src.fail_count > 0 || !src.last_ok);
  $('sources-dot').className = `dot ${failed.length ? 'neg' : 'pos'}`;
  $('sources-label').textContent = !sources.length ? 'Источники: нет данных'
    : failed.length ? `Источники: сбой в ${failed.length} из ${sources.length}` : `Источники: ${sources.length} из ${sources.length} в норме`;
  fill($('sources-list'), sources.map(src => {
    const bad = failed.includes(src);
    return h('li', null, h('i', { class: `dot ${bad ? 'neg' : 'pos'}` }), h('span', { text: SOURCES[src.source] || src.source }),
      h('span', { class: 'muted', text: bad ? `сбой, попыток подряд: ${src.fail_count}` : `получен ${timeLabel(src.last_ok)}` }));
  }));
  $('foot-meta').textContent = [reference?.kb_version && `база знаний ${reference.kb_version}`,
    data.counts && `новостей в базе: ${fmt(data.counts.news_total, 0, false)}`].filter(Boolean).join(' · ');
}

/** The picture in a minute: the state, the main reason, what is new, who looks first. A line about an event opens it. */
function renderBrief(data) {
  const lines = data.brief || [];
  fill($('brief'), !lines.length ? empty('Пока нет данных, чтобы описать обстановку.')
    : h('dl', { class: 'brief-list', 'data-testid': 'brief' }, lines.map(line => h('div', { 'data-key': line.key },
      h('dt', { text: line.label }),
      h('dd', null, line.id == null ? line.text
        : h('button', { class: 'news-title', type: 'button', 'data-fk': `brief-${line.key}`, text: line.text,
          onclick: e => openEvent(line.id, {}, e.currentTarget) })))))); 
}

function renderHero(data) {
  const ix = data.index, c = data.counts || {};
  const pos = (Math.max(-5, Math.min(5, ix.value)) + 5) * 10;  // percent along the −5…+5 scale
  const delta = (label, value) => h('div', null, h('dt', { text: label }), h('dd', null, h('i', { class: `arrow ${tone(value, 1)}` }), fmt(value, 1)));
  const part = (label, value) => h('div', null, h('dt', { text: label }), h('dd', { text: fmt(value, 2) }));
  const horizon = key => data.by_horizon?.find(item => item.key === key)?.label;
  fill($('hero'),
    h('div', { class: 'hero-main' },
      h('strong', { class: 'hero-value', 'data-testid': 'index-value', text: fmt(ix.value, 1) }),
      h('div', { class: 'hero-status' },
        h('span', { class: `status ${ix.status.key}`, 'data-testid': 'index-status', text: ix.status.label }),
        h('span', { class: 'hero-note', 'data-testid': 'index-sides',
          text: `Минусы ${fmt(ix.minus, 1)} · плюсы ${fmt(ix.plus, 1)} · шкала от ${MINUS}5 до +5` }))),
    h('div', { class: 'gauge', role: 'img', 'aria-label': `Положение индекса на шкале от ${MINUS}5 до +5: ${fmt(ix.value, 1)}` },
      h('i', { class: 'gauge-track' }),
      h('i', { class: `gauge-fill ${tone(ix.value, 1)}`, style: { left: `${Math.min(pos, 50)}%`, width: `${Math.abs(pos - 50)}%` } }),
      h('i', { class: 'gauge-mark', style: { left: `${pos}%` } }),
      [-5, -3, -1, 0, 1, 3, 5].map(t => h('span', { class: 'gauge-tick', style: { left: `${(t + 5) * 10}%` }, text: fmt(t, 0) }))),
    h('dl', { class: 'facts' }, delta('За сутки', ix.delta_day), delta('За неделю', ix.delta_week),
      part(horizon('operational') || 'Оперативное', ix.operational), part(horizon('strategic') || 'Стратегическое', ix.strategic)),
    h('p', { class: 'hero-foot' }, h('b', { text: `Событий в силе: ${fmt(c.in_force, 0, false)}` }),
      h('span', { text: `Оперативное и стратегическое в сумме дают индекс. За неделю прочитано новостей: ${fmt(c.news_week, 0, false)}, `
        + `значимых: ${fmt(c.relevant_week, 0, false)}, критических: ${fmt(c.critical_week, 0, false)}.` })));
}

/** 30-day index chart: fixed −5…+5 axis, zero line, band lines at ±1 and ±3, markers on days with critical events. */
function renderChart() {
  const box = $('chart'), series = overview?.series || [];
  if (!overview) return;
  if (series.length < 2) { fill(box, empty('История индекса пока не накоплена.')); return; }
  chartWidth = Math.round(box.clientWidth);
  const W = Math.max(280, chartWidth), H = W < 520 ? 260 : 420, m = { l: 30, r: 48, t: 16, b: 28 };
  const n = series.length, step = (W - m.l - m.r) / (n - 1);
  const x = i => m.l + i * step, y = v => m.t + (5 - Math.max(-5, Math.min(5, v))) * (H - m.t - m.b) / 10;
  const line = series.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join('');
  const area = `${line}L${x(n - 1).toFixed(1)} ${y(0)}L${x(0)} ${y(0)}Z`;
  const last = series[n - 1], values = series.map(p => p.value), dayIndex = new Map(series.map((p, i) => [p.day, i]));

  const tip = h('div', { class: 'tip', role: 'tooltip', hidden: true });
  const guide = s('line', { class: 'guide', y1: m.t, y2: H - m.b, visibility: 'hidden' });
  const showTip = (px, py, head, text) => {
    fill(tip, h('b', { text: head }), h('span', { text }));
    const half = Math.min(130, W / 2);
    tip.style.left = `${Math.max(half, Math.min(W - half, px))}px`;
    tip.style.top = `${py}px`;
    tip.hidden = false;
  };
  const hideTip = () => { tip.hidden = true; guide.setAttribute('visibility', 'hidden'); };

  const stacked = new Map();  // several critical events on one day are stacked towards the zero line
  const markers = (overview.markers || []).map(mk => {
    const i = dayIndex.get(mk.day);
    if (i == null) return null;
    const k = stacked.get(i) || 0;
    stacked.set(i, k + 1);
    const cx = x(i), cy = y(series[i].value) + (series[i].value < 0 ? -1 : 1) * k * 13;
    const head = `${dayLabel(mk.day)} · оценка ${fmt(mk.impact, 0)}`;
    const open = e => openEvent(mk.id, mk, e.currentTarget), show = () => showTip(cx, cy, head, mk.title);
    return s('g', { class: `marker ${tone(mk.impact, 0)}`, tabindex: 0, role: 'button', 'data-fk': `mk-${mk.id}`, 'aria-label': `${head}. ${mk.title}`,
      onclick: open, onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(e); } },
      onmouseenter: show, onfocus: show, onmouseleave: hideTip, onblur: hideTip },
    s('circle', { class: 'hit', cx, cy, r: 10 }), s('circle', { class: 'dot', cx, cy, r: 5 }));
  });

  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'group', 'data-testid': 'index-chart',
    'aria-label': `Индекс за 30 дней: от ${fmt(Math.min(...values), 1)} до ${fmt(Math.max(...values), 1)}, сейчас ${fmt(last.value, 1)}. `
      + `Критических событий за месяц: ${overview.markers?.length || 0}.` },
  s('defs', null,
    s('clipPath', { id: 'clip-neg' }, s('rect', { x: 0, y: y(0), width: W, height: H })),
    s('clipPath', { id: 'clip-pos' }, s('rect', { x: 0, y: 0, width: W, height: y(0) }))),
  [5, 3, 1, 0, -1, -3, -5].map(t => [
    s('line', { class: t === 0 ? 'g-zero' : Math.abs(t) === 5 ? 'g-edge' : 'g-band', x1: m.l, x2: W - m.r, y1: y(t), y2: y(t) }),
    s('text', { class: 'tick', x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end' }, fmt(t, 0))]),
  series.map((p, i) => (n - 1 - i) % 7 === 0 && s('text', { class: 'tick', x: x(i), y: H - 6, 'text-anchor': 'middle' }, dayLabel(p.day))),
  s('path', { class: 'area neg', d: area, 'clip-path': 'url(#clip-neg)' }),
  s('path', { class: 'area pos', d: area, 'clip-path': 'url(#clip-pos)' }),
  s('path', { class: 'line', d: line }),
  guide,
  s('rect', { class: 'hover', x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, onmouseleave: hideTip,
    onmousemove: e => {
      const rect = svg.getBoundingClientRect();
      const i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - rect.left) * W / rect.width - m.l) / step)));
      guide.setAttribute('x1', x(i)); guide.setAttribute('x2', x(i)); guide.setAttribute('visibility', 'visible');
      showTip(x(i), y(series[i].value), dayLabel(series[i].day), `Индекс ${fmt(series[i].value, 1)}`);
    } }),
  s('circle', { class: 'last', cx: x(n - 1), cy: y(last.value), r: 4 }),
  s('text', { class: 'last-label', x: x(n - 1) + 8, y: y(last.value) + 5 }, fmt(last.value, 1)),
  markers);
  fill(box, svg, tip);
}

function renderContributions(data) {
  const top = data.top || [], max = Math.max(0, ...top.map(t => Math.abs(t.contribution)));
  fill($('contributions'), !top.length ? empty('Сейчас нет событий и показателей, которые двигают индекс.')
    : h('ol', { class: 'contrib', 'data-testid': 'contributions' }, top.map(t => {
      const isEvent = t.kind === 'event';
      const story = t.news > 1 && `${count(t.news, ['новость', 'новости', 'новостей'])} об этом · ${t.state.label}`;
      const meta = isEvent ? [t.driver, story || sourceName(t.source), timeLabel(t.published_at)]
        : ['Внешний показатель', data.indicators?.find(ind => ind.key === t.id)?.detail].filter(text => text && !t.title.includes(text));
      const main = [h('span', { class: 'contrib-title', text: t.title }),
        h('span', { class: 'contrib-meta', text: [...meta, !t.counted && 'не учтён в индексе'].filter(Boolean).join(' · ') })];
      return h('li', { class: `contrib-row${t.counted ? '' : ' quiet'}` },
        isEvent ? h('button', { class: 'contrib-main', type: 'button', 'data-fk': `top-${t.id}`,
          onclick: e => openEvent(t.id, { title: t.title, contribution: t.contribution, value_now: t.value }, e.currentTarget) }, main)
          : h('div', { class: 'contrib-main' }, main),
        divBar(t.contribution, max), h('span', { class: 'num', text: fmt(t.contribution, 2) }));
    })));

  const rows = (title, list, share) => {
    const peak = Math.max(0, ...list.map(item => Math.abs(item.contribution)));
    return [h('h3', { class: 'sub', text: title }), h('ul', { class: 'breakdown' }, list.map(item => h('li', null,
      h('span', { class: 'breakdown-name' }, item.label, share && h('small', { text: `вес ${fmt(item.share * 100, 0, false)}%` })),
      divBar(item.contribution, peak), h('span', { class: 'num', text: fmt(item.contribution, 2) }))))];
  };
  fill($('breakdown'), rows('По категориям риска', data.by_category || [], true), rows('По горизонту', data.by_horizon || [], false));
}

/** Strength class of a link or department: h1 weak, h2 noticeable, h3 critical (same thresholds as the index status). */
function heat(value) {
  const sign = tone(value, 1), size = Math.abs(value);
  return sign === 'zero' ? 'zero' : `${sign} h${size >= 3 ? 3 : size >= 1 ? 2 : 1}`;
}

function renderChain(data) {
  const chain = data.chain || [];
  fill($('chain'), !chain.length ? empty('Звенья цепочки не заданы.') : h('ol', { class: 'chain', 'data-testid': 'chain-map' },
    chain.map((link, i) => h('li', null, h('a', { class: `cell ${heat(link.index)}`, href: `#feed?chain=${encodeURIComponent(link.key)}`,
      'data-fk': `chain-${link.key}`, title: 'Открыть события звена в ленте' },
    h('span', { class: 'cell-step', text: pad(i + 1) }), h('span', { class: 'cell-name', text: link.label }),
    h('strong', { class: 'cell-value', text: fmt(link.index, 1) }),
    h('span', { class: 'cell-events', text: link.events ? count(link.events, EVENTS) : 'нет событий' }))))));
}

function renderDepartments(data) {
  const list = data.departments || [];
  fill($('departments'), !list.length ? empty('Справочник подразделений пуст.') : h('ul', { class: 'deps', 'data-testid': 'departments' },
    list.map(dep => h('li', null, h('a', { class: `dep ${tone(dep.index, 1)}${!dep.events && tone(dep.index, 1) === 'zero' ? ' quiet' : ''}`,
      href: `#feed?department=${dep.id}`, 'data-fk': `dep-${dep.id}`, title: 'Открыть события подразделения в ленте' },
    h('span', { class: 'dep-name', text: dep.name }),
    h('span', { class: 'dep-events', text: dep.events ? count(dep.events, EVENTS) : 'нет событий' }),
    h('strong', { class: 'dep-value', text: fmt(dep.index, 1) }),
    h('i', { class: 'dep-bar', style: { '--share': `${Math.min(100, Math.abs(dep.index) * 20)}%` } }))))));
}

function renderIndicators(data) {
  const list = data.indicators || [];
  fill($('indicators'), !list.length ? empty('Внешние показатели не настроены.') : h('ul', { class: 'indicators', 'data-testid': 'indicators' },
    list.map(ind => h('li', { class: 'ind' },
      h('h3', { text: ind.name }),
      ind.value != null && h('p', { class: 'ind-value' }, plain(ind.value), ind.unit && h('span', { text: ` ${ind.unit}` })),
      h('p', { class: 'ind-marks' },
        h('span', { class: `delta ${tone(ind.score, 1)}`, text: `балл ${fmt(ind.score, 1)}` }),
        ind.stale && h('span', { class: 'delta stale', text: 'устарел' })),
      h('p', { class: 'ind-detail', text: ind.detail }),
      !ind.counted && tone(ind.score, 1) !== 'zero' && h('p', { class: 'ind-hint', text: 'Не учтён: сильнее новость по тому же фактору' }),
      h('p', { class: 'ind-foot', text: [ind.day && `данные за ${dayLabel(ind.day)}`, `вклад в индекс ${fmt(ind.contribution, 2)}`].filter(Boolean).join(' · ') })))));
}

let digestText = '';
async function loadDigest() {
  const box = $('digest');
  if (!digestText) fill(box, loading(4));
  try {
    digestText = ((await api('/digest')).text || '').trim();
    $('digest-copy').disabled = !digestText;
    fill(box, digestText ? h('blockquote', { class: 'quote', 'data-testid': 'digest-text', text: digestText }) : empty('Текст для дайджеста пока не сформирован.'));
  } catch {
    if (!digestText) fill(box, failure('Не удалось загрузить блок для дайджеста.', loadDigest));
  }
}

async function copyDigest() {
  const btn = $('digest-copy');
  try {
    await navigator.clipboard.writeText(digestText);
  } catch {  // clipboard API needs a secure context; fall back to a selection copy
    const area = h('textarea', { class: 'sr-only', 'aria-hidden': 'true' });
    area.value = digestText;
    document.body.append(area);
    area.select();
    document.execCommand('copy');
    area.remove();
  }
  btn.textContent = 'Скопировано';
  setTimeout(() => { btn.textContent = 'Скопировать'; }, 2000);
}

// -------------------------------------------------------------------------------------------- feed

const feed = { filters: { ...FILTER_DEFAULTS }, seq: 0, shown: false };

async function loadReference() {
  try { reference = await api('/reference'); } catch { reference = null; }  // selects then fall back to the overview lists
  fillSelects();
  if (overview) renderHeader(overview);
}

function fillSelects() {
  const options = (select, list) => {
    const first = select.options[0];
    fill(select, first, list.map(([value, text]) => h('option', { value, text })));
  };
  const deps = [...(reference?.departments || overview?.departments || [])].sort((a, b) => a.id - b.id);
  options($('f-department'), deps.map(d => [d.id, d.name]));
  options($('f-category'), (reference?.categories || CATS.map(([key, , label]) => ({ key, label }))).map(c => [c.key, c.label]));
  options($('f-chain'), (reference?.chain || overview?.chain || []).map(c => [c.key, c.label]));
  syncFilters();
}

function syncFilters() {
  const form = $('feed-filters');
  for (const [name, value] of Object.entries(feed.filters)) form.elements[name].value = value;
  $('feed-reset').hidden = Object.entries(FILTER_DEFAULTS).every(([name, value]) => feed.filters[name] === value);
}

const feedQuery = () => new URLSearchParams(Object.entries(feed.filters).map(([name, value]) => [name, value.trim()])
  .filter(([, value]) => value)).toString();

function setFilters(next) {
  feed.filters = Object.fromEntries(Object.keys(FILTER_DEFAULTS).map(name => [name, String(next[name] ?? FILTER_DEFAULTS[name])]));
  if (!['1', '3', '7', '30'].includes(feed.filters.days)) feed.filters.days = FILTER_DEFAULTS.days;
  if (!CATS.some(c => c[0] === feed.filters.category)) feed.filters.category = '';
  if (!/^\d{1,2}$/.test(feed.filters.department)) feed.filters.department = '';
  syncFilters();
  history.replaceState(null, '', `#feed?${feedQuery()}`);
  loadFeed();
}

async function loadFeed() {
  const seq = ++feed.seq, box = $('feed');
  if (feed.shown) box.setAttribute('aria-busy', 'true'); else fill(box, loading(10));
  $('feed-count').textContent = 'Загружаем события';
  try {
    const data = await api(`/feed?${feedQuery()}`);
    if (seq !== feed.seq) return;
    const items = data.items.filter(ev => !ev.by_model);  // the API order: the strongest first
    const background = data.items.filter(ev => ev.by_model);
    feed.shown = data.items.length > 0;
    $('feed-count').textContent = !data.total ? 'Событий не найдено'
      : `Найдено: ${count(data.total, EVENTS)}${data.news_total > data.total ? ` (${count(data.news_total, NEWS)})` : ''}`
        + `${data.total > data.items.length ? `, показаны первые ${data.items.length}` : ''}. Сначала самые сильные.`;
    fill(box, !data.items.length ? empty('По этим условиям событий нет. Измените период или снимите фильтры.') : [
      items.length ? h('ol', { class: 'feed', 'data-testid': 'feed-list' }, items.map(feedItem)) : null,
      background.length ? h('details', { class: 'feed-more', 'data-testid': 'feed-background', open: !items.length },
        h('summary', { text: `Фон: ${count(background.length, EVENTS)} с оценкой по модели, не сильнее ±1` }),
        h('p', { class: 'muted', text: 'Правила не нашли здесь канал влияния на компанию; собственная модель считает новость значимой. В индексе такие события весят мало.' }),
        h('ol', { class: 'feed' }, background.map(feedItem))) : null]);
  } catch {
    if (seq !== feed.seq) return;
    feed.shown = false;
    $('feed-count').textContent = '';
    fill(box, failure('Не удалось загрузить ленту.', loadFeed));
  }
  box.removeAttribute('aria-busy');
}

function feedItem(ev) {
  const meta = [sourceName(ev.source, ev.origin), timeLabel(ev.published_at), ev.n_sources > 1 && `в ${ev.n_sources} источниках`];
  return h('li', { class: `news${ev.critical ? ' critical' : flagText(ev) ? ' serious' : ''}`, 'data-testid': 'feed-item', 'data-id': ev.id,
    onclick: e => { if (!e.target.closest('a')) openEvent(ev.id, ev, e.currentTarget.querySelector('.news-title')); } },
  badge(ev.impact),
  h('div', { class: 'news-head' },
    flag(ev),
    h('h3', null, h('button', { class: 'news-title', type: 'button', 'data-fk': `ev-${ev.id}`, text: ev.title })),
    h('p', { class: 'news-meta' }, ev.tone && h('span', { class: tone(ev.impact, 0), 'data-testid': 'feed-tone', text: ev.tone }),
      meta.filter(Boolean).map(text => h('span', { text })), ev.by_model && h('span', { class: 'tag', text: 'по модели' }),
      ev.more > 0 && h('span', { class: 'tag', 'data-testid': 'feed-more', text: `ещё ${count(ev.more, NEWS)} об этом` }),
      ev.kind && ev.kind.key !== 'event' && h('span', { class: 'tag', text: ev.kind.label }), ev.confirmed && h('span', { class: 'tag', text: 'подтверждено' })),
    ev.summary && !ev.by_model && h('p', { class: 'news-why', 'data-testid': 'feed-summary', text: ev.summary })),
  meters(ev.categories),
  hitDepartments(ev));
}

/** Departments with their own scores: «Закупки и логистика −3». Falls back to plain names. */
function hitDepartments(ev) {
  const hit = (ev.effects || []).filter(e => e.score);
  if (hit.length) return h('ul', { class: 'pills' }, hit.slice(0, 4).map(e => h('li', null, e.name, ' ', h('b', { class: tone(e.score, 0), text: fmt(e.score, 0) }))));
  return ev.departments?.length ? pills(ev.departments.map(d => d.name)) : null;
}

// ------------------------------------------------------------------------------------ event drawer

let drawerOpener = null;
let drawerSeq = 0;

/** `opener` gets the focus back when the drawer closes. */
function openEvent(id, hint = {}, opener = null) {
  const dialog = $('drawer'), body = $('drawer-body'), seq = ++drawerSeq;
  if (!dialog.open) { drawerOpener = opener || document.activeElement; dialog.showModal(); }
  $('drawer-title').textContent = hint.title || 'Событие';
  fill(body, loading(8));
  api(`/events/${id}`).then(ev => { if (seq === drawerSeq) renderEvent(ev, hint); }, err => {
    if (seq === drawerSeq) fill(body, failure(err.status === 404 ? 'Событие не найдено: возможно, его убрали из ленты.' : 'Не удалось загрузить событие.', () => openEvent(id, hint)));
  });
}

function renderEvent(ev, hint) {
  const inTop = overview?.top?.find(t => t.kind === 'event' && t.id === ev.id);
  const contribution = hint.contribution ?? inTop?.contribution, valueNow = hint.value_now ?? inTop?.value;
  const url = safeUrl(ev.url);
  const also = (ev.also_in || []).map(a => h('li', null, safeUrl(a.url)
    ? h('a', { href: a.url, target: '_blank', rel: 'noopener', text: a.title || sourceName(a.source) }) : h('span', { text: a.title }),
  h('span', { class: 'muted', text: ` · ${sourceName(a.source)}` })));
  $('drawer-title').textContent = ev.title;
  fill($('drawer-body'),
    h('div', { class: 'verdict' }, badge(ev.impact, 'big'), h('div', null,
      h('p', { class: 'verdict-tone', text: `Тональность: ${ev.tone || 'не определена'}` }),
      h('p', { class: 'muted', text: [sourceName(ev.source, ev.origin), timeLabel(ev.published_at), ev.n_sources > 1 && `в ${ev.n_sources} источниках`,
        ev.by_model && 'по модели'].filter(Boolean).join(' · ') }))),
    flag(ev),
    url ? h('a', { class: 'link', href: url, target: '_blank', rel: 'noopener' }, 'Открыть первоисточник', arrowIcon())
      : h('p', { class: 'muted', text: 'Событие добавлено вручную, ссылки на первоисточник нет.' }),
    contribution != null && block('Вклад в индекс сейчас', h('p', { class: 'now' },
      h('strong', { class: `mark ${tone(contribution, 2)}`, text: fmt(contribution, 2) }),
      h('span', { class: 'muted', text: valueNow == null ? '' : tone(valueNow, 2) === 'zero' ? 'Событие уже вышло из расчёта.'
        : `Текущая сила события ${fmt(valueNow, 1)}: со временем она слабеет.` }))),
    ev.story && ev.story.total > 1 && block('Ситуация',
      h('p', { class: 'muted', 'data-testid': 'story', text: `${count(ev.story.total, ['новость', 'новости', 'новостей'])} об одном и том же, состояние: ${ev.story.state.label}. `
        + (ev.story.counted ? 'В индексе ситуацию представляет это событие.' : 'В индекс входит самое сильное событие ситуации, это — нет.') }),
      h('ul', { class: 'story' }, ev.story.news.filter(n => n.id !== ev.id).slice(0, 6).map(n => h('li', null,
        h('b', { class: tone(n.impact, 0), text: fmt(n.impact, 0) }),
        h('button', { class: 'news-title', type: 'button', text: n.title, onclick: () => openEvent(n.id, { title: n.title }) }),
        h('span', { class: 'muted', text: `${sourceName(n.source)} · ${timeLabel(n.published_at)}` }))))),
    scoreBody(ev, 'event-explanation'),
    ev.text && block(ev.reading?.article_read ? 'Начало статьи' : 'Анонс из ленты',
      h('p', { class: 'quote', 'data-testid': 'event-text', text: ev.text.length > 900 ? `${ev.text.slice(0, 900).trimEnd()}…` : ev.text })),
    ev.audits?.length && block('Независимая проверка', h('ul', { class: 'bullets', 'data-testid': 'event-audits' }, ev.audits.map(a => h('li', null,
      h('strong', { text: `Агент-скептик: ${a.agrees_now ? 'согласен с оценкой' : 'не согласен'}, его оценка ${fmt(a.impact, 0)}. ` }),
      h('span', { class: 'muted', text: a.note ? `${a.note[0].toUpperCase()}${a.note.slice(1)}.` : '' }))))),
    also.length && block('Также в', h('ul', { class: 'bullets' }, also)));
}

// ------------------------------------------------------------------------------------------- check

const check = { payload: null, result: null, addedId: null, note: '' };

async function runCheck() {
  const out = $('check-out'), btn = $('check-submit');
  btn.disabled = true;
  btn.textContent = 'Оцениваем';
  if (check.result) out.setAttribute('aria-busy', 'true'); else fill(out, h('div', { class: 'card' }, loading(8)));
  try {
    check.result = await api('/check', 'POST', check.payload);
    Object.assign(check, { addedId: null, note: '' });
    renderCheck();
    if (out.getBoundingClientRect().top > window.innerHeight * 0.6) out.scrollIntoView({ block: 'start' });  // phones: the result is below the form
  } catch (err) {
    check.result = null;
    fill(out, h('div', { class: 'card' }, failure(err.status === 422 ? 'Проверьте поля: заголовок от 3 до 500 знаков, дата из календаря.'
      : 'Не удалось оценить новость.', runCheck)));
  }
  out.removeAttribute('aria-busy');
  btn.disabled = false;
  btn.textContent = 'Оценить';
}

function renderCheck() {
  const { score, index } = check.result, same = tone(index.delta, 2) === 'zero';
  const whatIf = block('Что будет с индексом', h('p', { class: 'whatif' },
    h('span', { class: 'whatif-from', text: `сейчас ${fmt(index.before, 2)}` }), arrowIcon(),
    h('strong', { 'data-testid': 'check-index-after', text: fmt(index.after, 2) }),
    h('span', { class: `delta ${tone(index.delta, 2)}`, text: same ? 'без изменений' : `изменение ${fmt(index.delta, 2)}` })),
  h('p', { class: 'muted', text: check.result.can_add === false ? 'Расчёт для события, опубликованного сейчас. На этом показе новости в ленту не добавляются.'
      : 'Расчёт для события, опубликованного сейчас. Индекс на экране меняется только после добавления в ленту.' }));
  const verdict = h('div', { class: 'verdict' }, badge(score.impact, 'big', 'check-impact'), h('div', null,
    h('p', { class: 'verdict-tone', text: score.relevant ? `Тональность: ${score.tone}` : 'Не касается компании' }),
    h('p', { class: 'muted', text: check.payload.title })));
  fill($('check-out'), h('div', { class: `card result${score.relevant ? '' : ' calm'}`, 'data-testid': 'check-result' },
    h('p', { class: 'cap', text: 'Результат' }), verdict,
    flag(score),
    score.relevant ? [whatIf, checkActions(), scoreBody(score, 'check-explanation')] : [
      h('p', { 'data-testid': 'check-explanation', text: score.explanation || 'Факторы влияния на компанию не найдены.' }),
      score.trace?.noise?.length && traceBlock({ noise: score.trace.noise }), whatIf]));
}

function checkActions() {
  if (check.result?.can_add === false) return null; // a public demo: news are checked, not added
  const added = check.addedId != null;
  const btn = h('button', { class: `btn ${added ? 'btn-ghost' : 'btn-dark'}`, type: 'button', 'data-testid': added ? 'check-remove' : 'check-add',
    text: added ? 'Убрать из ленты' : 'Добавить в ленту и индекс', onclick: () => toggleManual(btn) });
  return h('div', { class: 'check-actions', id: 'check-actions' }, btn, h('span', { class: 'muted', role: 'status', text: check.note }));
}

/** Adds the checked headline to the feed and the index as a manual entry, or removes it again. */
async function toggleManual(btn) {
  const adding = check.addedId == null;
  btn.disabled = true;
  btn.textContent = adding ? 'Добавляем' : 'Убираем';
  try {
    if (adding) check.addedId = (await api('/check', 'POST', { ...check.payload, add: true })).id;
    else {
      await api(`/manual/${check.addedId}`, 'DELETE').catch(err => { if (err.status !== 404) throw err; });
      check.addedId = null;
    }
    check.note = adding ? 'Добавлено: индекс и лента пересчитаны.' : 'Убрано из ленты и индекса.';
    loadOverview(true);
    loadDigest();
  } catch {
    check.note = adding ? 'Не удалось добавить. Повторите попытку.' : 'Не удалось убрать. Повторите попытку.';
  }
  const old = $('check-actions'), next = checkActions();
  if (!old) return;
  old.replaceWith(next);
  next.querySelector('button').focus();
}

function submitCheck(event) {
  event.preventDefault();
  const form = event.currentTarget, date = form.elements.published_at.value;
  check.payload = { title: form.elements.title.value.trim(), text: form.elements.text.value.trim(), source: form.elements.source.value.trim() };
  if (date) check.payload.published_at = `${date.length === 16 ? `${date}:00` : date}+06:00`;  // the field is Bishkek time
  runCheck();
}

// ------------------------------------------------------------------------------------------- batch

const batch = { titles: [], result: null };

async function runBatch() {
  const out = $('check-out'), btn = $('batch-submit');
  btn.disabled = true;
  btn.textContent = 'Оцениваем';
  fill(out, h('div', { class: 'card' }, loading(8)));
  try {
    batch.result = await api('/batch', 'POST', { items: batch.titles.map(title => ({ title })) });
    renderBatch();
    if (out.getBoundingClientRect().top > window.innerHeight * 0.6) out.scrollIntoView({ block: 'start' });
  } catch (err) {
    fill(out, h('div', { class: 'card' }, failure(err.status === 422 ? 'Проверьте список: от 1 до 1000 строк, в каждой от 3 до 500 знаков.'
      : 'Не удалось оценить список.', runBatch)));
  }
  btn.disabled = false;
  btn.textContent = 'Оценить список';
}

function renderBatch() {
  const { items, index, status, counts } = batch.result;
  const openOne = title => {
    const form = $('check-form');
    form.reset();
    form.elements.title.value = title;
    form.requestSubmit();
  };
  fill($('check-out'), h('div', { class: 'card result', 'data-testid': 'batch-result' },
    h('div', { class: 'batch-head' },
      h('div', { class: 'verdict' }, h('strong', { class: `batch-index ${tone(index, 2)}`, 'data-testid': 'batch-index', text: fmt(index, 2) }),
        h('div', null, h('p', { class: 'verdict-tone', text: `Индекс по списку: ${status.label.toLowerCase()}` }),
          h('p', { class: 'muted', text: `${count(counts.total, ['новость', 'новости', 'новостей'])}, значимых ${counts.relevant}: `
            + `с минусом ${counts.negative}, с плюсом ${counts.positive}, критических ${counts.critical}.` }))),
      h('button', { class: 'btn btn-small btn-ghost', type: 'button', 'data-testid': 'batch-download', text: 'Скачать таблицу', onclick: downloadBatch })),
    h('div', { class: 'table-wrap' }, h('table', { class: 'batch-table' },
      h('thead', null, h('tr', null, ['Влияние', 'Заголовок', 'Категории', 'Кого касается'].map(text => h('th', { text })))),
      h('tbody', null, items.map(item => h('tr', { 'data-testid': 'batch-row' },
        h('td', null, badge(item.impact)),
        h('td', null, h('button', { class: 'news-title', type: 'button', title: 'Показать разбор по правилам', text: item.title,
          onclick: () => openOne(item.title) })),
        h('td', null, item.relevant ? meters(item.categories) : h('span', { class: 'muted', text: 'не касается компании' })),
        h('td', null, item.relevant ? hitDepartments(item) || '—' : h('span', { class: 'muted', text: item.reading.kind.key === 'event' ? '—' : item.reading.kind.label }))))))),
    h('p', { class: 'muted', text: 'Нажмите на заголовок, чтобы увидеть разбор по правилам.' })));
}

/** The same table as `golden-radar score-file`: ";" and a BOM open cleanly in Excel with Russian settings. */
function downloadBatch() {
  const cell = value => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const head = ['Заголовок', 'Тип материала', 'Тональность', ...CATS.map(c => c[2]), 'Влияние', 'Объяснение', 'Подразделения', 'Влияние по подразделениям', 'Как получена оценка'];
  const rows = batch.result.items.map(i => [i.title, i.reading.kind.label, i.tone, ...CATS.map(c => i.categories[c[0]]), i.impact, i.summary,
    i.departments.map(d => d.name).join(', '), i.effects.filter(e => e.score).map(e => `${e.name} (${fmt(e.score, 0)}): ${e.text}`).join(' '), i.explanation]);
  const blob = new Blob(['﻿' + [head, ...rows].map(r => r.map(cell).join(';')).join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const link = h('a', { href: URL.createObjectURL(blob), download: 'golden-radar-ocenka.csv' });
  link.click();
  URL.revokeObjectURL(link.href);
}

function submitBatch(event) {
  event.preventDefault();
  batch.titles = event.currentTarget.elements.titles.value.split('\n').map(line => line.trim()).filter(line => line.length >= 3).slice(0, 1000);
  if (batch.titles.length) runBatch();
}

// ----------------------------------------------------------------------------------------- quality

const QUALITY_SECTIONS = {
  tiles: sec => h('ul', { class: 'tiles' }, (sec.items || []).map(item => h('li', { class: 'tile' },
    h('b', { text: plain(item.value) }), h('span', { text: item.label }), item.hint && h('small', { text: item.hint })))),
  table: sec => [h('div', { class: 'table-wrap', tabindex: 0, role: 'region', 'aria-label': sec.title || 'Таблица' }, h('table', null,
    h('thead', null, h('tr', null, (sec.columns || []).map((col, i) => h('th', { scope: 'col', text: col,
      class: sec.rows?.length && sec.rows.every(row => typeof row[i] === 'number') ? 'n' : null })))),
    h('tbody', null, (sec.rows || []).map(row => h('tr', null, row.map(value => h('td', { class: typeof value === 'number' ? 'n' : null, text: plain(value) }))))))),
  sec.note && h('p', { class: 'muted', text: sec.note })],
  list: sec => h('ul', { class: 'bullets' }, (sec.items || []).map(item => h('li', { text: plain(item) }))),
  errors: sec => h('ul', { class: 'errors' }, (sec.items || []).map(item => {
    const mark = value => h('b', { class: `mark ${typeof value === 'number' ? tone(value, 0) : ''}`, text: typeof value === 'number' ? whole(value) : plain(value) });
    return h('li', null, h('p', { class: 'errors-title', text: item.title }),
      h('p', { class: 'errors-scores' }, h('span', null, 'Система: ', mark(item.system)), h('span', null, 'Эталон: ', mark(item.gold))),
      item.note && h('p', { class: 'muted', text: item.note }));
  })),
};

let qualityShown = false;
async function loadQuality() {
  const box = $('quality');
  if (!qualityShown) fill(box, loading(8));
  try {
    const data = await api('/quality');
    const sections = (data.sections || []).filter(sec => QUALITY_SECTIONS[sec.type]);  // unknown types are skipped
    qualityShown = Boolean(data.available && sections.length);
    fill(box, !qualityShown ? empty('Отчёт о качестве ещё не собран') : [
      data.summary && h('p', { class: 'quality-summary', text: data.summary }),
      data.generated_at && h('p', { class: 'muted', text: `Отчёт собран ${timeLabel(data.generated_at)}.` }),
      sections.map(sec => h('section', { class: 'block' }, sec.title && h('h3', { class: 'sub', text: sec.title }), QUALITY_SECTIONS[sec.type](sec)))]);
  } catch {
    qualityShown = false;
    fill(box, failure('Не удалось загрузить отчёт о качестве.', loadQuality));
  }
}

// --------------------------------------------------------------------------------- tabs and wiring

let currentTab = null;

/** The tab and the feed filters live in location.hash: #overview, #feed?chain=supply, #check, #quality. */
function route() {
  const [name, query = ''] = location.hash.slice(1).split('?');
  const tab = TABS.includes(name) ? name : 'overview';
  for (const item of TABS) {
    const on = item === tab, button = $(`tab-${item}`);
    button.setAttribute('aria-selected', String(on));
    button.tabIndex = on ? 0 : -1;
    $(`panel-${item}`).hidden = !on;
  }
  if (tab !== currentTab) {
    if (currentTab && !document.activeElement?.closest('[role="tablist"]')) $(`panel-${tab}`).focus({ preventScroll: true });
    if (currentTab) window.scrollTo(0, 0);
    currentTab = tab;
  }
  if (tab === 'feed') setFilters(query ? Object.fromEntries(new URLSearchParams(query)) : feed.filters);
  if (tab === 'quality') loadQuality();
}

function wire() {
  $('tabs').addEventListener('click', e => { const tab = e.target.closest('[role="tab"]'); if (tab) location.hash = tab.dataset.tab; });
  $('tabs').addEventListener('keydown', e => {
    const i = TABS.indexOf(currentTab), next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: TABS.length - 1 }[e.key];
    if (next == null) return;
    e.preventDefault();
    const name = TABS[(next + TABS.length) % TABS.length];
    location.hash = name;
    $(`tab-${name}`).focus();
  });
  window.addEventListener('hashchange', () => { if ($('drawer').open) $('drawer').close(); route(); });

  const filters = $('feed-filters');
  const readFilters = () => setFilters(Object.fromEntries(Object.keys(FILTER_DEFAULTS).map(name => [name, filters.elements[name].value])));
  let typing = 0;
  filters.addEventListener('change', e => { if (e.target.name !== 'q') readFilters(); });
  filters.addEventListener('input', e => { if (e.target.name === 'q') { clearTimeout(typing); typing = setTimeout(readFilters, 300); } });
  filters.addEventListener('submit', e => { e.preventDefault(); clearTimeout(typing); readFilters(); });
  $('feed-reset').addEventListener('click', () => setFilters({}));

  $('check-form').addEventListener('submit', submitCheck);
  $('batch-form').addEventListener('submit', submitBatch);
  fill($('samples'), SAMPLES.map(text => h('button', { class: 'sample', type: 'button', text, onclick: () => {
    const form = $('check-form');
    form.reset();
    form.elements.title.value = text;
    form.requestSubmit();
  } })));
  fill($('check-out'), h('div', { class: 'card' }, empty('Введите заголовок или выберите пример: оценка и разбор по правилам появятся здесь.')));

  const drawer = $('drawer');
  $('drawer-close').addEventListener('click', () => drawer.close());
  drawer.addEventListener('click', e => { if (e.target === drawer) drawer.close(); });  // a click on the backdrop
  drawer.addEventListener('close', () => {
    drawerSeq += 1;
    const back = drawerOpener?.isConnected ? drawerOpener : document.querySelector(`[data-fk="${CSS.escape(drawerOpener?.dataset?.fk || '')}"]`);
    back?.focus();
  });

  const sources = $('sources');
  document.addEventListener('click', e => { if (!sources.contains(e.target)) sources.open = false; });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') sources.open = false; });

  $('digest-copy').addEventListener('click', copyDigest);
  $('notice-retry').addEventListener('click', () => loadOverview(true));
  new ResizeObserver(() => { if (overview && Math.round($('chart').clientWidth) !== chartWidth) renderChart(); }).observe($('chart'));
  setInterval(() => { if (!document.hidden && !drawer.open) { loadOverview(true); loadDigest(); } }, REFRESH_MS);
}

wire();
route();
loadOverview();
loadDigest();
loadReference();
