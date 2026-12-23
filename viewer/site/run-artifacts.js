/* Shared, session-scoped metadata reads. No timers, storage or console logging. */
(() => {
  'use strict';
  const stamp = job => JSON.stringify([String(job.id),job.state || null,job.fir_user ?? null,
    job.lineage?.output_sha256 || null,job.updated_at || null,job.artifact_dependency || null,job.artifact_expected_extract || null,job.artifact_engineering || null,job.artifact_media || null]);
  function create({load,changed = () => {},now = () => Date.now()}) {
    const records = new Map(), queue = [];
    let active = 0, epoch = 0, notifying = false, budget = Infinity, selectedView = null, pumping = false, sequence = 0;
    const revalidateAfter = 15 * 60 * 1000;
    const notify = () => {
      if (notifying) return;
      notifying = true;
      const generation = epoch;
      queueMicrotask(() => {notifying = false;if (generation === epoch) changed();});
    };
    const key = (kind,id) => `${kind}:${id}`;
    // Collect this turn's readers before spending the poll budget. Due work
    // stays queued across polls; a newly changed job cannot jump older retries.
    const schedule = () => {
      if (pumping) return;
      pumping = true;
      queueMicrotask(() => {pumping = false;pump();});
    };
    function pump() {
      queue.sort((a,b) => a.entry.dueAt - b.entry.dueAt || a.entry.created - b.entry.created || a.sequence - b.sequence);
      while (active < 4 && budget > 0 && queue.length) {
        const task = queue.shift(), {entry,kind,job,generation} = task;
        if (generation !== epoch || records.get(key(kind,job.id)) !== entry) {task.reject(new DOMException('Stale artifact read','AbortError'));continue;}
        active++;budget--; entry.state = 'loading';
        Promise.resolve().then(() => load(kind,String(job.id),entry.controller.signal)).then(value => {
          if (generation !== epoch || records.get(key(kind,job.id)) !== entry) throw new DOMException('Stale artifact read','AbortError');
          entry.value = value;entry.state = 'ready';entry.error = false;
          const savedResults = kind === 'engineering' && value && (!job.artifact_dependency?.length ||
            String(value.extraction?.job_id) === String(job.artifact_expected_extract || (job.artifact_dependency.length === 1 ? job.artifact_dependency[0][0] : null)));
          const fixed = ['COMPLETED','COMPLETE','FINISHED'].includes(String(job.state).toUpperCase()) &&
            (kind === 'media' && value?.sha256 || savedResults);
          entry.settledAt = now();
          entry.nextAt = kind === 'youtube' && entry.published ? entry.settledAt + revalidateAfter : fixed || entry.fixed ? Infinity : entry.settledAt + [30000,120000,300000][Math.min(entry.attempt - 1,2)];
          task.resolve(value);
        }).catch(error => {
          if (generation === epoch && records.get(key(kind,job.id)) === entry && !entry.controller.signal.aborted) {
            entry.state = 'error';entry.error = true;entry.value = undefined;
            entry.nextAt = now() + [30000,120000,300000][Math.min(entry.attempt - 1,2)];
          }
          task.reject(error);
        }).finally(() => {
          active--;entry.promise = null;pump();
          if (generation === epoch && records.get(key(kind,job.id)) === entry && !entry.controller.signal.aborted) notify();
        });
      }
    }
    function read(kind,job) {
      const identity = key(kind,job.id), revision = stamp(job);
      let entry = records.get(identity);
      if (entry && entry.stamp !== revision) {entry.controller?.abort();records.delete(identity);entry = null;}
      if (entry?.promise) {schedule();return entry.promise;}
      if (entry && now() < entry.nextAt) return entry.error ? Promise.reject(new Error('Artifact unavailable')) : Promise.resolve(entry.value);
      if (!entry) {entry = {stamp:revision,state:'idle',attempt:0,nextAt:now(),created:sequence++};records.set(identity,entry);}
      if (kind === 'youtube') entry.published = false;
      entry.dueAt = entry.nextAt;entry.attempt++;entry.state = 'queued';entry.controller = new AbortController();
      entry.promise = new Promise((resolve,reject) => queue.push({entry,kind,job,generation:epoch,resolve,reject,sequence:sequence++}));
      schedule();return entry.promise;
    }
    const peek = (kind,id,job) => {
      const entry = records.get(key(kind,id));
      if (entry && job && entry.stamp !== stamp(job)) return {state:'idle'};
      return entry ? {state:entry.state,value:entry.value,error:entry.error === true} : {state:'idle'};
    };
    function freeze(kind,id) {
      const entry = records.get(key(kind,id));
      if (entry?.state === 'ready') {
        if (kind === 'youtube') {entry.published = true;entry.nextAt = entry.settledAt + revalidateAfter;}
        else {entry.fixed = true;entry.nextAt = Infinity;}
      }
    }
    function clear() {
      epoch++;
      for (const entry of records.values()) entry.controller?.abort();
      records.clear();
      for (const task of queue.splice(0)) task.reject(new DOMException('Artifacts cleared','AbortError'));
    }
    // Initial page loads use the concurrency cap; subsequent polls share two reads
    // across every consumer. Cache hits never spend the budget.
    function beginPoll() {budget = 2;schedule();}
    function beginView(id) {if (selectedView !== String(id)) {selectedView = String(id);budget = Infinity;}}
    function forget(id,required = new Set()) {
      for (const [identity,entry] of records) if (identity.endsWith(`:${id}`) && !required.has(identity)) {entry.controller?.abort();records.delete(identity);}
      for (let index = queue.length - 1; index >= 0; index--) if (String(queue[index].job.id) === String(id) && !required.has(key(queue[index].kind,id)))
        queue.splice(index,1)[0].reject(new DOMException('Artifact job replaced','AbortError'));
    }
    function reconcile(wanted,replacedIds) {
      const required = new Set(wanted.map(item => key(item.kind,item.job.id)));
      for (const id of replacedIds) forget(String(id),required);
    }
    return Object.freeze({read,peek,freeze,clear,beginPoll,beginView,forget,reconcile,inFlight:() => active});
  }
  globalThis.AeroRunArtifacts = Object.freeze({create,stamp});
})();
