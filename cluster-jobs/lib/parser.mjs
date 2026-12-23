import { InputError } from './validation.mjs';
import { CLA_PARTS_WARNING, claCheckText, claDecision, claDecisionText, validateClaReport } from './cla-report.mjs';

const privateGlobalText = /(?:[a-z]:[\\/]|\\\\|(?:^|[\s"'])\/(?:home|users|tmp|scratch|project|mnt|etc|var)\/|https?:\/\/|\b(?:password|passwd|secret|api[_ -]?key|access[_ -]?token|bearer)\b|\.(?:sim|csv|stl|step|iges|dat|txt|key|pem)(?:$|[\s"']))/i;
// JSON.parse accepts repeated object keys. Native selectors must have one unambiguous name.
function duplicateGlobalKeys(json) {
  const keys = new Set();
  let depth = 0;
  for (let i = 0; i < json.length; i++) {
    const char = json[i];
    if (char === '{' || char === '[') depth++;
    else if (char === '}' || char === ']') depth--;
    else if (char === '"') {
      const start = i++;
      for (; i < json.length; i++) {
        if (json[i] === '\\') i++;
        else if (json[i] === '"') break;
      }
      if (depth === 1 && /^\s*:/.test(json.slice(i + 1))) {
        const key = JSON.parse(json.slice(start, i + 1));
        if (keys.has(key)) return true;
        keys.add(key);
      }
    }
  }
  return false;
}
function parseGlobalParameters(rows = []) {
  const names = new Set();
  if (rows.length > 2000) throw new InputError('Global parameter inventory exceeds the supported size.');
  return rows.map(row => {
    let parameter;
    try { parameter = JSON.parse(row.value); } catch { throw new InputError('Global parameter inventory is invalid.'); }
    const text = (value, max) => typeof value === 'string' && value.length <= max && !/[\x00-\x1f\x7f]/.test(value) && !privateGlobalText.test(value);
    const finite = value => typeof value === 'number' && Number.isFinite(value);
    if (row.label !== 'Parameter' || !parameter || Array.isArray(parameter) || typeof parameter !== 'object' || duplicateGlobalKeys(row.value)
      || Object.keys(parameter).sort().join(',') !== 'kind,name,si_value,status,units,value'
      || !text(parameter.name, 160) || !parameter.name.trim() || !text(parameter.units, 40)
      || !['scalar', 'vector'].includes(parameter.kind) || !['resolved', 'unresolved'].includes(parameter.status)
      || names.has(parameter.name)) throw new InputError('Global parameter inventory is invalid or ambiguous.');
    const validValue = parameter.kind === 'scalar' ? finite : value => Array.isArray(value) && value.length === 3 && value.every(finite);
    if (parameter.status === 'resolved' ? !validValue(parameter.value) || !validValue(parameter.si_value)
      : parameter.value !== null || parameter.si_value !== null) throw new InputError('Global parameter values are invalid.');
    names.add(parameter.name);
    return parameter;
  });
}

export function parseInspectionLog(text) {
  if (typeof text !== 'string' || text.length > 8 * 1024 ** 2) throw new InputError('Inspection output exceeds the supported size.');
  const sections = [];
  let begun = false;
  let ended = false;
  for (const raw of text.replace(/^\uFEFF/, '').split(/\r?\n/)) {
    const line = raw;
    if (line === 'AERO_INSPECT_BEGIN') {
      if (begun || ended) throw new InputError('Inspection output has repeated markers.');
      begun = true;
    } else if (line === 'AERO_INSPECT_END') {
      if (!begun || ended) throw new InputError('Inspection output has invalid markers.');
      ended = true;
    } else if (line.startsWith('AERO_INSPECT\t')) {
      if (!begun || ended) throw new InputError('Inspection rows are outside the completed report.');
      const fields = line.split('\t');
      if (fields.length !== 4 || fields.some(field => field.length > 4096) || !fields[1] || !fields[2]) {
        throw new InputError('Inspection output contains a malformed row.');
      }
      if (sections.reduce((count, section) => count + section.rows.length, 0) >= 20000) throw new InputError('Inspection output contains too many rows.');
      let section = sections.find(item => item.name === fields[1]);
      if (!section) { section = { name: fields[1], rows: [] }; sections.push(section); }
      section.rows.push({ label: fields[2], value: fields[3] });
    }
  }
  if (!begun || !ended || !sections.length) throw new InputError('Inspection did not produce a complete report.');
  const saved = sections.find(section => section.name === 'Saved state');
  const value = label => saved?.rows.find(row => row.label === label)?.value;
  const integer = label => {
    const raw = value(label);
    return /^\d+$/.test(raw ?? '') && Number.isSafeInteger(Number(raw)) ? Number(raw) : 'unknown';
  };
  const initialized = value('Initialized')?.toLowerCase();
  const contractRows = sections.find(section => section.name === 'Saved contract')?.rows;
  let saved_state = null;
  if (contractRows) {
    if (contractRows.length !== 1 || contractRows[0].label !== 'Contract') throw new InputError('Saved-state contract is ambiguous.');
    try { saved_state = JSON.parse(contractRows[0].value); } catch { throw new InputError('Saved-state contract is invalid.'); }
    if (!saved_state || typeof saved_state !== 'object' || Array.isArray(saved_state)) throw new InputError('Saved-state contract is invalid.');
  }
  const global_parameters = parseGlobalParameters(sections.find(section => section.name === 'Global parameters')?.rows);
  const domainRows = sections.find(section => section.name === 'Simulated domain')?.rows || [];
  const domainValue = label => { const rows = domainRows.filter(row => row.label === label); return rows.length === 1 ? rows[0].value : null; };
  // Absent from older inspections; anything malformed is dropped and the run's domain stays undetermined.
  const simulated_domain = validateSimulatedDomain({ kind: domainValue('Kind'), reason: domainValue('Reason'),
    ...(domainValue('Detail') !== null ? { detail: domainValue('Detail') } : {}),
    ...(domainValue('Fluid parts') !== null ? { fluid_parts: domainValue('Fluid parts') } : {}),
    ...(domainValue('Symmetry boundaries') !== null ? { symmetry_boundaries: /^\d{1,6}$/.test(domainValue('Symmetry boundaries')) ? Number(domainValue('Symmetry boundaries')) : null } : {}) });
  // The preview shows the decision as used: an unproven "half" (or any unreadable record) reads as undetermined.
  const shownKind = simulated_domain?.kind ?? 'undetermined';
  for (const row of domainRows) {
    if (row.label === 'Kind') row.value = shownKind;
    if (row.label === 'Evidence') row.value = row.value.replace(/^AERO_DOMAIN_KIND=\S*/, `AERO_DOMAIN_KIND=${shownKind}`);
  }
  // The saved "Full Car CLA" report (InspectSetup ClaReport), absent from older inspections. The decision and the
  // warning-only geometry check are added as rows so the inspection report shows them before submit.
  const claSection = sections.find(section => section.name === 'Whole-car ClA');
  let cla_report = null;
  if (claSection) {
    const claValue = label => { const rows = claSection.rows.filter(row => row.label === label); return rows.length === 1 ? rows[0].value : null; };
    const area = claValue('Reference area m2');
    cla_report = validateClaReport({ status: claValue('Status'), name: claValue('Report'),
      reference_area_m2: area !== null && /^[0-9][0-9.Ee+-]{0,30}$/.test(area) ? Number(area) : null, parts: claValue('Report parts') }) ?? { status: 'unreadable' };
    const decision = claDecision(simulated_domain, cla_report);
    claSection.rows = claSection.rows.filter(row => !['Live whole-car ClA', 'Domain check', 'Direction check', 'Parts check'].includes(row.label));
    claSection.rows.push({ label: 'Live whole-car ClA', value: claDecisionText(decision) }, { label: 'Domain check', value: claCheckText(decision) });
    // The report's saved force direction as read: InspectSetup accepts only laboratory -z (downforce).
    const direction = claValue('Report direction');
    if (direction !== null) claSection.rows.push({ label: 'Direction check', value: cla_report.status !== 'wrong-direction'
      ? 'Downforce: laboratory -z.' : `Not used: force direction ${direction} is not laboratory -z (downforce).` });
    // Warning only: the report's parts against Full_Car_Cl's, when both selections were readable.
    if (cla_report.parts) claSection.rows.push({ label: 'Parts check', value: cla_report.parts === 'same' ? 'Same parts as Full_Car_Cl.' : `Warning: ${CLA_PARTS_WARNING}` });
  }
  // Coupled or segregated flow solver (InspectSetup.flowSolver), absent from older inspections. Anything malformed is
  // dropped (the solver reads as undetermined); the preview shows the solver as used. Information only: no default uses it.
  const flowSection = sections.find(section => section.name === 'Flow solver');
  let flow_solver = null;
  if (flowSection) {
    const flowValue = label => { const rows = flowSection.rows.filter(row => row.label === label); return rows.length === 1 ? rows[0].value : null; };
    flow_solver = validateFlowSolver({ solver: flowValue('Solver'), reason: flowValue('Reason') });
    for (const row of flowSection.rows) if (row.label === 'Solver') row.value = flow_solver?.solver ?? 'undetermined';
  }
  return { sections, saved_state, global_parameters, ...(simulated_domain ? { simulated_domain } : {}), ...(cla_report ? { cla_report } : {}),
    ...(flow_solver ? { flow_solver } : {}), summary: {
    iteration: integer('Iteration'),
    initialized: initialized === 'true' || initialized === 'yes' ? true : initialized === 'false' || initialized === 'no' ? false : 'unknown',
    cells: integer('Cells'),
  } };
}

// The inspection's half car / full domain decision (InspectSetup.simulatedDomain, the engineering extraction's
// DomainKind rule on read-only saved definitions). Fixed reasons only; the kind must agree with the reason: full only
// when all full-domain conditions hold, half only for a symmetry boundary on y=0, anything else undetermined (a
// legacy "half" with another reason is read as undetermined). An optional detail names the failing call, exception
// class and message (bounded, no control characters); it stays in the job's plan.json and is never published.
const DOMAIN_REASON = /^(?:all full-domain conditions hold|car or fluid y bounds unreadable|[1-9][0-9]{0,5} symmetry boundary\(ies\) (?:on y=0|of unknown extent)|car does not reach 0\.1 m to each side of y=0|fluid does not extend beyond the car on both sides in y|domain detection failed \([A-Za-z][A-Za-z0-9]{0,79}\))$/;
const HALF_EVIDENCE = /^[1-9][0-9]{0,5} symmetry boundary\(ies\) on y=0$/;
export function validateSimulatedDomain(value) {
  if (!value || typeof value !== 'object' || typeof value.reason !== 'string' || !DOMAIN_REASON.test(value.reason)) return null;
  const kind = value.reason === 'all full-domain conditions hold' ? 'full' : HALF_EVIDENCE.test(value.reason) ? 'half' : 'undetermined';
  if (!(value.kind === kind || kind === 'undetermined' && value.kind === 'half')) return null;
  const bounded = text => typeof text === 'string' && text.length >= 1 && text.length <= 300 && !/[\x00-\x1f\x7f]/.test(text) ? text : null;
  const detail = bounded(value.detail), fluidParts = bounded(value.fluid_parts);
  // fluid_parts: how each fluid-region part was accounted for (outer, cutter, simple-block, unaccounted) and the count of
  // cutters reused as fluid regions, which read-only definitions cannot bound.
  // symmetry_boundaries: how many symmetry boundaries the fluid regions have, recorded only when the read completed. 0 is
  // the "no symmetry plane" evidence for the Full Car CLA reference-area warning; a half car has at least one.
  const count = value.symmetry_boundaries;
  const symmetry = Number.isSafeInteger(count) && count >= 0 && count <= 999999 && !(kind === 'half' && count === 0) ? count : null;
  return { kind, reason: value.reason, ...(detail ? { detail } : {}), ...(fluidParts ? { fluid_parts: fluidParts } : {}),
    ...(symmetry !== null ? { symmetry_boundaries: symmetry } : {}) };
}

// The inspection's flow solver (InspectSetup.flowSolver): coupled or segregated only when every physics continuum used by
// a region that has a flow model agrees; fixed reasons only, and the solver must agree with the reason.
const FLOW_REASON = /^(?:(coupled|segregated) flow model in [1-9][0-9]{0,5} region continuum\(s\)|both coupled and segregated flow models|no flow model in the regions' physics|flow solver detection failed \([A-Za-z][A-Za-z0-9]{0,79}\))$/;
export function validateFlowSolver(value) {
  if (!value || typeof value !== 'object' || typeof value.reason !== 'string') return null;
  const match = FLOW_REASON.exec(value.reason);
  const solver = match ? match[1] ?? 'undetermined' : null;
  return solver !== null && value.solver === solver ? { solver, reason: value.reason } : null;
}
