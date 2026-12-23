/* Feed lineage with optional committed provenance evidence. */
(() => {
  'use strict';
  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const labels = {'hash-verified':'Hash-verified', 'asserted-by-backfill':'Asserted by backfill', unknown:'Link not verified', broken:'Hash mismatch'};
  const stageTypes = ['mesh','solve','extraction','preview','render','encode','audit','publish'];
  const provenance = ['recorded','backfilled-from-docs','unknown'];
  const fields = (value, names) => value !== null && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === names.length && names.every(name => Object.hasOwn(value, name));
  const slug = (value, max) => typeof value === 'string' && value.length <= max && /^[a-z0-9][a-z0-9-]*$/.test(value);
  const hash = value => value === null || typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  const timestamp = value => value === null || typeof value === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{3})?Z$/.test(value) &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString() === (value.length === 20 ? `${value.slice(0,19)}.000Z` : value);
  function validateResponse(value) {
    const fail = () => { throw Error('Invalid run chains.'); };
    if (!fields(value, ['chains']) || !Array.isArray(value.chains) || value.chains.length > 1000) fail();
    const chainIds = new Set();
    for (const chain of value.chains) {
      if (!fields(chain, ['schema_version','chain_id','study_id','title','variant','stages','links']) || chain.schema_version !== 1 ||
          !slug(chain.chain_id,80) || chainIds.has(chain.chain_id) || chain.study_id !== null && !slug(chain.study_id,80) ||
          typeof chain.title !== 'string' || !chain.title.trim() || chain.title.length > 160 || /[\u0000-\u001f\u007f]/.test(chain.title) ||
          !fields(chain.variant, ['source_sha256']) || !hash(chain.variant.source_sha256) ||
          !Array.isArray(chain.stages) || !chain.stages.length || chain.stages.length > 128 || !Array.isArray(chain.links)) fail();
      chainIds.add(chain.chain_id);
      const stages = new Set(), expected = new Set();
      for (const stage of chain.stages) {
        if (!fields(stage, ['stage_id','stage','parents','job_id','parameters_sha256','input_sha256','output_sha256','output_name','started_at','finished_at','provenance']) ||
            !slug(stage.stage_id,40) || stages.has(stage.stage_id) || !stageTypes.includes(stage.stage) ||
            stage.job_id !== null && !(typeof stage.job_id === 'string' && /^[1-9][0-9]{0,17}$/.test(stage.job_id)) ||
            !provenance.includes(stage.provenance) || !hash(stage.parameters_sha256) || !hash(stage.input_sha256) || !hash(stage.output_sha256) ||
            stage.output_name !== null && !(typeof stage.output_name === 'string' && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(stage.output_name)) ||
            !timestamp(stage.started_at) || !timestamp(stage.finished_at) ||
            stage.started_at !== null && stage.finished_at !== null && Date.parse(stage.finished_at) < Date.parse(stage.started_at) ||
            !Array.isArray(stage.parents) || stage.parents.length > 16 || new Set(stage.parents).size !== stage.parents.length ||
            stage.parents.some(parent => !stages.has(parent))) fail();
        for (const parent of stage.parents) expected.add(`${parent}/${stage.stage_id}`);
        stages.add(stage.stage_id);
      }
      if (chain.links.length !== expected.size) fail();
      for (const link of chain.links) {
        if (!fields(link, ['from','to','status']) || typeof link.from !== 'string' || typeof link.to !== 'string' ||
            typeof link.status !== 'string' || !Object.hasOwn(labels,link.status) || !expected.delete(`${link.from}/${link.to}`)) fail();
      }
      if (expected.size) fail();
    }
    return value;
  }
  const model = globalThis.AeroRunChain, views = new WeakMap(), disclosures = new Map();
  let generation = 0;
  document.addEventListener('aero:signed-out',() => {generation++;disclosures.clear();});
  const currentView = view => view?.generation === generation && disclosures.get(view.jobId) === view.saved;
  document.addEventListener('aero:artifact-reset',() => {
    const focused = document.activeElement, section = focused?.closest?.('.chain-panel'), view = views.get(section);
    if (currentView(view)) view.saved.pendingFocus = focused.dataset.focusKey;
  });
  function viewFor(ctx) {
    const owner = model.owner(ctx.job), jobId = ctx.jobId;
    let saved = disclosures.get(jobId);
    if (!saved || saved.owner !== owner) saved = {owner,open:new Map()};
    disclosures.delete(jobId);disclosures.set(jobId,saved);
    if (disclosures.size > 50) disclosures.delete(disclosures.keys().next().value);
    return {jobId,owner,generation,saved};
  }
  function remember(section) {
    const view = views.get(section);
    if (!currentView(view)) return;
    for (const details of section.querySelectorAll('details[data-disclosure-id]')) view.saved.open.set(details.dataset.disclosureId,details.open);
  }
  function evidence(row,view,key,paragraphs,title) {
    if (!paragraphs.length) return;
    const details = node('details','chain-evidence');
    details.dataset.disclosureId = key;details.dataset.chainId = key;
    details.open = view.saved.open.get(key) === true;
    const summary = node('summary','',title);summary.dataset.focusKey = `evidence:${key}`;
    details.append(summary,...paragraphs);
    details.addEventListener('toggle',() => {if (details.isConnected && currentView(view)) view.saved.open.set(key,details.open);});
    row.append(details);
  }
  const context = (job,ctx) => ({...ctx,job:ctx.job || job,jobId:String(ctx.jobId ?? job.id),
    jobs:Array.isArray(ctx.jobs) ? ctx.jobs : [ctx.job || job],monitorFor:typeof ctx.monitorFor === 'function' ? ctx.monitorFor : () => undefined});
  const expired = entry => entry?.state === 'error' && Date.now() - entry.at >= 30000;
  const jobLabels = {mesh:'Mesh',solve:'Solve','mesh+solve':'Mesh + solve',resume:'Resume',render:'Render',extract:'Extract results',encode:'Encode video',preflight:'Preflight',audit:'Audit'};
  function jobReference(job,ctx,key,label) {
    if (String(job.id) === ctx.jobId) return node('span','chain-current',label || `Job ${job.id} (this job)`);
    const link = node('a','',label || (String(job.id) === String(ctx.job.source_job) ? `Source job ${job.id}` : `Job ${job.id}`));
    link.href = `/?job=${encodeURIComponent(job.id)}`;link.dataset.focusKey = `job:${job.id}`;
    return link;
  }
  const project = (entry,ctx) => model.derive({job:ctx.job,jobs:ctx.jobs,chains:entry?.value?.chains || [],artifacts:ctx.artifacts || {},monitorFor:ctx.monitorFor,chainSummariesStatus:ctx.chainSummariesStatus});
  function catalogRows(entry,ctx) {
    const rows = [];
    for (const chain of entry.value.chains) for (const stage of chain.stages) {
      const job = ctx.jobs.find(row => String(row.id) === stage.job_id);
      const status = ['render','encode','publish','extraction'].includes(stage.stage) ? 'unknown' : model.scheduler(job);
      rows.push({key:`catalog:${chain.chain_id}:${stage.stage_id}`,job,type:stage.stage,label:stage.stage_id,status,substeps:[],
        reason:'Catalog evidence does not establish current task or publication completion.',catalog:{chain,stage},verified:job ? model.verified([chain],job,stage.stage) : false});
    }
    return rows;
  }
  function rowFor(step,ctx,view,chains,linkedJobs) {
    const row = node('li',`chain-step chain-step-${step.status}`);row.dataset.stepKey = step.key;
    const heading = node('div','chain-stage-heading');
    heading.append(node('strong','',step.label),node('span','chain-step-state',step.stateLabel ? `${model.vocabulary[step.status]?.[1] || '?'} ${step.stateLabel}` : step.replacedBy ? `\u2014 Replaced by job ${step.replacedBy}` : model.format(step.status)));
    if (step.job && !linkedJobs.has(String(step.job.id))) {
      heading.append(jobReference(step.job,ctx,step.key));linkedJobs.add(String(step.job.id));
    }
    else if (step.catalog?.stage.job_id) heading.append(node('span','',`Job ${step.catalog.stage.job_id} \u00b7 Not in current feed`));
    if (step.verified || step.job && chains.some(chain => chain.links.some(link => link.status === 'hash-verified' && chain.stages.some(stage => stage.stage_id === link.to && stage.job_id === String(step.job.id)))))
      heading.append(node('span','chain-verified','verified'));
    // Ownership is shown only where a step belongs to another member.
    if (step.job && model.owner(step.job) !== model.owner(ctx.job)) heading.append(node('span','chain-owner',`Submitted by ${model.owner(step.job)}`));
    row.append(heading);
    if (step.substeps.length) {
      const parts = node('p','chain-status');
      for (const [index,part] of step.substeps.filter(part => part.status !== 'disabled' || step.status !== 'disabled').entries()) {
        if (index) parts.append(document.createTextNode(' \u00b7 '));
        const substep = node('span',`chain-substep chain-substep-${part.status}`);
        substep.append(node('span','chain-substep-label',part.label),document.createTextNode(`: ${model.format(part.status)}`));
        parts.append(substep);
      }
      row.append(parts);
    }
    if (step.members?.length) {
      const references = node('p','chain-members');
      for (const member of step.members || []) if (!linkedJobs.has(String(member.id)) && !step.extraAttemptIds?.includes(String(member.id))) {
        const reference = node('span','chain-member');
        const earlier = step.earlierEncodes?.find(item => item.id === String(member.id));
        const label = earlier ? earlier.label : member.settings?.mode === 'preview' ? 'Preview' : jobLabels[member.kind] || 'Preview';
        reference.append(node('span','chain-member-label',label),document.createTextNode(earlier ? ' ' : ` ${model.format(model.scheduler(member))} `),jobReference(member,ctx,step.key),document.createTextNode(` \u00b7 Submitted by ${model.owner(member)}`));
        references.append(reference);
        linkedJobs.add(String(member.id));
      }
      if (references.childNodes.length) row.append(references);
    }
    if (step.savedSourceNote) row.append(node('p','chain-note',step.savedSourceNote));
    if (step.encodeNote) row.append(node('p','chain-note',step.encodeNote));
    const paragraphs = [];
    const records = step.catalog ? [step.catalog] : chains.flatMap(chain => chain.stages.filter(stage => stage.job_id === String(step.job?.id) && stage.stage === step.type).map(stage => ({chain,stage})));
    if (step.reason && (records.length || step.type === 'extraction' || step.status === 'unknown' && ['mesh','solve'].includes(step.type))) paragraphs.push(node('p','chain-note',step.reason));
    for (const {chain,stage} of records) {
      paragraphs.push(node('p','chain-note',chain.title));
      paragraphs.push(node('p','chain-provenance',`Provenance: ${stage.provenance === 'recorded' ? 'Recorded' : stage.provenance === 'backfilled-from-docs' ? 'Backfilled from documents' : 'Unknown'}`));
      for (const edge of chain.links.filter(link => link.to === stage.stage_id)) paragraphs.push(node('p',`chain-link chain-link-${edge.status}`,`${edge.from} \u2192 ${edge.to}: ${labels[edge.status]}`));
    }
    evidence(row,view,step.key,paragraphs,records.length ? `${step.label} provenance` : step.type === 'extraction' ? 'Saved results source' : `${step.label} phase evidence`);
    return row;
  }
  function panel(entry,ctx,result) {
    const section = node('section','chain-panel');section.setAttribute('aria-label','Run chain');
    const previous = entry.node, focused = previous?.contains(document.activeElement) ? document.activeElement : null;
    if (previous) remember(previous);
    const view = viewFor(ctx);views.set(section,view);entry.node = section;
    const focusKey = focused?.dataset.focusKey || view.saved.pendingFocus;
    view.saved.pendingFocus = null;
    section.append(node('h3','','Run chain'));
    const unavailable = ctx.chainSummariesStatus === 'unavailable';
    const catalogOnly = !unavailable && !result.related && entry.state === 'ready' && entry.value.chains.length;
    const steps = catalogOnly ? catalogRows(entry,ctx) : result.steps;
    const summary = catalogOnly ? `${steps.filter(step => step.status === 'done').length} of ${steps.length} done \u00b7 Can't tell status for stages without current evidence` : result.summary;
    section.append(node('p','chain-completion',summary));
    const counted = steps.filter(step => !step.excluded), done = counted.filter(step => step.status === 'done').length;
    if (counted.length > 1) {
      const bar = node('progress','chain-progress');bar.max = counted.length;bar.value = done;
      bar.setAttribute('aria-label',`Run chain progress · ${done} of ${counted.length} steps done`);
      section.append(bar);
    }
    if (ctx.job.source_job) {
      const parent = ctx.jobs.find(job => String(job.id) === String(ctx.job.source_job));
      const note = node('p','chain-note chain-parent');
      if (parent) {
        if (!steps.some(step => String(step.job?.id) === String(parent.id))) note.append(jobReference(parent,ctx,'parent',`Source job ${parent.id}`));
        else note.append(document.createTextNode(`Source job ${parent.id}`));
        const siblings = ctx.jobs.filter(job => String(job.source_job) === String(parent.id) && String(job.id) !== ctx.jobId && model.confirmed(parent,job)).length;
        note.append(document.createTextNode(` \u00b7 ${model.confirmed(parent,ctx.job) ? '' : "This page shows this job's work. "}${siblings} other ${siblings === 1 ? 'job uses' : 'jobs use'} the same source`));
      } else note.append(document.createTextNode(`Job ${ctx.job.source_job} \u00b7 not in current feed`));
      section.append(note);
    }
    if (result.related || entry.state === 'ready') {
      const list = node('ol','chain-steps');list.setAttribute('aria-label','Run steps');
      const linkedJobs = new Set();
      for (const step of steps) list.append(rowFor(step,ctx,view,unavailable ? [] : entry.value?.chains || [],linkedJobs));
      section.append(list);
      if (result.claims.length) {
        const title = "Other members' jobs using this run (not counted toward completion)";
        section.append(node('h4','',title));
        const claims = node('ul','chain-claims');claims.setAttribute('aria-label',title);
        for (const {child} of result.claims) {
          const row = node('li');
          row.append(node('strong','',`${jobLabels[child.kind] || 'Task'}${child.run_name ? ` \u00b7 ${child.run_name}` : ''}`),
            document.createTextNode(` \u00b7 ${model.format(model.scheduler(child))} \u00b7 Submitted by ${model.owner(child)} \u00b7 `),jobReference(child,ctx,`claim:${child.id}`));
          claims.append(row);
        }
        section.append(claims);
      }
    }
    if (!unavailable) {
      if (entry.state !== 'ready') section.append(node('p','chain-note',entry.state === 'error' ? "Run chains couldn't be loaded. The dashboard will try again on its next refresh." : 'Loading run chain\u2026'));
      else if (!result.related && !catalogOnly) section.append(node('p','chain-note','No run chain is recorded for this job.'));
      else if (!entry.value.chains.length) section.append(node('p','chain-note','No verified provenance catalog entry for this chain.'));
    }
    if (focusKey) queueMicrotask(() => {
      if (!section.isConnected || document.activeElement !== document.body && document.activeElement !== focused) return;
      [...section.querySelectorAll('[data-focus-key]')].find(control => control.dataset.focusKey === focusKey)?.focus({preventScroll:true});
    });
    return section;
  }
  globalThis.AeroSlots?.register('chain',{
    dispose:remember,
    key(job,base) {
      const ctx = context(job,base), entry = ctx.cache.get(ctx.jobId), result = project(entry,ctx);
      const visible = result.steps.map(step => [step.key,step.label,step.status,step.stateLabel,step.substeps,step.replacedBy,step.savedSourceNote,step.ambiguity,step.encodeNote,step.earlierRenderId,step.earlierEncodes,step.extraAttemptIds,step.job?.id,model.owner(step.job),step.members?.map(row => [row.id,model.owner(row),model.scheduler(row),row.settings?.mode])]);
      const catalogStates = (entry?.value?.chains || []).flatMap(chain => chain.stages.map(stage => {
        const job = ctx.jobs.find(job => String(job.id) === stage.job_id);return [stage.stage_id,model.scheduler(job),!!job,model.owner(job)];
      }));
      const parent = ctx.jobs.find(row => String(row.id) === String(ctx.job.source_job));
      const parentContext = [ctx.job.source_job,model.owner(parent),!!parent && model.confirmed(parent,ctx.job),
        parent ? ctx.jobs.filter(row => String(row.source_job) === String(parent.id) && String(row.id) !== ctx.jobId && model.confirmed(parent,row)).length : 0];
      return JSON.stringify([ctx.jobId,expired(entry) ? 'retry' : entry?.state || 'idle',result.summary,visible,
        result.claims.map(({child}) => [child.id,child.kind,child.run_name,model.owner(child),model.scheduler(child)]),catalogStates,parentContext]);
    },
    render(job,base) {
      const ctx = context(job,base), rootId = String(model.family(job,ctx.jobs).root.id);
      let entry = ctx.cache.get(ctx.jobId);
      if (!entry && ctx.chainSummariesStatus === 'unavailable') {
        entry={state:'unavailable',rootId};ctx.cache.set(ctx.jobId,entry);
      }
      if (ctx.chainSummariesStatus !== 'unavailable' && (!entry || entry.state === 'unavailable' || expired(entry) || entry.rootId !== rootId)) {
        const cache = ctx.cache,id = ctx.jobId,pending = {state:'loading',rootId,node:entry?.node};cache.set(id,pending);
        const aborted = () => {if (cache.get(id) === pending) cache.delete(id);};ctx.signal.addEventListener('abort',aborted,{once:true});
        Promise.all([...new Set([id,rootId])].map(job => ctx.request(`/api/index?route=chains&job=${encodeURIComponent(job)}`).then(validateResponse))).then(values => {
          const value = {chains:[...new Map(values.flatMap(value => value.chains).map(chain => [chain.chain_id,chain])).values()]};
          if (ctx.isCurrent() && cache.get(id) === pending) cache.set(id,{state:'ready',value,rootId,node:pending.node});
        }).catch(() => {if (ctx.isCurrent() && cache.get(id) === pending) cache.set(id,{state:'error',at:Date.now(),rootId,node:pending.node});})
          .finally(() => {ctx.signal.removeEventListener('abort',aborted);ctx.invalidate();});
        entry = pending;
      }
      return panel(entry,ctx,project(entry,ctx));
    }
  });
})();
