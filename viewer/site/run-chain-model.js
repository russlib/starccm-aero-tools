/* Explicit lineage, artifact evidence and same-target replacement jobs. */
(() => {
  'use strict';
  const id = job => String(job?.id);
  const validId = value => /^[1-9][0-9]{0,17}$/.test(value || '');
  const owner = job => !Object.hasOwn(job || {}, 'fir_user') ? 'cfdops'
    : typeof job.fir_user === 'string' && /^[a-z][a-z0-9_-]{0,31}$/.test(job.fir_user) ? job.fir_user : 'Unknown';
  const confirmed = (parent, child) => owner(child) === owner(parent) && owner(parent) !== 'Unknown'
    || Array.isArray(parent?.confirmed_child_jobs) && parent.confirmed_child_jobs.includes(id(child));
  const scheduler = job => {
    if (!job || job.ownership_unverified) return 'unknown';
    const state = String(job.state || '').toUpperCase().split(/[ +]/)[0];
    if (/^CANCELLED|^CANCELED/.test(state)) return 'cancelled';
    if (['COMPLETED','COMPLETE','FINISHED'].includes(state)) return 'done';
    if (['RUNNING','COMPLETING','STAGE_OUT','RESIZING'].includes(state)) return 'running';
    if (['STOPPED','SUSPENDED'].includes(state)) return 'paused';
    if (['PREEMPTED','REQUEUED'].includes(state)) return 'interrupted';
    if (['PENDING','QUEUED','CONFIGURING','REQUEUE_HOLD'].includes(state)) return 'queued';
    if (['FAILED','CANCELLED','CANCELED','TIMEOUT','OUT_OF_MEMORY','NODE_FAIL','BOOT_FAIL','DEADLINE','REVOKED'].includes(state)) return 'failed';
    return 'unknown';
  };
  const vocabulary = Object.freeze({done:['Done','\u2713'],running:['Running','\u25d0'],queued:['Queued','\u231b'],failed:['Failed','\u2717'],
    paused:['Paused','\u2161'],interrupted:['Interrupted','\u21aa'],'not-started':['Not started','\u25cb'],
    'needs-upload':['Needs YouTube upload','\u2b06'],'needs-results':['Needs results saved','\u2691'],unknown:["Can't tell",'?'],checking:['Checking\u2026','\u21bb'],
    waiting:['Waiting for solve','\u21b3'],cancelled:['Cancelled','\u2014'],'not-counted':['Not counted','\u2014'],processing:['YouTube processing','\u25d4'],disabled:['YouTube copies are turned off','\u2014'],replaced:['Replaced','\u2014']});
  const format = status => `${(vocabulary[status] || vocabulary.unknown)[1]} ${(vocabulary[status] || vocabulary.unknown)[0]}`;
  const leafKind = row => row.kind === 'render' && row.settings?.mode === 'preview' ? 'preview' : row.kind;
  const numericId = row => validId(id(row)) ? BigInt(id(row)) : 0n;
  const newest = rows => rows.reduce((best,row) => !best || numericId(row) > numericId(best) ? row : best,null);
  const live = row => ['running','queued','paused','interrupted'].includes(scheduler(row));
  const started = row => Date.parse(row.allocation_started_at);
  const afterBoth = (later,earlier) => validId(id(later)) && validId(id(earlier)) &&
    numericId(later) > numericId(earlier) && Number.isFinite(started(later)) &&
    Number.isFinite(started(earlier)) && started(later) > started(earlier);
  function currentSuccessful(rows) {
    const finished = rows.filter(row => scheduler(row) === 'done'), candidate = newest(finished);
    return candidate && (finished.length === 1 || finished.every(other => candidate === other || afterBoth(candidate,other))) ? candidate : null;
  }
  // Feed arrays are immutable within an update. One indexed projection is shared
  // by cards, artifact requirements and the detail panel. Mutable test/caller
  // arrays get a fresh projection rather than stale memoized results.
  const projections = new WeakMap();
  const immutable = rows => Object.isFrozen(rows) ? rows : Object.freeze(rows.slice());
  function projection(jobs) {
    if (Object.isFrozen(jobs) && projections.has(jobs)) return projections.get(jobs);
    const byId = new Map(jobs.map(row => [id(row),row])), children = new Map(), declaredParents = new Map();
    const families = new Map(), rowFamilies = new Map(), solves = new Map(), keys = new Map(), views = new WeakMap(), replacementsByRows = new WeakMap(), requirementsByRoot = new Map();
    for (const row of jobs) {
      const parent = String(row.source_job);
      if (!children.has(parent)) children.set(parent,[]);
      if (parent !== id(row)) children.get(parent).push(row);
      for (const childId of new Set(row.confirmed_child_jobs || [])) if (typeof childId === 'string' && validId(childId)) {
        if (!declaredParents.has(childId)) declaredParents.set(childId,[]);
        declaredParents.get(childId).push(row);
      }
    }
    function solveFor(job) {
      if (solves.has(job)) return solves.get(job);
      const path = [], seen = new Set();let row = job, solve = null;
      while (row && !seen.has(row)) {
        if (solves.has(row)) {solve = solves.get(row);break;}
        if (['solve','mesh+solve','resume'].includes(row.kind)) {solve = row;break;}
        path.push(row);seen.add(row);row = byId.get(String(row.source_job));
      }
      for (const item of path) solves.set(item,solve);
      return solve;
    }
    function backlinksTo(row,ancestor) {
      const visited = new Set();
      while (row && !visited.has(row)) {
        if (row === ancestor) return true;
        visited.add(row);row = byId.get(String(row.source_job));
      }
      return false;
    }
    function family(job) {
      job = byId.get(id(job)) || job;
      if (rowFamilies.has(job)) return rowFamilies.get(job);
      const seen = new Set();let root = job;
      while (root && !seen.has(root)) {
        const linked = byId.get(String(root.source_job));
        // An unconfirmed descendant cannot adopt its source through a broken
        // forward declaration. Validate declarations only in the visited family.
        const parent = linked && confirmed(linked,root) ? linked : (declaredParents.get(id(root)) || [])
          .filter(row => !backlinksTo(row,root))
          .reduce((best,row) => !best || numericId(row) < numericId(best) ? row : best,null);
        if (!parent) break;
        seen.add(root);root = parent;
      }
      if (families.has(root)) return families.get(root);
      const rows = [], claims = [], visited = new Set(), broken = new Map();
      function validate(parent,childId,child) {
        if (!child || String(child.source_job) !== id(parent)) broken.set(`${id(parent)}:${childId}`,{parent,childId,child});
      }
      function visit(parent) {
        if (visited.has(parent)) return;
        visited.add(parent);rows.push(parent);
        for (const child of children.get(id(parent)) || []) {
          if (confirmed(parent,child)) visit(child);else claims.push({parent,child});
        }
        for (const childId of new Set(parent.confirmed_child_jobs || [])) if (typeof childId === 'string' && validId(childId)) {
          const child = byId.get(childId);validate(parent,childId,child);
          if (child) visit(child);
        }
      }
      visit(root);
      const result = {root,rows:Object.freeze(rows),claims,brokenChildren:[...broken.values()],related:rows.length > 1 || claims.length > 0 || broken.size > 0 || validId(root?.source_job)};
      // A disputed forward declaration must not overwrite another root's family.
      families.set(root,result);
      if (!broken.size && rows.every(row => (declaredParents.get(id(row)) || []).every(parent => String(row.source_job) === id(parent))))
        for (const row of rows) rowFamilies.set(row,result);
      return result;
    }
    function viewKey(row) {
      if (keys.has(row)) return keys.get(row);
      let key = null;
      if (leafKind(row) === 'encode') {
        const parent = byId.get(String(row.source_job));
        if (parent && ['render','preview'].includes(leafKind(parent)) && confirmed(parent,row)) key = viewKey(parent) || `job:${id(parent)}`;
      }
      const solve = solveFor(row);
      key ||= row.run_name && solve ? JSON.stringify([id(solve),row.run_name]) : null;
      keys.set(row,key);return key;
    }
    function viewGroups(rows) {
      if (views.has(rows)) return views.get(rows);
      const groups = new Map();
      for (const row of rows) if (['preview','render','encode'].includes(leafKind(row))) {
        const key = viewKey(row) || `job:${id(row)}`;
        if (!groups.has(key)) groups.set(key,[]);
        groups.get(key).push(row);
      }
      const result = [...groups.values()].map(Object.freeze);views.set(rows,result);return result;
    }
    function replacements(rows) {
      if (replacementsByRows.has(rows)) return replacementsByRows.get(rows);
      const result = new Map(), extracts = new Map();
      for (const row of rows) if (leafKind(row) === 'extract') {
        const solve = solveFor(row);
        if (!solve) continue;
        if (!extracts.has(id(solve))) extracts.set(id(solve),[]);
        extracts.get(id(solve)).push(row);
      }
      for (const members of [...viewGroups(rows),...extracts.values()]) {
        const facts = groupFacts(members), running = members.some(live);
        for (const [kind,sameKind] of facts.byKind) {
          // An encode tied to an old render/preview must never replace a fresh
          // encode for the current render merely because it was allocated later.
          const candidates = kind === 'encode' && facts.currentRender ? sameKind.filter(row => facts.freshEncodes.has(row)) : sameKind;
          const winner = currentSuccessful(candidates), latestSuccess = newest(candidates.filter(row => scheduler(row) === 'done'));
          for (const row of sameKind) {
            if (!['done','failed'].includes(scheduler(row)) || kind !== 'extract' && !viewKey(row)) continue;
            if (kind !== 'extract' && scheduler(row) === 'failed' && latestSuccess && numericId(latestSuccess) > numericId(row)) {
              result.set(id(row),latestSuccess);continue;
            }
            const sameInput = kind !== 'encode' || facts.currentRender || String(row.source_job) === String(winner?.source_job);
            if (!running && winner && sameInput && afterBoth(winner,row)) result.set(id(row),winner);
          }
        }
      }
      replacementsByRows.set(rows,result);return result;
    }
    const result = {byId,children,solveFor,family,viewKey,viewGroups,replacements,requirementsByRoot};
    if (Object.isFrozen(jobs)) projections.set(jobs,result);
    return result;
  }
  const factsByGroup = new WeakMap();
  function groupFacts(members) {
    if (Object.isFrozen(members) && factsByGroup.has(members)) return factsByGroup.get(members);
    const byKind = new Map();
    for (const row of members) {const kind = leafKind(row);if (!byKind.has(kind)) byKind.set(kind,[]);byKind.get(kind).push(row);}
    const renders = byKind.get('render') || [], successfulRenders = renders.filter(row => scheduler(row) === 'done');
    const result = {byKind,successfulRenders,currentRender:currentSuccessful(successfulRenders)};
    result.freshEncodes = new Set((byKind.get('encode') || []).filter(row => freshEncode(row,result.currentRender,members,{})));
    if (Object.isFrozen(members)) factsByGroup.set(members,result);
    return result;
  }
  const family = (job,jobs = []) => projection(jobs).family(job);
  const solveFor = (job,jobs) => projection(jobs).solveFor(job);
  const viewGroups = (rows,jobs = rows) => projection(jobs).viewGroups(rows);
  const replacements = rows => projection(rows).replacements(rows);
  const replacementFor = (row,rows,replaced = replacements(rows)) => replaced.get(id(row)) || null;
  function publicationSources(job,encodes,jobs) {
    const sources = new Map([job,...encodes].map(row => [id(row),row])), byId = new Map(jobs.map(row => [id(row),row])), visited = new Set();
    let row = job;
    while (row && !visited.has(id(row))) {
      visited.add(id(row));sources.set(id(row),row);row = byId.get(String(row.source_job));
    }
    return [...sources.values()];
  }
  function requirements(job,jobs) {
    jobs = immutable(jobs);
    const index = projection(jobs), group = index.family(job);
    if (index.requirementsByRoot.has(group.root)) return index.requirementsByRoot.get(group.root);
    const wanted = new Map(), replaced = replacements(group.rows);
    const active = group.rows.filter(row => scheduler(row) !== 'cancelled' && !replacementFor(row,group.rows,replaced));
    const add = (kind,row) => {if (row && !row.ownership_unverified && !replaced.has(id(row)) && scheduler(row) !== 'cancelled') wanted.set(`${kind}:${id(row)}`,{kind,job:row});};
    for (const row of active) {
      if (leafKind(row) === 'preview' || row.kind === 'render' && scheduler(row) === 'failed') continue;
      if (['render','encode'].includes(leafKind(row))) {
        add('media',row);
        const encodes = active.filter(child => child.kind === 'encode' && String(child.source_job) === id(row));
        for (const source of publicationSources(row,encodes,jobs)) add('youtube',source);
      }
      if (row.kind === 'extract') add('engineering',solveFor(row,jobs));
    }
    if (group.related && active.some(row => row.kind === 'render' && scheduler(row) !== 'failed')) {add('media',group.root);add('youtube',group.root);}
    for (const row of active.filter(row => ['solve','mesh+solve','resume'].includes(row.kind))) add('engineering',row);
    const result = [...wanted.values()];index.requirementsByRoot.set(group.root,result);return result;
  }
  function verified(chains, job, type) {
    return chains.some(chain => chain.stages.some(stage => stage.job_id === id(job) && stage.stage === type &&
      stage.provenance !== 'unknown' && stage.parameters_sha256 && stage.input_sha256 && stage.output_sha256 &&
      (!stage.parents.length || stage.parents.every(parent => chain.links.some(link =>
        link.from === parent && link.to === stage.stage_id && link.status === 'hash-verified')))));
  }
  function verifiedLink(chains, parent, child) {
    return chains.some(chain => chain.links.some(link => link.status === 'hash-verified' &&
      chain.stages.some(stage => stage.stage_id === link.from && stage.job_id === id(parent)) &&
      chain.stages.some(stage => stage.stage_id === link.to && stage.job_id === id(child))));
  }
  const kinds = {mesh:'Mesh',solve:'Solve',resume:'Solve (resume)',extract:'Extract results',preview:'Preview',render:'Render',encode:'Encode video',preflight:'Preflight',audit:'Audit',other:'Other task',unknown:'Unknown task'};
  const order = {preflight:-1,mesh:0,solve:1,resume:1,'mesh+solve':1,extraction:2,extract:2,render:3,encode:4,publish:5};
  const hash = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  const readyClip = clip => /^[A-Za-z0-9_-]{11}$/.test(clip?.video_id || '') &&
    /^UC[A-Za-z0-9_-]{22}$/.test(clip?.channel_id || '') && clip.privacy === 'unlisted' &&
    clip.processing_status === 'succeeded' && clip.embeddable === true;
  const resource = (artifacts,row,kind) => {
    const data = artifacts[id(row)] || {};
    const error = data.errors?.includes(kind) === true;
    return {value:error ? undefined : data[kind],pending:data.pending?.includes(kind) === true,error};
  };
  function publication(media, manifests) {
    const hashes = media.filter(item => hash(item.value?.sha256)).map(item => item.value.sha256);
    const usable = manifests.filter(item => item.value?.enabled === true && Array.isArray(item.value.clips));
    if (hashes.length && usable.some(item => item.value.clips.some(clip => readyClip(clip) && hashes.includes(clip.source?.sha256)))) return 'done';
    if (media.some(item => item.pending && item.value === undefined) || manifests.some(item => item.pending && item.value === undefined)) return 'checking';
    if (manifests.length && manifests.every(item => item.value?.enabled === false)) return 'disabled';
    if (!hashes.length || !usable.length || manifests.some(item => item.error || !item.value || item.value.enabled !== true)) return 'unknown';
    const matched = usable.flatMap(item => item.value.clips).filter(clip => hashes.includes(clip.source?.sha256));
    if (matched.some(clip => ['failed','terminated'].includes(clip.processing_status))) return 'failed';
    if (matched.some(clip => ['uploaded','processing'].includes(clip.processing_status))) return 'processing';
    return 'needs-upload';
  }
  function aggregate(parts) {
    return ['failed','running','processing','paused','interrupted','queued','checking','unknown','disabled','needs-results','needs-upload','waiting','not-started']
      .find(status => parts.some(part => part.status === status)) || 'done';
  }
  function elapsedSeconds(value) {
    if (typeof value !== 'string') return null;
    const match = /^(?:(\d+)-)?(\d+):(\d{2})(?::(\d{2}))?$/.exec(value);
    if (!match || match[1] && !match[4]) return null;
    const days = Number(match[1] || 0), hours = match[4] ? Number(match[2]) : 0;
    const minutes = Number(match[4] ? match[3] : match[2]), seconds = Number(match[4] || match[3]);
    if (seconds >= 60 || match[4] && minutes >= 60 || match[1] && hours >= 24) return null;
    const total = days * 86400 + hours * 3600 + minutes * 60 + seconds;
    return Number.isSafeInteger(total) ? total : null;
  }
  function freshEncode(encode,render,rows,artifacts) {
    if (!render || artifacts[id(render)]?.overlapping_encodes?.includes(id(encode))) return false;
    const parent = projection(rows).byId.get(String(encode.source_job));
    if (parent && ['render','preview'].includes(leafKind(parent))) return id(parent) === id(render);
    const elapsed = elapsedSeconds(render.elapsed);
    return String(encode.source_job) === String(render.source_job) && elapsed !== null &&
      Number.isFinite(started(render)) && Number.isFinite(started(encode)) && started(encode) >= started(render) + elapsed * 1000;
  }
  // Completion has a deliberately narrower contract than the display projection.
  // Inspect original confirmed attempts, never replacement winners or hidden rows.
  // Locale-independent canonical names are used only to refuse certification.
  // Upper/lower folding also handles case expansions; visible names stay literal.
  // Only letters and digits count, so separator variants (mesh-x, mesh_x, mesh.x,
  // "mesh x") are the same view; a name with no letters or digits is unnamed.
  const normalizedView = value => typeof value === 'string' ? value.replace(/[хХ]/gu,'x').replace(/[٠-٩]/gu,char => String(char.charCodeAt(0)-0x660)).replace(/[۰-۹]/gu,char => String(char.charCodeAt(0)-0x6f0)).normalize('NFKC').toLowerCase().toUpperCase().toLowerCase().normalize('NFKC').replace(/[^\p{L}\p{N}]+/gu,'') : '';
  const completionShapes = new WeakMap();
  function completionShape(group,index) {
    if (completionShapes.has(group.rows)) return completionShapes.get(group.rows);
    const views = index.viewGroups(group.rows), solves = new Map(), repeats = new Map(), shown = new Map(), missing = new Set();
    const familyAttempts = new Map(), parentAttempts = new Map();
    function repeated(name,kind,rows) {
      if (rows.length < 2) return;
      const literal = String(name);
      name = normalizedView(name) || literal;
      if (!shown.has(name)) shown.set(name,literal);
      if (!repeats.has(name)) repeats.set(name,new Map());
      const types = repeats.get(name);
      if (!types.has(kind)) types.set(kind,new Set());
      for (const row of rows) types.get(kind).add(id(row));
    }
    function count(scope,row,name) {
      const kind = leafKind(row);
      if (!scope.has(kind)) scope.set(kind,new Map());
      const names = scope.get(kind);
      if (!names.has(name)) names.set(name,[]);
      names.get(name).push(row);
    }
    // Guard counts are family-wide and parent-kind independent. Display groups
    // may remain separate, but cannot disguise same-name attempts as new views.
    for (const row of group.rows) {
      const parent = index.byId.get(String(row.source_job));
      const kind = leafKind(row), nested = kind === 'encode' && parent && ['render','preview'].includes(leafKind(parent));
      const literalName = nested ? parent.run_name : row.run_name;
      const name = normalizedView(literalName);
      if (name && !shown.has(name)) shown.set(name,String(literalName));
      if (!name) {
        if (['render','preview'].includes(kind) || kind === 'encode' && !nested) missing.add(`unnamed view for ${kind} ${row.id}`);
        continue;
      }
      count(familyAttempts,row,name);
      if (!parentAttempts.has(String(row.source_job))) parentAttempts.set(String(row.source_job),new Map());
      count(parentAttempts.get(String(row.source_job)),row,name);
    }
    for (const scope of [familyAttempts,...parentAttempts.values()]) for (const [kind,names] of scope)
      for (const [name,rows] of names) repeated(name,kind,rows);
    for (const {parent,childId,child} of group.brokenChildren)
      missing.add(`confirmed child job ${childId} ${child ? `not linked to job ${parent.id}` : `not in current feed (parent ${parent.id})`}`);
    for (const row of group.rows) if (['solve','mesh+solve','resume'].includes(row.kind)) solves.set(id(row),{solve:row,extracts:[]});
    for (const row of group.rows.filter(row => row.kind === 'extract')) {
      const solve = index.solveFor(row);
      if (!solve) {missing.add('extract parent unavailable');continue;}
      if (!solves.has(id(solve))) solves.set(id(solve),{solve,extracts:[]});
      solves.get(id(solve)).extracts.push(row);
    }
    const video = views.map(members => {
      const renders = members.filter(row => leafKind(row) === 'render'), previews = members.filter(row => leafKind(row) === 'preview'), encodes = members.filter(row => leafKind(row) === 'encode');
      const name = members.find(row => row.run_name)?.run_name || `job ${members[0].id}`;
      repeated(name,'render',renders);repeated(name,'preview',previews);repeated(name,'encode',encodes);
      if (!renders.length) missing.add(`render lineage unavailable (${name})`);
      return {members,render:renders[0],encode:encodes[0]};
    });
    for (const {extracts} of solves.values()) repeated('extract','extract',extracts);
    const reasons = [];
    const namedAttempts = new Set(), repeatLabels = [];
    for (const [name,types] of repeats) {
      const labels = [];
      for (const [kind,ids] of types) {
        const unseen = [...ids].filter(value => !namedAttempts.has(value));
        if (!unseen.length) continue;
        const values = unseen.map(value => {
          namedAttempts.add(value);return `${value}${scheduler(index.byId.get(value)) === 'cancelled' ? ' (cancelled)' : ''}`;
        });
        labels.push(`${kind === 'mesh' ? 'mesh jobs' : `${kind}s`} ${values.join(', ')}`);
      }
      if (labels.length) repeatLabels.push(`${shown.get(name) || name}: ${labels.join('; ')}`);
    }
    if (repeatLabels.length) reasons.push(`re-runs present (${repeatLabels.join('; ')})`);
    for (const row of group.rows.filter(row => row.state !== 'COMPLETED' || scheduler(row) !== 'done')) {
      if (scheduler(row) === 'cancelled' && namedAttempts.has(id(row))) continue;
      reasons.push(`attempt ${row.id} ${['cancelled','failed','running','queued','paused','interrupted'].includes(scheduler(row)) ? scheduler(row) : 'status unavailable'}`);
    }
    if (group.rows.some(row => !validId(id(row)) || row.kind === 'unknown' || !Object.hasOwn(kinds,leafKind(row)) && row.kind !== 'mesh+solve')) missing.add('job identity or kind unavailable');
    if (validId(group.root.source_job)) {
      const parent = index.byId.get(String(group.root.source_job));
      if (!parent || group.rows.includes(parent)) missing.add('parent lineage unavailable or cyclic');
    }
    reasons.push(...missing);
    const result = {straightforward:reasons.length === 0,reasons,video,solves:[...solves.values()]};
    completionShapes.set(group.rows,result);return result;
  }
  function completionEvidence(shape,jobs,artifacts) {
    if (!shape.straightforward) return false;
    for (const {solve,extracts} of shape.solves) {
      const saved = resource(artifacts,solve,'engineering');
      if (!saved.value || saved.pending || saved.error || extracts.length === 1 && String(saved.value.extraction?.job_id) !== id(extracts[0])) return false;
    }
    for (const {members,render,encode} of shape.video) {
      if (encode && !freshEncode(encode,render,members,artifacts)) return false;
      const encoded = encode ? resource(artifacts,encode,'media') : null;
      // A null encode MP4 permits the operator's MP4-on-render shape. Missing or
      // failed metadata is not evidence that this output belongs to the render.
      const output = encoded && encoded.value !== null ? encoded : resource(artifacts,render,'media');
      if (output.pending || output.error || !hash(output.value?.sha256)) return false;
      const manifests = publicationSources(render,members.filter(row => leafKind(row) !== 'preview'),jobs).map(row => resource(artifacts,row,'youtube'));
      if (publication([output],manifests) !== 'done') return false;
    }
    return true;
  }
  // Observations are explicit inputs to the pure projection, scoped to the app
  // session. A queued encode has not started and is not an overlap observation.
  function createObservations() {
    const pairs = new Map();
    const identity = row => `${id(row)}:${owner(row)}`;
    return Object.freeze({
      observe(jobs) {
        jobs = immutable(jobs);
        const visited = new Set();
        for (const job of jobs) {
          const group = family(job,jobs);
          if (visited.has(id(group.root))) continue;
          visited.add(id(group.root));
          for (const members of viewGroups(group.rows,group.rows))
            for (const render of members.filter(row => leafKind(row) === 'render' && live(row)))
              for (const encode of members.filter(row => leafKind(row) === 'encode' && ['done','running','paused','interrupted','failed'].includes(scheduler(row)))) {
                const key = `${identity(render)}/${identity(encode)}`;
                pairs.set(key,{render:identity(render),encode:identity(encode),renderId:id(render),encodeId:id(encode)});
              }
        }
        // A temporary feed gap or artifact reset must not erase an overlap.
        // Discard it only when the same numeric ID belongs to a new owner.
        const present = new Map(jobs.map(row => [id(row),identity(row)]));
        for (const [key,pair] of pairs) if (present.has(pair.renderId) && present.get(pair.renderId) !== pair.render || present.has(pair.encodeId) && present.get(pair.encodeId) !== pair.encode) pairs.delete(key);
      },
      data(jobs) {
        const result = {};
        const present = jobs && new Set(jobs.map(identity));
        for (const pair of pairs.values()) if (!present || present.has(pair.render) && present.has(pair.encode))
          (result[pair.renderId] ||= {overlapping_encodes:[]}).overlapping_encodes.push(pair.encodeId);
        return result;
      },
      clear() {pairs.clear();}
    });
  }
  const unavailableMessage = 'Chain details unavailable \u2014 refresh to retry';
  function derive({job,jobs = [],chains = [],artifacts = {},monitorFor = () => null,chainSummariesStatus}) {
    const unavailable = chainSummariesStatus === 'unavailable';
    if (unavailable) chains = [];
    jobs = immutable(jobs);
    const index = projection(jobs), group = index.family(job), steps = [], replaced = replacements(group.rows);
    const kindOf = row => {
      if (row.kind !== 'unknown' && (Object.hasOwn(kinds,leafKind(row)) || row.kind === 'mesh+solve')) return leafKind(row);
      const monitor = monitorFor(id(row));
      return !row.ownership_unverified && monitor?.status === 'available' && ['mesh','solve'].includes(monitor.data?.kind) ? monitor.data.kind : 'unknown';
    };
    function add(row,type,label,status,reason,substeps = []) {
      const step = {key:`${type}:${row ? id(row) : label}`,job:row,type,label,status,reason,substeps,
        verified:row ? verified(chains,row,type) : false};
      steps.push(step); return step;
    }
    for (const {parent,childId,child} of group.brokenChildren) {
      const step = add(null,'confirmed-child',`Confirmed child job ${childId} ${child ? 'not linked' : 'not in current feed'}`,'unknown',
        `Job ${parent.id} confirms this child, but its source_job backlink is unavailable or inconsistent.`);
      step.key = `confirmed-child:${parent.id}:${childId}`;
    }
    const allVideoGroups = viewGroups(group.rows,group.rows), renderedGroups = new Set(), memberGroups = new Map(), viewAnchors = new Map();
    for (const allMembers of allVideoGroups) {
      const members = Object.freeze(allMembers.filter(row => scheduler(row) !== 'cancelled' && !replaced.has(id(row))));
      if (!members.length) {
        const name = allMembers[0].run_name || `job ${allMembers[0].id}`;
        const step = add(null,'render',`Render \u00b7 ${name}`,'not-started','All recorded attempts were cancelled.');
        for (const row of allMembers) viewAnchors.set(id(row),step.key);
      }
      for (const row of members) memberGroups.set(row,{members,allMembers});
    }
    for (const row of group.rows) {
      const kind = kindOf(row), state = scheduler(row), name = row.run_name || row.display_name || '';
      const replacement = replacementFor(row,group.rows,replaced);
      if (state === 'cancelled') {
        const step = add(row,kind === 'extract' ? 'extraction' : kind,`${kinds[kind] || 'Task'}${name ? ` \u00b7 ${name}` : ''}`,'cancelled','');
        step.excluded = true;step.stateLabel = `Cancelled (job ${row.id})`;continue;
      }
      if (replacement) {
        const step = add(row,kind === 'extract' ? 'extraction' : kind,`${kinds[kind] || 'Task'}${name ? ` \u00b7 ${name}` : ''}`,'replaced','');
        step.excluded = true;step.replacedBy = replacement.id;
        if (kind === 'extract' && String(resource(artifacts,solveFor(row,group.rows),'engineering').value?.extraction?.job_id) === id(row)) step.stateLabel = 'Results saved (earlier extract)';
        continue;
      }
      if (kind === 'mesh+solve') {
        const data = monitorFor(id(row))?.data;
        const meshDone = state === 'done' || data?.mesh?.stage === 'completed' || data?.kind !== 'mesh' && data?.iteration > 0;
        if (!meshDone && ['running','failed','paused','interrupted'].includes(state)) {
          const step = add(row,'mesh+solve','Mesh + solve',state,'The allocation state does not establish which phase was reached.');
          step.phaseUnknown = true;step.stateLabel = `${state[0].toUpperCase() + state.slice(1)} (phase unknown)`;
        } else {
          add(row,'mesh','Mesh',meshDone ? 'done' : state,'Combined job scheduler state; mesh completion requires evidence.');
          add(row,'solve','Solve',state,'Combined job scheduler state; solve phase requires completed mesh evidence.');
        }
      } else if (kind === 'extract') {
        const solve = solveFor(row,jobs), snapshot = resource(artifacts,solve,'engineering');
        const saved = snapshot.value && String(snapshot.value.extraction?.job_id) === id(row);
        const parts = [{label:'job finished',status:state}, {label:'results saved',status:live(solve) ? 'waiting' : saved ? 'done' : snapshot.pending ? 'checking' : snapshot.error || !solve || snapshot.value === undefined ? 'unknown' : 'needs-results'}];
        const step = add(row,'extraction',`Extract results${name ? ` \u00b7 ${name}` : ''}`,aggregate(parts),
          `Results must be saved under solve ${solve?.id || '(unknown)'} and name extract job ${row.id} in extraction.job_id.`,parts);
        step.checking = snapshot.pending;step.solveId = solve?.id;
        if (saved && group.rows.some(other => other.kind === 'extract' && solveFor(other,group.rows)?.id === solve?.id && scheduler(other) === 'done' && afterBoth(other,row))) step.stateLabel = 'Results saved (earlier extract)';
        const successes = group.rows.filter(other => other.kind === 'extract' && solveFor(other,group.rows)?.id === solve?.id && scheduler(other) === 'done');
        if (state === 'done' && successes.length > 1 && !currentSuccessful(successes)) {step.status = 'unknown';step.stateLabel = "Can't tell which extract is current";}
      } else if (['preview','render','encode'].includes(kind)) {
        const {members,allMembers} = memberGroups.get(row);
        if (renderedGroups.has(members)) continue;
        renderedGroups.add(members);
        const renders = members.filter(item => leafKind(item) === 'render'), encodes = members.filter(item => leafKind(item) === 'encode'), previews = members.filter(item => leafKind(item) === 'preview');
        const renderGroup = allMembers.some(item => leafKind(item) !== 'encode');
        const representative = newest(renders) || newest(members);
        const facts = groupFacts(allMembers), allRenders = facts.successfulRenders;
        const finishedRender = facts.currentRender;
        const ambiguousRender = allRenders.length > 1 && !finishedRender;
        const freshEncodes = encodes.filter(item => facts.freshEncodes.has(item) && !artifacts[id(finishedRender)]?.overlapping_encodes?.includes(id(item)));
        const finishedEncodes = freshEncodes.filter(item => scheduler(item) === 'done');
        const currentEncode = currentSuccessful(finishedEncodes);
        const ambiguousEncode = finishedEncodes.length > 1 && !currentEncode;
        const producers = ambiguousRender || ambiguousEncode ? [] : currentEncode ? [currentEncode,...(finishedRender ? [finishedRender] : [])] : finishedRender ? [finishedRender] : !renderGroup ? [currentSuccessful(encodes)].filter(Boolean) : [];
        const outputs = producers.map(output => resource(artifacts,output,'media'));
        const current = producers.find(item => resource(artifacts,item,'media').value !== null);
        const currentOutput = current ? [resource(artifacts,current,'media')] : [];
        const manifestJobs = publicationSources(representative,members.filter(item => leafKind(item) !== 'preview'),jobs).filter(item => leafKind(item) !== 'preview' && !replaced.has(id(item)));
        const manifests = manifestJobs.map(item => resource(artifacts,item,'youtube'));
        const encodeStates = encodes.filter(item => freshEncodes.includes(item) || live(item)).map(item => ({status:scheduler(item)}));
        const encodeUnfinished = encodeStates.some(part => part.status !== 'done');
        const encodedEvidence = outputs.some(item => hash(item.value?.sha256)) || finishedEncodes.length > 0 && !ambiguousEncode;
        const unverifiedEncodes = renderGroup ? encodes.filter(item => scheduler(item) === 'done' && !freshEncodes.includes(item)) : [];
        const clearlyEarlier = item => {
          const parent = index.byId.get(String(item.source_job));
          return parent && ['render','preview'].includes(leafKind(parent)) && id(parent) !== id(finishedRender) ||
            finishedRender && Number.isFinite(started(item)) && Number.isFinite(started(finishedRender)) && started(item) < started(finishedRender);
        };
        const videoUnknown = unverifiedEncodes.some(item => !clearlyEarlier(item)) && !outputs.some(item => item.pending);
        const encoded = videoUnknown ? 'unknown' : ambiguousRender || ambiguousEncode ? 'unknown' : encodeUnfinished ? aggregate(encodeStates) : encodedEvidence ? 'done' : outputs.some(item => item.pending) ? 'checking' :
          outputs.some(item => item.error || item.value === undefined) ? 'unknown' : 'not-started';
        const noOutput = !current && ![...outputs,...manifests].some(item => item.error);
        const onYoutube = videoUnknown || ambiguousRender || ambiguousEncode ? 'unknown' : noOutput ? 'not-started' : publication(currentOutput,manifests);
        const rendered = ambiguousRender ? 'unknown' : renders.length ? aggregate(renders.map(item => ({status:scheduler(item)}))) : 'not-started';
        const parts = renderGroup && rendered === 'failed' ? [{label:'rendered',status:rendered}] : renderGroup ? [{label:'rendered',status:rendered},{label:'encoded',status:encoded},
          {label:'on YouTube',status:onYoutube}] : [{label:'job finished',status:aggregate(encodes.map(item => ({status:scheduler(item)})))},
          {label:'on YouTube',status:onYoutube}];
        if (previews.length) parts.unshift({label:'preview',status:aggregate(previews.map(item => ({status:scheduler(item)})))});
        const type = renderGroup ? 'render' : 'encode', viewName = representative.run_name || representative.display_name || '';
        const step = add(representative,type,`${kinds[type]}${viewName ? ` \u00b7 ${viewName}` : ''}`,aggregate(parts),
          'Publication requires a ready clip whose source SHA-256 matches a current render/encode MP4. Names and old clips are not evidence.',parts);
        for (const item of allMembers) viewAnchors.set(id(item),step.key);
        step.members = members;step.encodes = encodes;
        const activeWork = members.filter(live);
        const memberStates = members.map(item => ({status:scheduler(item)}));
        if (activeWork.length) step.status = aggregate(activeWork.map(item => ({status:scheduler(item)})));
        else if (memberStates.some(part => part.status !== 'done')) step.status = aggregate([...parts,...memberStates]);
        if (ambiguousRender) {
          const missing = allRenders.filter(item => !Number.isFinite(started(item)));
          const times = new Set(allRenders.map(started));
          const why = missing.length ? `start time missing for ${missing.map(id).join(', ')}` : times.size < allRenders.length ? `renders ${allRenders.map(id).join(' and ')} started at the same time` : `job IDs and start times disagree for renders ${allRenders.map(id).join(', ')}`;
          step.currentRenderUnknown = true;step.ambiguity = `Can't tell which render is current for ${viewName || 'this view'}: ${why}. Competing jobs: ${allRenders.map(id).join(', ')}. Re-render so one is clearly newest.`;
          if (missing.length) {step.timingUnavailable = missing.map(id);step.ambiguity = 'Scheduler timing unavailable \u2014 check on Fir';}
          if (!activeWork.length && step.status !== 'failed') {step.status = 'unknown';}
        }
        if (videoUnknown && !ambiguousRender) {
          const reasons = unverifiedEncodes.map(item => {
            const parent = index.byId.get(String(item.source_job));
            if (parent && ['render','preview'].includes(leafKind(parent)) && id(parent) !== id(finishedRender))
              return `encode ${item.id} names ${leafKind(parent) === 'preview' ? 'preview' : 'earlier render'} ${parent.id}`;
            if (artifacts[id(finishedRender)]?.overlapping_encodes?.includes(id(item))) return `encode ${item.id} was observed while render ${finishedRender.id} was running`;
            if (!Number.isFinite(started(item))) return `start time missing for encode ${item.id}`;
            if (!finishedRender || !Number.isFinite(started(finishedRender))) return `render start time unavailable`;
            if (elapsedSeconds(finishedRender.elapsed) === null) return `elapsed duration missing for render ${finishedRender.id}`;
            return `encode ${item.id} began before render ${finishedRender.id} finished`;
          });
          step.videoUnknown = true;step.ambiguity = `Can't tell which render ${viewName || 'this view'}'s video came from \u2014 re-encode after the latest render. ${reasons.join('; ')}.`;
          if (finishedRender && (!Number.isFinite(started(finishedRender)) || elapsedSeconds(finishedRender.elapsed) === null || unverifiedEncodes.some(item => !Number.isFinite(started(item))))) {
            step.timingUnavailable = [id(finishedRender)];step.ambiguity = 'Scheduler timing unavailable \u2014 check on Fir';
          }
        }
        step.needsEncoding = renderGroup && !ambiguousRender && rendered === 'done' && encoded === 'not-started';
        step.earlierEncodes = encodes.filter(item => !freshEncodes.includes(item) && scheduler(item) === 'done').map(item => {
          const parent = index.byId.get(String(item.source_job)), nested = parent && ['render','preview'].includes(leafKind(parent));
          const preview = nested && leafKind(parent) === 'preview';
          return {id:id(item),renderId:nested ? id(parent) : null,preview:!!preview,
            label:nested ? `Encode of ${preview ? 'preview' : 'earlier render'} (job ${parent.id}) \u2014 not counted` : clearlyEarlier(item) ? `Encode of earlier render (job ${item.id}) \u2014 not counted` : `Encode input unverified (job ${item.id}) \u2014 not counted`};
        });
        // A view folds one job of each kind. Unreplaced extra attempts remain
        // individual counted rows; a group cannot silently swallow their work.
        step.extraAttemptIds = [];
        for (const kindMembers of [renders,previews,encodes]) {
          const primary = kindMembers.includes(representative) ? representative : kindMembers === encodes && currentEncode ? currentEncode : currentSuccessful(kindMembers) || newest(kindMembers);
          for (const attempt of kindMembers.filter(item => item !== primary)) {
            const kind = leafKind(attempt), extra = add(attempt,kind,`${kinds[kind]} attempt${attempt.run_name ? ` \u00b7 ${attempt.run_name}` : ''}`,scheduler(attempt),'Scheduler state for an unreplaced attempt.');
            extra.anchor = step.key;extra.type = 'attempt';step.extraAttemptIds.push(id(attempt));
            const earlier = step.earlierEncodes.find(item => item.id === id(attempt));
            extra.encodeNote = earlier?.label;
            if (earlier) {extra.status = 'not-counted';extra.excluded = true;}
          }
        }
        step.verified = members.some(item => verified(chains,item,leafKind(item)));
        step.checking = rendered !== 'failed' && [...outputs,...manifests].some(item => item.pending);
      } else add(row,kind,kinds[kind] || 'Unknown task',state,'Latest scheduler state; task completion is independent of provenance.');
    }
    // An absent extraction is still incomplete; a saved solve snapshot can prove
    // the saved-results step without inventing an extract job or its scheduler state.
    {
      for (const solve of group.rows.filter(row => ['solve','mesh+solve','resume'].includes(kindOf(row)))) {
        if (group.rows.length === 1 && scheduler(solve) !== 'done' && !(scheduler(solve) === 'failed' && resource(artifacts,solve,'engineering').value)) continue;
        // A failed solve already blocks completion; asking for its results is noise.
        if (scheduler(solve) === 'failed' && !resource(artifacts,solve,'engineering').value) continue;
        if (group.rows.some(row => kindOf(row) === 'extract' && scheduler(row) !== 'cancelled' && solveFor(row,jobs)?.id === solve.id && !replaced.has(id(row)))) continue;
        const saved = resource(artifacts,solve,'engineering');
        const step = add(null,'extraction',group.rows.length === 1 ? 'Extract results' : `Extract results for job ${solve.id}`,live(solve) ? 'waiting' : saved.value ? 'done' : saved.pending ? 'checking' : saved.error || saved.value === undefined ? 'unknown' : 'needs-results',
          'Saved engineering snapshot under the solve ID; no applicable extraction job is recorded in the current feed.');
        if (step.status === 'needs-results') step.stateLabel = 'Results not saved yet';
        step.checking = saved.pending;step.solveId = solve.id;
      }
    }
    for (const solveId of new Set(steps.map(step => step.solveId).filter(Boolean))) {
      const named = resource(artifacts,{id:solveId},'engineering').value?.extraction?.job_id;
      if (validId(String(named)) && !jobs.some(row => id(row) === String(named))) {
        const step = steps.find(step => step.solveId === solveId && !step.excluded);
        if (step) step.savedSourceNote = `Results saved from job ${named} (not in current feed)`;
      }
    }
    if (validId(group.root.source_job) && !jobs.some(row => id(row) === String(group.root.source_job)))
      add(null,'parent',`Parent job ${group.root.source_job}`,'unknown','Parent is not in the current feed.');
    if (group.rows.some(row => !validId(id(row)))) add(null,'identity','Job identity unavailable','unknown','A required job has no valid scheduler identity.');
    steps.sort((a,b) => (order[a.type] ?? 6) - (order[b.type] ?? 6));
    // Historical leaf attempts sit beside the row containing the replacing job.
    for (const step of steps.filter(step => step.replacedBy)) {
      const target = steps.find(item => !item.excluded && (id(item.job) === String(step.replacedBy) || item.members?.some(row => id(row) === String(step.replacedBy))));
      if (target) {steps.splice(steps.indexOf(step),1);steps.splice(steps.indexOf(target),0,step);}
    }
    for (const step of steps.filter(step => step.status === 'cancelled')) {
      const target = steps.find(item => item.key === viewAnchors.get(id(step.job)));
      if (target && target !== step) {steps.splice(steps.indexOf(step),1);steps.splice(steps.indexOf(target),0,step);}
    }
    for (const step of steps.filter(step => step.anchor)) {const anchor = steps.find(item => item.key === step.anchor);steps.splice(steps.indexOf(step),1);steps.splice(steps.indexOf(anchor)+1,0,step);}
    const counted = steps.filter(step => !step.excluded);
    const done = counted.filter(step => step.status === 'done').length, checking = counted.some(step => step.checking || step.status === 'checking' || step.substeps.some(part => part.status === 'checking'));
    const shape = completionShape(group,index);
    const complete = !unavailable && done === counted.length && completionEvidence(shape,jobs,artifacts) && !checking;
    const messages = unavailable ? [unavailableMessage] : [], reported = new Set();
    const report = (step,message) => {messages.push(message);reported.add(step);};
    for (const step of counted.filter(step => ['failed','running','processing','paused','interrupted','queued'].includes(step.status)))
      report(step,`${step.label} ${step.status === 'processing' ? 'YouTube processing' : step.status}${step.phaseUnknown ? ' (phase unknown)' : ''}`);
    {
      const timing = counted.filter(step => step.timingUnavailable?.length && !reported.has(step));
      const renderIds = new Set(timing.flatMap(step => step.timingUnavailable));
      if (renderIds.size) messages.push(`Scheduler timing unavailable for ${renderIds.size} ${renderIds.size === 1 ? 'render' : 'renders'} \u2014 check on Fir`);
      for (const step of timing) reported.add(step);
      for (const step of counted.filter(step => step.ambiguity && !reported.has(step))) report(step,`${step.label}: ${step.ambiguity}`);
      for (const step of counted.filter(step => step.needsEncoding && !reported.has(step))) report(step,`${step.label} needs encoding`);
      const upload = counted.filter(step => !reported.has(step) && step.substeps.some(part => part.label === 'on YouTube' && part.status === 'needs-upload'));
      if (upload.length) messages.push(`${upload.length} ${upload.length === 1 ? 'video needs' : 'videos need'} YouTube upload (${upload.map(step => step.job?.run_name || step.label).join(', ')})`);
      for (const step of upload) reported.add(step);
      const unknownYoutube = counted.filter(step => !reported.has(step) && step.substeps.some(part => part.label === 'on YouTube' && part.status === 'unknown') && !step.currentRenderUnknown && !step.videoUnknown);
      if (unknownYoutube.length) messages.push(`Can't tell YouTube status for ${unknownYoutube.length} ${unknownYoutube.length === 1 ? 'video' : 'videos'}`);
      for (const step of unknownYoutube) reported.add(step);
      const disabled = counted.filter(step => !reported.has(step) && step.substeps.some(part => part.status === 'disabled'));
      if (disabled.length) messages.push('YouTube copies are turned off');
      for (const step of disabled) reported.add(step);
      const needsResults = counted.filter(step => step.status === 'needs-results');
      if (needsResults.length) messages.push(`${needsResults.length} ${needsResults.length === 1 ? 'extraction needs' : 'extractions need'} results saved`);
      const unknown = counted.filter(step => step.status === 'unknown' && !reported.has(step)).length;
      if (unknown) messages.push(`Can't tell status for ${unknown} ${unknown === 1 ? 'step' : 'steps'}`);
      messages.push(`${done} of ${counted.length} done${complete ? ' \u00b7 Complete' : ''}`);
      if (!unavailable && !complete && !checking && counted.every(step => ['done','unknown'].includes(step.status)))
        messages.push(`completion not determined: ${shape.straightforward ? 'evidence unavailable' : shape.reasons.join('; ')}`);
      if (checking) messages.push('checking\u2026');
    }
    return {...group,steps,total:counted.length,done,checking,complete,straightforward:shape.straightforward,unknown:steps.filter(step => step.status === 'unknown').length,summary:messages.join(' \u00b7 ')};
  }
  globalThis.AeroRunChain = Object.freeze({owner,confirmed,scheduler,family,replacements,replacementFor,solveFor,viewGroups,currentSuccessful,createObservations,elapsedSeconds,requirements,verified,verifiedLink,publication,derive,vocabulary,format,unavailableMessage});
})();
