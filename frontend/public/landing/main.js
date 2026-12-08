/* YesBoss landing page: smooth scroll, scroll animations, the feature hub, FAQ */

const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const hasGsap = typeof window.gsap !== 'undefined' && typeof window.ScrollTrigger !== 'undefined';
const motion = hasGsap && !reduce;

/* ---------- nav: solid once you scroll ---------- */
const nav = document.getElementById('nav');
const onScroll = () => nav.classList.toggle('is-scrolled', window.scrollY > 40);
window.addEventListener('scroll', onScroll, { passive: true }); onScroll();


/* ---------- light / dark mode ---------- */
(() => {
  const btn = document.getElementById('theme-btn'); if (!btn) return;
  const root = document.documentElement;
  const meta = document.querySelector('meta[name="theme-color"]');
  const current = () => root.dataset.theme === 'light' ? 'light' : 'dark';
  const sync = () => {
    const t = current();
    btn.setAttribute('aria-label', t === 'light' ? 'Switch to dark mode' : 'Switch to light mode');
    if (meta) meta.setAttribute('content', t === 'light' ? '#E6D5BD' : '#101010');
  };
  const apply = t => {
    root.dataset.theme = t;
    try { localStorage.setItem('yb-theme', t); } catch (e) {}
    // the YesBoss app (login, sign up and everything after) reads its theme from "yesboss-ui": keep both the same
    try { const o = JSON.parse(localStorage.getItem('yesboss-ui') || 'null') || { state: {}, version: 0 }; o.state = Object.assign({}, o.state, { theme: t }); localStorage.setItem('yesboss-ui', JSON.stringify(o)); } catch (e) {}
    sync();
  };
  sync();
  btn.addEventListener('click', e => {
    const next = current() === 'light' ? 'dark' : 'light';
    if (!document.startViewTransition || reduce) { apply(next); return; }
    const r = btn.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const end = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    let done = false;
    const vt = document.startViewTransition(() => { done = true; apply(next); });
    // safety net: some browsers and embedded viewers stall view transitions; switch anyway
    setTimeout(() => { if (!done) { try { vt.skipTransition(); } catch (err) {} apply(next); } }, 250);
    vt.ready.then(() => {
      root.animate({ clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${end}px at ${x}px ${y}px)`] },
        { duration: 750, easing: 'cubic-bezier(.7, 0, .2, 1)', pseudoElement: '::view-transition-new(root)' });
    });
  });
})();


/* ---------- log in / sign up / install ---------- */
// Paste the YesBoss app's addresses here when they are live. Empty ones show a short notice instead.
const AUTH_URLS = { login: '/login', signup: '/signup', install: '' };
(() => {
  const toast = document.getElementById('toast');
  let hideT;
  const say = msg => {
    if (!toast) return;
    toast.textContent = msg; toast.classList.add('is-on');
    clearTimeout(hideT); hideT = setTimeout(() => toast.classList.remove('is-on'), 3200);
  };
  const MSG = { login: 'Log in opens when YesBoss launches.', signup: 'Sign up opens when YesBoss launches.', install: 'Installing the app is coming soon.' };
  document.querySelectorAll('[data-auth]').forEach(a => {
    const url = AUTH_URLS[a.dataset.auth];
    if (url) { a.href = url; return; }
    a.addEventListener('click', e => { e.preventDefault(); e.stopImmediatePropagation(); say(MSG[a.dataset.auth]); });
  });
  // footer pages that are still being written (About, Contact, Legal)
  document.querySelectorAll('[data-soon]').forEach(a => a.addEventListener('click', e => { e.preventDefault(); e.stopImmediatePropagation(); say(a.dataset.soon + ' page is coming soon.'); }));
})();

/* ---------- FAQ accordion ---------- */
document.querySelectorAll('.qa button').forEach(btn => {
  btn.addEventListener('click', () => {
    const qa = btn.closest('.qa');
    const open = qa.hasAttribute('data-open');
    qa.toggleAttribute('data-open', !open);
    btn.setAttribute('aria-expanded', String(!open));
  });
});

/* ---------- the feature hub ---------- */
const ICONS = {
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
  grid: '<rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v4"/>',
  cal: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  trend: '<path d="m3 17 6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
  file: '<path d="M6 2h8l5 5v15H6z"/><path d="M14 2v5h5M9 13h6M9 17h6"/>'
};
const FEATURES = [
  { name: 'Business analytics', icon: 'chart', x: 420, y: 118, side: 'l',
    body: 'Ask anything about your business. Answers come from your own numbers, never a guess, and YesBoss can assign the follow-up task.',
    vis: '<div class="q">Collections this fortnight?</div><div class="bars"><i style="--v:42%"></i><i style="--v:55%"></i><i style="--v:48%"></i><i style="--v:62%"></i><i style="--v:58%"></i><i style="--v:70%"></i><i style="--v:66%"></i><i style="--v:92%"></i></div>' },
  { name: 'Goals and tasks', icon: 'target', x: 612, y: 62, side: 'r',
    body: 'Set goals, split them into tasks with owners and deadlines, and let automatic reminders keep everyone on track.',
    vis: '<div class="prog"><div><span>Open Pune showroom <em>60%</em></span><i style="--v:60%"></i></div><div><span>Onboard 12 dealers <em>35%</em></span><i class="late" style="--v:35%"></i></div><div><span>Hire 2 sales leads <em>80%</em></span><i style="--v:80%"></i></div></div>' },
  { name: 'Live dashboards', icon: 'grid', x: 808, y: 176, side: 'r',
    body: 'Live KPIs, your goal pipeline and progress at a glance for owners. Focused tasks and reminders for the team.',
    vis: '<div class="kpis"><div class="kpi"><b>₹38.2 L</b><small>Collected</small></div><div class="kpi"><b>14</b><small>Active goals</small></div><div class="kpi kpi--wide"><span><b>92%</b><small>Tasks on time</small></span><span class="accent">↑ 6%</span></div></div>' },
  { name: 'Smart journal', icon: 'mic', x: 838, y: 392, side: 'r',
    body: 'A private journal you can write in or talk to in English, Hindi or Hinglish. It tracks your mood, logs decisions and keeps every idea.',
    vis: '<div class="vline vline--me">Aaj decide kiya, Pune launch ek hafta aage.</div><div class="vline vline--bot">Added to your decision log.</div>' },
  { name: 'Meetings and calendar', icon: 'cal', x: 640, y: 586, side: 'r',
    body: 'Book meetings, get reminders before they start and keep the notes in one place, synced with Zoho, Google or Microsoft calendars.',
    vis: '<div class="rows"><div class="row"><time>10:30</time><span>Weekly sales review</span></div><div class="row"><time>13:00</time><span>Vendor call, packaging</span></div><div class="row"><time>16:00</time><span>Bank meeting · deck pending</span></div></div>' },
  { name: 'Reports and insights', icon: 'trend', x: 398, y: 540, side: 'l',
    body: 'A weekly report on how the business is doing, plus how market trends are likely to affect it.',
    vis: '<svg class="spark" viewBox="0 0 300 90" preserveAspectRatio="none"><defs><linearGradient id="sparkfill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#D5360C" stop-opacity=".25"/><stop offset="1" stop-color="#D5360C" stop-opacity="0"/></linearGradient></defs><path class="area" d="M0 70 C40 60 60 72 90 55 S150 40 180 46 S240 20 300 12 V90 H0Z"/><path d="M0 70 C40 60 60 72 90 55 S150 40 180 46 S240 20 300 12"/></svg><div class="note"><i>YB</i><span><b>Weekly report is ready</b>Revenue up 8%. Steel prices up 4%.</span></div>' },
  { name: 'Documents and tools', icon: 'file', x: 318, y: 330, side: 'l',
    body: 'Upload reports and files for YesBoss to read, and connect your Zoho, Google Workspace or Microsoft 365 apps.',
    vis: '<div class="files"><div class="file"><img src="/landing/img/xlsx.svg" alt="">P&amp;L Oct</div><div class="file"><img src="/landing/img/pdf.svg" alt="">Price list</div><div class="file"><img src="/landing/img/pptx.svg" alt="">Board deck</div><div class="file"><img src="/landing/img/zoho.svg" alt="">Zoho</div><div class="file"><img src="/landing/img/google-icon.svg" alt="">Google</div><div class="file"><img src="/landing/img/microsoft-icon.svg" alt="">Microsoft</div></div>' }
];
const CX = 560, CY = 330, SVGNS = 'http://www.w3.org/2000/svg';
const hub = document.getElementById('hub');
const spokesG = document.getElementById('hub-spokes');
const pulsesG = document.getElementById('hub-pulses');
const defs = document.getElementById('hub-defs');
const nodesEl = document.getElementById('hub-nodes');
const listEl = document.getElementById('hub-list');
const icon = k => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[k]}</svg>`;
const spokes = [], nodes = [], items = [];

FEATURES.forEach((f, i) => {
  // a curved spoke from the centre to the node, bending alternately left and right
  const mx = (CX + f.x) / 2, my = (CY + f.y) / 2, dx = f.x - CX, dy = f.y - CY;
  const k = (i % 2 ? 0.22 : -0.22);
  const qx = mx - dy * k, qy = my + dx * k;
  const grad = document.createElementNS(SVGNS, 'linearGradient');
  grad.id = `sg${i}`; grad.setAttribute('gradientUnits', 'userSpaceOnUse');
  grad.setAttribute('x1', CX); grad.setAttribute('y1', CY); grad.setAttribute('x2', f.x); grad.setAttribute('y2', f.y);
  grad.innerHTML = '<stop offset="0" stop-color="#101010"/><stop offset=".55" stop-color="#7A2410"/><stop offset="1" stop-color="#D5360C"/>';
  defs.appendChild(grad);
  const path = document.createElementNS(SVGNS, 'path');
  path.setAttribute('d', `M${CX} ${CY} Q${qx} ${qy} ${f.x} ${f.y}`);
  path.setAttribute('class', 'spoke'); path.setAttribute('stroke', `url(#sg${i})`);
  spokesG.appendChild(path); spokes.push(path);

  const node = document.createElement('button');
  node.type = 'button';
  node.className = `hnode hnode--${f.side}`;
  node.style.left = `${f.x / 1100 * 100}%`; node.style.top = `${f.y / 640 * 100}%`;
  node.innerHTML = `<span class="hnode__dot">${icon(f.icon)}</span><span class="hnode__pill">${f.name}</span>`;
  node.setAttribute('aria-label', f.name);
  nodesEl.appendChild(node); nodes.push(node);

  const li = document.createElement('li');
  li.innerHTML = `<button type="button"><span class="hnode__dot">${icon(f.icon)}</span>${f.name}</button>`;
  listEl.appendChild(li); items.push(li.firstElementChild);
});

const dN = document.getElementById('detail-n'), dT = document.getElementById('detail-title');
const dB = document.getElementById('detail-body'), dV = document.getElementById('detail-vis');
const chipsEl = document.getElementById('dchips'), ind = document.getElementById('dind');
const SHORT = ['Analytics', 'Goals', 'Dashboards', 'Journal', 'Meetings', 'Reports', 'Documents'];
const chips = SHORT.map((label, i) => {
  const c = document.createElement('button');
  c.type = 'button'; c.className = 'dchip'; c.setAttribute('role', 'tab'); c.textContent = label;
  c.addEventListener('click', () => select(i));
  chipsEl.appendChild(c); return c;
});
let current = -1;

// the lime pill slides under the active chip
function moveIndicator(instant) {
  const c = chips[current]; if (!c) return;
  const props = { x: c.offsetLeft, y: c.offsetTop, width: c.offsetWidth, height: c.offsetHeight };
  if (motion && !instant) gsap.to(ind, { ...props, duration: .55, ease: 'power3.out' });
  else Object.assign(ind.style, { transform: `translate(${props.x}px, ${props.y}px)`, width: props.width + 'px', height: props.height + 'px' });
}
addEventListener('resize', () => moveIndicator(true));
addEventListener('load', () => moveIndicator(true));
if (document.fonts) document.fonts.ready.then(() => moveIndicator(true));

function select(i) {
  i = (i + FEATURES.length) % FEATURES.length;
  if (i === current) return;
  const dir = current === -1 ? 0 : (i > current ? 1 : -1);
  current = i;
  const f = FEATURES[i];
  nodes.forEach((n, j) => n.classList.toggle('is-on', j === i));
  items.forEach((n, j) => n.classList.toggle('is-on', j === i));
  spokes.forEach((s, j) => s.classList.toggle('is-on', j === i));
  chips.forEach((c, j) => { c.classList.toggle('is-on', j === i); c.setAttribute('aria-selected', String(j === i)); });
  hub.classList.add('is-focus');
  moveIndicator(dir === 0);
  const swap = () => {
    dN.textContent = `${String(i + 1).padStart(2, '0')} / ${String(FEATURES.length).padStart(2, '0')}`;
    dT.textContent = f.name; dB.textContent = f.body; dV.innerHTML = f.vis;
  };
  if (!motion || dir === 0) { swap(); return; }
  // quick and direction-aware: the old card slides out one way, the new one comes in from the other
  gsap.killTweensOf(['#detail-n', '#detail-title', '#detail-body', '#detail-vis']);
  const out = -40 * dir, inn = 40 * dir;
  gsap.timeline()
    .to(['#detail-n', '#detail-title', '#detail-body'], { x: out, opacity: 0, duration: .16, ease: 'power2.in' })
    .to('#detail-vis', { x: out * 1.5, opacity: 0, rotateY: -8 * dir, duration: .16, ease: 'power2.in' }, '<')
    .add(swap)
    .fromTo(['#detail-n', '#detail-title', '#detail-body'], { x: inn, opacity: 0 }, { x: 0, opacity: 1, duration: .45, stagger: .04, ease: 'power3.out' })
    .fromTo('#detail-vis', { x: inn * 1.5, opacity: 0, rotateY: 8 * dir }, { x: 0, opacity: 1, rotateY: 0, duration: .55, ease: 'power3.out' }, '<')
    .from('#detail-vis .bars i, #detail-vis .kpi, #detail-vis .row, #detail-vis .file, #detail-vis .vline, #detail-vis .note, #detail-vis .prog > div', { opacity: 0, y: 12, duration: .4, stagger: .035, ease: 'back.out(2)' }, '-=.4');
  gsap.fromTo(nodes[i].querySelector('.hnode__dot'), { rotate: -20 }, { rotate: 0, duration: .8, ease: 'elastic.out(1, .4)' });
}
[...nodes, ...items].forEach((n, idx) => {
  const i = idx % FEATURES.length;
  n.addEventListener('mouseenter', () => select(i));
  n.addEventListener('focus', () => select(i));
  n.addEventListener('click', () => select(i));
});
document.getElementById('dprev').addEventListener('click', () => select(current - 1));
document.getElementById('dnext').addEventListener('click', () => select(current + 1));
// arrow keys while the card has focus, swipe on touch screens
const detail = document.getElementById('detail');
detail.addEventListener('keydown', e => { if (e.key === 'ArrowRight') select(current + 1); if (e.key === 'ArrowLeft') select(current - 1); });
let sx = null;
detail.addEventListener('pointerdown', e => { sx = e.clientX; });
detail.addEventListener('pointerup', e => { if (sx === null) return; const d = e.clientX - sx; sx = null; if (Math.abs(d) > 50) select(current + (d < 0 ? 1 : -1)); });
select(0);


/* ---------- testimonials: drift left to right, stop under the cursor, arrows, drag and swipe ---------- */
(() => {
  const mq = document.getElementById('marquee'); if (!mq || reduce) return; // reduced motion: cards simply wrap
  const track = mq.querySelector('.marquee__track');
  const set = mq.querySelector('.marquee__set');
  const card = () => set.querySelector('.tcard').offsetWidth + 24;
  const SPEED = reduce ? 0 : 38;           // px per second; 0 when the visitor prefers less motion
  let pos = 0, hover = false, drag = null, nudge = null, last = performance.now();
  const W = () => set.offsetWidth;
  const render = () => { const w = W(); const x = ((pos % w) + w) % w - w; track.style.transform = `translate3d(${x}px,0,0)`; };
  const loop = now => {
    const dt = Math.min(.05, (now - last) / 1000); last = now;
    if (!hover && !drag && !nudge) pos += SPEED * dt;
    render(); requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
  mq.addEventListener('mouseenter', () => { hover = true; });
  mq.addEventListener('mouseleave', () => { hover = false; });
  mq.addEventListener('focusin', () => { hover = true; });
  mq.addEventListener('focusout', () => { hover = false; });
  // arrows glide one card at a time
  const go = dir => {
    const from = pos, to = pos + dir * card(), t0 = performance.now(), D = 600;
    nudge = true;
    const step = now => {
      const k = Math.min(1, (now - t0) / D), e = 1 - Math.pow(1 - k, 3);
      pos = from + (to - from) * e;
      if (k < 1) requestAnimationFrame(step); else nudge = null;
    };
    requestAnimationFrame(step);
  };
  // inverted click: the right arrow slides the cards left to bring in the next one, the left arrow slides them right
  document.getElementById('mq-next').addEventListener('click', () => go(-1));
  document.getElementById('mq-prev').addEventListener('click', () => go(1));
  // drag with the mouse or swipe with a finger
  mq.addEventListener('pointerdown', e => { drag = { x: e.clientX, p: pos }; mq.classList.add('is-drag'); mq.setPointerCapture(e.pointerId); });
  mq.addEventListener('pointermove', e => { if (drag) pos = drag.p + (e.clientX - drag.x); });
  const end = () => { drag = null; mq.classList.remove('is-drag'); };
  mq.addEventListener('pointerup', end); mq.addEventListener('pointercancel', end);
  // sideways trackpad scroll moves it too
  mq.addEventListener('wheel', e => { if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) { pos -= e.deltaX; e.preventDefault(); } }, { passive: false });
  // keyboard
  mq.tabIndex = 0;
  mq.addEventListener('keydown', e => { if (e.key === 'ArrowRight') go(-1); if (e.key === 'ArrowLeft') go(1); });
})();

/* ---------- animations ---------- */
if (!motion) {
  document.documentElement.classList.remove('js');
  document.querySelectorAll('[data-step]').forEach(el => { el.style.opacity = 1; el.style.transform = 'none'; });
} else {
  gsap.registerPlugin(ScrollTrigger);
  const ease = 'power3.out';

  // smooth scrolling (Lenis) on GSAP's clock so ScrollTrigger stays in sync
  if (window.Lenis) {
    const lenis = new Lenis({ duration: 1.15, smoothWheel: true });
    lenis.on('scroll', ScrollTrigger.update);
    gsap.ticker.add(t => lenis.raf(t * 1000));
    gsap.ticker.lagSmoothing(0);
    document.querySelectorAll('a[href^="#"]').forEach(a => a.addEventListener('click', e => {
      const id = a.getAttribute('href');
      const target = id === '#top' ? 0 : document.querySelector(id);
      if (target === null) return;
      e.preventDefault();
      lenis.scrollTo(target, { offset: id === '#top' ? 0 : -20 });
    }));
  }

  // split text into words (headings) or letters (hero), keeping highlighted phrases whole
  const splitWords = el => {
    const walk = node => {
      [...node.childNodes].forEach(c => {
        if (c.nodeType === 3) {
          const frag = document.createDocumentFragment();
          c.textContent.split(/(\s+)/).forEach(part => {
            if (!part) return;
            if (/^\s+$/.test(part)) frag.appendChild(document.createTextNode(' '));
            else { const s = document.createElement('span'); s.className = 'split-w'; s.textContent = part; frag.appendChild(s); }
          });
          c.replaceWith(frag);
        } else if (c.nodeType === 1 && c.tagName !== 'BR') {
          if (c.classList.contains('hl')) c.classList.add('split-w'); else walk(c);
        }
      });
    };
    walk(el);
    return el.querySelectorAll('.split-w');
  };

  // hero: letters rise and un-blur, then the rest follows
  document.querySelectorAll('.hero h1 .line > span').forEach(sp => {
    sp.innerHTML = [...sp.textContent].map(ch => ch === ' ' ? ' ' : `<span class="ch" style="display:inline-block">${ch}</span>`).join('');
  });
  // the hero waits for the logo intro to finish (if it is playing)
  const intro = gsap.timeline({ defaults: { ease }, paused: document.documentElement.classList.contains('has-intro') });
  window.addEventListener('yb:intro-done', () => intro.play());
  intro.from('.hero h1 .ch', { yPercent: 120, rotate: 12, opacity: 0, filter: 'blur(10px)', duration: 1, stagger: .028 })
       .from('[data-hero]', { y: 30, opacity: 0, filter: 'blur(6px)', duration: .9, stagger: .1 }, '-=.6')
       .from('.window', { y: 120, opacity: 0, duration: 1.3 }, '-=.7')
       .to('[data-step]', { opacity: 1, y: 0, duration: .6, stagger: .7, ease: 'power2.out' }, '-=.3');

  // hero window: tilts flat as you scroll, leans toward the pointer
  gsap.fromTo('.window', { rotateX: 22, scale: .9 }, {
    rotateX: 0, scale: 1, ease: 'none',
    scrollTrigger: { trigger: '.stage', start: 'top 90%', end: 'top 20%', scrub: true }
  });
  const leanY = gsap.quickTo('.window', 'rotationY', { duration: .8, ease: 'power3' });
  document.querySelector('.hero').addEventListener('pointermove', e => leanY((e.clientX / innerWidth - .5) * 8));
  gsap.to('.hero__glow', { yPercent: 40, opacity: .3, ease: 'none', scrollTrigger: { trigger: '.hero', start: 'top top', end: 'bottom top', scrub: true } });
  gsap.to('.hero__grid', { backgroundPositionY: '144px', ease: 'none', scrollTrigger: { trigger: '.hero', start: 'top top', end: 'bottom top', scrub: true } });

  // statement: words light up as you scroll
  const st = document.getElementById('statement');
  st.innerHTML = st.textContent.split(' ').map(w => `<span class="w">${w}</span>`).join(' ');
  gsap.to('.statement .w', { opacity: 1, stagger: .1, ease: 'none', scrollTrigger: { trigger: '.statement', start: 'top 75%', end: 'bottom 45%', scrub: true } });

  // section headings: each word rises out of a blur
  document.querySelectorAll('h2[data-reveal], h2[data-split]').forEach(h => {
    h.removeAttribute('data-reveal');
    const words = splitWords(h);
    gsap.from(words, { yPercent: 70, opacity: 0, rotate: 4, filter: 'blur(8px)', duration: 1, stagger: .06, ease, scrollTrigger: { trigger: h, start: 'top 85%' } });
  });
  gsap.fromTo('.hl', { '--hl': 0 }, { '--hl': 1, duration: 1, delay: .5, ease: 'power4.out', scrollTrigger: { trigger: '.hl', start: 'top 85%' } });

  // everything else marked data-reveal: fade and rise
  ScrollTrigger.batch('[data-reveal]', { start: 'top 88%', onEnter: els => gsap.to(els, { opacity: 1, y: 0, duration: 1, stagger: .12, ease, overwrite: true }) });

  // the hub: core pops, spokes draw, nodes bounce in, pills slide out, then pulses run
  const lens = spokes.map(p => p.getTotalLength());
  spokes.forEach((p, i) => gsap.set(p, { strokeDasharray: lens[i], strokeDashoffset: lens[i] }));
  gsap.set('#hub-nodes .hnode__dot', { scale: 0 });
  gsap.set('.hnode--r .hnode__pill', { opacity: 0, x: -24 });
  gsap.set('.hnode--l .hnode__pill', { opacity: 0, x: 24 });
  const hubTl = gsap.timeline({ paused: true, defaults: { ease } });
  hubTl.from('.hub__core', { scale: 0, rotate: -180, duration: 1.1, ease: 'back.out(1.6)' })
       .to(spokes, { strokeDashoffset: 0, duration: 1, stagger: .09, ease: 'power2.inOut' }, '-=.5')
       .to('#hub-nodes .hnode__dot', { scale: 1, duration: .8, stagger: .09, ease: 'back.out(3)' }, '-=.8')
       .to('#hub-nodes .hnode__pill', { opacity: 1, x: 0, duration: .7, stagger: .09 }, '-=.7')
       .add(startPulses);
  ScrollTrigger.create({ trigger: '#hub', start: 'top 70%', once: true, onEnter: () => hubTl.play() });
  gsap.to('.hub__ring--a', { rotate: 360, duration: 24, repeat: -1, ease: 'none' });
  gsap.fromTo('.hub', { scale: .9 }, { scale: 1, ease: 'none', scrollTrigger: { trigger: '.hubsec', start: 'top bottom', end: 'center center', scrub: true } });
  gsap.to('.hubsec__dots', { yPercent: -12, ease: 'none', scrollTrigger: { trigger: '.hubsec', start: 'top bottom', end: 'bottom top', scrub: true } });
  // gentle float on each node
  nodes.forEach((n, i) => gsap.to(n.querySelector('.hnode__dot'), { y: i % 2 ? 4 : -4, duration: 2.2 + i * .2, yoyo: true, repeat: -1, ease: 'sine.inOut' }));
  gsap.from('.detail', { y: 60, opacity: 0, duration: 1, ease, scrollTrigger: { trigger: '.detail', start: 'top 92%' } });

  function startPulses() {
    spokes.forEach((p, i) => {
      const dot = document.createElementNS(SVGNS, 'circle');
      dot.setAttribute('r', 5); dot.setAttribute('class', 'pulse');
      pulsesG.appendChild(dot);
      const st = { t: 0 };
      gsap.to(st, {
        t: 1, duration: 2.2, repeat: -1, delay: i * .35, repeatDelay: 1.2, ease: 'power1.inOut',
        onUpdate: () => {
          const pt = p.getPointAtLength(st.t * lens[i]);
          dot.setAttribute('cx', pt.x); dot.setAttribute('cy', pt.y);
          dot.setAttribute('opacity', Math.sin(st.t * Math.PI).toFixed(2));
        }
      });
    });
  }


  // comparison: rows slide in, crosses fade in, YesBoss ticks draw one by one, then a shine sweeps the table
  (() => {
    const cmp = document.getElementById('cmp'); if (!cmp) return;
    const ticks = cmp.querySelectorAll('tbody .cmp__us .ic-yes path');
    ticks.forEach(p => { const L = p.getTotalLength(); gsap.set(p, { strokeDasharray: L, strokeDashoffset: L }); });
    const shine = document.createElement('span'); shine.className = 'cmp__shine'; cmp.appendChild(shine);
    const tl = gsap.timeline({ paused: true, defaults: { ease } });
    tl.from(cmp, { y: 60, opacity: 0, scale: .97, duration: .9 })
      .from('#cmp thead th', { y: -16, opacity: 0, duration: .5, stagger: .07 }, '-=.4')
      .from('#cmp tbody tr', { x: -40, opacity: 0, duration: .6, stagger: .08 }, '-=.3')
      .from('#cmp tbody td:not(.cmp__us) .cmp__ic', { scale: 0, opacity: 0, duration: .4, stagger: .03, ease: 'back.out(2)' }, '-=.5')
      .from('#cmp tbody .cmp__us .cmp__ic', { scale: 0, duration: .5, stagger: .1, ease: 'back.out(3)' }, '-=.2')
      .to(ticks, { strokeDashoffset: 0, duration: .35, stagger: .1, ease: 'power2.out' }, '<.15')
      .from('.cmp__badge', { scale: .6, duration: .7, ease: 'elastic.out(1, .4)' }, '<')
      .to(shine, { x: '380%', duration: 1.1, ease: 'power2.inOut' }, '-=.2')
      .from('.cmp__legend', { opacity: 0, y: 10, duration: .5 }, '-=.6');
    ScrollTrigger.create({ trigger: cmp, start: 'top 75%', once: true, onEnter: () => tl.play() });
  })();

  // journal: the two lines type in
  document.querySelectorAll('[data-type]').forEach((el, i) => {
    const full = el.textContent; el.textContent = ''; el.style.minHeight = '1.5em';
    ScrollTrigger.create({ trigger: '.voice', start: 'top 70%', once: true, onEnter: () => {
      let n = 0;
      setTimeout(() => { const tick = setInterval(() => { el.textContent = full.slice(0, ++n); if (n >= full.length) clearInterval(tick); }, 28); }, i * 2000 + 400);
    } });
  });
  gsap.from('.orb', { scale: 0, duration: 1.2, ease: 'elastic.out(1, .5)', scrollTrigger: { trigger: '.voice', start: 'top 75%' } });

  // how it works: line draws, numbers spin in
  gsap.to('#stepline', { scaleX: 1, ease: 'none', scrollTrigger: { trigger: '.steps', start: 'top 75%', end: 'bottom 60%', scrub: true } });
  gsap.from('.step__n', { rotate: -180, scale: 0, duration: 1, stagger: .2, ease: 'back.out(2)', scrollTrigger: { trigger: '.steps', start: 'top 80%' } });

  // integrations: each brand card rises, then its app chips pop in one by one
  gsap.utils.toArray('.icard').forEach((card, k) => {
    gsap.from(card.querySelectorAll('.chip'), { scale: .6, opacity: 0, y: 10, duration: .5, stagger: .06, delay: .25 + k * .12, ease: 'back.out(2.2)', clearProps: 'transform', scrollTrigger: { trigger: card, start: 'top 88%' } });
  });

  // security icons pop
  gsap.from('.sec__ico', { scale: 0, rotate: -45, duration: .9, stagger: .15, ease: 'back.out(2.5)', scrollTrigger: { trigger: '.sec', start: 'top 80%' } });

  // footer word rises into place
  gsap.from('.foot__word', { yPercent: 50, opacity: 0, ease: 'none', scrollTrigger: { trigger: '.foot', start: 'top bottom', end: 'bottom bottom', scrub: true } });

  // magnetic buttons
  document.querySelectorAll('.btn').forEach(b => {
    const xTo = gsap.quickTo(b, 'x', { duration: .5, ease: 'power3' }), yTo = gsap.quickTo(b, 'y', { duration: .5, ease: 'power3' });
    b.addEventListener('pointermove', e => { const r = b.getBoundingClientRect(); xTo((e.clientX - r.left - r.width / 2) * .3); yTo((e.clientY - r.top - r.height / 2) * .4); });
    b.addEventListener('pointerleave', () => { xTo(0); yTo(0); });
  });

  // a soft lime glow follows the pointer
  if (matchMedia('(hover: hover)').matches) {
    const glow = document.createElement('div'); glow.className = 'glow'; glow.setAttribute('aria-hidden', 'true');
    document.body.appendChild(glow);
    const gx = gsap.quickTo(glow, 'x', { duration: .6, ease: 'power3' }), gy = gsap.quickTo(glow, 'y', { duration: .6, ease: 'power3' });
    addEventListener('pointermove', e => { glow.style.opacity = 1; gx(e.clientX); gy(e.clientY); });
  }

  addEventListener('load', () => ScrollTrigger.refresh());
}
