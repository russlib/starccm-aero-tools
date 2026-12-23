/* AeroSlots: named, ordered sections in the selected-run detail view.
 *
 *   AeroSlots.register(id, {order?, key(job, ctx) -> string, render(job, ctx) -> Node|null, dispose?(node)}) -> unregister()
 *   AeroSlots.update(host, job, base?, accept?(id) -> boolean) renders the accepted slots into host.
 *
 * - id: lower-case slug. app.js reserves four positions, ordered by AeroSlots.ORDER:
 *   chain (lineage chips), compare (baseline deltas), points ("is the car better"),
 *   cop-balance. Other ids need a finite order; ties sort by id. Registering an id
 *   again replaces the previous slot (its node is disposed and its signal aborted).
 * - key(job, ctx) returns a string naming everything the slot shows. render runs when
 *   a run is first shown and afterwards only when key returns a different string.
 *   Otherwise the mounted node is never touched, so an open <details>, typed input,
 *   focus and scroll survive dashboard refreshes. key is read again right after
 *   render, so a render that records "loading" in its own cache is not rendered twice.
 *   A changed key replaces the node even if it has focus; keep editable state out of key.
 * - render(job, ctx) returns a new, detached Element or Text node, or null/undefined to
 *   show nothing (no empty wrapper is left). Anything else (fragments, nodes already in
 *   the page, strings) is rejected. A key, render or mount that throws is logged as a
 *   warning and that slot shows nothing; other slots and the run view still render.
 *   Key failures (throws or non-string results, before or after render) fail empty:
 *   the current node is unmounted and disposed, no replacement is mounted, and the
 *   next valid key re-renders even if it matches the last successful key.
 * - dispose(node) is called exactly once for every valid returned node, when it
 *   leaves the view or is discarded after a key or mount failure.
 * - ctx is frozen and rebuilt on each update:
 *     jobId, job, jobs, monitor, terminal, meshOnly  frozen copies; never mutate
 *     monitorFor(jobId)    read-only monitor of any run in the latest snapshot, or undefined
 *     engineering(jobId?)  Promise of the selected or named run's saved metrics snapshot (null if none
 *                          exported). Memoised per job and shared by every slot; failures
 *                          and null results are not cached. Cleared on sign-out. Validation
 *                          matches the metrics panel. Rejects with AbortError after this
 *                          slot aborts. Consumer aborts do not cancel
 *                          a shared request that another slot may still need.
 *     youtube(jobId)       Promise of that run's YouTube catalog from the run page's shared artifact
 *                          cache, the same copy (and revalidation) its own video section uses.
 *                          Rejects with AbortError after this slot aborts.
 *     request(url, opts)   the dashboard's authenticated JSON fetch; aborts with ctx.signal
 *                          (and opts.signal, if given). Rejects with AbortError after
 *                          slot abort/sign-out, even if the fetch returns afterwards.
 *     cache                Map owned by this registration, keyed by jobId. Keeps the
 *                          last 50 written job ids (oldest write evicted). Ready data
 *                          persists for the session across run switches; cleared on
 *                          sign-out, unregister and replacement.
 *     signal               AbortSignal for this slot on this run. Aborted when another
 *                          run is selected, the slot is unregistered or replaced, or the
 *                          user signs out, or a key/render/mount is rejected. Successful
 *                          renders (including null) keep the signal across key changes.
 *     isCurrent()          false once signal has aborted. Check it after every await.
 *     invalidate()         re-read every slot's key soon (coalesced). Ignored when called
 *                          synchronously from key/render/dispose and after isCurrent()
 *                          turns false, so it cannot loop.
 *   Never put secrets in rendered DOM.
 * - Use ctx.cache for async data, and include its state in key. Always check
 *   ctx.isCurrent() before writing after an await. Remove aborted loading entries
 *   so returning to that run retries. Failures stay cached for at least 30 seconds;
 *   a dashboard refresh after that backoff permits another attempt. Ready data
 *   persists for the session. Panels for running jobs must include a changing field
 *   (e.g. job.updated_at or ctx.monitor?.data?.last_solver_update_at) in key(), and
 *   replace stale ready data when that field changes. Include the same revision in
 *   cached entries when fetching versioned data. This example fetches fixed data:
 *     AeroSlots.register('compare', {
 *       key(job, ctx) {
 *         const entry = ctx.cache.get(ctx.jobId);
 *         const state = entry?.state === 'error' && Date.now() - entry.at >= 30000
 *           ? 'retry' : entry?.state || 'idle';
 *         return `${ctx.jobId}|${state}`;
 *       },
 *       render(job, ctx) {
 *         const cache = ctx.cache, id = ctx.jobId;
 *         const entry = cache.get(id);
 *         if (!entry || entry.state === 'error' && Date.now() - entry.at >= 30000) {
 *           const pending = {state: 'loading'};
 *           cache.set(id, pending);
 *           ctx.signal.addEventListener('abort', () => {
 *             if (cache.get(id) === pending) cache.delete(id);
 *           }, {once: true});
 *           ctx.request(`/api/...?job=${encodeURIComponent(id)}`).then(value => {
 *             if (ctx.isCurrent()) cache.set(id, {state: 'ready', value});
 *           }, () => { if (ctx.isCurrent()) cache.set(id, {state: 'error', at: Date.now()}); })
 *             .finally(() => ctx.invalidate());
 *         }
 *         // Return null while loading, or a new node for cache.get(id).
 *         return cache.get(id)?.state === 'ready' ? makePanel(cache.get(id).value) : null;
 *       }
 *     });
 * Each mounted node is wrapped in <div class="run-slot" data-slot="id"> inside .run-slots.
 */
(() => {
  'use strict';
  const ORDER = Object.freeze({chain: 10, compare: 20, points: 30, 'cop-balance': 40});
  class JobCache extends Map {
    set(id, value) {
      this.delete(id);
      super.set(id, value);
      if (this.size > 50) this.delete(this.keys().next().value);
      return this;
    }
  }
  const registry = new Map(), listeners = new Set(), resources = new WeakMap();
  function resetEntry(entry) {
    if (!entry) return;
    const resource = resources.get(entry);
    for (const mount of resource.mounts) mount.controller.abort();
    resource.cache.clear();
  }
  document.addEventListener?.('aero:signed-out', () => {
    for (const entry of registry.values()) resetEntry(entry);
  });
  let notifyQueued = false, updating = 0;
  function notify() {
    if (notifyQueued) return;
    notifyQueued = true;
    queueMicrotask(() => { notifyQueued = false; for (const listener of [...listeners]) listener(); });
  }
  function register(id, spec = {}) {
    if (typeof id !== 'string' || !/^[a-z][a-z0-9-]{0,39}$/.test(id)) throw new TypeError('Slot id must be a lower-case slug.');
    const order = spec.order ?? ORDER[id];
    if (typeof order !== 'number' || !Number.isFinite(order)) throw new TypeError(`Slot ${id} needs a finite order.`);
    if (typeof spec.key !== 'function') throw new TypeError(`Slot ${id} needs a key function.`);
    if (typeof spec.render !== 'function') throw new TypeError(`Slot ${id} needs a render function.`);
    if (spec.dispose != null && typeof spec.dispose !== 'function') throw new TypeError(`Slot ${id} dispose must be a function.`);
    const entry = Object.freeze({id, order, key: spec.key, render: spec.render, dispose: spec.dispose || null});
    resetEntry(registry.get(id));
    resources.set(entry, {cache: new JobCache(), mounts: new Set()});
    registry.set(id, entry); notify();
    return () => { if (registry.get(id) === entry) { resetEntry(entry); registry.delete(id); notify(); } };
  }
  const list = () => [...registry.values()].sort((a, b) => a.order - b.order || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const warn = (id, step, error) => console.warn(`Aero slot ${id} ${step} failed`, error);
  // Only a new Element or Text node from this document can be mounted.
  const insertable = (value, host) => value != null && typeof value === 'object' && (value.nodeType === 1 || value.nodeType === 3) &&
    value.ownerDocument === host.ownerDocument && !value.isConnected && !value.contains?.(host);
  const stateOf = host => host.aeroSlots || (host.aeroSlots = {jobKey: null, mounts: new Map()});
  function disposeNode(mount) {
    const node = mount.node;
    if (!node) return;
    mount.node = null;
    try { mount.entry.dispose?.(node); } catch (error) { warn(mount.entry.id, 'dispose', error); }
  }
  function unmount(mount) {
    try { mount.wrapper?.remove(); } catch (error) { warn(mount.entry.id, 'unmount', error); }
    mount.wrapper = null;
    disposeNode(mount);
  }
  function renewSignal(mount) {
    mount.controller.abort();
    mount.controller = new AbortController();
  }
  function rejectMount(mount, candidate = null) {
    renewSignal(mount);
    // mountNode may have taken ownership before failing. Only dispose a separate
    // candidate here; unmount owns disposal of the current node.
    const discarded = candidate && candidate !== mount.node ? {entry: mount.entry, node: candidate} : null;
    unmount(mount);
    if (discarded) disposeNode(discarded);
    mount.rendered = false; mount.key = null;
  }
  function release(state, id) {
    const mount = state.mounts.get(id);
    if (!mount) return;
    state.mounts.delete(id);
    resources.get(mount.entry).mounts.delete(mount);
    mount.controller.abort();
    unmount(mount);
  }
  function clear(host, {cache = false} = {}) {
    const state = stateOf(host);
    for (const id of [...state.mounts.keys()]) release(state, id);
    state.jobKey = null; host.hidden = true;
    // Ownership boundaries invalidate saved slot data as well as mounted DOM.
    if (cache) for (const entry of registry.values()) resetEntry(entry);
  }
  // Reject promptly on abort, including when a fetch/body implementation ignores
  // its signal. Keep handlers on the underlying promise to consume late failures.
  function whileCurrent(signal, action) {
    return new Promise((resolve, reject) => {
      const aborted = () => reject(signal.reason);
      if (signal.aborted) { aborted(); return; }
      signal.addEventListener('abort', aborted, {once: true});
      let result;
      try { result = action(); } catch (error) { signal.removeEventListener('abort', aborted); reject(error); return; }
      Promise.resolve(result).then(value => {
        signal.removeEventListener('abort', aborted);
        if (signal.aborted) aborted(); else resolve(value);
      }, error => {
        signal.removeEventListener('abort', aborted);
        if (signal.aborted) aborted(); else reject(error);
      });
    });
  }
  function contextFor(mount, base) {
    const signal = mount.controller.signal, isCurrent = () => !signal.aborted;
    return Object.freeze({...base, signal, isCurrent, cache: resources.get(mount.entry).cache,
      engineering: jobId => whileCurrent(signal, () => jobId === undefined ? base.engineering() : base.engineering(jobId)),
      ...(base.youtube ? {youtube: jobId => whileCurrent(signal, () => base.youtube(jobId))} : {}),
      request: (url, options = {}) => {
        const combined = options.signal ? AbortSignal.any([options.signal, signal]) : signal;
        return whileCurrent(combined, () => base.request(url, {...options, signal: combined}));
      },
      invalidate: () => { if (!updating && isCurrent()) base.invalidate?.(); }});
  }
  function readKey(entry, job, ctx) {
    try {
      const key = entry.key(job, ctx);
      if (typeof key !== 'string') throw new TypeError('key must return a string.');
      return {key};
    } catch (error) { warn(entry.id, 'key', error); return null; }
  }
  function mountNode(mount, next, document) {
    if (next === mount.node) return;
    if (next == null) { unmount(mount); return; }
    const wrapper = mount.wrapper || document.createElement('div');
    wrapper.className = 'run-slot'; wrapper.dataset.slot = mount.entry.id;
    wrapper.replaceChildren(next);
    mount.wrapper = wrapper;
    disposeNode(mount);
    mount.node = next;
  }
  // Reconcile host children with the registered slots for one run.
  // accept(id), when given, limits this host to some slots so one run can show
  // its slots in more than one place. Each slot id should be accepted by one host.
  function update(host, job, base = {}, accept = null) {
    const state = stateOf(host), jobKey = job?.id == null ? null : String(job.id);
    if (state.jobKey !== jobKey) clear(host);
    if (jobKey === null) return;
    state.jobKey = jobKey;
    const document = host.ownerDocument, order = [], slotJob = base.job ?? job;
    const accepted = id => typeof accept !== 'function' || accept(id) === true;
    updating++;
    try {
      for (const [id, mount] of [...state.mounts]) if (registry.get(id) !== mount.entry || !accepted(id)) release(state, id);
      for (const entry of list().filter(entry => accepted(entry.id))) {
        let mount = state.mounts.get(entry.id);
        if (!mount) { mount = {entry, controller: new AbortController(), rendered: false, key: null, node: null, wrapper: null}; state.mounts.set(entry.id, mount); resources.get(entry).mounts.add(mount); }
        const ctx = contextFor(mount, base), current = readKey(entry, slotJob, ctx);
        if (!current) {
          rejectMount(mount);
          continue;
        }
        if (!mount.rendered || current.key !== mount.key) {
          mount.rendered = true; mount.key = current.key;
          let next = null, rejected = false;
          try { next = entry.render(slotJob, ctx); } catch (error) { warn(entry.id, 'render', error); rejected = true; }
          if (next != null && !insertable(next, host)) { warn(entry.id, 'render', new TypeError('render must return a new, detached Element or Text node, or null.')); next = null; rejected = true; }
          if (rejected) { rejectMount(mount); continue; }
          const after = readKey(entry, slotJob, ctx);
          if (!after) {
            rejectMount(mount, next);
            continue;
          }
          mount.key = after.key;
          try {
            mountNode(mount, next, document);
          } catch (error) { warn(entry.id, 'mount', error); rejectMount(mount, next); }
        }
        if (mount.wrapper) order.push(mount.wrapper);
      }
      // Move only out-of-place wrappers so unchanged slots are never detached.
      order.forEach((wrapper, index) => {
        if (host.children[index] !== wrapper) try { host.insertBefore(wrapper, host.children[index] || null); } catch (error) {
          warn(wrapper.dataset.slot, 'mount', error); rejectMount(state.mounts.get(wrapper.dataset.slot));
        }
      });
    } finally { updating--; }
    host.hidden = host.children.length === 0;
  }
  function subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); }
  window.AeroSlots = Object.freeze({ORDER, register, list, update, clear, subscribe});
})();
