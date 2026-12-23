/* Read-only, source-bound run settings. Presentation never edits a simulation. */
(() => {
  'use strict';
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const format = value => finite(value) ? value.toLocaleString(undefined, {maximumSignificantDigits: 8}) : 'Not reported';
  const numeric = value => finite(value) || Array.isArray(value) && value.length === 3 && value.every(finite);
  const valueText = value => Array.isArray(value) ? `[${value.map(format).join(', ')}]` : finite(value) ? format(value) : typeof value === 'boolean' ? String(value) : typeof value === 'string' ? value : 'Not resolved';
  const validId = value => /^[1-9]\d{0,17}$/.test(String(value));
  const cache = new Map(), panels = new Map();
  globalThis.AeroBaseline?.subscribe((id, baseline) => {
    for (const [key, state] of panels) if (key.startsWith(`${id}/`) && state.baselineId !== baseline) state.selectBaseline?.(baseline);
  });
  let generation = 0;
  function savedOpen(key) {
    try { return sessionStorage.getItem(`aero-settings/${key}`) === 'open'; } catch { return false; }
  }
  function rememberOpen(key, open) {
    try { sessionStorage.setItem(`aero-settings/${key}`, open ? 'open' : 'closed'); } catch { /* Storage may be disabled. */ }
  }
  const friendlyName = row => row.key === 'global/Air_Speed' ? 'Air speed' : row.name.replaceAll('_', ' ');
  // RunVariables.java GETTERS and capture roots define the only paths we interpret.
  const savedGetters = new Set(`getObjects getMethod getQuantity getDefinition getSelected getSelectedElement
    getConditions getValues getMaterial getMaterialProperties getInitialConditions getReferenceValues
    getDirection getAxis getOrigin getCoordinate getComponents getVelocity getAngularVelocity
    getRotationAxis getRotationOrigin getRotationRate getTranslationVelocity getWallMotion getRelativeVelocity
    getRotationSpecification getRotationSpecificationOption getAxisVector getAxisDirection getOriginVector
    getXProfile getYProfile getZProfile getReferenceDensity getReferenceVelocity getReferenceArea getReferencePressure
    getMaxPhysicalTime getMaximumTime getMaximumNumberSteps getIsUsed getLogicalOption getCriterionOption
    getAsymptoticLimit getNumberSamples getRange getMinimum getMaximum getLength getScale getConstant
    getScalar getVector getX getY getZ getMagnitude getSize getRelativeSize getAbsoluteSize
    getBaseSize getTargetSurfaceSize getMinimumSurfaceSize getSurfaceCurvature getSurfaceProximity
    getNumPrismLayers getPrismLayerStretching getPrismLayerThickness getPrismLayerMinimumThickness
    getPrismLayerReductionPercentage getPrismLayerGapFillPercentage getBoundaryMarchAngle getMaximumCellSize
    getVolumeGrowthRate getSurfaceGrowthRate getGrowthRate getMaximumTetSize getCustomSizeOption
    getEnableControl getUseRelativeSize getSizeType getSelectedOption getNumberOfLayers`.split(/\s+/));
  const physicsLabels = new Map([['initial', 'initial conditions'], ['reference', 'reference values'], ['model', 'models']]);
  const branch = part => ['conditions', 'values'].includes(part);
  const collectionAccessor = part => ['getConditions', 'getObjects'].includes(part);
  const indexPart = part => /^(0|[1-9]\d*)$/.test(part) && Number(part) < 200;
  /* RunVariables.java capture()/walk() grammar ("/" is literal):
   * N = user-controlled presentation name, UNESCAPED, including any "/".
   * G = one savedGetters member; I = iterable index (0..199).
   * W = empty | /G W | /I/N W | /coverage (walk's terminal marker).
   * category   capture root                         suffix
   * global     global/N                             empty (direct quantity)
   * stopping   stopping/N                           W
   * physics    physics/N/(initial|reference)         W
   * physics    physics/N/model/N                     W
   * boundary   boundary/N/(conditions|values)        W (region)
   * boundary   boundary/N/N/(conditions|values)      W (boundary)
   * mesh       mesh/N/defaults                      W
   * mesh       mesh/N/control/N/(enabled|conditions|values) W
   * coverage   coverage/scope | coverage/withheld/J  empty (J = positive counter)
   * run/* is viewer-added plan metadata, not emitted by capture().
   * getConditions/getObjects are G, NOT separators in N. Only walk's
   * /G followed by /I/N emits the accessor+index pair we may normalize.
   * boundedKey() keeps the first 235 UTF-16 units (possibly mid-segment) and
   * appends /SHA256. That prefix may still parse; it is not a complete walk.
   */
  function savedPath(row) {
    const parts = row.key.split('/'), category = parts[0], candidates = [];
    if (parts.some(part => !part) || row.name.includes('/')) return null;
    // Count ALL parses, including names spanning getters, indices or root
    // keywords. Ignoring walk's depth/visit limits only adds possible parses,
    // so cannot turn an ambiguous key into a unique one. Saturate at two.
    const walkCounts = new Map();
    function walks(start) {
      if (walkCounts.has(start)) return walkCounts.get(start);
      let count = start === parts.length ? 1 : 0;
      if (savedGetters.has(parts[start])) count += walks(start + 1);
      if (parts[start] === 'coverage' && start === parts.length - 1) count++;
      if (indexPart(parts[start])) {
        for (let end = start + 2; end <= parts.length && count < 2; end++) count += walks(end);
      }
      count = Math.min(2, count);
      walkCounts.set(start, count);
      return count;
    }
    function candidate(start, context) {
      const count = walks(start);
      for (let i = 0; i < count && candidates.length < 2; i++) candidates.push({parts, start, context});
    }
    for (let end = 2; end <= parts.length && candidates.length < 2; end++) {
      const owner = parts.slice(1, end).join('/'), kind = parts[end];
      if (category === 'stopping') candidate(end, ['Stopping criterion', owner]);
      if (category === 'physics') {
        if (kind === 'initial' || kind === 'reference') candidate(end + 1, [owner, physicsLabels.get(kind)]);
        if (kind === 'model') for (let childEnd = end + 2; childEnd <= parts.length; childEnd++)
          candidate(childEnd, [owner, physicsLabels.get(kind), parts.slice(end + 1, childEnd).join('/')]);
      }
      if (category === 'mesh') {
        if (kind === 'defaults') candidate(end + 1, [owner, 'default controls']);
        if (kind === 'control') for (let childEnd = end + 2; childEnd < parts.length; childEnd++)
          if (['enabled', 'conditions', 'values'].includes(parts[childEnd]))
            candidate(childEnd + 1, [owner, 'custom control', parts.slice(end + 1, childEnd).join('/'), parts[childEnd]]);
      }
      if (category === 'boundary') {
        if (branch(kind)) candidate(end + 1, [owner, `region ${kind}`]);
        for (let childEnd = end + 1; childEnd < parts.length; childEnd++)
          if (branch(parts[childEnd])) candidate(childEnd + 1,
            [owner, `boundary: ${parts.slice(end, childEnd).join('/')}`, parts[childEnd]]);
      }
    }
    // Even a unique parse with a slash-containing name stays literal.
    const path = candidates.length === 1 ? candidates[0] : null;
    return path && !path.context.some(part => part.includes('/')) ? path : null;
  }
  function rootAccessor(path) {
    return path && collectionAccessor(path.parts[path.start]) && indexPart(path.parts[path.start + 1]) &&
      path.parts[path.start + 2] ? path.parts[path.start] : null;
  }
  function settingContext(row) {
    const parts = row.key.split('/'), [category] = parts;
    if (category === 'global') return 'Global parameters';
    if (category === 'run') return 'Run plan';
    if (category === 'coverage') return ['Capture coverage', ...parts.slice(1)].join(' › ');
    const path = savedPath(row);
    // Only the collection directly below a confirmed capture root is elided.
    // Nested names and unknown shapes retain literal accessor words and indices.
    const context = path ? path.context : [], rest = path ? parts.slice(path.start + (rootAccessor(path) ? 2 : 0)) : parts;
    if (rest.at(-1) === row.name) rest.pop();
    return [...context, ...rest].join(' › ');
  }
  // Display readings NEVER participate in identity, comparison or badges.
  // Prefer single-segment names only when the ENTIRE canonical walk is valid.
  // Other parses may have slash-containing names: this is a reading, not proof
  // of an owner boundary. Keep boundary/region wording neutral when they differ.
  function displayContext(row) {
    const parts = row.key.split('/'), category = parts[0];
    if (row.key.length === 300 && /^\/[a-f0-9]{64}$/.test(row.key.slice(235))) {
      // Truncation can cut a getter or name. Retain ALL surviving tokens and
      // indices, even when savedPath happens to find a unique interpretation.
      // An unshortened 300-unit key with this exact prefix + /lowercase-SHA256
      // shape is indistinguishable without exporter metadata. Conservatively
      // show the same marker; the expandable raw key retains the original.
      return [...row.key.slice(0, 235).split('/').filter(Boolean), '(shortened key)'].join(' › ');
    }
    if (!['stopping', 'physics', 'boundary', 'mesh'].includes(category) ||
        parts.some(part => !part) || row.name.includes('/')) return settingContext(row);
    const walkMemo = new Map();
    function walk(start, canonical) {
      const key = `${start}/${canonical}`;
      if (walkMemo.has(key)) return walkMemo.get(key);
      let valid = start === parts.length || parts[start] === 'coverage' && start === parts.length - 1;
      if (savedGetters.has(parts[start])) valid ||= walk(start + 1, canonical);
      if (indexPart(parts[start])) {
        const limit = canonical ? Math.min(start + 2, parts.length) : parts.length;
        for (let end = start + 2; end <= limit && !valid; end++) valid = walk(end, canonical);
      }
      walkMemo.set(key, valid);
      return valid;
    }
    const readings = [], types = new Set();
    function root(start, type, context, canonical) {
      if (!walk(start, false)) return;
      types.add(type);
      if (canonical && walk(start, true)) readings.push({start, type, context});
    }
    for (let end = 2; end <= parts.length; end++) {
      const owner = parts.slice(1, end).join('/'), kind = parts[end], single = end === 2;
      if (category === 'stopping') root(end, 'stopping', ['Stopping criterion', owner], single);
      if (category === 'physics') {
        if (kind === 'initial' || kind === 'reference') root(end + 1, kind, [owner, physicsLabels.get(kind)], single);
        if (kind === 'model') for (let childEnd = end + 2; childEnd <= parts.length; childEnd++)
          root(childEnd, 'model', [owner, 'models', parts.slice(end + 1, childEnd).join('/')], single && childEnd === end + 2);
      }
      if (category === 'mesh') {
        if (kind === 'defaults') root(end + 1, 'defaults', [owner, 'default controls'], single);
        if (kind === 'control') for (let childEnd = end + 2; childEnd < parts.length; childEnd++)
          if (['enabled', 'conditions', 'values'].includes(parts[childEnd]))
            root(childEnd + 1, 'control', [owner, 'custom control', parts.slice(end + 1, childEnd).join('/'), parts[childEnd]], single && childEnd === end + 2);
      }
      if (category === 'boundary') {
        if (branch(kind)) root(end + 1, 'region', [owner, `region ${kind}`], single);
        for (let childEnd = end + 1; childEnd < parts.length; childEnd++)
          if (branch(parts[childEnd])) root(childEnd + 1, 'boundary',
            [owner, parts.slice(end, childEnd).join('/'), parts[childEnd]], single && childEnd === end + 1);
      }
    }
    if (readings.length !== 1 || category !== 'boundary' && types.size !== 1) return settingContext(row);
    const path = readings[0], rest = [], context = [...path.context];
    if (category === 'boundary' && types.size > 1 && path.type === 'region') context[1] = parts[path.start - 1];
    for (let i = path.start; i < parts.length; i++) {
      const part = parts[i];
      if (savedGetters.has(part)) {
        // Elide collection plumbing; preserve the child's single-segment name,
        // even if that name itself is a getter, index or prototype-like word.
        if (indexPart(parts[i + 1]) && parts[i + 2]) { rest.push(parts[i + 2]); i += 2; }
        else if (!(i === parts.length - 1 && part === row.name))
          rest.push(part.slice(3).replace(/([a-z])([A-Z])/g, '$1 $2').toLocaleLowerCase());
      } else if (indexPart(part)) { rest.push(parts[i + 1]); i++; }
      else rest.push(part);
    }
    if (rest.at(-1) === row.name) rest.pop();
    return [...context, ...rest].join(' › ');
  }
  function accessorIdentity(row) {
    const path = savedPath(row);
    if (!rootAccessor(path)) return JSON.stringify(['literal', row.key]);
    // Preserve the entire owner prefix, collection index and nested path.
    return JSON.stringify(['accessor', ...path.parts.map((part, index) => index === path.start ? null : part)]);
  }
  function exact(a, b) {
    if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => exact(v, b[i]));
    return a === b;
  }
  function sameCapture(a, b) {
    if (!a || !b) return a === b;
    const fields = [...new Set([...Object.keys(a), ...Object.keys(b)])].filter(key => key !== 'key');
    return fields.every(key => Object.hasOwn(a, key) === Object.hasOwn(b, key) && exact(a[key], b[key]));
  }
  function comparisonRows(currentRows, previousRows = null) {
    const current = new Map(currentRows.map(row => [row.key, row]));
    const previous = new Map((previousRows || []).map(row => [row.key, row]));
    return [...new Set([...current.keys(), ...previous.keys()])].map(key => {
      const row = current.get(key), old = previous.get(key);
      return {row, old, result:previousRows ? compare(row, old) : null};
    });
  }
  function displayRows(compared) {
    const groups = new Map();
    for (const item of compared) {
      const key = accessorIdentity(item.row || item.old);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(item);
    }
    return [...groups.values()].flatMap(group => {
      const first = group[0];
      // Compare both sides AFTER exact-key diffing. Missing or differing baseline
      // aliases must not be hidden behind an otherwise identical current value.
      const identical = group.every(item => sameCapture(item.row, first.row) && sameCapture(item.old, first.old));
      return identical ? [{...first, captures:group}] : group.map(item => ({...item, captures:[item]}));
    });
  }
  const shownValue = item => item.row ? item.row.status === 'resolved' ? valueText(item.row.value)
    : item.row.status === 'definition-only' ? 'Definition only' : 'Not resolved' : 'Not captured in this run';
  const cueHasAccessor = (cue, accessor) => (cue || '').split(/\W+/).includes(accessor);
  function captureNote(item) {
    return item.captures.length > 1 ? ` · ×${item.captures.length} (identical captures)`
      : item.accessors.length && !cueHasAccessor(item.cue, item.accessors[0]) ? ` · ${item.accessors[0]}` : '';
  }
  function chipText(item) {
    const value = item.row || item.old;
    const context = ['global', 'run'].includes(value.key.split('/')[0]) ? '' : ` · ${item.context}`;
    return differenceText(item.row, item.old, item.result) + context +
      (item.cue ? ` · ${item.cue}` : '') + captureNote(item);
  }
  function labelRows(displayed) {
    const visibleText = text => text.replace(/\s+/g, ' ').trim();
    const labelled = displayed.map(item => ({...item, context:displayContext(item.row || item.old), cue:'',
      rawKeys:[...new Set(item.captures.map(capture => (capture.row || capture.old).key))],
      accessors:[...new Set(item.captures.map(capture => rootAccessor(savedPath(capture.row || capture.old))).filter(Boolean))]}));
    function distinguish(items, identity) {
      const groups = new Map();
      for (const item of items) {
        const key = identity(item);
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(item);
      }
      for (const group of groups.values()) {
        if (group.length < 2) continue;
        const paths = group.map(item => (item.row || item.old).key.split('/'));
        const shortest = Math.min(...paths.map(parts => parts.length));
        let prefix = 0, suffix = 0;
        while (prefix < shortest && paths.every(parts => parts[prefix] === paths[0][prefix])) prefix++;
        while (suffix < shortest - prefix && paths.every(parts => parts.at(-suffix - 1) === paths[0].at(-suffix - 1))) suffix++;
        const cues = paths.map(parts => {
          let start = prefix, end = parts.length - suffix;
          if (indexPart(parts[start]) && savedGetters.has(parts[start - 1])) start--;
          if (indexPart(parts[end])) end++;
          const tokens = parts.slice(start, end).map(part => indexPart(part) ? `#${part}` : part);
          return tokens.length ? `via ${tokens.join(' › ').replaceAll(' › #', ' #')}` : 'end of key';
        });
        // Cues quote differing raw-key tokens, not inferred owners or aliases.
        // Literal names can mimic the short notation: use full quoted keys if
        // that happens. Representative keys are distinct after strict grouping.
        const unique = new Set(cues.map(visibleText)).size === cues.length;
        group.forEach((item, index) => {
          const quoted = JSON.stringify((item.row || item.old).key).replace(/\s/g,
            character => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`);
          item.cue = unique ? cues[index] : `key ${quoted}`;
        });
      }
    }
    // Existing capture badges already distinguish strict aliases. Resolve any
    // remaining table collisions across ALL rows before search/changed filters.
    distinguish(labelled, item => JSON.stringify([(item.row || item.old).name, item.context, captureNote(item)].map(visibleText)));
    // Friendly names and omitted global/run contexts can also collide in chips.
    // Reuse the resulting cue on the corresponding table row as well.
    distinguish(labelled.filter(item => item.result?.changed), item => visibleText(chipText(item)));
    return labelled;
  }
  const searchTexts = new WeakMap();
  function settingSearchText(item) {
    if (searchTexts.has(item)) return searchTexts.get(item);
    const values = (item.captures || [item]).flatMap(({row, old}) => [row, old].filter(Boolean));
    const haystack = values.map(value => [displayContext(value), value.key, value.category, value.name, value.definition,
      value.units, valueText(value.value), valueText(value.si_value)].join(' ')).join(' ').toLocaleLowerCase();
    searchTexts.set(item, haystack);
    return haystack;
  }
  function matchesSetting(item, query) {
    const words = query.toLocaleLowerCase().trim();
    return !words || words.split(/\s+/).every(word => settingSearchText(item).includes(word));
  }
  const settingPriority = row => {
    const key = ['global/Air_Speed', 'run/target_iterations', 'run/source_cells'].indexOf(row.key);
    return key >= 0 ? key : row.category === 'Global parameters' ? 3 : 4;
  };
  function speedKph(row) {
    const factor = {'kph':1, 'km/h':1, 'm/s':3.6}[row?.units?.trim().replace(/^\(([^()]*)\)$/, '$1')];
    return row?.status === 'resolved' && row.kind === 'vector' && Array.isArray(row.value) && row.value.every(finite) && factor
      ? Math.hypot(...row.value) * factor : null;
  }
  function differenceText(row, old, result) {
    const name = friendlyName(row || old);
    if (!row || !old || result.label !== 'Value changed') return `${name}: ${result.label}`;
    if (row.key === 'global/Air_Speed') {
      const current = speedKph(row), previous = speedKph(old);
      if (current !== null && previous !== null && !equivalent(current, previous))
        return `${name} ${format(previous)} \u2192 ${format(current)} km/h`;
    }
    const current = `${valueText(row.value)}${row.units ? ` ${row.units}` : ''}`;
    const previous = `${valueText(old.value)}${old.units ? ` ${old.units}` : ''}`;
    return `${name} ${previous} \u2192 ${current}`;
  }
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }
  function featured(job, monitor, {showCells = true} = {}) {
    const root = el('span', 'variable-chips');
    const values = job?.run_variables?.featured;
    if (!values) {
      root.append(el('span', 'variable-chip muted', job?.run_variables_error ? 'Variables unavailable' : 'Variables not recorded'));
      return root;
    }
    root.append(el('span', 'variable-chip', finite(values.speed_kph) ? `Air speed ${format(values.speed_kph)} km/h` : 'Air speed not reported'));
    if (Number.isSafeInteger(values.target_iterations) && values.target_iterations > 0)
      root.append(el('span', 'variable-chip', `Target ${values.target_iterations.toLocaleString()} iterations`));
    const data = (!monitor?.status || monitor.status === 'available') && (monitor?.data?.job_id == null || String(monitor.data.job_id) === String(job.id)) ? monitor?.data : null;
    // source_cells describes the input before execution. The summary carries no
    // unchanged-mesh assertion, so it cannot stand in for this run's mesh.
    const cells = [data?.cells, data?.mesh?.cells].find(value => Number.isSafeInteger(value) && value > 0);
    if (showCells && cells) root.append(el('span', 'variable-chip', `${cells.toLocaleString()} cells`));
    return root;
  }
  function equivalent(a, b) {
    if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => equivalent(v, b[i]));
    if (finite(a) && finite(b)) return Math.abs(a - b) <= 1e-12 * Math.max(1, Math.abs(a), Math.abs(b));
    return a === b;
  }
  function compare(current, baseline) {
    if (!current) return {changed: true, label: 'Only in baseline'};
    if (!baseline) return {changed: true, label: 'Only in this run'};
    if (current.kind !== baseline.kind) return {changed: true, label: 'Type changed'};
    if (current.status !== baseline.status) return {changed: true, label: 'Resolution differs'};
    if (current.status !== 'resolved') return current.definition !== baseline.definition || current.units !== baseline.units
      ? {changed: true, label: 'Definition changed'} : {changed: false, label: 'Not comparable · unresolved'};
    const a = numeric(current.si_value) ? current.si_value : current.value;
    const b = numeric(baseline.si_value) ? baseline.si_value : baseline.value;
    if (!equivalent(a, b)) return {changed: true, label: 'Value changed'};
    if (current.units !== baseline.units) return {changed: true, label: 'Units changed'};
    if (current.definition !== baseline.definition) return {changed: true, label: 'Definition changed'};
    return {changed: false, label: 'Unchanged'};
  }
  function rows(snapshot) {
    const run = snapshot.run || {};
    const planned = [
      ['mode', 'Run mode', run.mode], ['solution_policy', 'Solution policy', run.solution_policy],
      ['start_iteration', 'Start iteration', run.start_iteration], ['target_iterations', 'Iteration target', run.target_iterations],
      ['source_cells', 'Saved input mesh cells', run.source_cells]
    ].map(([key, name, value]) => ({key:`run/${key}`, category:'Run plan', name, kind:typeof value === 'number' ? 'scalar' : 'text',
      value, si_value:null, units:'', definition:'', status:value == null ? 'unresolved' : 'resolved'}));
    return [...planned, ...snapshot.variables];
  }
  async function load(job, onAuthFailure) {
    const id = String(job?.id), sha = job?.run_variables?.sha256;
    if (!validId(id) || !/^[a-f0-9]{64}$/.test(sha || '')) return null;
    const key = `${id}/${sha}`;
    if (cache.has(key)) return cache.get(key);
    const epoch = generation;
    const promise = (async () => {
      const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 20000);
      try {
        const response = await fetch(`/api/variables?job=${encodeURIComponent(id)}`, {credentials:'same-origin', cache:'no-store', signal:controller.signal, headers:{Accept:'application/json'}});
        if ([401,403].includes(response.status)) { if (epoch === generation) onAuthFailure?.(response.status); throw Error('Sign in to view run variables.'); }
        if (!response.ok) throw Error('Couldn\'t load run variables.');
        const result = await response.json();
        if (epoch !== generation) throw Error('Session changed.');
        if (!result.snapshot) return null;
        if (result.sha256 !== sha || result.snapshot.job_id !== id || result.snapshot.source_sha256 !== job.run_variables.source_sha256 || !Array.isArray(result.snapshot.variables))
          throw Error('The variables snapshot does not match this run.');
        return result.snapshot;
      } finally { clearTimeout(timer); }
    })();
    cache.set(key, promise);
    while (cache.size > 30) cache.delete(cache.keys().next().value);
    promise.catch(() => { if (cache.get(key) === promise) cache.delete(key); });
    return promise;
  }
  function mount(job, jobs = [], onAuthFailure) {
    const id = String(job.id), sha = job.run_variables?.sha256 || 'missing';
    const key = `${id}/${sha}`;
    if (panels.has(key)) {
      const state = panels.get(key); state.jobs = jobs; state.onAuthFailure = onAuthFailure;
      state.updateKeys(job); state.updateOptions();
      return state.root;
    }
    const root = el('section', 'run-variables'); root.setAttribute('aria-label', 'Captured settings');
    const keyStrip = el('div', 'variable-key-strip'), title = el('h3', 'variable-key-title visually-hidden', 'Key settings');
    const keyValues = el('div', 'variable-key-values');
    keyStrip.append(title, keyValues); root.append(keyStrip);
    const target = el('span', 'variable-chip'); keyValues.append(target);
    function updateKeys(currentJob) {
      const iterations = currentJob.run_variables?.featured?.target_iterations;
      target.textContent = Number.isSafeInteger(iterations) && iterations > 0 ? `Iteration target ${iterations.toLocaleString()}` : currentJob.run_variables ? 'Iteration target not reported' : currentJob.run_variables_error ? 'Variables unavailable' : 'Variables not recorded';
    }
    updateKeys(job);
    if (!job.run_variables) {
      root.append(el('p', 'chart-note', job.run_variables_error ? 'The settings snapshot is unavailable or invalid. Settings are not inferred from the run name.' : 'Settings weren\'t recorded for this run. Settings are not inferred from its name.'));
      return root;
    }
    const differences = el('div', 'variable-key-differences'); differences.hidden = true;
    differences.tabIndex = 0; differences.setAttribute('role', 'region'); differences.setAttribute('aria-label', 'Settings differing from the selected baseline');
    const comparisonLabel = el('span', 'variable-comparison-label'); comparisonLabel.hidden = true;
    keyValues.append(comparisonLabel, differences);
    const baselineControl = el('div', 'variable-baseline-select'), baselineLabel = el('label', '', 'Compare with'), baseline = el('select');
    baseline.id = `variable-baseline-${id}`; baselineLabel.htmlFor = baseline.id;
    const unavailable = el('option', '', 'Comparison unavailable'); unavailable.value = ''; baseline.append(unavailable);
    baseline.disabled = true; baselineControl.hidden = true;
    baselineControl.append(baselineLabel, baseline); keyStrip.append(baselineControl);
    const details = el('details', 'variable-all-settings'), summary = el('summary', '', 'All captured settings');
    details.dataset.key = `all-settings-${id}`; details.open = savedOpen(key);
    details.addEventListener('toggle', () => rememberOpen(key, details.open));
    details.append(summary); root.append(details);
    const message = el('p', 'chart-note', 'Loading captured settings\u2026'); message.setAttribute('role', 'status'); details.append(message);
    const retry = el('button', '', 'Try again'); retry.type = 'button'; retry.hidden = true; details.append(retry);
    const body = el('div'); details.append(body);
    const state = {root, jobs, onAuthFailure, updateKeys, snapshot:null, baseline:null, baselineStatus:'idle', baselineError:'', baselineId:globalThis.AeroBaseline?.get(id) || '', sequence:0, limit:200, query:'', changedOnly:false, updateOptions:() => {}};
    panels.set(key, state);
    while (panels.size > 30) panels.delete(panels.keys().next().value);
    function build(snapshot) {
      state.baselineId = globalThis.AeroBaseline?.get(id) || '';
      body.replaceChildren();
      const controls = el('div', 'variable-controls');
      const searchLabel = el('label', '', 'Search settings'), search = el('input');
      search.type = 'search'; search.id = `variable-search-${id}`; search.maxLength = 300; search.placeholder = 'Setting, context, key, value or definition'; searchLabel.htmlFor = search.id;
      const changeLabel = el('label', 'variable-toggle'), change = el('input'); change.type = 'checkbox'; change.disabled = true;
      changeLabel.append(change, document.createTextNode('Changed only'));
      const comparisonNote = el('p', 'chart-note'); comparisonNote.setAttribute('role', 'status');
      const count = el('p', 'chart-note'); count.setAttribute('role', 'status');
      searchLabel.append(search);
      controls.append(searchLabel, changeLabel); comparisonNote.hidden = true;
      const tableWrap = el('div', 'variable-table-wrap'), table = el('table', 'variable-table');
      tableWrap.tabIndex = 0; tableWrap.setAttribute('role', 'region'); tableWrap.setAttribute('aria-label', 'Captured settings table');
      const caption = el('caption', 'visually-hidden', 'Captured settings and baseline comparison');
      const head = el('thead'), titles = el('tr');
      for (const title of ['Setting', 'Value', 'Units', 'Definition', 'Baseline']) { const th = el('th', '', title); th.scope = 'col'; if (title === 'Baseline') th.className = 'variable-baseline-column'; titles.append(th); }
      head.append(titles); const tbody = el('tbody'); table.append(caption, head, tbody); tableWrap.append(table);
      const more = el('button', '', 'Show more settings'); more.type = 'button';
      body.append(controls, comparisonNote, count, tableWrap, more);
      const provenance = el('details', 'variable-provenance'), summary = el('summary', '', 'Snapshot provenance');
      provenance.dataset.key = `variables-provenance-${id}`;
      provenance.append(summary, el('p', '', `STAR ${snapshot.star_build} · Captured before execution: ${snapshot.captured_at}`),
        el('p', 'hash', `Source SHA-256: ${snapshot.source_sha256}`), el('p', 'hash', `Snapshot SHA-256: ${sha}`),
        el('p', '', 'Run plan entries describe execution settings. Other entries describe the captured input setup, not live solver values.'),
        el('p', '', 'Readable labels prefer names without slashes when that reading fits the captured path. Expand Raw key to inspect the original.'));
      body.append(provenance);
      let prepared, preparedBaseline;
      function prepareRows() {
        if (prepared && preparedBaseline === state.baseline) return prepared;
        preparedBaseline = state.baseline;
        const compared = comparisonRows(rows(snapshot), state.baseline ? rows(state.baseline) : null);
        const displayed = labelRows(displayRows(compared)).map(item =>
          ({...item, searchText:`${settingSearchText(item)} ${item.cue.toLocaleLowerCase()}`}));
        const changed = displayed.filter(item => item.result?.changed).sort((a, b) => settingPriority(a.row || a.old) - settingPriority(b.row || b.old));
        prepared = {compared, displayed, changed, rawDifferences:compared.filter(item => item.result?.changed).length};
        return prepared;
      }
      function renderRows() {
        const {compared, displayed, changed, rawDifferences} = prepareRows();
        differences.replaceChildren();
        differences.hidden = !state.baselineId;
        comparisonLabel.hidden = !state.baseline;
        target.hidden = !!state.baselineId;
        if (state.baseline) {
          const total = rawDifferences !== changed.length
            ? `${rawDifferences.toLocaleString()} raw differences in ${changed.length.toLocaleString()} ${changed.length === 1 ? 'setting' : 'settings'}`
            : `${rawDifferences.toLocaleString()} ${rawDifferences === 1 ? 'difference' : 'differences'}`;
          comparisonLabel.textContent = `${total} vs #${state.baseline.job_id}`;
          if (snapshot.coverage.truncated || state.baseline.coverage.truncated) differences.append(el('span', 'variable-comparison-label', 'Partial capture'));
          for (const item of changed) {
            const text = chipText(item), chip = el('span', 'variable-diff-chip', text);
            chip.title = text; differences.append(chip);
          }
        } else if (state.baselineStatus === 'loading') {
          differences.append(el('span', 'chart-note', 'Loading baseline\u2026'));
        } else if (state.baselineStatus === 'error') {
          const note = el('span', 'chart-note', 'Baseline unavailable. Choose a run to retry.');
          note.title = state.baselineError; differences.append(note);
        }
        const query = state.query.toLocaleLowerCase().trim(), words = query ? query.split(/\s+/) : [];
        let visible = state.changedOnly ? displayed.filter(item => state.baseline && item.result.changed) : displayed;
        if (words.length) visible = visible.filter(item => words.every(word => item.searchText.includes(word)));
        tbody.replaceChildren();
        for (const item of visible.slice(0, state.limit)) {
          const {row, old, result, captures, context, cue, rawKeys, accessors} = item;
          const value = row || old, tr = el('tr', result?.changed ? 'variable-changed' : '');
          const name = el('th'); name.scope = 'row'; name.append(el('span', '', value.name), el('small', 'variable-context', context));
          if (!['global', 'run'].includes(value.key.split('/')[0]) && context.toLocaleLowerCase() !== value.category.toLocaleLowerCase())
            name.append(el('small', '', value.category));
          if (captures.length > 1) name.append(el('small', 'variable-accessors', `captured ${captures.length === 2 ? 'twice' : `${captures.length} times`} (identical)`));
          else if (accessors.length && !cueHasAccessor(cue, accessors[0])) name.append(el('small', 'variable-accessors', `via ${accessors[0]}`));
          if (cue) name.append(el('small', 'variable-cue', cue));
          const raw = el('details', 'variable-raw-key');
          const rawSummary = el('summary', '', rawKeys.length > 1 ? `${rawKeys.length} raw keys` : 'Raw key');
          rawSummary.setAttribute('aria-label', `${rawSummary.textContent}: ${value.name} · ${context}${cue ? ` · ${cue}` : ''}${captures.length === 1 && accessors.length && !cueHasAccessor(cue, accessors[0]) ? ` · ${accessors[0]}` : ''}`);
          raw.append(rawSummary);
          for (const key of rawKeys) raw.append(el('code', '', key));
          name.append(raw);
          const status = el('td', 'variable-baseline-column'); status.hidden = !state.baseline; status.append(el('span', result?.changed ? 'variable-difference' : '', result?.label || ''));
          if (old && result?.changed) status.append(el('small', '', `Baseline: ${old.status === 'resolved' ? valueText(old.value) : 'Not resolved'} ${old.units || ''}`));
          tr.append(name, el('td', '', shownValue(item)), el('td', '', row?.units || '—'), el('td', 'variable-definition', row?.definition || '—'), status);
          tbody.append(tr);
        }
        changeLabel.hidden = !state.baseline;
        titles.querySelector('.variable-baseline-column').hidden = !state.baseline;
        const baselineCount = state.baseline ? ` · ${compared.length.toLocaleString()} keys across both runs` : '';
        count.textContent = `${Math.min(state.limit, visible.length).toLocaleString()} of ${visible.length.toLocaleString()} matches · ${snapshot.variables.length.toLocaleString()} native + 5 run plan · ${displayed.length.toLocaleString()} distinct rows${baselineCount}. Identical accessor captures are shown together; comparisons use raw keys.`;
        more.hidden = visible.length <= state.limit;
        if (!visible.length) { const row = el('tr'), cell = el('td', '', 'No captured settings match this search.'); cell.colSpan = state.baseline ? 5 : 4; row.append(cell); tbody.append(row); }
      }
      state.updateOptions = () => {
        const available = state.jobs.filter(other => String(other.id) !== id);
        const signature = available.map(other => `${other.id}/${other.run_variables?.sha256 || ''}/${other.display_name || other.name || ''}`).join('|');
        if (baseline.dataset.options === signature) return;
        baseline.dataset.options = signature; baseline.replaceChildren();
        const none = el('option', '', 'Choose a baseline run'); none.value = ''; baseline.append(none);
        for (const other of available) { const option = el('option', '', `${other.display_name || other.name || 'Fir run'} · #${other.id}`); option.value = String(other.id); baseline.append(option); }
        if (state.baselineId && !available.some(other => String(other.id) === state.baselineId)) {
          state.sequence++; state.baselineId = ''; state.baseline = null; state.changedOnly = false;
          state.baselineStatus = 'idle'; state.baselineError = '';
          globalThis.AeroBaseline?.set(id, '');
          change.checked = false; change.disabled = true;
          comparisonNote.textContent = 'The baseline is no longer listed. Choose another run to compare.'; comparisonNote.hidden = false;
          renderRows();
        }
        baseline.value = state.baselineId;
      };
      state.updateOptions();
      search.addEventListener('input', () => { state.query = search.value.slice(0, 300); state.limit = 200; renderRows(); });
      change.addEventListener('change', () => { state.changedOnly = change.checked; state.limit = 200; renderRows(); });
      more.addEventListener('click', () => { state.limit += 200; renderRows(); });
      state.selectBaseline = async value => {
        baseline.value = value;
        const sequence = ++state.sequence, epoch = generation; state.baselineId = value; state.baseline = null; state.changedOnly = false; change.checked = false; change.disabled = true;
        state.baselineStatus = value ? 'loading' : 'idle'; state.baselineError = '';
        globalThis.AeroBaseline?.set(id, value);
        renderRows(); comparisonNote.textContent = state.baselineId ? 'Loading baseline…' : ''; comparisonNote.hidden = !comparisonNote.textContent;
        if (!state.baselineId) return;
        const other = state.jobs.find(value => String(value.id) === state.baselineId);
        try {
          const value = await load(other, state.onAuthFailure);
          if (sequence !== state.sequence || epoch !== generation) return;
          if (!value) throw Error('No variables snapshot is available for this baseline.');
          state.baseline = value; state.baselineStatus = 'ready'; change.disabled = false; state.limit = 200;
          comparisonNote.textContent = `This run was compared with #${value.job_id}. Missing keys were not captured; removal is unconfirmed.${snapshot.coverage.truncated || value.coverage.truncated ? ' One snapshot is truncated; this comparison is partial.' : ''}`;
          renderRows();
        } catch (error) { if (sequence === state.sequence && epoch === generation) {
          state.baselineStatus = 'error'; state.baselineError = error.message;
          comparisonNote.textContent = `${error.message} Select the baseline again to retry.`;
          renderRows();
        } }
      };
      baseline.addEventListener('change', () => state.selectBaseline(baseline.value));
      baseline.disabled = false; baselineControl.hidden = false;
      renderRows();
      if (state.baselineId) state.selectBaseline(state.baselineId);
    }
    async function refresh() {
      const epoch = generation; retry.hidden = true; message.textContent = 'Loading captured settings…';
      try {
        const value = await load(job, state.onAuthFailure);
        if (epoch !== generation) return;
        if (!value) { baselineControl.hidden = true; summary.textContent = 'All captured settings (unavailable)'; message.textContent = 'The settings snapshot is unavailable for this run.'; retry.hidden = false; return; }
        state.snapshot = value;
        summary.textContent = `All captured settings (${value.variables.length.toLocaleString()})`;
        message.textContent = `${value.variables.length.toLocaleString()} native settings · ${value.coverage.unresolved.toLocaleString()} unresolved.${value.coverage.truncated ? ' Capture reached its limit; additional settings are not included.' : ''}`;
        build(value);
      } catch (error) { if (epoch === generation) { baselineControl.hidden = true; summary.textContent = 'All captured settings (unavailable)'; message.textContent = error.message; retry.hidden = false; } }
    }
    retry.addEventListener('click', () => { cache.delete(key); refresh(); });
    refresh();
    return root;
  }
  function clear() { generation++; cache.clear(); panels.clear(); }
  globalThis.AeroVariables = Object.freeze({featured, mount, clear, settingContext, displayContext, labelRows, comparisonRows, displayRows, matchesSetting});
})();
