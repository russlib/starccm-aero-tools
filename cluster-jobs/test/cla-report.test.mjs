import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFile, mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseInspectionLog } from '../lib/parser.mjs';
import { buildPackage } from '../lib/fir-package.mjs';
import { CLA_REPORT_NAME, validateClaReport, expectedClaArea, claDecision, claDecisionText, claCheckText, claFallbackMessage, claMismatchMessage, areaText } from '../lib/cla-report.mjs';
import { runFields } from './fixtures.mjs';

// The live whole-car ClA is the saved "Full Car CLA" report exactly as STAR computes it, with the reference area the team set
// (0.5 m^2 half car, 1 m^2 full domain). No factor is applied; the geometry check only warns; without the report the
// trend falls back to Full_Car_Cl x reference area x domain factor, labelled. Plans without the field are unchanged.
const root = fileURLToPath(new URL('../', import.meta.url));
const templates = path.join(root, 'templates');
const HALF = { kind: 'half', reason: '1 symmetry boundary(ies) on y=0' };
const FULL = { kind: 'full', reason: 'all full-domain conditions hold' };
const UNDETERMINED = { kind: 'undetermined', reason: 'car extent not readable read-only' };
function python(program, args = []) {
  const result = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3'] : []), '-c', program, templates, ...args],
    { encoding: 'utf8', windowsHide: true, timeout: 30000 });
  assert.equal(result.status, 0, result.stderr);
  return result.stdout.trim();
}
const block = (source, start, end) => {
  const from = source.indexOf(start);
  assert.ok(from >= 0, start);
  const to = source.indexOf(end, from);
  assert.ok(to > from, end);
  return source.slice(from, to + end.length);
};
const log = sections => ['AERO_INSPECT_BEGIN', 'AERO_INSPECT\tSaved state\tIteration\t0',
  ...Object.entries(sections).flatMap(([section, rows]) => rows.map(([label, value]) => `AERO_INSPECT\t${section}\t${label}\t${value}`)), 'AERO_INSPECT_END'].join('\n');
function plan(localInspection) {
  const source = { path: 'C:\\Cases\\original.sim', sha256: 'a'.repeat(64), size_bytes: 100 };
  return { id: randomUUID(), mode: 'solve', source, resources: { cores: 48, ram_gib: 256, hours: 2 }, target_iterations: 1000,
    mesh_operations: [], ...runFields('solve', source), ...(localInspection === undefined ? {} : { local_inspection: localInspection }) };
}

test('the report is matched by presentation name: Full Car CLA in any case, spaces or underscores; never Full_Car_Cl', () => {
  for (const name of ['Full Car CLA', 'Full_Car_ClA', 'full car cla', 'FULL__CAR__CLA', 'Full _Car_ CLA'])
    assert.ok(CLA_REPORT_NAME.test(name), name);
  for (const name of ['Full_Car_Cl', 'Full_Car_ClA_2', 'Full Car CLA ', ' Full Car CLA', 'FullCarCLA', 'Full-Car-CLA', 'Full Car Cl A', 'Full    Car CLA'])
    assert.ok(!CLA_REPORT_NAME.test(name), name);
  assert.deepEqual(validateClaReport({ status: 'found', name: 'Full_Car_ClA', reference_area_m2: .5, extra: 1 }), { status: 'found', name: 'Full_Car_ClA', reference_area_m2: .5 });
  for (const bad of [{ status: 'found', name: 'Full_Car_Cl', reference_area_m2: .5 }, { status: 'found', name: 'Full_Car_ClA', reference_area_m2: 0 },
    { status: 'found', name: 'Full_Car_ClA', reference_area_m2: Number.NaN }, { status: 'found', name: 'Full_Car_ClA', reference_area_m2: '0.5' },
    { status: 'found', name: 'Full_Car_ClA' }, { status: 'guessed' }, [], null, 'found'])
    assert.equal(validateClaReport(bad), null, JSON.stringify(bad));
  for (const status of ['missing', 'ambiguous', 'wrong-type', 'wrong-direction', 'direction-unreadable', 'unreadable']) assert.deepEqual(validateClaReport({ status, detail: 'x' }), { status });
});

test('rules: half car at 0.5 and full domain at 1 match; a mismatch either way only warns; undetermined is not checked', () => {
  const found = area => ({ status: 'found', name: 'Full_Car_ClA', reference_area_m2: area });
  const half = claDecision(HALF, found(.5));
  assert.deepEqual(half, { source: 'report', name: 'Full_Car_ClA', reference_area_m2: .5, expected_area_m2: .5, basis: 'half', check: 'match' });
  assert.equal(claDecisionText(half), 'Full_Car_ClA report value as STAR computes it, reference area 0.5 m²; no factor applied.');
  assert.equal(claCheckText(half), 'Consistent: symmetry plane on y=0 and reference area 0.5 m².');
  const full = claDecision(FULL, found(1));
  assert.equal(full.check, 'match'); assert.equal(full.expected_area_m2, 1);
  assert.equal(claCheckText(full), 'Consistent: no symmetry plane and reference area 1 m².');
  // No symmetry plane at all (a completed read counted 0) is the full-domain expectation even when the kind is undetermined.
  assert.equal(claDecision({ ...UNDETERMINED, symmetry_boundaries: 0 }, found(1)).check, 'match');
  const halfAtOne = claDecision(HALF, found(1));
  assert.equal(halfAtOne.check, 'mismatch'); assert.equal(halfAtOne.reference_area_m2, 1);
  assert.equal(halfAtOne.warning, 'Full Car CLA reference area is 1 m², but the setup has a symmetry plane on y=0 (half car: 0.5 m² expected). The value is shown as the report gives it.');
  const fullAtHalf = claDecision(FULL, found(.5));
  assert.equal(fullAtHalf.check, 'mismatch'); assert.equal(fullAtHalf.reference_area_m2, .5);
  assert.equal(fullAtHalf.warning, 'Full Car CLA reference area is 0.5 m², but the setup has no symmetry plane (full domain: 1 m² expected). The value is shown as the report gives it.');
  assert.equal(claDecision({ ...UNDETERMINED, symmetry_boundaries: 0 }, found(.5)).check, 'mismatch');
  for (const domain of [UNDETERMINED, { ...UNDETERMINED, symmetry_boundaries: 2 }, null, undefined]) {
    const decision = claDecision(domain, found(.73));
    assert.equal(decision.check, 'unchecked'); assert.equal(decision.warning, undefined); assert.equal(decision.reference_area_m2, .73);
  }
  assert.equal(claDecision(HALF, found(.5 * (1 + 5e-7))).check, 'match');
  assert.equal(claDecision(HALF, found(.5 * (1 + 5e-6))).check, 'mismatch');
  assert.deepEqual(expectedClaArea(HALF), { basis: 'half', expected_area_m2: .5 });
  assert.equal(areaText(1.1234567890123456), '1.12345678901');
  assert.equal(areaText(.5), '0.5');
  for (const status of ['missing', 'ambiguous', 'wrong-type', 'wrong-direction', 'direction-unreadable', 'unreadable']) {
    const decision = claDecision(HALF, { status });
    assert.equal(decision.source, 'fallback'); assert.equal(decision.message, claFallbackMessage(status));
    assert.match(decision.message, /^Whole-car ClA fallback \(.+\): trend derived from Full_Car_Cl × reference area × domain factor\.$/);
  }
  assert.equal(claDecision(HALF, null).message, claFallbackMessage('missing'));
  assert.equal(claMismatchMessage(.5, 'half'), 'Full Car CLA reference area is 0.5 m², but the setup has a symmetry plane on y=0 (half car: 0.5 m² expected). The value is shown as the report gives it.');
});

test('inspection report: the Whole-car ClA section shows the decision before submit and reaches plan.json for this file only', () => {
  const domain = [['Kind', 'half'], ['Reason', HALF.reason], ['Symmetry boundaries', '1']];
  const parsed = parseInspectionLog(log({ 'Simulated domain': domain,
    'Whole-car ClA': [['Status', 'found'], ['Report', 'Full_Car_ClA'], ['Report class', 'ForceCoefficientReport'], ['Reference area m2', '0.5'], ['Reference area definition', '0.5']] }));
  assert.deepEqual(parsed.cla_report, { status: 'found', name: 'Full_Car_ClA', reference_area_m2: .5 });
  assert.equal(parsed.simulated_domain.symmetry_boundaries, 1);
  const rows = Object.fromEntries(parsed.sections.find(section => section.name === 'Whole-car ClA').rows.map(row => [row.label, row.value]));
  assert.equal(rows['Live whole-car ClA'], 'Full_Car_ClA report value as STAR computes it, reference area 0.5 m²; no factor applied.');
  assert.equal(rows['Domain check'], 'Consistent: symmetry plane on y=0 and reference area 0.5 m².');
  const mismatch = parseInspectionLog(log({ 'Simulated domain': [['Kind', 'full'], ['Reason', FULL.reason], ['Symmetry boundaries', '0']],
    'Whole-car ClA': [['Status', 'found'], ['Report', 'Full Car CLA'], ['Reference area m2', '0.5']] }));
  assert.match(mismatch.sections.find(section => section.name === 'Whole-car ClA').rows.at(-1).value,
    /^Warning: Full Car CLA reference area is 0.5 m², but the setup has no symmetry plane \(full domain: 1 m² expected\)/);
  const PARTS = 'The Full Car CLA report does not cover the same parts as Full_Car_Cl. The value is shown as the report gives it.';
  const differ = parseInspectionLog(log({ 'Simulated domain': [['Kind', 'half'], ['Reason', HALF.reason]],
    'Whole-car ClA': [['Status', 'found'], ['Report', 'Full_Car_ClA'], ['Reference area m2', '0.5'], ['Report parts', 'differ']] }));
  assert.deepEqual(differ.cla_report, { status: 'found', name: 'Full_Car_ClA', reference_area_m2: .5, parts: 'differ' });
  assert.equal(differ.sections.find(section => section.name === 'Whole-car ClA').rows.find(row => row.label === 'Parts check').value, `Warning: ${PARTS}`);
  const same = parseInspectionLog(log({ 'Whole-car ClA': [['Status', 'found'], ['Report', 'Full_Car_ClA'], ['Reference area m2', '0.5'], ['Report parts', 'same']] }));
  assert.equal(same.sections.find(section => section.name === 'Whole-car ClA').rows.find(row => row.label === 'Parts check').value, 'Same parts as Full_Car_Cl.');
  const unread = parseInspectionLog(log({ 'Whole-car ClA': [['Status', 'found'], ['Report', 'Full_Car_ClA'], ['Reference area m2', '0.5']] }));
  assert.equal('parts' in unread.cla_report, false);
  assert.equal(unread.sections.find(section => section.name === 'Whole-car ClA').rows.some(row => row.label === 'Parts check'), false);
  const missing = parseInspectionLog(log({ 'Whole-car ClA': [['Status', 'missing']] }));
  assert.deepEqual(missing.cla_report, { status: 'missing' });
  assert.equal(missing.sections.find(section => section.name === 'Whole-car ClA').rows.find(row => row.label === 'Live whole-car ClA').value,
    'Whole-car ClA fallback (no Full Car CLA report in this file): trend derived from Full_Car_Cl × reference area × domain factor.');
  for (const rows of [[['Status', 'found'], ['Report', 'Full_Car_Cl'], ['Reference area m2', '0.5']], [['Status', 'found'], ['Report', 'Full_Car_ClA'], ['Reference area m2', 'C:\\x']],
    [['Status', 'found'], ['Report', 'Full_Car_ClA']], [['Status', 'found'], ['Status', 'missing']], [['Status', 'surprise']]])
    assert.deepEqual(parseInspectionLog(log({ 'Whole-car ClA': rows })).cla_report, { status: 'unreadable' }, JSON.stringify(rows));
  // An older inspection has no section and no field.
  const old = parseInspectionLog(log({ 'Simulated domain': [['Kind', 'half'], ['Reason', HALF.reason]] }));
  assert.equal('cla_report' in old, false);
  assert.equal('symmetry_boundaries' in old.simulated_domain, false);

  const packaged = local => JSON.parse(buildPackage(plan(local))['plan.json']);
  const found = { status: 'found', name: 'Full_Car_ClA', reference_area_m2: .5 };
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), simulated_domain: HALF, cla_report: found }).cla_report, found);
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), cla_report: { status: 'missing' } }).cla_report, { status: 'missing' });
  // Without an inspected record for this file, Fir finds the report itself by the same rule.
  const discover = { status: 'discover' };
  assert.deepEqual(packaged({ source_sha256: 'b'.repeat(64), cla_report: found }).cla_report, discover);   // another file's inspection
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), simulated_domain: HALF }).cla_report, discover);   // older inspection
  assert.deepEqual(packaged(undefined).cla_report, discover);
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), cla_report: { status: 'found', name: 'Full_Car_Cl', reference_area_m2: .5 } }).cla_report, discover);
  // The parts comparison (warning only) is carried when the inspection read it.
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), cla_report: { ...found, parts: 'differ' } }).cla_report, { ...found, parts: 'differ' });
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), cla_report: { ...found, parts: 'odd' } }).cla_report, found);
});

test('InspectSetup reads the report name, class and reference area read-only, by presentation name', async t => {
  const compiler = spawnSync('javac', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (compiler.error?.code === 'ENOENT') return t.skip('Local JDK unavailable');
  const inspect = await readFile(path.join(root, 'InspectSetup.java'), 'utf8');
  const cla = block(inspect, 'final class ClaReport {', '\n}\n');
  // Only report-manager and report-definition reads: nothing STAR refuses in -readonly, nothing evaluated or changed.
  for (const call of ['computeBoundsForParts', 'getPartExtents', 'getRegionExtents', 'getSceneManager', 'getReportMonitorValue', 'getValue"', 'set', 'create', 'remove', 'printReport'])
    assert.ok(!new RegExp(`"${call}`).test(cla), `ClaReport must not call ${call}`);
  assert.match(inspect, /    simulatedDomain\(\);\n    claReport\(\);/);
  const classes = block(inspect, 'final class DefinitionDomain {', '\n}\n') + '\n' + block(inspect, 'final class DomainKind {', '\n}\n') + '\n' + cla;
  const directory = await mkdtemp(path.join(tmpdir(), 'inspect-cla-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  await writeFile(path.join(directory, 'ClaHarness.java'), `import java.util.*;
${classes}
public class ClaHarness {
  public static class Quantity {Object value;String definition;boolean definitionFails;Quantity(Object v,String d){value=v;definition=d;}
    public Object getSIValue(){if(value instanceof RuntimeException e)throw e;return value;}
    public String getDefinition(){if(definitionFails)throw new IllegalStateException("no definition");return definition;}}
  public static class Report {String name;Report(String n){name=n;}public String getPresentationName(){return name;}}
  public static class ExpressionReport extends Report {ExpressionReport(String n){super(n);}}
  public static class Vector {double[] xyz;Vector(double... v){xyz=v;}public double[] toDoubleArray(){return xyz;}}
  public static class Direction {Vector v;Direction(double... xyz){v=new Vector(xyz);}public Vector getSIVector(){return v;}}
  public static class LabCoordinateSystem {public String getPresentationName(){return "Laboratory";}}
  public static class CartesianCoordinateSystem {public String getPresentationName(){return "Car frame";}}
  public static class ForceCoefficientReport extends Report {Quantity area;Direction direction=new Direction(0,0,-1);ForceCoefficientReport(String n,Object a){super(n);area=new Quantity(a,String.valueOf(a));}
    public Quantity getReferenceArea(){return area;}public Direction getDirection(){return direction;}public Object getCoordinateSystem(){return frame;}Object frame=new LabCoordinateSystem();}
  public static class NoDirectionReport extends ForceCoefficientReport {NoDirectionReport(String n,Object a){super(n,a);direction=null;}}
  public static class Region {String n;Region(String n){this.n=n;}public String getPresentationName(){return n;}}
  public static class Boundary {String n;Region region;Boundary(String r,String n){region=new Region(r);this.n=n;}public String getPresentationName(){return n;}public Region getRegion(){return region;}}
  public static class Parts {List<Object> items=new ArrayList<>();public List<Object> getObjects(){return items;}}
  public static class PartsReport extends ForceCoefficientReport {Parts parts=new Parts();PartsReport(String n,Object a,Boundary... b){super(n,a);parts.items.addAll(Arrays.asList(b));}public Parts getParts(){return parts;}}
  public static class Reports {List<Object> items=new ArrayList<>();public List<Object> getObjects(){return items;}
    public Object getReport(String n){for(Object r:items)if(((Report)r).name.equals(n))return r;throw new IllegalStateException("no "+n);}}
  public static class Sim {Reports reports=new Reports();public Reports getReportManager(){return reports;}}
  public static void main(String[] args){
    for(String mode:args){
      Sim sim=new Sim();List<Object> r=sim.reports.items;
      r.add(new ForceCoefficientReport("Full_Car_Cl",1.1234567890123456));r.add(new ExpressionReport("Full_Car_Downforce"));
      switch(mode){
        case "half" -> r.add(new ForceCoefficientReport("Full_Car_ClA",0.5));
        case "full-spaced" -> r.add(new ForceCoefficientReport("Full Car CLA",1.0));
        case "missing" -> {}
        case "ambiguous" -> {r.add(new ForceCoefficientReport("Full_Car_ClA",0.5));r.add(new ForceCoefficientReport("Full Car CLA",1.0));}
        case "wrong-type" -> r.add(new ExpressionReport("Full_Car_ClA"));
        case "throws" -> r.add(new ForceCoefficientReport("Full_Car_ClA",new IllegalStateException("UNRESOLVED")));
        case "nan" -> r.add(new ForceCoefficientReport("Full_Car_ClA",Double.NaN));
        case "no-definition" -> {ForceCoefficientReport f=new ForceCoefficientReport("full car cla",0.5);f.area.definitionFails=true;r.add(f);}
        case "no-manager" -> sim.reports=null;
        // The team's 2026-10-15 file: Full_Car_ClA along laboratory +x with a 1.0 m^2 reference area (REPORT-DEFINITIONS).
        case "oct15-plus-x" -> {ForceCoefficientReport f=new ForceCoefficientReport("Full_Car_ClA",1.0);f.direction=new Direction(1,0,0);r.add(f);}
        case "scaled-down" -> {ForceCoefficientReport f=new ForceCoefficientReport("Full_Car_ClA",0.5);f.direction=new Direction(0,1e-9,-2);r.add(f);}
        case "tilted" -> {ForceCoefficientReport f=new ForceCoefficientReport("Full_Car_ClA",0.5);f.direction=new Direction(0.01,0,-1);r.add(f);}
        case "up" -> {ForceCoefficientReport f=new ForceCoefficientReport("Full_Car_ClA",0.5);f.direction=new Direction(0,0,1);r.add(f);}
        case "local-frame" -> {ForceCoefficientReport f=new ForceCoefficientReport("Full_Car_ClA",0.5);f.frame=new CartesianCoordinateSystem();r.add(f);}
        case "no-direction" -> r.add(new NoDirectionReport("Full_Car_ClA",0.5));
        case "nan-direction" -> {ForceCoefficientReport f=new ForceCoefficientReport("Full_Car_ClA",0.5);f.direction=new Direction(0,Double.NaN,-1);r.add(f);}
        // Warning only, read from definitions: the report's parts against Full_Car_Cl's (same set in another order is the same).
        case "parts-same" -> {r.set(0,new PartsReport("Full_Car_Cl",1.11,new Boundary("Fluid","Wing"),new Boundary("Fluid","Body")));
          r.add(new PartsReport("Full_Car_ClA",0.5,new Boundary("Fluid","Body"),new Boundary("Fluid","Wing")));}
        case "parts-differ" -> {r.set(0,new PartsReport("Full_Car_Cl",1.11,new Boundary("Fluid","Wing"),new Boundary("Fluid","Body")));
          r.add(new PartsReport("Full_Car_ClA",0.5,new Boundary("Fluid","Wing")));}
        case "parts-other-region" -> {r.set(0,new PartsReport("Full_Car_Cl",1.11,new Boundary("Fluid","Wing")));
          r.add(new PartsReport("Full_Car_ClA",0.5,new Boundary("Radiator","Wing")));}
        case "parts-unreadable" -> {r.add(new PartsReport("Full_Car_ClA",0.5,new Boundary("Fluid","Wing")));}
        default -> throw new AssertionError(mode);
      }
      System.out.println(mode+" "+ClaReport.read(sim));
    }
  }
}`);
  const compiled = spawnSync('javac', ['-d', directory, path.join(directory, 'ClaHarness.java')], { encoding: 'utf8', windowsHide: true, timeout: 60000 });
  assert.equal(compiled.status, 0, compiled.stderr);
  const modes = ['half', 'full-spaced', 'missing', 'ambiguous', 'wrong-type', 'throws', 'nan', 'no-definition', 'no-manager', 'oct15-plus-x', 'scaled-down', 'tilted', 'up', 'local-frame', 'no-direction',
    'nan-direction', 'parts-same', 'parts-differ', 'parts-other-region', 'parts-unreadable'];
  const result = spawnSync('java', ['-cp', directory, 'ClaHarness', ...modes], { encoding: 'utf8', windowsHide: true, timeout: 60000 });
  assert.equal(result.status, 0, result.stderr);
  const out = Object.fromEntries(result.stdout.trim().split(/\r?\n/).map(line => [line.slice(0, line.indexOf(' ')), line.slice(line.indexOf(' ') + 1)]));
  assert.equal(out.half, '{name=Full_Car_ClA, class=ForceCoefficientReport, direction=[0.0, 0.0, -1.0] in Laboratory, definition=0.5, status=found, reference_area_m2=0.5}');
  assert.equal(out['full-spaced'], '{name=Full Car CLA, class=ForceCoefficientReport, direction=[0.0, 0.0, -1.0] in Laboratory, definition=1.0, status=found, reference_area_m2=1.0}');
  // Only laboratory -z (downforce) is used; anything else, or an unreadable direction, is the fallback.
  assert.equal(out['oct15-plus-x'], '{name=Full_Car_ClA, class=ForceCoefficientReport, direction=[1.0, 0.0, 0.0] in Laboratory, status=wrong-direction}');
  assert.equal(out['scaled-down'], '{name=Full_Car_ClA, class=ForceCoefficientReport, direction=[0.0, 1.0E-9, -2.0] in Laboratory, definition=0.5, status=found, reference_area_m2=0.5}');
  for (const mode of ['tilted', 'up', 'local-frame']) assert.match(out[mode], /, status=wrong-direction\}$/, mode);
  assert.match(out['local-frame'], /direction=\[0\.0, 0\.0, -1\.0\] in Car frame/);
  assert.match(out['no-direction'], /^\{name=Full_Car_ClA, class=NoDirectionReport, status=direction-unreadable, detail=direction: IllegalStateException: getSIVector on a missing object\}$/);
  // A non-finite direction is unreadable (never a NaN in the record); it is only text in the inspection log.
  assert.match(out['nan-direction'], /^\{name=Full_Car_ClA, class=ForceCoefficientReport, direction=\[0\.0, NaN, -1\.0\] in Laboratory, status=direction-unreadable, detail=direction: IllegalStateException: direction is not finite\}$/);
  assert.match(out['parts-same'], /, status=found, reference_area_m2=0\.5, parts=same\}$/);
  assert.match(out['parts-differ'], /, status=found, reference_area_m2=0\.5, parts=differ\}$/);
  assert.match(out['parts-other-region'], /, parts=differ\}$/);
  assert.match(out['parts-unreadable'], /, status=found, reference_area_m2=0\.5\}$/);   // Full_Car_Cl's parts unreadable: not checked
  assert.equal(out.missing, '{status=missing}');
  assert.equal(out.ambiguous, '{status=ambiguous, detail=2 reports match Full Car CLA: Full_Car_ClA, Full Car CLA}');
  assert.equal(out['wrong-type'], '{name=Full_Car_ClA, class=ExpressionReport, status=wrong-type}');
  assert.match(out.throws, /^\{name=Full_Car_ClA, class=ForceCoefficientReport, direction=.*, definition=.*, status=unreadable, detail=reference area: IllegalStateException: UNRESOLVED\}$/);
  assert.match(out.nan, /status=unreadable, detail=reference area: IllegalStateException: reference area is not a finite positive number: NaN\}$/);
  assert.equal(out['no-definition'], '{name=full car cla, class=ForceCoefficientReport, direction=[0.0, 0.0, -1.0] in Laboratory, status=found, reference_area_m2=0.5}');
  assert.match(out['no-manager'], /^\{status=unreadable, detail=report names: /);
  // The parser accepts what InspectSetup writes for a found report, and shows the direction check before submit.
  const rows = direction => {
    const parsed = parseInspectionLog(log({ 'Whole-car ClA': [['Status', 'found'], ['Report', 'Full_Car_ClA'], ['Report class', 'ForceCoefficientReport'],
      ...(direction ? [['Report direction', direction]] : []), ['Reference area m2', '0.5']] }));
    assert.deepEqual(parsed.cla_report, { status: 'found', name: 'Full_Car_ClA', reference_area_m2: .5 });
    return Object.fromEntries(parsed.sections.find(section => section.name === 'Whole-car ClA').rows.map(row => [row.label, row.value]));
  };
  assert.equal(rows('[0.0, 0.0, -1.0] in Laboratory')['Direction check'], 'Downforce: laboratory -z.');
  assert.equal('Direction check' in rows(null), false);
  // What InspectSetup writes for the Oct 15 +x report: the fallback, and why.
  const oct15 = parseInspectionLog(log({ 'Simulated domain': [['Kind', 'full'], ['Reason', FULL.reason]], 'Whole-car ClA': [['Status', 'wrong-direction'],
    ['Report', 'Full_Car_ClA'], ['Report class', 'ForceCoefficientReport'], ['Report direction', '[1.0, 0.0, 0.0] in Laboratory']] }));
  assert.deepEqual(oct15.cla_report, { status: 'wrong-direction' });
  const oct15Rows = Object.fromEntries(oct15.sections.find(section => section.name === 'Whole-car ClA').rows.map(row => [row.label, row.value]));
  assert.equal(oct15Rows['Live whole-car ClA'], 'Whole-car ClA fallback (the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used): trend derived from Full_Car_Cl × reference area × domain factor.');
  assert.equal(oct15Rows['Direction check'], 'Not used: force direction [1.0, 0.0, 0.0] in Laboratory is not laboratory -z (downforce).');
  assert.deepEqual(parseInspectionLog(log({ 'Whole-car ClA': [['Status', 'direction-unreadable'], ['Report', 'Full_Car_ClA']] })).cla_report, { status: 'direction-unreadable' });
});

test('FirRun samples the named report as saved and prints its area once; lookup and sample failures are markers only', async t => {
  const compiler = spawnSync('javac', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (compiler.error?.code === 'ENOENT') return t.skip('Local JDK unavailable');
  const source = await readFile(path.join(templates, 'FirRun.java'), 'utf8');
  const methods = source.slice(source.indexOf('  private boolean matchingRegionReport('), source.indexOf('  private void finiteFlow('))
    .replaceAll('star.base.report.Report', 'Report').replaceAll('star.flow.ForceCoefficientReport', 'CoefficientReport')
    .replaceAll('star.flow.ForceReportForceOption.Type', 'ForceType').replaceAll('star.flow.ForceReport', 'ForceReport');
  // Nothing is created, renamed or scaled for this report.
  const prepare = block(source, '    String claName=System.getenv("FIR_CLA_REPORT");', '\n    }\n');
  for (const call of ['createReport', 'setPresentationName', 'setValue', 'setDefinition', 'removeObjects']) assert.ok(!prepare.includes(call), call);
  const directory = await mkdtemp(path.join(tmpdir(), 'fir-cla-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const harness = path.join(directory, 'ClaRunHarness.java');
  await writeFile(harness, `import java.util.*;
class ClaRunHarness {
  enum ForceType {PRESSURE_AND_SHEAR}
  static class Units {}
  static class Report {
    String name; boolean existing; double value=7; boolean fails;
    Report(String n){name=n;existing=true;} Report(){existing=false;}
    String getPresentationName(){return name;}
    void setPresentationName(String n){if(existing)throw new AssertionError("existing modified");name=n;}
    double getReportMonitorValue(){if(fails)throw new IllegalStateException("PRIVATE");return value;}
  }
  static class Quantity {double value; Quantity(double v){value=v;} double getSIValue(){return value;} void setValue(double v){throw new AssertionError("area changed");}}
  public static class LabCoordinateSystem {} public static class CartesianCoordinateSystem {}
  public static class ClaVector {double[] xyz;ClaVector(double... v){xyz=v;}public double[] toDoubleArray(){return xyz;}}
  public static class ClaDirection {ClaVector v;ClaDirection(double... xyz){v=new ClaVector(xyz);}public ClaVector getSIVector(){return v;}}
  public static class Part {String n;Part(String n){this.n=n;}public String getPresentationName(){return n;}}
  public static class PartList {List<Part> items=new ArrayList<>(Arrays.asList(new Part("Body"),new Part("Wing")));public List<Part> getObjects(){return items;}}
  static class CoefficientReport extends Report {
    Quantity area; CoefficientReport(String n,double a){super(n);area=new Quantity(a);}
    Quantity getReferenceArea(){return area;}
    ClaDirection direction=new ClaDirection(0,0,-1); Object frame=new LabCoordinateSystem(); PartList parts=new PartList();
    public ClaDirection getDirection(){return direction;} public Object getCoordinateSystem(){return frame;} public PartList getParts(){return parts;}
  }
  static class Direction {double[] xyz; void setComponents(double x,double y,double z){xyz=new double[]{x,y,z};}Direction getSIVector(){return this;}double[] toDoubleArray(){return xyz;}}
  static class Force {ForceType type;void setSelected(ForceType t){type=t;}ForceType getSelectedElement(){return type;}}
  static class Parts {List<Boundary> boundaries=new ArrayList<>();
    void setObjects(Boundary b){boundaries=Arrays.asList(b);} void setObjects(Collection<Boundary> b){boundaries=new ArrayList<>(b);}
    List<Boundary> getObjects(){return boundaries;}}
  static class ForceReport extends Report {
    Object representation;void setRepresentation(Object r){representation=r;}Object getRepresentation(){return representation;}Quantity pressure=new Quantity(0);Quantity getReferencePressure(){return pressure;}
    Object frame; Units units; boolean ideal=true; Direction direction=new Direction();Force force=new Force();Parts parts=new Parts();
    void setCoordinateSystem(Object v){frame=v;} Direction getDirection(){return direction;}
    void setUnits(Units v){units=v;} Force getForceOption(){return force;} void setUseIdealization(boolean v){ideal=v;}
    Parts getParts(){return parts;}Object getCoordinateSystem(){return frame;}Units getUnits(){return units;}boolean getUseIdealization(){return ideal;}
  }
  static class Boundary {String name;Boundary(String n){name=n;}String getPresentationName(){return name;}}
  static class Boundaries {List<Boundary> values=new ArrayList<>();List<Boundary> getObjects(){return values;}}
  static class Region {Boundaries boundaries=new Boundaries();Boundaries getBoundaryManager(){return boundaries;}}
  static class Regions {Region region=new Region();Collection<Region> getRegions(){return Arrays.asList(region);}}
  static class Reports {
    List<Report> values=new ArrayList<>();List<Report> getObjects(){return values;}
    Report getReport(String n){return values.stream().filter(r->n.equals(r.name)).findFirst().orElseThrow(()->new IllegalStateException("Named object does not exist"));}
    ForceReport createReport(Class<ForceReport> c){ForceReport r=new ForceReport();values.add(r);return r;}
    void removeObjects(Report r){if(r.existing||!values.remove(r))throw new AssertionError("Wrong removal");}
  }
  static class Sim {
    Reports reports=new Reports();Regions regions=new Regions();Units units=new Units();Object lab=new Object();List<String> lines=new ArrayList<>();
    Reports getReportManager(){return reports;}Regions getRegionManager(){return regions;}
    Sim getCoordinateSystemManager(){return this;}Object getLabCoordinateSystem(){return lab;}
    Sim getUnitsManager(){return this;}Units getObject(String n){return units;}
    Sim getSimulationIterator(){return this;}int getCurrentIteration(){return 100;}
    void println(String s){lines.add(s);}
  }
  Object volume(){return sim;}
  Sim sim=new Sim();
  ${methods}
  public static void main(String[] args){
    String mode=args[0];
    ClaRunHarness h=new ClaRunHarness();
    h.sim.reports.values.add(new CoefficientReport("Full_Car_Cl",.6));
    if(mode.equals("expression"))h.sim.reports.values.add(new Report("Full_Car_ClA"));
    else if(mode.equals("ambiguous")){h.sim.reports.values.add(new CoefficientReport("Full_Car_ClA",.5));h.sim.reports.values.add(new CoefficientReport("Full Car CLA",1));}
    else if(!mode.equals("missing"))h.sim.reports.values.add(new CoefficientReport("Full_Car_ClA",mode.equals("bad-area")?Double.NaN:.5));
    CoefficientReport cla=h.sim.reports.values.size()>1&&h.sim.reports.values.get(1) instanceof CoefficientReport c?c:null;
    if(cla!=null){cla.value=2.5;cla.fails=mode.equals("sample-fails");}
    if(cla!=null&&mode.equals("plus-x"))cla.direction=new ClaDirection(1,0,0);
    if(cla!=null&&mode.equals("local-frame"))cla.frame=new CartesianCoordinateSystem();
    if(cla!=null&&mode.equals("no-direction"))cla.direction=null;
    if(cla!=null&&mode.equals("parts-differ"))cla.parts.items.remove(1);
    h.prepareTelemetry();
    h.sampleReports();h.sampleReports();
    if(cla!=null&&mode.equals("nan-sample")){cla.value=Double.NaN;h.sampleReports();h.sampleReports();}
    for(String line:h.sim.lines)if(line.startsWith("FIR_CLA_")||line.startsWith("FIR_CL_"))System.out.println(line);
  }
}`);
  const compiled = spawnSync('javac', [harness], { encoding: 'utf8', windowsHide: true, timeout: 30000 });
  assert.equal(compiled.status, 0, compiled.stderr);
  const run = (mode, name, discover) => {
    const env = { ...process.env, FIR_REPORT_ALLOWLIST: 'Full_Car_Cl' };
    delete env.FIR_CLA_REPORT; delete env.FIR_CLA_REPORT_DISCOVER;
    if (name !== undefined) env.FIR_CLA_REPORT = name;
    if (discover) env.FIR_CLA_REPORT_DISCOVER = '1';
    const result = spawnSync('java', ['-cp', directory, 'ClaRunHarness', mode], { encoding: 'utf8', windowsHide: true, timeout: 30000, env });
    assert.equal(result.status, 0, result.stderr);
    return result.stdout.trim().split(/\r?\n/);
  };
  const cl = 'FIR_CL_REFERENCE_AREA_M2: 0.6';
  assert.deepEqual(run('normal'), [cl]);   // an older plan: no marker, nothing sampled
  assert.deepEqual(run('normal', 'Full_Car_ClA'), [cl, 'FIR_CLA_REFERENCE_AREA_M2: 0.5', 'FIR_CLA_REPORT: iteration=100 value=2.5', 'FIR_CLA_REPORT: iteration=100 value=2.5']);
  assert.deepEqual(run('missing', 'Full_Car_ClA'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: lookup-failed']);
  assert.deepEqual(run('expression', 'Full_Car_ClA'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: lookup-failed']);
  assert.deepEqual(run('bad-area', 'Full_Car_ClA'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: lookup-failed']);
  assert.deepEqual(run('normal', 'Full_Car_Cl'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: lookup-failed']);   // never the lift coefficient
  assert.deepEqual(run('normal', 'full_car_cla'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: lookup-failed']);   // exact saved name only
  // Fir applies the same direction rule: the Oct 15 +x report (or another frame) is not sampled; an unreadable one neither.
  assert.deepEqual(run('plus-x', 'Full_Car_ClA'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: wrong-direction']);
  assert.deepEqual(run('local-frame', 'Full_Car_ClA'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: wrong-direction']);
  assert.deepEqual(run('no-direction', 'Full_Car_ClA'), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: direction-unreadable']);
  assert.deepEqual(run('sample-fails', 'Full_Car_ClA'), [cl, 'FIR_CLA_REFERENCE_AREA_M2: 0.5', 'FIR_CLA_REPORT_UNAVAILABLE: evaluation-failed']);
  assert.deepEqual(run('nan-sample', 'Full_Car_ClA'), [cl, 'FIR_CLA_REFERENCE_AREA_M2: 0.5', 'FIR_CLA_REPORT: iteration=100 value=2.5',
    'FIR_CLA_REPORT: iteration=100 value=2.5', 'FIR_CLA_REPORT_UNAVAILABLE: non-finite']);
  // Parts read from definitions differ from Full_Car_Cl's: a warning marker, still sampled.
  assert.deepEqual(run('parts-differ', 'Full_Car_ClA'), [cl, 'FIR_CLA_PARTS_DIFFER', 'FIR_CLA_REFERENCE_AREA_M2: 0.5', 'FIR_CLA_REPORT: iteration=100 value=2.5', 'FIR_CLA_REPORT: iteration=100 value=2.5']);
  // No inspected record: Fir finds the report by the same name, class and direction rule and names it for the monitor.
  assert.deepEqual(run('normal', undefined, true), [cl, 'FIR_CLA_REPORT_NAME: Full_Car_ClA', 'FIR_CLA_REFERENCE_AREA_M2: 0.5', 'FIR_CLA_REPORT: iteration=100 value=2.5', 'FIR_CLA_REPORT: iteration=100 value=2.5']);
  assert.deepEqual(run('missing', undefined, true), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: missing']);
  assert.deepEqual(run('ambiguous', undefined, true), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: ambiguous']);
  assert.deepEqual(run('expression', undefined, true), [cl, 'FIR_CLA_REPORT_UNAVAILABLE: wrong-type']);
  assert.deepEqual(run('plus-x', undefined, true), [cl, 'FIR_CLA_REPORT_NAME: Full_Car_ClA', 'FIR_CLA_REPORT_UNAVAILABLE: wrong-direction']);
  assert.deepEqual(run('parts-differ', undefined, true).slice(0, 4), [cl, 'FIR_CLA_REPORT_NAME: Full_Car_ClA', 'FIR_CLA_PARTS_DIFFER', 'FIR_CLA_REFERENCE_AREA_M2: 0.5']);
  // An inspected name wins over the discovery flag.
  assert.deepEqual(run('normal', 'Full_Car_ClA', true)[1], 'FIR_CLA_REFERENCE_AREA_M2: 0.5');
});

test('run_job passes only a validated found name to the macro and configures the monitor only for plans with the field', async () => {
  const job = await readFile(path.join(templates, 'run_job.py'), 'utf8');
  assert.match(job, /collector\.set_domain\(plan\.get\('simulated_domain'\)\)\n    # .*\n    if 'cla_report' in plan:\n        collector\.set_cla_report\(plan\['cla_report'\], plan\.get\('simulated_domain'\)\)/);
  assert.match(job, /env = report_environment\(plan\)\n/);
  python(`import sys,os
sys.path.insert(0,sys.argv[1])
os.environ['FIR_CLA_REPORT']='Inherited'
from run_job import report_environment
assert 'FIR_CLA_REPORT' not in report_environment()
assert 'FIR_CLA_REPORT' not in report_environment({})
assert report_environment(dict(cla_report=dict(status='found',name='Full Car CLA',reference_area_m2=.5)))['FIR_CLA_REPORT']=='Full Car CLA'
os.environ['FIR_CLA_REPORT_DISCOVER']='1'
assert 'FIR_CLA_REPORT_DISCOVER' not in report_environment() and 'FIR_CLA_REPORT_DISCOVER' not in report_environment({})
env=report_environment(dict(cla_report=dict(status='discover')))
assert env['FIR_CLA_REPORT_DISCOVER']=='1' and 'FIR_CLA_REPORT' not in env
assert 'FIR_CLA_REPORT_DISCOVER' not in report_environment(dict(cla_report=dict(status='found',name='Full Car CLA',reference_area_m2=.5)))
for record in [dict(status='missing'),dict(status='found',name='Full_Car_Cl',reference_area_m2=.5),dict(status='found',name='Full_Car_ClA\\nx',reference_area_m2=.5),
               dict(status='found',name='Full_Car_ClA',reference_area_m2=float('nan')),'Full_Car_ClA',None]:
    assert 'FIR_CLA_REPORT' not in report_environment(dict(cla_report=record)), record
`);
});

test('monitor: the report value is the whole-car ClA, labelled with its area; checks warn; fallbacks keep the old trend', () => {
  python(`import sys,tempfile,json
sys.path.insert(0,sys.argv[1])
from monitoring import Collector, CLA_NAME, CLA_FULL_NAME, CLA_DOMAIN_NAME
from run_job import FORCE_COLUMNS
HALF=dict(kind='half',reason='1 symmetry boundary(ies) on y=0',symmetry_boundaries=1)
FULL=dict(kind='full',reason='all full-domain conditions hold',symmetry_boundaries=0)
UND=dict(kind='undetermined',reason='car extent not readable read-only')
def found(area,name='Full_Car_ClA'): return dict(status='found',name=name,reference_area_m2=area)
def run(root,domain,record,lines,configure=True):
    c=Collector(root,'123',forces=FORCE_COLUMNS)
    c.set_domain(domain)
    if configure: c.set_cla_report(record,domain)
    c.consume('FIR_CL_REFERENCE_AREA_M2: .6')
    for line in lines: c.consume(line)
    c.consume('FIR_REPORT: iteration=100 name=Full_Car_Cl value=3')
    c.publish()
    cla={name:s['points'] for (kind,name),s in c.series.items() if 'ClA' in name}
    return c,cla
LEGACY=(CLA_NAME,CLA_FULL_NAME,CLA_DOMAIN_NAME)
with tempfile.TemporaryDirectory() as root:
    # Half car, area 0.5: the report value as saved, no factor; nothing derived from Full_Car_Cl.
    c,cla=run(root+'/h',HALF,found(.5),['FIR_CLA_REFERENCE_AREA_M2: 0.5','FIR_CLA_REPORT: iteration=100 value=3.6'])
    assert cla=={'Whole-car ClA (Full Car CLA report, reference area 0.5 m^2)':[[100,3.6]]}, cla
    assert c.status['cla_report']==dict(source='report',name='Full_Car_ClA',reference_area_m2=.5,expected_area_m2=.5,check='match'), c.status['cla_report']
    assert not any('Full Car CLA' in w or 'ClA fallback' in w for w in c.status['warnings']), c.status['warnings']
    assert c.series['force','Whole-car ClA (Full Car CLA report, reference area 0.5 m^2)']['unit']=='m^2'
    # Full domain, area 1.
    c,cla=run(root+'/f',FULL,found(1,'Full Car CLA'),['FIR_CLA_REFERENCE_AREA_M2: 1.0','FIR_CLA_REPORT: iteration=100 value=3.6'])
    assert cla=={'Whole-car ClA (Full Car CLA report, reference area 1 m^2)':[[100,3.6]]}, cla
    assert c.status['cla_report']['check']=='match' and c.status['cla_report']['expected_area_m2']==1 and c.status['cla_report']['name']=='Full Car CLA'
    # Mismatch each way: warned, value unchanged, label carries the area actually used.
    c,cla=run(root+'/m1',HALF,found(1),['FIR_CLA_REFERENCE_AREA_M2: 1','FIR_CLA_REPORT: iteration=100 value=7.2'])
    assert cla=={'Whole-car ClA (Full Car CLA report, reference area 1 m^2)':[[100,7.2]]}, cla
    assert c.status['cla_report']['check']=='mismatch'
    assert 'Full Car CLA reference area is 1 m², but the setup has a symmetry plane on y=0 (half car: 0.5 m² expected). The value is shown as the report gives it.' in c.status['warnings']
    c,cla=run(root+'/m2',FULL,found(.5),['FIR_CLA_REFERENCE_AREA_M2: 0.5','FIR_CLA_REPORT: iteration=100 value=1.8'])
    assert cla=={'Whole-car ClA (Full Car CLA report, reference area 0.5 m^2)':[[100,1.8]]}, cla
    assert 'Full Car CLA reference area is 0.5 m², but the setup has no symmetry plane (full domain: 1 m² expected). The value is shown as the report gives it.' in c.status['warnings']
    # No symmetry plane counted (kind undetermined) expects 1; undetermined geometry is never checked or warned.
    c,_=run(root+'/n0',dict(UND,symmetry_boundaries=0),found(.5),['FIR_CLA_REFERENCE_AREA_M2: 0.5'])
    assert c.status['cla_report']['check']=='mismatch' and c.status['cla_report']['expected_area_m2']==1
    c,cla=run(root+'/u',UND,found(.73),['FIR_CLA_REFERENCE_AREA_M2: 0.73','FIR_CLA_REPORT: iteration=100 value=2'])
    assert c.status['cla_report']==dict(source='report',name='Full_Car_ClA',reference_area_m2=.73,expected_area_m2=None,check='unchecked')
    assert not any('Full Car CLA reference area' in w for w in c.status['warnings']) and set(cla)=={'Whole-car ClA (Full Car CLA report, reference area 0.73 m^2)'}
    # Fir reads a different area than the inspection: labelled and checked with Fir's value, with a note.
    c,cla=run(root+'/d',HALF,found(.5),['FIR_CLA_REFERENCE_AREA_M2: 0.56','FIR_CLA_REPORT: iteration=100 value=2'])
    assert set(cla)=={'Whole-car ClA (Full Car CLA report, reference area 0.56 m^2)'} and c.status['cla_report']['check']=='mismatch'
    assert 'Full Car CLA reference area on Fir is 0.56 m², not the 0.5 m² read before submit; the label uses the value on Fir.' in c.status['warnings']
    # Missing report (and every other fallback): today's derived trend, labelled as a fallback.
    for reason,text in [('missing','no Full Car CLA report in this file'),('ambiguous','more than one Full Car CLA report in this file'),
                        ('wrong-type','the Full Car CLA report is not a force coefficient report'),('unreadable','the Full Car CLA reference area could not be read'),
                        ('wrong-direction','the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used'),
                        ('direction-unreadable','the Full Car CLA report was found but its direction could not be read, so it was not used')]:
        c,cla=run(root+'/'+reason,HALF,dict(status=reason),[])
        assert cla=={CLA_NAME:[[100,2*3*.6]]}, cla
        assert c.status['cla_report']==dict(source='fallback',reason=reason)
        assert 'Whole-car ClA fallback ('+text+'): trend derived from Full_Car_Cl × reference area × domain factor.' in c.status['warnings']
    c,_=run(root+'/bad',HALF,dict(status='found',name='Full_Car_Cl',reference_area_m2=.5),[])
    assert c.status['cla_report']==dict(source='fallback',reason='unreadable')
    # Fir could not read it (lookup failed, or no confirmation before the first sample): fallback, labelled.
    for i,lines in enumerate([['FIR_CLA_REPORT_UNAVAILABLE: lookup-failed'],[],['FIR_CLA_REFERENCE_AREA_M2: nan']]):
        c,cla=run(root+'/fir'+str(i),FULL,found(1),lines)
        assert cla=={CLA_FULL_NAME:[[100,3*.6]]}, (lines,cla)
        assert c.status['cla_report']==dict(source='fallback',reason='unavailable-on-fir')
        assert 'Whole-car ClA fallback (the Full Car CLA report could not be read on Fir): trend derived from Full_Car_Cl × reference area × domain factor.' in c.status['warnings']
    # Fir refuses the report's direction (Oct 15 +x report, another frame, or unreadable): the labelled fallback, as on the desktop.
    for reason,text in [('wrong-direction','the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used'),
                        ('direction-unreadable','the Full Car CLA report was found but its direction could not be read, so it was not used')]:
        c,cla=run(root+'/fd'+reason,FULL,found(1),['FIR_CLA_REPORT_UNAVAILABLE: '+reason])
        assert cla=={CLA_FULL_NAME:[[100,3*.6]]}, cla
        assert c.status['cla_report']==dict(source='fallback',reason=reason)
        assert 'Whole-car ClA fallback ('+text+'): trend derived from Full_Car_Cl × reference area × domain factor.' in c.status['warnings']
        assert not any(w.startswith('Report sample unavailable') for w in c.status['warnings'])
    # A failed report sample: from that iteration on the run uses the labelled fallback, in its own series, so the trend is
    # never blank or stale; the report's earlier points keep their own name; the record says fallback and why.
    SAMPLE_FAILED='Whole-car ClA fallback (the Full Car CLA report sample failed on Fir, so the rest of the run uses the fallback): trend derived from Full_Car_Cl × reference area × domain factor.'
    c,cla=run(root+'/s',HALF,found(.5),['FIR_CLA_REFERENCE_AREA_M2: 0.5','FIR_CLA_REPORT: iteration=99 value=3.5','FIR_REPORT: iteration=99 name=Full_Car_Cl value=3',
        'FIR_CLA_REPORT_UNAVAILABLE: evaluation-failed','FIR_CLA_REPORT_UNAVAILABLE: evaluation-failed','FIR_CLA_REPORT: iteration=101 value=3.6','FIR_CLA_REPORT_UNAVAILABLE: PRIVATE text'])
    assert cla=={'Whole-car ClA (Full Car CLA report, reference area 0.5 m^2)':[[99,3.5]],CLA_NAME:[[100,2*3*.6]]}, cla
    assert c.status['cla_report']==dict(source='fallback',reason='sample-failed'), c.status['cla_report']
    assert c.status['warnings'].count('Report sample unavailable: Full Car CLA report (evaluation-failed).')==1 and SAMPLE_FAILED in c.status['warnings']
    assert not any('PRIVATE' in w for w in c.status['warnings'])
    # The first sample fails (non-finite): the fallback value is there from that first iteration.
    c,cla=run(root+'/s0',FULL,found(1),['FIR_CLA_REFERENCE_AREA_M2: 1','FIR_CLA_REPORT_UNAVAILABLE: non-finite'])
    assert cla=={CLA_FULL_NAME:[[100,3*.6]]} and c.status['cla_report']==dict(source='fallback',reason='sample-failed'), cla
    assert 'Report sample unavailable: Full Car CLA report (non-finite).' in c.status['warnings'] and SAMPLE_FAILED in c.status['warnings']
    # No inspected record (discovery): Fir names the report; there is no pre-submit area, so no "read before submit" note.
    c,cla=run(root+'/disc',HALF,dict(status='discover'),['FIR_CLA_REPORT_NAME: Full_Car_ClA','FIR_CLA_REFERENCE_AREA_M2: 0.56','FIR_CLA_REPORT: iteration=100 value=2'])
    assert c.status['cla_report']==dict(source='report',name='Full_Car_ClA',reference_area_m2=.56,expected_area_m2=.5,check='mismatch'), c.status['cla_report']
    assert set(cla)=={'Whole-car ClA (Full Car CLA report, reference area 0.56 m^2)'} and not any('read before submit' in w for w in c.status['warnings'])
    for reason in ('missing','ambiguous','wrong-type','wrong-direction','direction-unreadable'):
        c,cla=run(root+'/dm'+reason,HALF,dict(status='discover'),['FIR_CLA_REPORT_UNAVAILABLE: '+reason])
        assert cla=={CLA_NAME:[[100,2*3*.6]]} and c.status['cla_report']==dict(source='fallback',reason=reason), (reason,cla)
    for lines in (['FIR_CLA_REFERENCE_AREA_M2: 0.5'],[],['FIR_CLA_REPORT_NAME: Full_Car_Cl','FIR_CLA_REFERENCE_AREA_M2: 0.5']):   # never an unnamed report
        c,cla=run(root+'/dn'+str(len(lines)),HALF,dict(status='discover'),lines)
        assert c.status['cla_report']==dict(source='fallback',reason='unavailable-on-fir') and cla=={CLA_NAME:[[100,2*3*.6]]}, (lines,cla)
    # Parts differ from Full_Car_Cl's (before submit, or as read on Fir): one warning, the report value still used.
    PARTS='The Full Car CLA report does not cover the same parts as Full_Car_Cl. The value is shown as the report gives it.'
    c,cla=run(root+'/p1',HALF,dict(found(.5),parts='differ'),['FIR_CLA_PARTS_DIFFER','FIR_CLA_REFERENCE_AREA_M2: 0.5','FIR_CLA_REPORT: iteration=100 value=2'])
    assert c.status['warnings'].count(PARTS)==1 and c.status['cla_report']['source']=='report' and set(cla)=={'Whole-car ClA (Full Car CLA report, reference area 0.5 m^2)'}
    c,_=run(root+'/p2',HALF,found(.5),['FIR_CLA_PARTS_DIFFER','FIR_CLA_REFERENCE_AREA_M2: 0.5'])
    assert PARTS in c.status['warnings'] and c.status['cla_report']['source']=='report'
    c,_=run(root+'/p3',HALF,dict(found(.5),parts='same'),['FIR_CLA_REFERENCE_AREA_M2: 0.5'])
    assert PARTS not in c.status['warnings']
    # Old plan (no cla_report key): byte-for-byte today's status and series; stray markers are ignored.
    for domain in (HALF,FULL,UND,None):
        old,ocla=run(root+'/o',domain,None,['FIR_CLA_REFERENCE_AREA_M2: 0.5','FIR_CLA_REPORT: iteration=100 value=9'],configure=False)
        ref,rcla=run(root+'/r',domain,None,[],configure=False)
        assert 'cla_report' not in old.status and ocla==rcla and set(ocla)<=set(LEGACY), ocla
        assert json.dumps(old.status['warnings'])==json.dumps(ref.status['warnings'])
        assert {k:v for k,v in old.series.items()}=={k:v for k,v in ref.series.items()}
        none,_=run(root+'/x',domain,None,[])   # set_cla_report(None): same as never configured
        assert 'cla_report' not in none.status
`);
});

test('worked example: where the old factor was right, the report value equals the old derived ClA', () => {
  // A force coefficient report gives Cl = F / (q x A_ref) over its parts and direction. With the team's convention:
  //   half car, A_ref = 0.5: Cl_report = F_half / (0.5 q) = 2 F_half / q = F_whole / q; old: 2 x Cl x A = 2 F_half / q.
  //   full domain, A_ref = 1: Cl_report = F_whole / q; old: 1 x Cl x A = F_whole / q.
  // Invented inputs: half car Full_Car_Cl 2.1, area 0.55; full domain Full_Car_Cl 1.9, area 1.1; the report value is what STAR would print for that force.
  const out = python(`import sys,tempfile
sys.path.insert(0,sys.argv[1])
from monitoring import Collector, CLA_NAME, CLA_FULL_NAME
from run_job import FORCE_COLUMNS
def value(root,domain,record,report_area,cl,area):
    c=Collector(root,'1',forces=FORCE_COLUMNS)
    c.set_domain(domain)
    if record: c.set_cla_report(record,domain)
    c.consume('FIR_CL_REFERENCE_AREA_M2: '+repr(area))
    force_over_q=cl*area   # F_sim / q for the simulated domain
    if record:
        c.consume('FIR_CLA_REFERENCE_AREA_M2: '+repr(report_area))
        c.consume('FIR_CLA_REPORT: iteration=10 value='+repr(force_over_q/report_area))
    c.consume('FIR_REPORT: iteration=10 name=Full_Car_Cl value='+repr(cl))
    (name,series),=[(n,s) for (k,n),s in c.series.items() if 'ClA' in n]
    return name,series['points'][-1][1]
HALF=dict(kind='half',reason='1 symmetry boundary(ies) on y=0')
FULL=dict(kind='full',reason='all full-domain conditions hold')
with tempfile.TemporaryDirectory() as root:
    old_half=value(root+'/a',HALF,None,None,2.1,0.55)
    new_half=value(root+'/b',HALF,dict(status='found',name='Full Car CLA',reference_area_m2=.5),.5,2.1,0.55)
    old_full=value(root+'/c',FULL,None,None,1.9,1.1)
    new_full=value(root+'/d',FULL,dict(status='found',name='Full Car CLA',reference_area_m2=1),1.0,1.9,1.1)
    assert old_half[0]==CLA_NAME and old_full[0]==CLA_FULL_NAME
    assert new_half[0]=='Whole-car ClA (Full Car CLA report, reference area 0.5 m^2)'
    assert abs(old_half[1]-new_half[1])<=1e-12*old_half[1] and abs(old_full[1]-new_full[1])<=1e-12*old_full[1]
    print(old_half[1],new_half[1],old_full[1],new_full[1])
`);
  const [oldHalf, newHalf, oldFull, newFull] = out.split(' ').map(Number);
  assert.ok(Math.abs(oldHalf - 2.31) < 1e-9, out);
  assert.ok(Math.abs(newHalf - oldHalf) < 1e-12 && Math.abs(newFull - oldFull) < 1e-12, out);
});
