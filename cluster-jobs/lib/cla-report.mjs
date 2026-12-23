// The live whole-car ClA source (the team, 2026-12-03): the saved "Full Car CLA" force coefficient report, used exactly as
// STAR computes it with the reference area he set. His convention is 0.5 m^2 for a half car against a y=0 symmetry
// plane and 1 m^2 for a full domain, so the report's value is already the whole-car ClA. Nothing here scales it.
//
// Name: the report's presentation name is "Full Car CLA" in any letter case, with spaces or underscores between the
// words ("Full_Car_ClA" is the spelling in the team's saved files). "Full_Car_Cl" (the lift coefficient the fallback
// uses) does not match. Exactly one matching ForceCoefficientReport is required; anything else falls back to today's
// Full_Car_Cl x reference area x domain factor, labelled as a fallback.
//
// The geometry check (InspectSetup's simulated domain) only warns: a proven symmetry plane on y=0 expects 0.5 m^2,
// no symmetry plane (or a proven full domain) expects 1 m^2, and an undetermined domain is not checked.
// Same rule and wording: templates/monitoring.py (live) and postprocess/shared/engineering-results.mjs (finished results).
export const CLA_REPORT_NAME = /^full[ _]{1,3}car[ _]{1,3}cla$/i;
export const CLA_FALLBACK_STATUSES = Object.freeze(['missing', 'ambiguous', 'wrong-type', 'wrong-direction', 'direction-unreadable', 'unreadable']);
const FALLBACK_TEXT = Object.freeze({
  missing: 'no Full Car CLA report in this file',
  ambiguous: 'more than one Full Car CLA report in this file',
  'wrong-type': 'the Full Car CLA report is not a force coefficient report',
  'wrong-direction': 'the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used',
  'direction-unreadable': 'the Full Car CLA report was found but its direction could not be read, so it was not used',
  unreadable: 'the Full Car CLA reference area could not be read',
});
export const CLA_AREA_TOLERANCE = 1e-6;
// Warning only (no fallback): the report's part selection, read from definitions, differs from Full_Car_Cl's. Unreadable
// selections are not checked. Same wording: templates/monitoring.py, postprocess/shared/engineering-results.mjs.
export const CLA_PARTS_WARNING = 'The Full Car CLA report does not cover the same parts as Full_Car_Cl. The value is shown as the report gives it.';
const finite = value => typeof value === 'number' && Number.isFinite(value);

/** {status:'found', name, reference_area_m2[, parts:'same'|'differ']} or {status:<fallback>}; null for anything malformed. */
export function validateClaReport(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  if (value.status === 'found') {
    const area = value.reference_area_m2;
    if (typeof value.name !== 'string' || !CLA_REPORT_NAME.test(value.name) || !finite(area) || area <= 0 || area > 1e6) return null;
    return { status: 'found', name: value.name, reference_area_m2: area, ...(['same', 'differ'].includes(value.parts) ? { parts: value.parts } : {}) };
  }
  return CLA_FALLBACK_STATUSES.includes(value.status) ? { status: value.status } : null;
}

/** Shortest decimal for a reference area, the same digits Python's format(area, '.12g') gives for ordinary values. */
export const areaText = area => String(Number(area.toPrecision(12)));

/** What the inspected geometry expects by the team's convention: 0.5 (half car proven), 1 (no symmetry plane), or null. */
export function expectedClaArea(domain) {
  if (domain?.kind === 'half') return { basis: 'half', expected_area_m2: .5 };
  if (domain?.kind === 'full' || domain?.symmetry_boundaries === 0) return { basis: 'full', expected_area_m2: 1 };
  return { basis: 'undetermined', expected_area_m2: null };
}

export function claMismatchMessage(area, basis) {
  return `Full Car CLA reference area is ${areaText(area)} m², but the setup has ${basis === 'half'
    ? 'a symmetry plane on y=0 (half car: 0.5 m² expected)' : 'no symmetry plane (full domain: 1 m² expected)'}. The value is shown as the report gives it.`;
}

export function claFallbackMessage(status) {
  return `Whole-car ClA fallback (${FALLBACK_TEXT[status] ?? FALLBACK_TEXT.unreadable}): trend derived from Full_Car_Cl × reference area × domain factor.`;
}

/** The pre-submit decision shown in the inspection report and the review: which value the live ClA uses, and the
 *  warning-only geometry check. */
export function claDecision(domain, report) {
  const cla = validateClaReport(report);
  if (!cla || cla.status !== 'found') return { source: 'fallback', status: cla?.status ?? 'missing', message: claFallbackMessage(cla?.status ?? 'missing') };
  const { basis, expected_area_m2: expected } = expectedClaArea(domain);
  const check = expected === null ? 'unchecked' : Math.abs(cla.reference_area_m2 - expected) <= CLA_AREA_TOLERANCE * expected ? 'match' : 'mismatch';
  return { source: 'report', name: cla.name, reference_area_m2: cla.reference_area_m2, expected_area_m2: expected, basis, check,
    ...(check === 'mismatch' ? { warning: claMismatchMessage(cla.reference_area_m2, basis) } : {}),
    ...(cla.parts === 'differ' ? { parts_warning: CLA_PARTS_WARNING } : {}) };
}

export function claDecisionText(decision) {
  if (decision.source !== 'report') return decision.message;
  return `${decision.name} report value as STAR computes it, reference area ${areaText(decision.reference_area_m2)} m²; no factor applied.`;
}

export function claCheckText(decision) {
  if (decision.source !== 'report') return 'Not checked: the live ClA uses the fallback.';
  if (decision.check === 'mismatch') return `Warning: ${decision.warning}`;
  if (decision.check === 'match') return decision.basis === 'half' ? 'Consistent: symmetry plane on y=0 and reference area 0.5 m².'
    : 'Consistent: no symmetry plane and reference area 1 m².';
  return 'Not checked: half car or full domain is undetermined. The value is used as the report gives it.';
}
