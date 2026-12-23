/* Saved-result snapshots are independent of the live monitoring feed. */
(() => {
  'use strict';
  const sections = new Map();
  let generation = 0;
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const number = value => finite(value) ? (Math.abs(value) < .00005 ? 0 : value).toLocaleString(undefined, {maximumFractionDigits: 4}) : 'Unavailable';
  const millimetres = value => finite(value) ? (value * 1000).toFixed(0) : 'Unavailable';
  const node = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };
  function fact(label, value, note) {
    const element = node('div'); element.append(node('dt', '', label), node('dd', '', value));
    if (note) element.append(node('small', '', note));
    return element;
  }
  function diagram(snapshot) {
    const figure = node('figure', 'engineering-cop-figure'), heading = node('div', 'section-heading');
    heading.append(node('h4', '', 'CoP location · ground-plane convention'));
    if (globalThis.AeroCoP) heading.append(globalThis.AeroCoP.createInfo());
    figure.append(heading);
    const b = snapshot.derived?.balance, g = snapshot.geometry;
    const available = b?.status === 'available' && finite(b.ground_equivalent_x_m) && finite(b.front_percent) && finite(b.rear_percent) &&
      Array.isArray(g?.front_axle_m) && Array.isArray(g?.rear_axle_m) && finite(g.front_axle_m[0]) && finite(g.rear_axle_m[0]) &&
      g.front_axle_m[0] > g.rear_axle_m[0] && finite(g.ground_z_m);
    if (!available) {
      figure.append(node('p', 'update', 'The CoP diagram needs a qualified ground-plane balance and valid axle geometry. No measured marker is shown.'));
      return figure;
    }
    const svgNode = (tag, attributes = {}, text) => {
      const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
      for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, String(value));
      if (text !== undefined) element.textContent = text;
      return element;
    };
    const titleId = `engineering-cop-title-${snapshot.job_id}`, descId = `engineering-cop-desc-${snapshot.job_id}`;
    const svg = svgNode('svg', {class:'engineering-cop-diagram', viewBox:'0 0 720 430', role:'img', 'aria-labelledby':`${titleId} ${descId}`});
    const front = g.front_axle_m[0], rear = g.rear_axle_m[0], cop = b.ground_equivalent_x_m, span = front - rear;
    // Orthographic UV25 render anchors; see docs/engineering-results/2026-10-15/uv25-side/render-metadata.json.
    // Registration only maps the visual reference onto the saved longitudinal axle span.
    const reference = {width:2400, height:1100, rearX:381.3585877418518, frontX:1591.6986465454102,
      rearY:835.7441708445549, frontY:833.5507065057755, groundY:1015.7086104154587};
    const pixelSpan = reference.frontX - reference.rearX;
    const minimum = Math.min(rear - span * reference.rearX / pixelSpan, cop) - .04 * span;
    const maximum = Math.max(front + span * (reference.width - reference.frontX) / pixelSpan, cop) + .04 * span;
    if (![span, minimum, maximum, maximum - minimum].every(finite) || maximum <= minimum) {
      figure.append(node('p', 'update', 'The CoP diagram cannot be drawn because the coordinate range is not finite. No measured marker is shown.'));
      return figure;
    }
    const scaleX = value => 48 + 624 * (value - minimum) / (maximum - minimum);
    const rx = scaleX(rear), fx = scaleX(front), cx = scaleX(cop), ground = 335;
    const imageWidth = (fx - rx) * reference.width / pixelSpan;
    const imageX = rx - imageWidth * reference.rearX / reference.width;
    const imageY = ground - imageWidth * reference.groundY / reference.width;
    svg.append(svgNode('title', {id:titleId}, 'Recorded ground-plane CoP relative to the saved wheel axes'));
    svg.append(svgNode('desc', {id:descId}, `Laboratory x increases forward, to the right. Rear axle x ${number(rear)} metres, front axle x ${number(front)} metres. Ground-plane CoP x ${number(cop)} metres at z ${number(g.ground_z_m)} metres. Front share ${number(b.front_percent)} percent; rear share ${number(b.rear_percent)} percent. ${b.outside_axle_span ? 'CoP lies outside the axle span. The diagram expands without clamping.' : ''} The UV25 side view is a visual reference, scaled uniformly to the saved axle span. It is not CAD geometry from this CFD source. Vertical heights are illustrative.`));
    svg.append(svgNode('image', {href:'/assets/uv25-side.png', x:imageX, y:imageY, width:imageWidth,
      height:imageWidth * reference.height / reference.width, preserveAspectRatio:'xMidYMid meet', 'aria-hidden':'true'}));
    svg.append(svgNode('path', {d:`M 24 ${ground} H 696`, class:'cop-axles'}));
    svg.append(svgNode('text', {x:24, y:359, 'text-anchor':'start', class:'engineering-cop-ground'}, `Ground plane z = ${number(g.ground_z_m)} m`));
    svg.append(svgNode('path', {d:`M 24 ${ground} V 282 M 18 292 L 24 282 L 30 292`, class:'cop-direction'}));
    svg.append(svgNode('text', {x:24, y:271, 'text-anchor':'middle'}, '+z'));
    svg.append(svgNode('path', {d:'M 580 35 H 675 M 665 29 L 675 35 L 665 41', class:'cop-direction'}));
    svg.append(svgNode('text', {x:628, y:22, 'text-anchor':'middle'}, '+x forward'));
    for (const [x, label, actual, share, hubY] of [[rx, 'Rear', rear, b.rear_percent, reference.rearY], [fx, 'Front', front, b.front_percent, reference.frontY]]) {
      const y = imageY + imageWidth * hubY / reference.width;
      svg.append(svgNode('path', {d:`M ${x} ${y - 12} V ${ground + 7}`, class:'cop-axles'}));
      svg.append(svgNode('circle', {cx:x, cy:y, r:3, class:'cop-axle-point', 'data-axle':label.toLowerCase(), 'data-lab-x-m':actual}));
      svg.append(svgNode('text', {x, y:385, 'text-anchor':'middle'}, `${label} ${number(share)}%`));
      svg.append(svgNode('text', {x, y:407, 'text-anchor':'middle'}, `x = ${number(actual)} m`));
    }
    svg.append(svgNode('path', {d:`M ${cx} 69 V ${ground - 7} M ${cx - 6} ${ground - 16} L ${cx} ${ground - 7} L ${cx + 6} ${ground - 16}`, class:'cop-location'}));
    svg.append(svgNode('circle', {cx, cy:ground, r:5, class:'cop-point', 'data-ground-cop-m':cop, 'data-ground-z-m':g.ground_z_m}));
    svg.append(svgNode('text', {x:cx, y:56, 'text-anchor':cx < 120 ? 'start' : cx > 600 ? 'end' : 'middle', class:'cop-point-label'}, `CoP x = ${number(cop)} m`));
    svg.append(svgNode('text', {x:24, y:28, 'text-anchor':'start', class:'cop-reference-label'}, 'UV25 Aero Package (Reference)'));
    figure.append(svg);
    figure.append(node('figcaption', 'update', 'Longitudinal positions use recorded laboratory coordinates. The UV25 visual reference is scaled uniformly to the saved axle span. It is not this CFD source’s geometry. Small hub markers identify saved rotation axes. Vertical heights are illustrative. CoP lies on the stated ground plane and includes drag pitching moment.'));
    if (b.outside_axle_span) figure.append(node('p', 'update', 'CoP is outside the axle span. The diagram widens to include it and keeps the signed front/rear percentages.'));
    return figure;
  }
  // Saved radiator mass-flow / pressure-drop reports. Runs without them show nothing here.
  const coolingBasis = {
    'pressure-difference': 'Pressure difference · not doubled',
    'one-side-device': 'Whole device in the simulated half · not doubled',
    'simulated-domain': 'Simulated-domain value · not doubled',
    'full-domain': 'Value as saved for this report’s selection (full-domain run) · not doubled'
  };
  function cooling(rows, iteration, omitted) {
    const valid = (Array.isArray(rows) ? rows : []).filter(r => typeof r?.name === 'string' && finite(r.si_value) && typeof r.si_unit === 'string');
    const more = Number.isSafeInteger(omitted) && omitted > 0 ? omitted : 0;
    if (!valid.length && !more) return [];
    const heading = node('div', 'section-heading'), list = node('dl', 'facts cooling-reports');
    heading.append(node('h4', '', 'Cooling · saved reports'));
    for (const r of valid) {
      const saved = r.unit !== r.si_unit && finite(r.value) ? ` · saved as ${number(r.value)} ${r.unit}` : '';
      list.append(fact(r.name, `${number(r.si_value)} ${r.si_unit}`, `${coolingBasis[r.basis] || coolingBasis['simulated-domain']}${saved}`));
    }
    const section = node('section', 'engineering-cooling');
    section.append(heading, list, node('p', 'update', `Saved report values at iteration ${iteration}, with each report's own selection and sign. No iteration history was recorded for these reports.${more ? ` ${more} further saved mass-flow or pressure-drop ${more === 1 ? 'report is' : 'reports are'} not shown.` : ''}`));
    return [section];
  }
  function render(snapshot) {
    const result = node('div'), facts = node('dl', 'facts'), d = snapshot.derived || {}, vertical = d.vertical, cop = d.saved_cop, balance = d.balance, savedReport = snapshot.saved_report_cop;
    // One CoP when the saved report matches the ground-plane CoP (cop-agreement.js): its row and note are left out; otherwise both, as before.
    const saved = globalThis.AeroCoPAgreement?.savedReportAgrees(snapshot) === true ? null : savedReport;
    // A qualified full-domain sim already models the whole car: its values are full-car values as saved, never scaled.
    const fullDomain = snapshot.geometry?.scope === 'full-domain';
    facts.append(fact('Vertical Cl', vertical?.status === 'available' ? number(vertical.cl) : 'Unavailable', 'Positive downforce · −z'));
    facts.append(fact('Vertical ClA · simulated domain', vertical?.status === 'available' ? `${number(vertical.domain_cla_m2)} m²` : 'Unavailable', 'Cl × the same saved reference area'));
    // Newer snapshots: the whole-car ClA is the saved Full Car CLA report as is (reference area shown); without it, the
    // Cl × area derivation is labelled as the fallback. Older snapshots carry neither and render as before.
    const fromReport = vertical?.cla_source === 'full-car-cla-report' && typeof vertical.cla_report?.name === 'string' && finite(vertical.cla_report.reference_area_m2);
    if (fromReport) facts.append(fact('Whole-car ClA · Full Car CLA report', finite(vertical.whole_car_cla_m2) ? `${number(vertical.whole_car_cla_m2)} m²` : 'Unavailable',
      `${vertical.cla_report.name} as saved, reference area ${String(Number(vertical.cla_report.reference_area_m2.toPrecision(12)))} m² · no factor applied`));
    else facts.append(fact(fullDomain ? 'Vertical ClA · full car' : 'Vertical ClA · whole-car convention', finite(vertical?.whole_car_cla_m2) ? `${number(vertical.whole_car_cla_m2)} m²` : 'Unavailable',
      `${vertical?.scope || 'No qualified vertical coefficient export'}${vertical?.cla_source === 'fallback' && typeof vertical.cla_fallback === 'string' ? ` · fallback: ${vertical.cla_fallback}` : ''}`));
    facts.append(fact('CoP · ground-plane convention', balance?.status === 'available' ? `${number(balance.ground_equivalent_x_m)} m` : 'Unavailable', 'Includes drag pitching moment'));
    if (!savedReport || saved) facts.append(fact('Raw saved Full_Car_CoP · x', saved ? `${number(saved.value_m)} m` : 'Not exported', saved ? `${saved.location_option} · Laboratory [x, y, z] = [${saved.location_m.map(number).join(', ')}] m` : 'Raw saved report unavailable'));
    facts.append(fact(snapshot.geometry?.scope === 'simulated-half' ? 'STAR half-domain load center · x' : fullDomain ? 'STAR full-domain load center · x' : 'STAR domain load center · x', cop?.status === 'available' ? `${number(cop.location_m?.[0])} m` : 'Unavailable', cop?.status === 'available' ? `${cop.location_option} · ${cop.report_basis === 'derived-transient-report' ? 'read-only postprocessing report' : 'saved report'}` : 'Not exported'));
    const reference = d.reference_balance;
    facts.append(fact('Front aero', reference?.status === 'available' ? `${reference.front_percent.toFixed(1)} % (${millimetres(reference.wheelbase_m)} mm design wheelbase)` : 'Unavailable',
      reference?.status === 'available' ? `Front axle fixed at x = ${number(reference.front_axle_x_m)} m; design rear axle x = ${number(reference.rear_axle_x_m)} m (+x forward). Same ground-plane CoP; signed shares are kept.` : 'No qualified ground-plane balance'));
    facts.append(fact('Front / rear aerodynamic load · saved geometry', balance?.status === 'available' ? `${number(balance.front_percent)}% / ${number(balance.rear_percent)}%` : 'Unavailable',
      balance?.status === 'available' ? `Saved CAD axles ${millimetres(snapshot.geometry?.front_axle_m?.[0] - snapshot.geometry?.rear_axle_m?.[0])} mm apart.${balance.outside_axle_span ? ' CoP is outside the axle span; signed shares are kept.' : ''}` : 'Ground-plane aerodynamic load balance'));
    result.append(facts);
    if (fromReport && vertical.cla_check?.status === 'mismatch' && typeof vertical.cla_check.warning === 'string') result.append(node('p', 'alert cla-warning', vertical.cla_check.warning));
    if (fromReport && typeof vertical.cla_parts_warning === 'string') result.append(node('p', 'alert cla-warning', vertical.cla_parts_warning));
    result.append(...cooling(d.cooling, snapshot.source.iteration, d.cooling_omitted), diagram(snapshot));
    if (saved) result.append(node('p', 'update', `Saved Full_Car_CoP uses ${saved.location_option}. Its location may differ from the ground-plane CoP; the conventions are separate.`));
    if (cop?.report_basis === 'derived-transient-report') result.append(node('p', 'update', savedReport ? 'The ground-plane load center comes from a separate read-only postprocessing report.' : 'The load center comes from a separate read-only postprocessing report. This does not establish that the source contains a saved Full_Car_CoP report.'));
    result.append(node('p', 'update', 'A residual pitching moment can separate STAR’s domain load center from ground-plane CoP. The ground-plane load balance includes drag pitching moment and uses saved wheel rotation axes. The axle coordinates are not CAD verified.'));
    result.append(node('p', 'update', fullDomain
      ? 'This full-domain simulation models the whole car with no symmetry plane. Values are full-car values as saved; nothing is doubled or scaled. Monitoring trends labelled half-domain or 2 × half-domain assume a half car and do not apply to this run. This snapshot does not establish convergence or engineering acceptance.'
      : fromReport ? 'The whole-car ClA is the saved Full Car CLA report’s value with its own reference area; nothing is doubled or scaled. This snapshot does not establish convergence or engineering acceptance.'
      : 'The 2 × half-domain whole-car value is a symmetry-equivalent modeling convention. This snapshot does not establish convergence or engineering acceptance.'));
    if (balance?.status !== 'available') result.append(node('p', 'update', `The load balance cannot be shown because ${({
      'saved-center-of-loads-not-exported': 'the center of loads was not exported', 'geometry-not-qualified': 'the ground and axle geometry are not qualified',
      'axle-axes-not-exported': 'the transverse wheel axes were not exported', 'vertical-force-near-zero': 'the vertical force is near zero',
      'result-not-finite': 'the calculation is not finite'
    })[balance?.reason] || 'qualified evidence is missing'}.`));
    const provenance = node('details'); provenance.append(node('summary', '', 'Snapshot provenance'));
    provenance.append(node('p', '', `Simulation job ${snapshot.job_id} · Saved iteration ${snapshot.source.iteration} · ${snapshot.source.cells.toLocaleString()} cells`));
    if (snapshot.domain?.kind === 'full' || snapshot.domain?.kind === 'half') provenance.append(node('p', '', `Simulated domain: ${snapshot.domain.kind === 'full' ? 'full domain (whole car)' : 'half car'} · ${snapshot.domain.reason}`));
    provenance.append(node('p', 'mesh-hash', `Source SHA-256: ${snapshot.source.sha256}`));
    provenance.append(node('p', 'mesh-hash', `Definition evidence SHA-256: ${snapshot.definition_sha256}`));
    // The public example withholds the extraction job's ID.
    provenance.append(node('p', '', `Read-only extraction${snapshot.extraction.job_id ? ` job ${snapshot.extraction.job_id}` : ''} · Laboratory frame · Recorded ${snapshot.created_at}`));
    provenance.append(node('p', '', 'This is one saved-result sample; it provides no CoP or ClA history. The original and private input copies were unchanged.'));
    result.append(provenance);
    return result;
  }
  function statusMessage(status) {
    if (status?.state === 'queued') return status.reason?.startsWith('waiting: ') ? `CoP ${status.reason}` : 'CoP queued for extraction';
    if (status?.state === 'extracting') return `CoP extracting — results in a few minutes${status.job_id ? ` (Fir job ${status.job_id})` : ''}`;
    if (status?.state === 'unavailable') return `CoP unavailable: ${status.reason || 'extraction unavailable'}`;
    if (status?.state === 'published') return 'CoP published; check metrics to load the saved result';
    return 'CoP not extracted for this run yet';
  }
  function mount(jobId, engineering, onUnauthorized, status) {
    jobId = String(jobId);
    if (sections.has(jobId)) {
      const previous = sections.get(jobId);
      const changed = previous.status?.state !== status?.state;
      previous.status = status;
      if (!previous.hasSnapshot && !previous.loadError && !previous.controller) previous.message.textContent = statusMessage(status);
      if (changed && status?.state === 'published' && !previous.hasSnapshot) previous.load();
      return previous.element;
    }
    const element = node('section', 'engineering-results'), heading = node('div', 'section-heading'), check = node('button', '', 'Check metrics'); check.type = 'button';
    heading.append(node('h3', '', 'Saved aerodynamic metrics'), check);
    const message = node('p', 'update'); message.setAttribute('role', 'status'); message.setAttribute('aria-live', 'polite');
    const content = node('div'); element.append(heading, message, content);
    const entry = {element, message, status, loadError: false, controller: null, sequence: 0, hasSnapshot: false}; sections.set(jobId, entry);
    async function load() {
      entry.controller?.abort();
      const epoch = generation, sequence = ++entry.sequence, controller = new AbortController(); entry.controller = controller;
      const current = () => epoch === generation && sections.get(jobId) === entry && sequence === entry.sequence;
      const timer = setTimeout(() => controller.abort(), 20000);
      entry.loadError = false;
      check.disabled = true; message.textContent = 'Checking saved metrics…';
      try {
        // The dashboard loader owns authentication, validation and per-job
        // request sharing. This consumer's signal never cancels other panels.
        const snapshot = await engineering(jobId, {signal:controller.signal});
        if (!current() || controller.signal.aborted) return;
        if (snapshot === null) { content.replaceChildren(); entry.hasSnapshot = false; message.textContent = statusMessage(entry.status); return; }
        if (snapshot?.job_id !== jobId) throw Error('Snapshot belongs to another run');
        const open = !!content.querySelector('details[open]');
        content.replaceChildren(render(snapshot)); if (open) content.querySelector('details').open = true;
        entry.hasSnapshot = true; message.textContent = `Saved iteration ${snapshot.source.iteration} · Engineering review required`;
      } catch (error) {
        if (!current()) return;
        if ([401, 403].includes(error.status)) { clear(); onUnauthorized?.(error.status); return; }
        entry.loadError = true;
        message.textContent = entry.hasSnapshot ? 'Showing previous snapshot; refresh failed. Try again.' : 'Couldn\'t check metrics exports. Try again.';
      }
      finally { clearTimeout(timer); if (current()) { entry.controller = null; check.disabled = false; } }
    }
    entry.load = load;
    check.addEventListener('click', load); load(); return element;
  }
  function clear() {
    generation++;
    for (const entry of sections.values()) { entry.controller?.abort(); entry.element.replaceChildren(); }
    sections.clear();
  }
  document.addEventListener('aero:signed-out', clear);
  globalThis.AeroEngineering = Object.freeze({mount, clear});
})();
