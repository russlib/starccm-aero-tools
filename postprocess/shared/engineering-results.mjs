const validJob = value => typeof value === 'string' && /^[1-9][0-9]{0,17}$/.test(value);
const MEDIA_SOURCE_USERS = Object.freeze(['cfdreader', 'cfdops']);

export const MAX_ENGINEERING_BYTES = 64 * 1024;
export const engineeringPath = (job, owner = 'cfdreader') => {
  if (!MEDIA_SOURCE_USERS.includes(owner)) throw Error('Unsupported engineering source account');
  return `engineering-results/${owner}/${job}/snapshot.json`;
};
const finite = value => typeof value === 'number' && Number.isFinite(value);
const positive = value => finite(value) && value > 0;
const hash = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const vector = value => Array.isArray(value) && value.length === 3 && value.every(finite);
const equal = (a, b) => vector(a) && a.every((value, i) => value === b[i]);
const integer = value => Number.isSafeInteger(value) && value >= 0;
const fail = () => { throw Error('Invalid engineering snapshot'); };
// Same rule as the extraction macro's CoolingReports.label: 1..max UTF-16 units, no control characters.
const label = (value, max) => typeof value === 'string' && value.length >= 1 && value.length <= max && !/[\u0000-\u001f\u007f]/.test(value);
const COOLING_UNITS = {'mass-flow': 'kg/s', 'pressure-drop': 'Pa'};
// Half car or full domain, as decided by the extraction macro (the slice videos' rule) and re-derived by qualification.
// Only these fixed reasons pass; older snapshots carry no domain and are half cars, as before.
const DOMAIN_REASON = /^(?:all full-domain conditions hold|car or fluid y bounds unreadable|[1-9][0-9]{0,5} symmetry boundary\(ies\) (?:on y=0|of unknown extent)|car does not reach 0\.1 m to each side of y=0|fluid does not extend beyond the car on both sides in y|domain detection failed \([A-Za-z][A-Za-z0-9]{0,79}\))$/;
export const FULL_DOMAIN_CAR_SIDE_M = .1, FULL_DOMAIN_TOLERANCE_M = .005;
// The saved "Full Car CLA" report (the team's whole-car ClA: reference area 0.5 m² for a half car against y=0, 1 m² for a
// full domain), evaluated as saved by the extraction macro. Same name rule and warning wording as the live trend
// (cluster-jobs/lib/cla-report.mjs, templates/monitoring.py). Snapshots from older macros carry no field.
const CLA_REPORT_NAME = /^full[ _]{1,3}car[ _]{1,3}cla$/i;
const CLA_FALLBACK = {missing:'no Full Car CLA report in this file', ambiguous:'more than one Full Car CLA report in this file',
  'wrong-type':'the Full Car CLA report is not a force coefficient report',
  'wrong-direction':'the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used',
  'direction-unreadable':'the Full Car CLA report was found but its direction could not be read, so it was not used',
  unavailable:'the Full Car CLA report could not be evaluated'};
// Warning only: the report's parts differ from Full_Car_Cl's (same wording as cluster-jobs/lib/cla-report.mjs).
export const CLA_PARTS_WARNING = 'The Full Car CLA report does not cover the same parts as Full_Car_Cl. The value is shown as the report gives it.';
const areaText = area => String(Number(area.toPrecision(12)));

// Saved radiator mass-flow / pressure-drop reports. Optional: snapshots from older macros have no field and keep
// byte-identical output. Values keep the saved report's selection and sign; nothing here scales them.
function validateCoolingReports(rows) {
  if (!Array.isArray(rows) || rows.length > 8) fail();
  return rows.map(r => {
    if (!r || !label(r.name, 80) || !Object.hasOwn(COOLING_UNITS, r.kind) || r.si_unit !== COOLING_UNITS[r.kind] ||
        !label(r.unit, 16) || !finite(r.value) || !finite(r.si_value)) fail();
    const b = r.parts_bounds_m;
    if (b !== null && (!Array.isArray(b) || b.length !== 2 || !b.every(vector) || b[0].some((low, i) => low > b[1][i]))) fail();
    return {name: r.name, kind: r.kind, value: r.value, unit: r.unit, si_value: r.si_value, si_unit: r.si_unit,
      parts_bounds_m: b === null ? null : b.map(v => [...v])};
  });
}

// Whitelist the native evidence contract. Arbitrary report text, paths and storage URLs never pass through.
export function validateEngineeringResults(raw, job) {
  if (!validJob(job) || raw?.schema_version !== 1 || raw.job_id !== job || raw.frame !== 'laboratory' ||
      typeof raw.created_at !== 'string' || raw.created_at.length > 40 ||
      !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(raw.created_at) || !Number.isFinite(Date.parse(raw.created_at)) ||
      new Date(raw.created_at).toISOString().slice(0, 19) !== raw.created_at.slice(0, 19) ||
      !hash(raw.definition_sha256) || !hash(raw.source?.sha256) || !integer(raw.source?.bytes) || raw.source.bytes === 0 ||
      raw.qualification?.version !== 1 || !hash(raw.qualification?.package_inspection_digest) ||
      raw.qualification?.evidence_sha256 !== raw.definition_sha256 ||
      !integer(raw.source?.iteration) || !integer(raw.source?.cells) || raw.source.cells === 0 ||
      !validJob(raw.extraction?.job_id) || raw.extraction.job_id === job || !hash(raw.extraction?.macro_sha256) ||
      !hash(raw.extraction?.package_sha256) || raw.extraction.original_unchanged !== true || raw.extraction.private_copy_unchanged !== true) fail();
  const output = {
    schema_version: 1, job_id: job, created_at: new Date(raw.created_at).toISOString(), frame: 'laboratory',
    source: {sha256: raw.source.sha256, bytes: raw.source.bytes, iteration: raw.source.iteration, cells: raw.source.cells},
    extraction: {job_id: raw.extraction.job_id, macro_sha256: raw.extraction.macro_sha256, package_sha256: raw.extraction.package_sha256, original_unchanged: true, private_copy_unchanged: true},
    // This receipt is emitted by the offline qualifier after its checks; it is not a cryptographic signature.
    qualification: {version:1, package_inspection_digest:raw.qualification.package_inspection_digest, evidence_sha256:raw.qualification.evidence_sha256},
    definition_sha256: raw.definition_sha256, cl: null, cop: null, geometry: null, saved_report_cop: null
  };
  if (raw.domain !== undefined) {
    const d = raw.domain;
    if (!d || !['half', 'full'].includes(d.kind) || typeof d.reason !== 'string' || !DOMAIN_REASON.test(d.reason) ||
        (d.kind === 'full') !== (d.reason === 'all full-domain conditions hold')) fail();
    output.domain = {kind: d.kind, reason: d.reason};
  }
  if (raw.cl !== null) {
    const c = raw.cl;
    if (!c || !finite(c.value) || !positive(c.area_m2) || !positive(c.rho_kg_m3) || !positive(c.velocity_m_s) ||
        !equal(c.direction, [0, 0, -1]) || c.idealization !== false || !hash(c.selection_sha256)) fail();
    output.cl = {value: c.value, area_m2: c.area_m2, rho_kg_m3: c.rho_kg_m3, velocity_m_s: c.velocity_m_s,
      direction: [0, 0, -1], idealization: false, selection_sha256: c.selection_sha256};
  }
  if (raw.cop !== null) {
    const c = raw.cop;
    if (!c || !vector(c.location_m) || !vector(c.force_n) || !vector(c.residual_moment_nm) || !equal(c.direction, [1, 0, 0]) ||
        !equal(c.report_frame_origin_m, [0, 0, 0]) || !finite(c.independent_pitch_moment_nm) || !['PartGeometry', 'ReferencePlane'].includes(c.location_option) ||
        !['saved-report', 'derived-transient-report'].includes(c.report_basis) || c.idealization !== false || !hash(c.selection_sha256)) fail();
    if (c.location_option === 'ReferencePlane' && (!vector(c.reference_plane_origin_m) || !equal(c.reference_plane_normal, [0, 0, 1]))) fail();
    output.cop = {location_m: [...c.location_m], force_n: [...c.force_n], residual_moment_nm: [...c.residual_moment_nm],
      direction: [1, 0, 0], report_frame_origin_m: [0, 0, 0], independent_pitch_moment_nm: c.independent_pitch_moment_nm,
      location_option: c.location_option, report_basis: c.report_basis, idealization: false, selection_sha256: c.selection_sha256,
      ...(c.location_option === 'ReferencePlane' ? {reference_plane_origin_m:[...c.reference_plane_origin_m], reference_plane_normal:[0, 0, 1]} : {})};
  }
  if (raw.geometry !== null) {
    const g = raw.geometry;
    if (!g || !vector(g.front_axle_m) || !vector(g.rear_axle_m) || !finite(g.ground_z_m) ||
        !Array.isArray(g.car_bounds_m) || g.car_bounds_m.length !== 2 || !g.car_bounds_m.every(vector) ||
        !Array.isArray(g.volume_bounds_m) || g.volume_bounds_m.length !== 6 || !g.volume_bounds_m.every(finite) ||
        g.source_sha256 !== raw.source.sha256 || !hash(g.proof_sha256) ||
        g.axle_basis !== 'saved-wheel-rotation-axes' || !['simulated-half', 'unknown', 'full-domain'].includes(g.scope)) fail();
    // A full domain has no symmetry plane (null, no plane extent) and must be the recorded domain kind; anything else keeps y = 0.
    const full = g.scope === 'full-domain';
    if (full ? g.symmetry_y_m !== null || g.symmetry_bounds_y_m !== undefined || output.domain?.kind !== 'full'
      : g.symmetry_y_m !== 0 || output.domain?.kind === 'full') fail();
    for (let i = 0; i < 3; i++) if (g.car_bounds_m[0][i] > g.car_bounds_m[1][i] || g.volume_bounds_m[i] >= g.volume_bounds_m[i + 3]) fail();
    if (g.axle_axis_vectors !== undefined && (!Array.isArray(g.axle_axis_vectors) || g.axle_axis_vectors.length !== 2 || !g.axle_axis_vectors.every(vector))) fail();
    // Measured y extent of the symmetry boundary (qualification keeps it within 0.1 mm of 0). Older snapshots omit it.
    const plane = g.symmetry_bounds_y_m;
    if (plane !== undefined && (!Array.isArray(plane) || plane.length !== 2 || !plane.every(finite) || plane[0] > plane[1])) fail();
    output.geometry = {front_axle_m: [...g.front_axle_m], rear_axle_m: [...g.rear_axle_m], ground_z_m: g.ground_z_m,
      car_bounds_m: g.car_bounds_m.map(v => [...v]), volume_bounds_m: [...g.volume_bounds_m], symmetry_y_m: full ? null : 0,
      source_sha256: g.source_sha256, proof_sha256: g.proof_sha256, axle_basis: g.axle_basis, scope: g.scope,
      ...(g.axle_axis_vectors ? {axle_axis_vectors: g.axle_axis_vectors.map(v => [...v])} : {}),
      ...(plane ? {symmetry_bounds_y_m: [...plane]} : {})};
  }
  if (output.cl && output.cop) {
    if (output.cl.selection_sha256 !== output.cop.selection_sha256) fail();
    const {cl, cop} = output, expected = .5 * cl.rho_kg_m3 * cl.velocity_m_s ** 2 * cl.value * cl.area_m2;
    if (!finite(expected) || Math.abs(expected + cop.force_n[2]) > 1e-6 * Math.max(1, Math.abs(expected), Math.abs(cop.force_n[2]))) fail();
  }
  if (output.cop) {
    const c = output.cop, g = output.geometry;
    if (c.location_option === 'ReferencePlane' && g && (Math.abs(c.reference_plane_origin_m[0]) > 1e-6 || Math.abs(c.reference_plane_origin_m[1]) > 1e-6 || Math.abs(c.reference_plane_origin_m[2] - g.ground_z_m) > 1e-6)) fail();
    const reconstructed = c.residual_moment_nm[1] + c.location_m[2] * c.force_n[0] - c.location_m[0] * c.force_n[2];
    const length = g ? g.car_bounds_m[1][0] - g.car_bounds_m[0][0] : Math.max(1, ...c.location_m.map(Math.abs));
    const forceLength = Math.hypot(...c.force_n) * length;
    if (!finite(reconstructed) || !finite(forceLength) || Math.abs(reconstructed - c.independent_pitch_moment_nm) > 1e-6 * Math.max(1, Math.abs(reconstructed), Math.abs(c.independent_pitch_moment_nm), forceLength)) fail();
  }
  if (raw.saved_report_cop !== undefined && raw.saved_report_cop !== null) {
    const c = raw.saved_report_cop;
    if (!c || c.name !== 'Full_Car_CoP' || !finite(c.value_m) || !vector(c.location_m) ||
        !['PartGeometry', 'ReferencePlane'].includes(c.location_option) || !equal(c.direction, [1, 0, 0]) ||
        !equal(c.report_frame_origin_m, [0, 0, 0]) || c.idealization !== false || !hash(c.selection_sha256) ||
        Math.abs(c.value_m - c.location_m[0]) > 1e-9 * Math.max(1, Math.abs(c.value_m), Math.abs(c.location_m[0])) ||
        output.cl && c.selection_sha256 !== output.cl.selection_sha256 || output.cop && c.selection_sha256 !== output.cop.selection_sha256) fail();
    output.saved_report_cop = {name:'Full_Car_CoP', value_m:c.value_m, location_m:[...c.location_m], location_option:c.location_option,
      direction:[1, 0, 0], report_frame_origin_m:[0, 0, 0], idealization:false, selection_sha256:c.selection_sha256};
  }
  if (raw.cooling_reports !== undefined) output.cooling_reports = validateCoolingReports(raw.cooling_reports);
  if (raw.cla_report !== undefined) {
    const c = raw.cla_report;
    if (c && Object.hasOwn(CLA_FALLBACK, c.status) && Object.keys(c).length === 1) output.cla_report = {status: c.status};
    else if (!c || typeof c.name !== 'string' || !CLA_REPORT_NAME.test(c.name) || !finite(c.value) || !positive(c.reference_area_m2) ||
      c.reference_area_m2 > 1e6 || (c.parts !== undefined && !['same', 'differ'].includes(c.parts))) fail();
    else output.cla_report = {name: c.name, value: c.value, reference_area_m2: c.reference_area_m2, ...(c.parts ? {parts: c.parts} : {})};
  }
  // Reports the extraction did not emit (successful rows beyond its cap, or beyond its examination bound).
  if (raw.cooling_reports_omitted !== undefined) {
    if (!output.cooling_reports || !Number.isSafeInteger(raw.cooling_reports_omitted) || raw.cooling_reports_omitted < 0 || raw.cooling_reports_omitted > 1e6) fail();
    output.cooling_reports_omitted = raw.cooling_reports_omitted;
  }
  return output;
}

// Example value: set your own car's design wheelbase.
const DESIGN_WHEELBASE_M = 1.700;

// Reference shares require the same qualified ground-plane equivalent as saved shares.
export function deriveReferenceBalance(balance, geometry) {
  const label = `${DESIGN_WHEELBASE_M * 1000} mm design wheelbase (front axle fixed)`;
  if (balance?.status !== 'available' || !finite(balance.ground_equivalent_x_m) ||
      !finite(geometry?.front_axle_m?.[0]) || !positive(balance.wheelbase_m))
    return {status:'unavailable', label};
  const front = geometry.front_axle_m[0], rear = front - DESIGN_WHEELBASE_M;
  const share = 100 * (balance.ground_equivalent_x_m - rear) / DESIGN_WHEELBASE_M;
  if (![rear, share].every(finite) || front <= rear) return {status:'unavailable', label};
  return {status:'available', label, front_axle_x_m:front, rear_axle_x_m:rear, wheelbase_m:DESIGN_WHEELBASE_M,
    matches_saved_span:Math.abs(balance.wheelbase_m - DESIGN_WHEELBASE_M) <= .001 + 1e-12,
    ground_equivalent_x_m:balance.ground_equivalent_x_m, front_percent:share, rear_percent:100 - share,
    outside_axle_span:share < 0 || share > 100};
}

export function deriveEngineeringResults(snapshot) {
  const {cl, cop, geometry: g} = snapshot, tolerance = 1e-6;
  const half = !!g && g.scope === 'simulated-half' && g.car_bounds_m[0][1] < -tolerance && Math.abs(g.car_bounds_m[1][1]) <= tolerance &&
    g.volume_bounds_m[1] < -tolerance && Math.abs(g.volume_bounds_m[4]) <= tolerance;
  // A qualified full domain already simulates the whole car: its saved values are full-car values, never scaled.
  const full = !half && !!g && g.scope === 'full-domain' && snapshot.domain?.kind === 'full' &&
    g.car_bounds_m[0][1] <= -FULL_DOMAIN_CAR_SIDE_M && g.car_bounds_m[1][1] >= FULL_DOMAIN_CAR_SIDE_M &&
    g.volume_bounds_m[1] < g.car_bounds_m[0][1] - FULL_DOMAIN_TOLERANCE_M && g.volume_bounds_m[4] > g.car_bounds_m[1][1] + FULL_DOMAIN_TOLERANCE_M;
  const factor = half ? 2 : full ? 1 : null;
  const area = cl ? cl.value * cl.area_m2 : null, q = cl ? .5 * cl.rho_kg_m3 * cl.velocity_m_s ** 2 : null;
  let vertical = cl && finite(area) && positive(q) && (!half || finite(2 * area)) ? {
    status: 'available', cl: cl.value, domain_cla_m2: area, dynamic_pressure_pa: q,
    whole_car_cla_m2: half ? 2 * area : full ? area : null, whole_car_factor: factor,
    scope: half ? 'symmetry-equivalent whole car (2 × simulated half)' : full ? 'full car as saved (full-domain simulation, not scaled)' : 'simulated domain; whole-car scope unavailable'
  } : {status: 'unavailable', reason: cl ? 'normalization-not-finite' : 'vertical-coefficient-not-exported'};
  if (vertical.status === 'available' && snapshot.cla_report) vertical = {...vertical, ...wholeCarClaFromReport(snapshot, factor)};
  // Laboratory +x is forward: aerodynamic drag acts in -x. Reuse the saved
  // coefficient's dynamic pressure and the very same qualified half-domain test.
  const dragArea = cop && positive(q) ? -cop.force_n[0] / q : null;
  const drag = finite(dragArea) && (!half || finite(2 * dragArea)) ? {
    status:'available', domain_cda_m2:dragArea, dynamic_pressure_pa:q,
    whole_car_cda_m2:half ? 2 * dragArea : full ? dragArea : null, whole_car_factor:factor,
    scope:vertical.scope
  } : {status:'unavailable', reason:'saved-drag-normalization-unavailable'};
  let balance = {status: 'unavailable', reason: !cop ? 'saved-center-of-loads-not-exported' : 'geometry-not-qualified'};
  if (cop && g && !g.axle_axis_vectors) balance.reason = 'axle-axes-not-exported';
  const transverse = g?.axle_axis_vectors?.every(v => Math.abs(v[0]) <= tolerance && Math.abs(v[2]) <= tolerance && Math.abs(Math.abs(v[1]) - 1) <= tolerance);
  const span = g ? g.front_axle_m[0] - g.rear_axle_m[0] : 0;
  const floor = g && Math.abs(g.volume_bounds_m[2] - g.ground_z_m) <= tolerance && g.car_bounds_m[0][2] >= g.ground_z_m - tolerance;
  const inside = g && [g.front_axle_m, g.rear_axle_m].every(v => v.every((n, i) => n >= g.car_bounds_m[0][i] - tolerance && n <= g.car_bounds_m[1][i] + tolerance));
  if (cop && g && transverse && span > tolerance && floor && inside) {
    const [x, , z] = cop.location_m, [fx, , fz] = cop.force_n;
    const threshold = 1e-9 * Math.max(1, ...cop.force_n.map(Math.abs));
    if (Math.abs(fz) <= threshold) balance = {status: 'unavailable', reason: 'vertical-force-near-zero'};
    else {
      const my = cop.residual_moment_nm[1] + z * fx - x * fz;
      const equivalent = (g.ground_z_m * fx - my) / fz;
      const front = 100 * (equivalent - g.rear_axle_m[0]) / span;
      balance = [my, equivalent, front].every(finite) ? {status: 'available', ground_equivalent_x_m: equivalent,
        front_percent: front, rear_percent: 100 - front, outside_axle_span: front < 0 || front > 100,
        origin_pitch_moment_nm: my, ground_z_m: g.ground_z_m, wheelbase_m: span,
        basis: 'aerodynamic axle-load equivalent including drag pitching moment; saved wheel rotation axes'} : {status: 'unavailable', reason: 'result-not-finite'};
    }
  }
  return {vertical, drag, saved_cop: cop ? {status: 'available', location_m: [...cop.location_m], location_option: cop.location_option, report_basis: cop.report_basis} : {status: 'unavailable'}, balance, reference_balance:deriveReferenceBalance(balance, g),
    ...(snapshot.cooling_reports ? {cooling: deriveCooling(snapshot.cooling_reports, half, g, full)} : {}),
    ...(snapshot.cooling_reports_omitted ? {cooling_omitted: snapshot.cooling_reports_omitted} : {})};
}

// Newer macros: the whole-car ClA is the saved Full Car CLA report's value as is, with its reference area. The qualified
// geometry above (factor 2: the measured symmetry plane on y=0; factor 1: a proven full domain) only warns when that area
// is not the convention's 0.5 or 1 m²; anything else is not checked. Without the report the Cl × area derivation above
// stays, labelled as the fallback. whole_car_factor and scope keep describing the geometry (CdA and comparisons use it).
export function wholeCarClaFromReport(snapshot, factor) {
  const report = snapshot.cla_report;
  if (!report?.name) return {cla_source: 'fallback', cla_fallback: CLA_FALLBACK[report?.status] || CLA_FALLBACK.unavailable};
  const basis = factor === 2 ? 'half' : factor === 1 ? 'full' : null;
  const expected = basis === 'half' ? .5 : basis === 'full' ? 1 : null, area = report.reference_area_m2;
  const status = expected === null ? 'unchecked' : Math.abs(area - expected) <= 1e-6 * expected ? 'match' : 'mismatch';
  return {whole_car_cla_m2: report.value, cla_source: 'full-car-cla-report', cla_report: {name: report.name, reference_area_m2: area},
    ...(report.parts === 'differ' ? {cla_parts_warning: CLA_PARTS_WARNING} : {}),
    cla_check: {status, expected_area_m2: expected, ...(status === 'mismatch' ? {warning: `Full Car CLA reference area is ${areaText(area)} m², but the setup has ${basis === 'half'
      ? 'a symmetry plane on y=0 (half car: 0.5 m² expected)' : 'no symmetry plane (full domain: 1 m² expected)'}. The value is shown as the report gives it.`} : {})}};
}

// Cooling reports are never doubled, unlike whole-car forces. A pressure drop is intensive. A mass flow is the saved
// selection's own flow: when that selection lies wholly on the simulated side of the measured symmetry plane, with at
// least COOLING_PLANE_CLEARANCE_M to spare, it is one complete device, not half of one. The clearance is ten times the 0.1 mm planarity tolerance qualification accepts. Without a
// measured plane position, a selection that touches or straddles the plane, or no qualified half model, the value is
// labelled as the simulated-domain value. In a qualified full domain a mass flow is the whole car's own flow as saved.
export const COOLING_PLANE_CLEARANCE_M = 1e-3;
export function deriveCooling(rows, half, geometry, full = false) {
  const plane = geometry?.symmetry_bounds_y_m;
  const clear = bounds => !!half && Array.isArray(plane) && plane.length === 2 && plane.every(finite) && Array.isArray(bounds) &&
    finite(bounds[1]?.[1]) && bounds[1][1] < plane[0] - COOLING_PLANE_CLEARANCE_M;
  return rows.map(r => ({name: r.name, kind: r.kind, si_value: r.si_value, si_unit: r.si_unit, value: r.value, unit: r.unit, whole_car_factor: null,
    basis: r.kind === 'pressure-drop' ? 'pressure-difference' : full ? 'full-domain' : clear(r.parts_bounds_m) ? 'one-side-device' : 'simulated-domain'}));
}

export function publicEngineeringResults(snapshot) {
  return {...snapshot, derived: deriveEngineeringResults(snapshot), review_status: 'engineering-review-required', sample_kind: 'saved-result-snapshot'};
}
