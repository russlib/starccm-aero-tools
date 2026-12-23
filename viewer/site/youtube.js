/* Cataloged streaming copies. Build URLs only from validated IDs; never autoplay. */
(() => {
  'use strict';
  const sections = new Set();
  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const date = value => new Date(value).toLocaleString();
  const seconds = value => Number.isFinite(value) && value >= 0;
  // A clip of a joined video, in the whole seconds YouTube's start, end and t= take, rounded inward so the request
  // stays inside the clip. YouTube's player may still overrun its end. Contract frame counts are multiples of 30 fps,
  // so nothing is lost in practice. With no whole second inside, there is nothing safe to request (whole: false).
  const span = clip => {
    if (clip.start === undefined && clip.end === undefined) return null;
    const start = Math.ceil(clip.start), end = Math.floor(clip.end);
    return {start, end, whole:end > start};
  };
  const wholeSpan = clip => { const part = span(clip); return part?.whole ? part : null; };
  const clock = value => `${Math.floor(value / 60)}:${String(value % 60).padStart(2, '0')}`;
  const validSpan = clip => (clip.start === undefined && clip.end === undefined) || (seconds(clip.start) && seconds(clip.end) && clip.start < clip.end);
  const valid = clip => clip && validSpan(clip) && /^[A-Za-z0-9_-]{11}$/.test(clip.video_id) && /^UC[A-Za-z0-9_-]{22}$/.test(clip.channel_id) && ['private', 'unlisted'].includes(clip.privacy) && ['uploaded', 'processing', 'succeeded', 'failed', 'terminated'].includes(clip.processing_status) && typeof clip.embeddable === 'boolean';
  const playable = clip => clip.privacy === 'unlisted' && clip.processing_status === 'succeeded' && clip.embeddable;
  const ready = clip => playable(clip) && span(clip)?.whole !== false;
  const embed = (videoId, query = '') => `https://www.youtube-nocookie.com/embed/${videoId}?autoplay=0&rel=0${query}`;
  // One player. Only a load the viewer asked for (play) may start by itself, so only that frame is allowed to autoplay.
  // Per-frame Referer identifies this site to YouTube (error 153 with no-referrer).
  const playerFrame = (videoId, query, play = false) => {
    const frame = node('iframe');
    frame.referrerPolicy = 'strict-origin-when-cross-origin';
    frame.allow = play ? 'autoplay; encrypted-media' : 'encrypted-media'; frame.allowFullscreen = true;
    frame.src = play ? embed(videoId, query).replace('autoplay=0', 'autoplay=1') : embed(videoId, query);
    return frame;
  };
  const watchLink = (videoId, part) => {
    const watch = node('a', 'youtube-watch', 'Open on YouTube ↗');
    watch.href = `https://www.youtube.com/watch?v=${videoId}${part ? `&t=${part.start}s` : ''}`; watch.target = '_blank'; watch.rel = 'noopener noreferrer';
    return watch;
  };
  // Clips of one joined video share a video ID and each carries a span. Two or more of them make one card with one
  // player for the whole video; any other clip keeps its own card. Cards keep the order of their first clip.
  const items = clips => {
    const spanned = new Map();
    for (const clip of clips) if (span(clip)) spanned.set(clip.video_id, [...(spanned.get(clip.video_id) || []), clip]);
    const seen = new Set(), list = [];
    for (const clip of clips) {
      const group = span(clip) && spanned.get(clip.video_id);
      if (!group || group.length < 2) { list.push({key:clip.id, video_id:clip.video_id, clips:[clip], clip}); continue; }
      if (seen.has(clip.video_id)) continue;
      seen.add(clip.video_id);
      list.push({key:`joined:${clip.video_id}`, video_id:clip.video_id, clips:[...group].sort((a, b) => a.start - b.start)});
    }
    return list;
  };
  // The cap counts clips, and a joined video is kept or left out whole.
  const capped = (list, limit) => { const kept = []; let used = 0; for (const item of list) { if (used + item.clips.length > limit) break; kept.push(item); used += item.clips.length; } return kept; };
  const itemReady = item => item.clip ? ready(item.clip) : item.clips.every(playable);
  // A slice's name from its catalog entry: the target in the clip ID (auto-velocity-x-<hash>), else the title's middle part.
  const sliceName = clip => {
    const target = /^auto-([a-z0-9-]+)-[0-9a-f]{12}$/.exec(clip.id)?.[1];
    if (target) return target.replace(/-/g, ' ');
    const parts = String(clip.title).split(' · ');
    return parts.length >= 3 && /^job /.test(parts.at(-1)) ? parts.at(-2) : String(clip.title);
  };
  const axisName = name => name.replace(/ ([a-z])$/, (_, axis) => ` ${axis.toUpperCase()}`);
  // "velocity x, velocity y, pressure x" reads "velocity X, Y · pressure X".
  const sliceSummary = names => {
    const groups = [];
    for (const name of names) {
      const match = /^(.+) ([a-z])$/.exec(name), last = groups.at(-1);
      if (match && last?.base === match[1]) last.axes.push(match[2].toUpperCase());
      else groups.push(match ? {base:match[1], axes:[match[2].toUpperCase()]} : {text:name});
    }
    return groups.map(group => group.text ?? `${group.base} ${group.axes.join(', ')}`).join(' · ');
  };
  const joinedTitle = item => `Joined video: ${sliceSummary(item.clips.map(sliceName))}`;
  function updateMetadata(card, clip, title = clip.title, joined = false) {
    const metadata = card.querySelector('.youtube-metadata'), manual = clip.four_k_verification;
    metadata.replaceChildren(node('h4', '', title), node('p', 'youtube-status', `${clip.privacy === 'private' ? 'Private' : 'Unlisted'} · YouTube processing: ${clip.processing_status}`),
      node('p', 'youtube-quality', manual ? `4K manually confirmed · ${date(manual.verified_at)}` : '4K playback not manually confirmed. Processing success does not establish 4K readiness.'));
    if (manual) metadata.append(node('p', 'update', `Verification evidence: ${manual.evidence}`));
    const part = !joined && wholeSpan(clip);
    if (part) metadata.append(node('p', 'update', `${clock(part.start)} to ${clock(part.end)} of this run's joined video.`));
    if (clip.source) metadata.append(node('p', 'update', `Source render: ${clip.source.width} × ${clip.source.height} · Metadata checked ${date(clip.checked_at)}`));
  }
  // Each slice of a joined video: its start as a control that moves the one player there, and its own YouTube link.
  // A slice with no whole second inside has nothing safe to seek to, so it is listed without a control.
  function updateSlices(card, item) {
    const list = card.querySelector('.youtube-slices'), frame = card.querySelector('iframe');
    // Rebuild only when the slices change: the page refreshes every few seconds, and replacing a focused control loses the viewer's place.
    const signature = JSON.stringify([Boolean(frame), item.video_id, item.clips.map(clip => [clip.id, clip.start, clip.end, clip.title])]);
    if (list.dataset.signature === signature) return;
    list.dataset.signature = signature;
    list.replaceChildren(...item.clips.map(clip => {
      const row = node('li'), part = wholeSpan(clip), name = axisName(sliceName(clip));
      if (part && frame) {
        const jump = node('button', 'youtube-jump', clock(part.start));
        jump.type = 'button'; jump.setAttribute('aria-label', `Play ${name} from ${clock(part.start)}`);
        // The viewer asked for this slice, so this load may play. A new frame in place of the old one, not a new address
        // in the old frame, which would add a step to the browser's Back history for every jump.
        jump.addEventListener('click', () => {
          const current = card.querySelector('iframe'); if (!current) return;
          const next = playerFrame(item.video_id, `&start=${part.start}`, true); next.title = current.title; current.replaceWith(next);
        });
        row.append(jump);
      } else row.append(node('span', 'youtube-time', part ? clock(part.start) : 'under 1 s'));
      row.append(node('span', 'youtube-slice', name), watchLink(item.video_id, part));
      return row;
    }));
  }
  function updateItem(card, item, demo) {
    const first = item.clips[0], title = item.clip ? first.title : joinedTitle(item);
    updateMetadata(card, first, title, !item.clip);
    const frame = card.querySelector('iframe');
    if (frame) frame.title = `${demo ? 'Demo placeholder: ' : ''}${title}`;
    if (!item.clip) updateSlices(card, item);
  }
  function clipCard(item, demo) {
    const card = node('article', 'youtube-clip'), clip = item.clips[0], joined = !item.clip, part = joined ? null : wholeSpan(clip);
    card.dataset.clipId = item.key; card.dataset.videoId = item.video_id;
    card.append(node('div', 'youtube-metadata'));
    const player = node('div', 'youtube-player');
    if (itemReady(item)) {
      player.append(playerFrame(clip.video_id, part ? `&start=${part.start}&end=${part.end}` : ''));
    } else {
      player.append(node('p', 'media-description', !joined && span(clip)?.whole === false ? 'This clip is shorter than a whole second of the joined video, so it has no player here. The link opens the whole video.' : clip.privacy === 'private' ? 'Private videos require Google account sharing. Aero sign-in does not grant access.' : clip.processing_status !== 'succeeded' ? 'The player appears once YouTube finishes processing, if embedding is allowed.' : 'Embedding is unavailable for this video.'));
    }
    card.append(player);
    if (joined) card.append(node('ol', 'youtube-slices'));
    else card.append(watchLink(clip.video_id, part));
    updateItem(card, item, demo);
    return card;
  }
  function create({jobId, load, request, canRequest = () => false, mediaStatus = () => null, demo = false}) {
    const section = node('section', 'detail-card run-media youtube-media'), heading = node('div', 'section-heading');
    section.dataset.jobId = jobId;
    heading.append(node('h3', '', 'YouTube streaming copies'));
    const status = node('p', 'youtube-summary', 'Loading YouTube copies…');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite'); status.setAttribute('aria-atomic', 'true');
    status.dataset.state = 'loading'; heading.append(status);
    const progress = node('ul', 'media-progress');
    const content = node('div', 'youtube-clips');
    const actions = request ? request() : node('div', 'media-actions'); actions.hidden = true;
    section.append(heading, progress, content, actions, node('p', 'youtube-privacy', 'Anyone with an unlisted link can watch and reshare it without Aero sign-in. Ready players load automatically when you open a run. This connects your browser to YouTube and shares connection information. Playback starts when you press play.'),
      node('p', 'update', 'Keep the original render/master in your project archive. YouTube provides streaming copies. Original download availability appears separately.'));
    sections.add(section);
    let destroyed = false, pending = null, refreshQueued = false, empty = false, hasClips = false;
    section.updateRequest = () => { actions.hidden = !empty || !canRequest(); };
    const setStatus = (state, text) => { status.dataset.state = state; status.textContent = text; };
    section.updateStatus = () => {
      // A collector fault says nothing about clips already listed here.
      const rows = Object.entries(mediaStatus() || {}).filter(([target,row]) => !target.startsWith('streamline-stills') && !target.startsWith('bottom-stills') && !target.startsWith('rear-stills') && !target.startsWith('radiator-stills') && target !== 'cp-sweep' && ['queued','preparing','rendering','encoding','uploading','published','unavailable','skipped'].includes(row?.state)
        && !(hasClips && row.reason === 'collector media state unavailable'));
      progress.replaceChildren(...rows.map(([target,row]) => node('li', '', `${target.replace(/-/g,' ')}: ${row.state}${row.job_id && /^[1-9][0-9]{0,17}$/.test(row.job_id) ? ` (Fir job ${row.job_id})` : ''}${row.reason ? `, ${row.reason}` : ''}`)));
      progress.hidden = !rows.length;
      if(empty && rows.length) setStatus(rows.some(([,r]) => !['published','unavailable','skipped'].includes(r.state)) ? 'pending' : 'unavailable', 'Automatic field videos, progress by target below.');
    };
    async function update() {
      section.updateStatus();
      if (!content.children.length) setStatus('loading', 'Loading YouTube copies…');
      try {
        const result = await load(jobId);
        if (destroyed || refreshQueued) return;
        if (!result || result.enabled === false) { content.replaceChildren(); section.hidden = true; return; }
        section.hidden = false;
        const cards = capped(items(Array.isArray(result.clips) ? result.clips.filter(valid) : []), 12);
        // Preserve the iframe while updating metadata. Never detach a loaded player.
        const current = new Map([...content.children].filter(card => card.dataset.clipId).map(card => [card.dataset.clipId, card]));
        for (const card of current.values()) if (!cards.some(item => item.key === card.dataset.clipId && item.video_id === card.dataset.videoId && itemReady(item))) card.remove();
        for (const item of cards) {
          const previous = current.get(item.key);
          if (previous?.parentNode === content && previous.dataset.videoId === item.video_id && previous.querySelector('iframe')) {
            updateItem(previous, item, demo);
            continue;
          }
          const card = clipCard(item, demo);
          if (previous?.parentNode === content) previous.replaceWith(card); else content.append(card);
        }
        for (const message of content.querySelectorAll(':scope > p')) message.remove();
        // Counts are per card, so a joined video is one copy.
        empty = cards.length === 0; hasClips = !empty; section.updateRequest();
        const readyCount = cards.filter(itemReady).length, processingCount = cards.filter(item => ['uploaded', 'processing'].includes(item.clips[0].processing_status)).length;
        if (!cards.length) setStatus('empty', 'No YouTube copies registered for this run yet.');
        else if (readyCount) setStatus('ready', `${readyCount} YouTube ${readyCount === 1 ? 'copy ready' : 'copies ready'}${processingCount ? ` · ${processingCount} processing` : ''}.`);
        else if (processingCount) setStatus('processing', `${processingCount} YouTube ${processingCount === 1 ? 'copy is' : 'copies are'} processing. Players appear when ready.`);
        else setStatus('unavailable', `${cards.length} YouTube ${cards.length === 1 ? 'copy registered' : 'copies registered'} · Embedded playback unavailable. Use the video links below.`);
        section.updateStatus();
      } catch {
        if (!destroyed && !refreshQueued) setStatus('error', 'Couldn\'t refresh YouTube copies. Retrying on the next update.');
      }
    }
    function refresh() {
      if (destroyed) return Promise.resolve();
      refreshQueued = true;
      if (pending) return pending;
      pending = (async () => {
        do { refreshQueued = false; await update(); } while (!destroyed && refreshQueued);
      })().finally(() => { pending = null; });
      return pending;
    }
    section.refresh = refresh;
    section.destroy = () => { destroyed = true; section.querySelectorAll('iframe').forEach(frame => frame.remove()); section.remove(); sections.delete(section); };
    refresh();
    return section;
  }
  document.addEventListener('aero:signed-out', () => { for (const section of [...sections]) section.destroy(); });
  window.AeroYouTube = Object.freeze({create});
})();
