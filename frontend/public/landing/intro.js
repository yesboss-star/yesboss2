/* YesBoss intro: chaos to clarity. Cluttered work tiles shake on screen; when the two halves of the cut-Y meet,
   a wave goes out and everything falls into order. Then the name writes itself
   with its line underneath, then the logo grows toward you and the site opens up through it.
   The logo grows by changing its real size (not by stretching a picture), so it stays razor sharp.
   Plays once per browser session. Click, tap or any key skips it. */
(() => {
  const root = document.documentElement;
  const el = document.getElementById('intro');
  const finish = () => {
    if (root.classList.contains('intro-done')) return;
    root.classList.add('intro-done');
    root.classList.remove('has-intro');
    try { sessionStorage.setItem('yb-intro', '1'); } catch (e) {}
    if (el) el.remove();
    window.dispatchEvent(new Event('yb:intro-done'));
  };
  if (!el || !root.classList.contains('has-intro')) { finish(); return; }
  if (typeof gsap === 'undefined') { setTimeout(finish, 300); return; }

  const q = s => el.querySelector(s);
  const page = document.querySelector('main');
  const mark = q('.in-mark');
  const letters = el.querySelectorAll('.in-word span');
  const big = () => Math.max(innerWidth, innerHeight) * 1.9; // final logo width in real pixels

  /* Floating glass tiles: the everyday work YesBoss takes off an owner's plate, drifting in 3D around the logo.
     Only transform and opacity move, so the graphics card does the work. */
  const ICONS = {
    mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3.5 6 8.5 7 8.5-7"/>',
    chart: '<path d="M5 20V13M10 20V9M15 20v-6M20 20V5"/>',
    team: '<circle cx="9" cy="8" r="3.2"/><circle cx="16.5" cy="9" r="2.6"/><path d="M3 19c.6-3.4 3-5 6-5s5.4 1.6 6 5M14.5 14.2c3 .1 5.4 1.6 6 4.8"/>',
    tasks: '<path d="m4 6.5 1.6 1.6L8.5 5M4 12.5l1.6 1.6 2.9-3.1M4 18.5l1.6 1.6 2.9-3.1M11.5 7h8.5M11.5 13h8.5M11.5 19h8.5"/>',
    cal: '<rect x="3" y="5" width="18" height="16" rx="2.5"/><path d="M3 10h18M8 3v4M16 3v4M7 14h2M11 14h2M15 14h2M7 17.5h2M11 17.5h2"/>',
    trend: '<path d="M3 18 9 12l4 4 8-9"/><path d="M15 7h6v6"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9.5h8M8 12.5h5"/>',
    doc: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
    bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 21h4"/>',
  };
  const tilesEl = q('.in-tiles');
  const small = innerWidth < 700;
  const W = innerWidth / 2, H = innerHeight / 2;
  const rnd = gsap.utils.random;

  /* CHAOS -> CLARITY.
     Chaos: the owner's day. Work tiles flood the screen, pile over each other, drift restlessly and pile up unread
     counts, while the words "Emails. Meetings. Follow-ups. Approvals. All at once." stack up in the middle.
     Clarity: as the two halves of the Y come together, every tile is drawn into the logo and dissolves there,
     leaving one calm mark: YesBoss. Only transform and opacity move, so the graphics card does the work. */
  const make = (icon, cls, badge) => {
    const t = document.createElement('div');
    t.className = 'in-tile ' + cls;
    t.innerHTML = `<svg viewBox="0 0 24 24">${ICONS[icon]}</svg>` + (badge ? `<span class="in-badge">${badge}</span>` : '');
    tilesEl.appendChild(t);
    return t;
  };
  const ic = Object.keys(ICONS);
  const near = Array.from({ length: small ? 12 : 20 }, (_, i) => make(ic[i % ic.length], i < 6 ? 'is-front' : 'is-clutter', i % 2 === 0 ? Math.ceil(rnd(2, 40)) : 0));
  const far = Array.from({ length: small ? 4 : 8 }, (_, i) => make(ic[(i + 3) % ic.length], 'is-far', 0));
  const all = [...near, ...far];

  // the mess: tiles thrown everywhere, many right over the middle, tilted at odd angles
  all.forEach((t, i) => {
    const centre = i % 2 === 1 && !t.classList.contains('is-far');   // half of them crowd the middle
    t._x = (centre ? rnd(-.45, .45) : rnd(-.92, .92)) * W;
    t._y = (centre ? rnd(-.4, .4) : rnd(-.86, .86)) * H;
    t.style.setProperty('--s', t.classList.contains('is-front') ? 1 : rnd(.7, 1).toFixed(2));
    gsap.set(t, { x: t._x, y: t._y, z: t.classList.contains('is-far') ? rnd(-700, -380) : rnd(-220, 200),
      rotation: rnd(-30, 30), rotationX: rnd(-30, 30), rotationY: rnd(-40, 40) });
  });
  // ...restless: every tile keeps wandering on its own smooth path
  let jitter = near.map(t => gsap.to(t, { x: () => t._x + rnd(-30, 30), y: () => t._y + rnd(-24, 24), rotation: () => rnd(-30, 30),
    duration: () => rnd(.5, .8), ease: 'sine.inOut', repeat: -1, repeatRefresh: true, paused: true }));
  const badges = [...tilesEl.querySelectorAll('.in-badge')];
  jitter.push(...badges.map((b, i) => gsap.to(b, { scale: 1.2, duration: .35, ease: 'sine.inOut', yoyo: true, repeat: -1, delay: (i % 5) * .07, paused: true })));
  // counts keep climbing while nobody deals with them
  jitter.push(gsap.to({}, { duration: .3, repeat: -1, paused: true, onRepeat: () => {
    const b = badges[Math.floor(rnd(0, badges.length))]; if (b) b.textContent = Number(b.textContent) + 1;
  } }));

  // the words in the middle of the mess
  const msg = document.createElement('p');
  msg.className = 'in-msg';
  msg.innerHTML = ['Emails.', 'Meetings.', 'Follow-ups.', 'Approvals.'].map(w => `<span>${w}</span>`).join('') + '<span class="in-msg__hot">All at once.</span>';
  el.appendChild(msg);
  gsap.set(msg, { xPercent: -50, yPercent: -50 });
  const words = msg.querySelectorAll('span');

  const wave = document.createElement('span');
  wave.className = 'in-wave';
  mark.appendChild(wave);
  gsap.set(wave, { xPercent: -50, yPercent: -50, scale: .02, autoAlpha: 0 });

  // where the logo sits, measured from the middle of the screen (the tiles are placed from the middle)
  const toMark = () => { const r = mark.getBoundingClientRect(); return { x: r.left + r.width / 2 - innerWidth / 2, y: r.top + r.height / 2 - innerHeight / 2 }; };
  const CLEAR = 2.4; // the moment the Y clicks together
  const stopChaos = () => { jitter.forEach(j => j.kill()); jitter = []; };
  const tl = gsap.timeline({ defaults: { ease: 'power3.out' }, onComplete: () => { stopChaos(); gsap.set(page, { clearProps: 'opacity,transform' }); finish(); } });
  tl.set(el, { autoAlpha: 1 })
    .set(page, { opacity: 0, transformOrigin: '50% 20%' })
    .add(() => jitter.forEach(j => j.play()), 0)
    // 0. CHAOS: tiles flood in from everywhere
    .from(all, { opacity: 0, scale: .4, duration: .5, ease: 'back.out(1.8)', stagger: { each: .04, from: 'random' } }, 0)
    // the overload, spelled out word by word
    .from(words, { y: 18, autoAlpha: 0, scale: .9, duration: .35, ease: 'back.out(2)', stagger: .22 }, .3)
    .to(msg, { autoAlpha: 0, scale: .94, duration: .4, ease: 'power2.in' }, CLEAR - .8)
    // 1. YesBoss arrives: the two halves of the Y slide together along the cut...
    .from(q('.in-top'), { x: 46, y: -18, autoAlpha: 0, duration: .8 }, CLEAR - .8)
    .from(q('.in-bot'), { x: -46, y: 18, autoAlpha: 0, duration: .8 }, CLEAR - .8)
    // ...and pulls everything into itself: each tile glides in, shrinks and melts away inside the logo
    .add(stopChaos, CLEAR - .56)
    .to(all, { x: () => toMark().x, y: () => toMark().y, z: 0, rotation: 0, rotationX: 0, rotationY: 0, scale: .1,
      duration: .8, ease: 'power2.inOut', stagger: { each: .01, from: 'edges' } }, CLEAR - .55)
    .to(all, { opacity: 0, duration: .45, ease: 'power1.in', stagger: { each: .01, from: 'edges' } }, CLEAR - .2)
    // 2. click: red light and a soft wave going out
    .fromTo(q('.in-flash'), { scale: .3, autoAlpha: 0 }, { scale: 1.3, autoAlpha: 1, duration: .5, ease: 'power2.out' }, CLEAR - .06)
    .to(q('.in-flash'), { autoAlpha: .35, scale: 1.6, duration: .9, ease: 'sine.out' }, CLEAR + .44)
    .fromTo(wave, { scale: .02, autoAlpha: .9 }, { scale: 1, autoAlpha: 0, duration: 1.3, ease: 'expo.out' }, CLEAR + .1)
    // 3. the name writes itself, then its line
    .from(q('.in-word'), { width: 0, duration: .75, ease: 'power3.inOut' }, CLEAR + .5)
    .from(letters, { yPercent: 110, duration: .55, stagger: .045 }, CLEAR + .6)
    .from(q('.in-tag'), { y: 10, autoAlpha: 0, duration: .6 }, CLEAR + 1.05)
    // 4. a short hold, then the name and line step back...
    .to([q('.in-word'), q('.in-tag')], { autoAlpha: 0, y: -6, duration: .4, ease: 'power2.in' }, CLEAR + 2.05)
    // ...the logo zooms past the camera
    .add(zoom, CLEAR + 2.2)
    .to(q('.in-flash'), { autoAlpha: 0, duration: .5, ease: 'power1.in' }, CLEAR + 2.2)
    // the backdrop melts away, leaving the site
    .to(q('.in-bg'), { opacity: 0, duration: .8, ease: 'power1.inOut' }, CLEAR + 2.55)
    .fromTo(page, { opacity: 0 }, { opacity: 1, duration: 1, ease: 'power2.out' }, CLEAR + 2.6);

  /* The zoom: a copy of the logo is drawn once at its FINAL (big) size, then shrunk to sit exactly on the
     small logo and grown back with a native browser animation. The graphics card only moves and scales
     that ready-made picture, so it runs smoothly, and because the picture was drawn big it stays sharp. */
  function zoom() {
    const r = mark.getBoundingClientRect(), B = big(), H = B * 192 / 196;
    const z = document.createElement('div');
    z.className = 'in-zoom';
    z.innerHTML = mark.querySelector('svg').outerHTML;
    Object.assign(z.style, { left: (innerWidth - B) / 2 + 'px', top: (innerHeight - H) / 2 + 'px', width: B + 'px', height: H + 'px' });
    const from = `translate(${r.left + r.width / 2 - innerWidth / 2}px, ${r.top + r.height / 2 - innerHeight / 2}px) scale(${r.width / B})`;
    z.style.transform = from;
    el.appendChild(z);
    mark.querySelector('svg').style.opacity = 0;
    if (!z.animate) { z.remove(); return; }
    z.animate([{ transform: from }, { transform: 'translate(0px, 0px) scale(1)' }], { duration: 1200, easing: 'cubic-bezier(.7, 0, .3, 1)', fill: 'forwards' });
    z.animate([{ opacity: 1 }, { opacity: 1, offset: .55 }, { opacity: 0 }], { duration: 1200, easing: 'ease-in', fill: 'forwards' });
  }

  window.__ybIntro = tl; // lets us pause it while checking the design
  const skip = () => tl.progress(1);
  el.addEventListener('click', skip);
  window.addEventListener('keydown', skip, { once: true });
})();
