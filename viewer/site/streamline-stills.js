/* Read-only streamline stills. The API protects the manifest and every image on this origin. */
(() => {
  'use strict';
  const sections = new Map();
  const views = [['plus-x', 'Front', '+X'], ['minus-y', 'Side', '−Y'], ['plus-z', 'Top', '+Z'], ['isometric', 'Isometric', '']];
  const below = [['minus-z', 'From below', '−Z']], behind = [['minus-x', 'From behind', '−X']], upstream = [['upstream', 'From upstream', '']];
  // Published sets per run, each with its own manifest, state and media status row.
  // The first keeps the original URLs (no target parameter). The two bottom stills
  // (#216) are one image each of the car seen from directly below; the rear wing
  // stills are the same stills with every part but the rear wing hidden, from below and from behind.
  const SETS = [
    { target: 'streamline-stills', tab: 'Pressure + velocity', name: 'Streamline stills', noun: 'streamline stills', colourLabel: 'Surface colour', alt: 'surface coloured by', extra: '', views },
    { target: 'streamline-stills-velocity', tab: 'Velocity', name: 'Velocity stills', noun: 'velocity stills', colourLabel: 'Streamline colour', alt: 'streamlines coloured by', extra: '; grey car surface', views },
    { target: 'bottom-stills-pressure', tab: 'Pressure from below', name: 'Pressure from below', noun: 'pressure still from below', colourLabel: 'Surface colour', alt: 'surface coloured by', extra: '', views: below, single: true },
    { target: 'bottom-stills-wall-shear-stress', tab: 'Skin friction from below', name: 'Skin friction coefficient from below', noun: 'skin friction coefficient still from below', legacy: { tab: 'Wall shear from below', name: 'Wall shear stress from below', noun: 'wall shear stress still from below' }, colourLabel: 'Surface colour', alt: 'Line Integral Convolution streaks of the wall shear direction on a surface coloured by', extra: '', views: below, single: true },
    { target: 'bottom-stills-rear-wing-pressure', tab: 'Rear wing, from below: pressure', name: 'Rear wing, from below: pressure', noun: 'rear wing pressure still from below', colourLabel: 'Surface colour', alt: 'surface coloured by', extra: '', views: below, single: true, subject: 'rear wing' },
    { target: 'bottom-stills-rear-wing-wall-shear-stress', tab: 'Rear wing, from below: skin friction coefficient', name: 'Rear wing, from below: skin friction coefficient', noun: 'rear wing skin friction coefficient still from below', legacy: { tab: 'Rear wing, from below: wall shear stress', name: 'Rear wing, from below: wall shear stress', noun: 'rear wing wall shear stress still from below' }, colourLabel: 'Surface colour', alt: 'Line Integral Convolution streaks of the wall shear direction on a surface coloured by', extra: '', views: below, single: true, subject: 'rear wing' },
    { target: 'rear-stills-rear-wing-pressure', tab: 'Rear wing, from behind: pressure', name: 'Rear wing, from behind: pressure', noun: 'rear wing pressure still from behind', colourLabel: 'Surface colour', alt: 'surface coloured by', extra: '', views: behind, single: true, subject: 'rear wing', seen: 'behind' },
    { target: 'rear-stills-rear-wing-wall-shear-stress', tab: 'Rear wing, from behind: skin friction coefficient', name: 'Rear wing, from behind: skin friction coefficient', noun: 'rear wing skin friction coefficient still from behind', legacy: { tab: 'Rear wing, from behind: wall shear stress', name: 'Rear wing, from behind: wall shear stress', noun: 'rear wing wall shear stress still from behind' }, colourLabel: 'Surface colour', alt: 'Line Integral Convolution streaks of the wall shear direction on a surface coloured by', extra: '', views: behind, single: true, subject: 'rear wing', seen: 'behind' },
    // The radiator's upstream face square-on from upstream; the rest of the car grey, cut 2 mm behind the face.
    // Its tab and names come from the loaded still's own colour field.
    { target: 'radiator-stills-upstream-pressure', tab: 'Radiator face', name: 'Radiator face', noun: 'radiator face still', colourLabel: 'Face colour', alt: 'face coloured by', extra: '; rest of the car in grey', note: '. Rest of the car in plain grey, cut 2 mm behind the face', views: upstream, single: true, subject: 'radiator face', seen: 'upstream', fromColour: field => ({ tab: `Radiator face: ${field}`, name: `Radiator face: ${field}`, noun: `radiator face ${field} still` }) }
  ];
  // Wall shear stills are coloured by the skin friction coefficient from 2026-11-27 (same target ids). A loaded still is named
  // by its own colour metadata: one coloured by anything else (the earlier wall shear stress in Pa) keeps its legacy labels.
  const labelled = item => {
    const field = item.stills?.colour && typeof item.stills.colour.field === 'string' ? item.stills.colour.field.trim().slice(0, 80) : '';
    if (item.set.fromColour) return field && !/[\u0000-\u001f\u007f]/.test(field) ? { ...item.set, ...item.set.fromColour(field.toLowerCase()) } : item.set;
    return legacyLabelled(item);
  };
  const legacyLabelled = item => item.set.legacy && item.stills?.colour && !/skin friction/i.test(String(item.stills.colour.field || '')) ? { ...item.set, ...item.set.legacy } : item.set;
  // What a still from below shows, capitalised: the car, or only its rear wing.
  const shownBelow = set => { const subject = set.subject || 'car'; return subject[0].toUpperCase() + subject.slice(1); };
  const MEDIA_STATES = ['queued', 'preparing', 'rendering', 'encoding', 'uploading', 'published', 'unavailable', 'skipped'];
  const MAX_BUTTONS = 8;
  let generation = 0;
  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = String(text);
    return element;
  }
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const count = value => finite(value) ? value.toLocaleString() : 'not reported';
  const plain = (value, max) => typeof value === 'string' && value.trim() && value.length <= max && !/[\u0000-\u001f\u007f]/.test(value) ? value : null;
  const targetQuery = set => set === SETS[0] ? '' : `&target=${set.target}`;
  // Only same-origin image URLs for this exact job, set, streamline, view, size and version are used.
  function stillUrl(image, jobId, index, view, size, set) {
    if (!image || !/^[a-f0-9]{64}$/.test(image.sha256 || '') || typeof image.url !== 'string') return null;
    try {
      const url = new URL(image.url, location.origin), params = url.searchParams, named = set !== SETS[0];
      if (url.origin !== location.origin || url.pathname !== '/api/index' || url.hash || [...params.keys()].length !== (named ? 7 : 6) ||
          params.get('route') !== 'streamline-image' || params.get('job') !== jobId || params.get('part') !== String(index) ||
          params.get('view') !== view || params.get('size') !== size || params.get('v') !== image.sha256 ||
          (named ? params.getAll('target').length !== 1 || params.get('target') !== set.target : params.has('target'))) return null;
      // The public example page (example-data.js) serves its frozen images as static files.
      if (globalThis.AeroExampleRun) return globalThis.AeroExampleRun.stillUrl(image.sha256);
      return `/api/index?route=streamline-image&job=${encodeURIComponent(jobId)}&part=${index}&view=${encodeURIComponent(view)}&size=${size}&v=${image.sha256}${targetQuery(set)}`;
    } catch (_) { return null; }
  }
  // Keep only streamlines with a usable label and index; images are checked per view.
  function streamlinesOf(stills) {
    const seen = new Set();
    return (Array.isArray(stills?.streamlines) ? stills.streamlines : []).slice(0, 100).filter(item => {
      if (!Number.isSafeInteger(item?.index) || item.index < 0 || seen.has(item.index) || !plain(item.label, 80) || !Array.isArray(item.images)) return false;
      seen.add(item.index); return true;
    });
  }
  function dimension(image) { return finite(image?.width) && finite(image?.height) && image.width > 0 && image.height > 0; }
  function colourText(colour) {
    const field = plain(colour?.field, 80), units = plain(colour?.units, 20);
    return field && units && finite(colour.min) && finite(colour.max) ? `${field}, fixed ${colour.min.toLocaleString()} to ${colour.max.toLocaleString()} ${units}` : null;
  }
  function figure(streamline, jobId, [id, name, axis], colour, set) {
    const title = axis ? `${name} (${axis})` : name, element = node('figure', 'stills-view');
    element.dataset.view = id;
    element.append(node('h4', '', title));
    const entry = streamline.images.find(item => item?.view === id);
    const web = stillUrl(entry?.web, jobId, streamline.index, id, 'web', set), full = stillUrl(entry?.full, jobId, streamline.index, id, 'full', set);
    if (!web || !full || !dimension(entry.web) || !dimension(entry.full)) {
      element.append(node('p', 'stills-missing', 'View not exported'));
      return element;
    }
    const link = node('a', 'stills-link'), image = node('img');
    link.href = full; link.target = '_blank'; link.rel = 'noopener noreferrer';
    const subject = set.single ? `the ${set.subject || 'car'}` : `${streamline.label} streamlines`;
    link.setAttribute('aria-label', `Open full-size ${name.toLowerCase()} view of ${subject}, ${entry.full.width} by ${entry.full.height} pixels (opens in a new tab)`);
    image.src = web; image.loading = 'lazy'; image.decoding = 'async';
    image.width = entry.web.width; image.height = entry.web.height;
    image.alt = `${set.single ? `${shownBelow(set)} seen from directly ${set.seen || 'below'}, parallel view` : `${streamline.label} streamlines, ${title.toLowerCase()} view`}${colour ? `; ${set.alt} ${colour}` : ''}${set.extra}`;
    const failure = node('p', 'stills-failure', 'This view couldn’t load. Check again, or sign in again if your session ended.'); failure.hidden = true;
    image.addEventListener('error', () => { image.hidden = true; failure.hidden = false; });
    link.append(image, node('span', 'stills-full', `Full size ${entry.full.width} × ${entry.full.height} ↗`));
    element.append(link, failure);
    return element;
  }
  function stopImages(root) { for (const image of root.querySelectorAll('img')) image.removeAttribute('src'); }
  function mount(input, onUnauthorized, mediaStatus = () => null) {
    const jobId = String(input);
    if (sections.has(jobId)) { const entry = sections.get(jobId); entry.mediaStatus = mediaStatus; entry.element.updateStatus(); return entry.element; }
    const element = node('section', 'detail-card run-media streamline-stills'), heading = node('div', 'section-heading');
    const check = node('button', '', 'Check again'); check.type = 'button';
    const title = node('h3', '', 'Streamlines');
    heading.append(title, check);
    // Tabs appear only when at least two sets have something to show.
    const tabs = node('div', 'stills-tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Streamline colouring'); tabs.hidden = true;
    element.append(heading, tabs);
    const entry = { element, mediaStatus, sets: [], active: SETS[0].target, enabled: true };
    sections.set(jobId, entry);
    for (const [position, set] of SETS.entries()) {
      const panel = node('div', 'stills-panel'), tab = node('button', 'stills-tab', set.tab);
      const panelId = `stills-${jobId}-${position}`, tabId = `${panelId}-tab`;
      panel.dataset.target = set.target; panel.id = panelId;  // layout() sets the tabpanel role and label.
      tab.type = 'button'; tab.id = tabId; tab.dataset.target = set.target; tab.setAttribute('role', 'tab'); tab.setAttribute('aria-controls', panelId);
      const status = node('p', 'update stills-status', `Loading ${set.noun}…`);
      status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite'); status.dataset.state = 'loading';
      const content = node('div', 'stills-content');
      panel.append(status, content); element.append(panel); tabs.append(tab);
      entry.sets.push({ set, panel, tab, status, content, controller: null, stills: null, selected: null, version: null, state: 'loading' });
      tab.addEventListener('click', () => activate(set.target, false));
      tab.addEventListener('keydown', event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault?.();
        const shown = entry.sets.filter(item => !item.tab.hidden), at = shown.findIndex(item => item.set.target === set.target);
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? shown.length - 1 : (at + (event.key === 'ArrowRight' ? 1 : -1) + shown.length) % shown.length;
        if (shown[next]) activate(shown[next].set.target, true);
      });
    }
    const row = item => { const value = entry.mediaStatus()?.[item.set.target]; return value && MEDIA_STATES.includes(value.state) ? value : null; };
    // A set is shown when it has stills, an automatic media state or a load error.
    const known = item => streamlinesOf(item.stills).length > 0 || row(item) !== null || item.state === 'error';
    function layout() {
      if (!entry.enabled) return;
      let shown = entry.sets.filter(known);
      if (!shown.length) shown = [entry.sets[0]];  // Loading, or nothing published yet: the original single panel.
      if (!shown.some(item => item.set.target === entry.active)) entry.active = shown[0].set.target;
      // The section is about streamlines until a still from below joins it.
      const withBelow = shown.some(item => item.set.single);
      title.textContent = withBelow ? 'Stills' : 'Streamlines';
      tabs.setAttribute('aria-label', withBelow ? 'Stills' : 'Streamline colouring');
      tabs.hidden = shown.length < 2;
      for (const item of entry.sets) {
        const visible = shown.includes(item), selected = item.set.target === entry.active;
        item.tab.hidden = !visible || shown.length < 2;
        item.tab.setAttribute('aria-selected', String(selected));
        item.tab.setAttribute('tabindex', selected ? '0' : '-1');
        item.panel.hidden = !visible || !selected;
        // A lone panel is plain content: no tabpanel role and no label pointing at a hidden tab.
        if (shown.length < 2) { item.panel.removeAttribute('role'); item.panel.removeAttribute('aria-labelledby'); }
        else { item.panel.setAttribute('role', 'tabpanel'); item.panel.setAttribute('aria-labelledby', item.tab.id); }
      }
    }
    function activate(target, focus) {
      entry.active = target; layout();
      if (focus) entry.sets.find(item => item.set.target === target)?.tab.focus?.();
    }
    const setStatus = (item, state, text) => { item.state = state; item.status.dataset.state = state; item.status.textContent = text; };
    element.updateStatus = () => {
      for (const item of entry.sets) {
        const value = row(item);
        if (!value) continue;
        if (!item.stills && value.state !== 'published') setStatus(item, value.state, `${item.set.name}: ${value.state}${value.job_id && /^[1-9][0-9]{0,17}$/.test(value.job_id) ? ` (Fir job ${value.job_id})` : ''}${value.reason ? `, ${value.reason}` : ''}`);
        if (value.state === 'published' && item.version !== 'published') { item.version = 'published'; load(item); }
      }
      layout();
    };
    function select(item, index) {
      const streamline = streamlinesOf(item.stills).find(each => each.index === index);
      if (!streamline) return;
      item.selected = index;
      for (const button of item.content.querySelectorAll('.stills-picker button')) button.setAttribute('aria-pressed', String(button.dataset.index === String(index)));
      const chooser = item.content.querySelector('.stills-picker select'); if (chooser) chooser.value = String(index);
      const grid = item.content.querySelector('.stills-grid'), colour = colourText(item.stills.colour);
      stopImages(grid);
      const set = labelled(item);
      grid.setAttribute('aria-label', set.single ? `${set.name}` : `${streamline.label} streamline views`);
      grid.replaceChildren(...set.views.map(view => figure(streamline, jobId, view, colour, set)));
    }
    function render(item, stills) {
      stopImages(item.content);
      item.stills = stills;
      item.tab.textContent = labelled(item).tab;
      const streamlines = streamlinesOf(stills);
      if (!streamlines.length) { item.selected = null; item.content.replaceChildren(); setStatus(item, 'empty', `No ${item.set.noun} published for this run.`); element.updateStatus(); return; }
      const picker = node('div', 'stills-picker');
      if (item.set.single) picker.hidden = true;  // One car, one view: nothing to pick.
      else if (streamlines.length > MAX_BUTTONS) {
        const label = node('label', '', 'Streamline'), chooser = node('select');
        for (const each of streamlines) { const option = node('option', '', each.label); option.value = String(each.index); chooser.append(option); }
        chooser.addEventListener('change', () => select(item, Number(chooser.value)));
        label.append(chooser); picker.append(label);
      } else {
        picker.setAttribute('role', 'group'); picker.setAttribute('aria-label', 'Streamline');
        for (const each of streamlines) {
          const button = node('button', 'stills-choice', each.label); button.type = 'button'; button.dataset.index = String(each.index);
          if (plain(each.part_name, 200) && each.part_name !== each.label) button.title = `Saved part: ${each.part_name}`;
          button.addEventListener('click', () => select(item, each.index));
          picker.append(button);
        }
      }
      const grid = node('div', item.set.single ? 'stills-grid stills-single' : 'stills-grid'); grid.setAttribute('role', 'group');
      const source = stills.source || {}, colour = colourText(stills.colour);
      const note = node('p', 'update stills-note', `Rendered from the saved result of job ${jobId} at iteration ${count(source.iteration)}${colour ? `. ${item.set.colourLabel}: ${colour}` : ''}${item.set.note ?? (item.set.extra ? `. Car surface in plain grey` : '')}. Select a view to open the full-size image.`);
      item.content.replaceChildren(picker, grid, note);
      select(item, streamlines.some(each => each.index === item.selected) ? item.selected : streamlines[0].index);
      setStatus(item, 'ready', item.set.single ? `${shownBelow(item.set)} from ${item.set.seen || 'below'} · parallel view` : `${streamlines.length} ${streamlines.length === 1 ? 'streamline' : 'streamlines'} · 4 views each`);
      layout();
    }
    async function load(item) {
      if (item.controller || sections.get(jobId) !== entry) return;
      const epoch = generation, controller = new AbortController(); item.controller = controller;
      const timer = setTimeout(() => controller.abort(), 20000);
      const current = () => epoch === generation && sections.get(jobId) === entry;
      check.disabled = true;
      if (!item.stills) setStatus(item, 'loading', `Loading ${item.set.noun}…`);
      try {
        const response = await fetch(`/api/index?route=streamline-stills&job=${encodeURIComponent(jobId)}${targetQuery(item.set)}`, { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' }, signal: controller.signal });
        if (!current()) return;
        if ([401, 403].includes(response.status)) { onUnauthorized?.(response.status); clear(); return; }
        if (!response.ok) throw new Error('Request failed');
        const result = await response.json();
        if (!current()) return;
        if (result?.enabled === false) { entry.enabled = false; for (const each of entry.sets) { stopImages(each.content); each.stills = null; each.content.replaceChildren(); } element.hidden = true; return; }
        element.hidden = false; entry.enabled = true;
        if (result?.stills === null) { render(item, null); return; }
        const stills = result?.stills;
        if (stills?.schema_version !== 1 || String(stills?.job_id) !== jobId || !Array.isArray(stills.streamlines) ||
            (item.set === SETS[0] ? stills.target !== undefined : stills.target !== item.set.target)) throw new Error('Invalid stills');
        render(item, stills);
      } catch (_) {
        if (current()) setStatus(item, 'error', item.stills ? `Couldn’t refresh ${labelled(item).noun}. The previous stills are shown. Try again.` : `Couldn’t load ${item.set.noun}. Try again.`);
      } finally {
        clearTimeout(timer);
        if (current()) { item.controller = null; check.disabled = entry.sets.some(each => each.controller); layout(); }
      }
    }
    const loadAll = () => Promise.all(entry.sets.map(load));
    element.refresh = loadAll;
    element.refreshMissing = () => Promise.all(entry.sets.filter(item => !item.stills).map(load));
    check.addEventListener('click', loadAll); layout(); loadAll(); element.updateStatus();
    return element;
  }
  function clear() {
    generation++;
    for (const { element, sets } of sections.values()) {
      for (const item of sets) item.controller?.abort();
      stopImages(element);
      element.replaceChildren();
    }
    sections.clear();
  }
  document.addEventListener('aero:signed-out', clear);
  globalThis.AeroStreamlineStills = Object.freeze({ mount, clear, refresh: job => { const entry = sections.get(String(job)); entry?.element.updateStatus(); entry?.element.refreshMissing(); } });
})();
