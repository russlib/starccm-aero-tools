/* Read-only dashboard: media. Initialized by app.js. */
globalThis.AeroRunMedia = run => {
  'use strict';
  // Requests file an issue for triage; rendering and publication require review.
  async function checkMediaAccess(entry) {
    if (!run.session || run.session !== entry.owner || entry.checking || entry.completed) return;
    entry.checking = true;
    if (!entry.enabled) entry.button.title = 'Checking feedback access\u2026';
    if (!run.mediaFeedbackAccess) run.mediaFeedbackAccess = fetch('/api/feedback/config', {credentials:'same-origin', cache:'no-store', signal:AbortSignal.timeout(15000)})
      .then(async response => {
        const data = await response.json().catch(() => null);
        return {enabled:response.ok && data?.enabled === true, message:[401,403].includes(response.status) ? 'Sign in again to request media.' : typeof data?.error === 'string' ? data.error : response.ok ? "Feedback sending isn't set up yet. Refresh to check again." : 'Feedback is temporarily unavailable. Refresh to check again.'};
      }).catch(() => ({enabled:false, message:'Feedback is temporarily unavailable. Refresh to check again.'}));
    const pendingAccess = run.mediaFeedbackAccess, access = await pendingAccess;
    if (run.session !== entry.owner || run.mediaRequests.get(entry.identity) !== entry) return;
    entry.checking = false; entry.enabled = access.enabled;
    entry.button.disabled = !entry.enabled || entry.pending || entry.completed;
    entry.button.title = entry.enabled ? '' : access.message;
    if (!entry.pending && !entry.completed) entry.note.textContent = entry.enabled ? entry.defaultNote : access.message;
    if (!access.enabled && run.mediaFeedbackAccess === pendingAccess) run.mediaFeedbackAccess = null;
  }
  function refreshMediaAccess() {
    const entries = [...run.mediaRequests.values()].filter(entry => !entry.enabled && !entry.pending && !entry.completed);
    if (!entries.length) return;
    run.mediaFeedbackAccess = null;
    for (const entry of entries) checkMediaAccess(entry);
  }
  function mediaRequest(jobId, type) {
    const identity = `${jobId}:${type}`;
    if (run.mediaRequests.has(identity)) return run.mediaRequests.get(identity).actions;
    const actions = run.node('div', 'media-actions'), button = run.node('button', 'request-button', `Request ${type}`);
    const defaultNote = 'Creates an issue for review. Rendering and publication require review.', note = run.node('p', 'update media-request-note');
    button.type = 'button'; button.disabled = true; button.title = run.session ? 'Checking feedback access\u2026' : 'Sign in to request media.';
    note.textContent = button.title;
    note.setAttribute('role', 'status');
    actions.append(button, note);
    const owner = run.session, entry = {identity, owner, actions, button, note, defaultNote, key:'', pending:false, completed:false, enabled:false, checking:false};
    run.mediaRequests.set(identity, entry);
    checkMediaAccess(entry);
    const retryMessage = "Request couldn't be sent. Please retry; the same request identity will be used.";
    button.addEventListener('click', async () => {
      if (button.disabled || entry.pending || entry.completed || !run.session || run.session !== owner) return;
      if (!entry.key) entry.key = crypto.randomUUID();
      const fields = {title:`Request ${type}: run ${jobId}`, description:`Please review a request for ${type} for run/job ${jobId}. View: velocity slice along the car${type === 'YouTube copy' ? ' (streaming copy of the published MP4)' : ''}. Rendering and publication require review.`, category:'results', job_id:jobId, idempotency_key:entry.key};
      entry.pending = true; button.disabled = true; button.textContent = 'Sending\u2026'; note.textContent = 'Creating request issue\u2026';
      try {
        const response = await fetch('/api/feedback', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body:JSON.stringify(fields), signal:AbortSignal.timeout(30000)});
        if ([401,403].includes(response.status)) {
          if (run.session === owner && run.mediaRequests.get(identity) === entry) run.showSignedOut('Sign in again to request media. Your dashboard access must be restored before sending requests.');
          return;
        }
        const data = await response.json().catch(() => null);
        if (run.session !== owner || run.mediaRequests.get(identity) !== entry) return;
        if (!response.ok || !data) throw new Error(typeof data?.error === 'string' ? data.error : retryMessage);
        if (!Number.isSafeInteger(data.issue?.number) || data.issue.number < 1 || data.issue.url !== `https://github.com/russlib/fir-aero/issues/${data.issue.number}`) throw new Error('Issue confirmation was not valid. Retry to check the existing request.');
        entry.completed = true; button.textContent = 'Requested'; button.className = 'request-button requested';
        const link = run.node('a', '', `Requested \u2014 issue #${data.issue.number}`); link.href = data.issue.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
        note.replaceChildren(link, run.node('span', '', ' \u00b7 Sent for review. Rendering and publication require review.'));
        if (!document.activeElement || document.activeElement === button || document.activeElement === document.body) link.focus({preventScroll:true});
      } catch (failure) {
        if (run.session === owner && run.mediaRequests.get(identity) === entry) note.textContent = failure.name === 'TimeoutError' ? 'Confirmation timed out. Retry checks the existing request without creating a duplicate.' : failure.name === 'TypeError' ? retryMessage : failure.message;
      } finally {
        if (run.session === owner && run.mediaRequests.get(identity) === entry) { entry.pending = false; button.disabled = entry.completed || !entry.enabled; if (!entry.completed) button.textContent = `Request ${type}`; }
      }
    });
    return actions;
  }
  function mediaSection(jobId) {
    if (run.mediaSections.has(jobId)) { const section = run.mediaSections.get(jobId); section.updateRequest?.(); return section; }
    const section = run.node('section', 'detail-card run-media video-export'), heading = run.node('div', 'section-heading');
    heading.append(run.node('h3', '', 'Video export'));
    const state = run.node('p', 'update media-state', 'Checking published export…');
    state.setAttribute('role', 'status');
    heading.append(state); section.append(heading);
    const content = run.node('div'); section.append(content); run.mediaSections.set(jobId, section);
    let loading = false, destroyed = false, currentHash = null, nextMedia = null, published = false;
    function updateExportMetadata(media) {
      const title = media.title || 'Velocity slice along the car';
      content.querySelector('h4').textContent = title;
      content.querySelector('video').setAttribute('aria-label', title);
      const description = content.querySelector('.media-description');
      description.textContent = media.description || ''; description.hidden = !media.description;
      content.querySelector('.media-size').textContent = `${run.number(media.size_bytes / 1024 ** 2)} MiB MP4 · Rendered from saved results. The full simulation stays on Fir.`;
    }
    function display(media) {
      const actions = !media && run.doneStates.has(run.stateOf(run.getJobs().find(job => String(job.id) === jobId))) ? mediaRequest(jobId, 'MP4') : null;
      if (!media && !currentHash && (actions ? actions.parentNode === content : !content.children.length)) { state.textContent = 'No MP4 published'; return; }
      const previous = content.querySelector('video');
      if (previous) { previous.pause(); previous.removeAttribute('src'); previous.load(); }
      content.replaceChildren();
      currentHash = media?.sha256 || null; nextMedia = null;
      if (!media) {
        state.textContent = 'No MP4 published';
        if (actions) content.append(actions);
        return;
      }
      state.textContent = 'MP4 ready';
      const video = run.node('video');
      video.controls = true; video.preload = 'metadata'; video.playsInline = true;
      video.src = `/api/video?job=${encodeURIComponent(jobId)}&v=${encodeURIComponent(media.sha256)}`;
      video.setAttribute('aria-label', media.title || 'Velocity slice along the car');
      content.append(run.node('h4', '', media.title || 'Velocity slice along the car'), video);
      const download = run.node('a', 'youtube-watch', 'Download MP4 export');
      download.href = video.getAttribute('src'); download.download = `velocity-slice-${jobId}.mp4`; content.append(download);
      content.append(run.node('p', 'media-description'), run.node('p', 'media-size update'));
      updateExportMetadata(media);
      const failure = run.node('p', 'alert', 'The video couldn\'t load. Refresh the run, or sign in again if your session expired.'); failure.hidden = true;
      video.addEventListener('error', () => { failure.hidden = false; }); content.append(failure);
      video.addEventListener('ended', () => { if (nextMedia && !destroyed) display(nextMedia); });
    }
    async function load() {
      if (loading || destroyed || !run.session) return;
      loading = true;
      const loadSession = run.session;
      try {
        const result = globalThis.AeroRunData ? {media:await run.readArtifact('media',jobId)} : await run.request(`/api/media?job=${encodeURIComponent(jobId)}`);
        if (destroyed || run.session !== loadSession) return;
        const media = result?.media;
        published = !!media;
        run.youtubeSections.get(jobId)?.updateRequest?.();
        if (!media) { display(null); return; }
        if (media.sha256 === currentHash) { nextMedia = null; updateExportMetadata(media); state.textContent = 'MP4 ready'; return; }
        const playing = content.querySelector('video');
        if (playing && !playing.paused && !playing.ended) {
          nextMedia = media;
          state.textContent = 'New MP4 ready · current playback continues';
          return;
        }
        display(media);
      } catch (_) { if (!destroyed && run.session === loadSession) state.textContent = 'Export status unavailable · retries with dashboard refresh'; }
      finally { loading = false; }
    }
    section.refresh = load;
    section.updateRequest = () => { const actions = content.querySelector('.media-actions'); if (actions) actions.hidden = !run.doneStates.has(run.stateOf(run.getJobs().find(job => String(job.id) === jobId))); };
    section.hasExport = () => published;
    section.destroy = () => { destroyed = true; nextMedia = null; };
    load();
    return section;
  }
  function refreshPublishedMedia() {
    if (!run.session || !run.selected) return;
    const group = globalThis.AeroRunChain?.family(run.getJobs().find(row => String(row.id) === run.selected),run.getJobs());
    if (group && globalThis.AeroRunChain.replacementFor(run.getJobs().find(row => String(row.id) === run.selected),group.rows,globalThis.AeroRunChain.replacements(group.rows))) return;
    run.mediaSections.get(String(run.selected))?.refresh?.();
    run.youtubeSections.get(String(run.selected))?.updateStatus?.();
    run.youtubeSections.get(String(run.selected))?.refresh?.();
    globalThis.AeroStreamlineStills?.refresh?.(run.selected);
  }

  return {
    mediaSection,
    mediaRequest,
    refreshMediaAccess,
    refreshPublishedMedia,
    checkMediaAccess
  };
};
