"""The saved Full Car CLA report in finished results: the macro's name rule, the qualifier binding the candidate to the
native evidence, and the website using the report value as is (warning-only domain check, labelled fallback).
Explicitly synthetic values; no SIM, STAR or Fir."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import qualify_snapshot as qualifier
from test_qualify_snapshot import synthetic_fixture, encode

HERE = Path(__file__).resolve().parent
MODULE = (HERE.parents[1] / 'postprocess/shared/engineering-results.mjs').as_uri()


def with_cla(evidence, row):
    candidate, raw, complete = synthetic_fixture()
    raw['cla_report'] = evidence
    candidate['cla_report'] = row
    candidate['definition_sha256'] = hashlib.sha256(encode(raw)).hexdigest()
    return candidate, raw, complete


def available(name='Full_Car_ClA', value=2.5, area=.5):
    evidence = dict(status='available', name=name, value=value, reference_area_m2=area, direction_si=[0.0, 0.0, -1.0],
                    frame_class='star.common.LabCoordinateSystem', definition={'class': 'synthetic'})
    return evidence, dict(name=name, value=value, reference_area_m2=area)


class MacroNameTests(unittest.TestCase):
    def test_javac_name_rule_matches_the_launcher(self):
        text = (HERE / 'ExtractEngineeringResults.java').read_text(encoding='utf-8')
        helper = text[text.index('final class ClaReportName {'):]
        helper = helper[:helper.index('\n}\n') + 3]
        inspect = (HERE.parents[1] / 'cluster-jobs/InspectSetup.java').read_text(encoding='utf-8')
        self.assertIn('Pattern.compile("full[ _]{1,3}car[ _]{1,3}cla",java.util.regex.Pattern.CASE_INSENSITIVE)', inspect)
        self.assertIn('name.matches("(?i)full[ _]{1,3}car[ _]{1,3}cla")', helper)
        probe = '''public class ClaNameProbe{
  public static class Region{String n;Region(String n){this.n=n;}public String getPresentationName(){return n;}}
  public static class Boundary{String n;Region r;Boundary(String r,String n){this.r=new Region(r);this.n=n;}public String getPresentationName(){return n;}public Region getRegion(){return r;}}
  public static void main(String[] a) throws Exception{
  for(String n:new String[]{"Full Car CLA","Full_Car_ClA","full car cla","FULL__CAR__CLA"})if(!ClaReportName.matches(n))throw new AssertionError(n);
  for(String n:new String[]{"Full_Car_Cl","Full_Car_ClA_2"," Full Car CLA","FullCarCLA","Full-Car-CLA",null})if(ClaReportName.matches(n))throw new AssertionError(n);
  String lab="star.common.LabCoordinateSystem";
  if(ClaReportName.direction(lab,new double[]{0,0,-1})!=null||ClaReportName.direction(lab,new double[]{0,1e-9,-3})!=null)throw new AssertionError("-z refused");
  // The team's 2026-10-15 Full_Car_ClA: laboratory +x.
  for(double[] v:new double[][]{{1,0,0},{0,0,1},{.01,0,-1},{0,0,0}})if(!"wrong-direction".equals(ClaReportName.direction(lab,v)))throw new AssertionError(java.util.Arrays.toString(v));
  if(!"wrong-direction".equals(ClaReportName.direction("star.common.CartesianCoordinateSystem",new double[]{0,0,-1})))throw new AssertionError("frame");
  for(double[] v:new double[][]{null,{0,-1},{0,0,Double.NaN}})if(!"direction-unreadable".equals(ClaReportName.direction(lab,v)))throw new AssertionError("unreadable");
  if(!"direction-unreadable".equals(ClaReportName.direction(null,new double[]{0,0,-1})))throw new AssertionError("no frame");
  // The evidence JSON refuses NaN/Infinity: a non-finite direction is stored as null.
  for(double[] v:new double[][]{null,{0,-1},{0,Double.NaN,-1},{Double.POSITIVE_INFINITY,0,-1}})if(ClaReportName.finiteOrNull(v)!=null)throw new AssertionError("finite");
  if(ClaReportName.finiteOrNull(new double[]{0,0,-1}).length!=3)throw new AssertionError("kept");
  // Parts: the same set in any order is the same; another region or a missing part differs.
  java.util.List<Object> cl=java.util.List.of(new Boundary("Fluid","Wing"),new Boundary("Fluid","Body"));
  if(!ClaReportName.partKeys(java.util.List.of(new Boundary("Fluid","Body"),new Boundary("Fluid","Wing"))).equals(ClaReportName.partKeys(cl)))throw new AssertionError("same");
  if(ClaReportName.partKeys(java.util.List.of(new Boundary("Fluid","Wing"))).equals(ClaReportName.partKeys(cl)))throw new AssertionError("subset");
  if(ClaReportName.partKeys(java.util.List.of(new Boundary("Radiator","Wing"),new Boundary("Fluid","Body"))).equals(ClaReportName.partKeys(cl)))throw new AssertionError("region");
  System.out.println("ok");}}'''
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'ClaReportName.java').write_text(helper)
            (root / 'ClaNameProbe.java').write_text(probe)
            try:
                compiled = subprocess.run(['javac', '-d', str(root), str(root / 'ClaReportName.java'), str(root / 'ClaNameProbe.java')], capture_output=True, text=True)
            except FileNotFoundError:
                self.skipTest('Local JDK unavailable')
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            result = subprocess.run(['java', '-cp', str(root), 'ClaNameProbe'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_macro_reads_the_report_without_creating_changing_or_scaling_it(self):
        text = (HERE / 'ExtractEngineeringResults.java').read_text(encoding='utf-8')
        block = text[text.index('    Map<String,Object> claData=null,claEvidence;'):text.index('    raw.put("cla_report",claEvidence);')]
        for call in ('createReport', 'setPresentationName', 'setValue', 'setDefinition', 'removeObjects', 'setReferenceArea', '*2', '* 2'):
            self.assertNotIn(call, block)
        # Recorded in the native evidence before its hash, and carried by the candidate.
        self.assertLess(text.index('raw.put("cla_report",claEvidence);'), text.index('byte[] evidence=json(raw)'))
        self.assertIn('candidate.put("cla_report",claData!=null?claData:map("status",claEvidence.get("status")));', text)
        # A refused or unreadable direction is written through finiteOrNull: never NaN/Infinity in the evidence JSON.
        self.assertIn('"direction_si",ClaReportName.finiteOrNull(claDirection),"frame_class",claFrame);', block)
        self.assertEqual(block.count('"direction_si",claDirection'), 1)   # only the available branch, already proven finite
        # Parts, warning only, compared with the saved Full_Car_Cl report's selection; never read through a created report.
        self.assertIn('ClaReportName.partKeys(claReport.getParts().getObjects()).equals(ClaReportName.partKeys(cl.getParts().getObjects()))', block)


class QualifyTests(unittest.TestCase):
    def test_older_macro_output_qualifies_unchanged(self):
        candidate, raw, complete = synthetic_fixture()
        self.assertNotIn('cla_report', qualifier.qualify(candidate, encode(raw), complete))

    def test_report_and_statuses_are_bound_to_native_evidence(self):
        for evidence, row in (available(), available('Full Car CLA', 2.4, 1.0)):
            candidate, raw, complete = with_cla(evidence, row)
            qualified = qualifier.qualify(candidate, encode(raw), complete)
            self.assertEqual(qualified['cla_report'], row)
        for parts in ('same', 'differ'):
            evidence, row = available()
            candidate, raw, complete = with_cla(dict(evidence, parts=parts), dict(row, parts=parts))
            self.assertEqual(qualifier.qualify(candidate, encode(raw), complete)['cla_report'], dict(row, parts=parts))
        # An unreadable (non-finite) direction is recorded as null and still qualifies as the fallback.
        candidate, raw, complete = with_cla(dict(status='direction-unreadable', name='Full_Car_ClA', direction_si=None, frame_class='star.common.LabCoordinateSystem'),
                                            dict(status='direction-unreadable'))
        self.assertEqual(qualifier.qualify(candidate, encode(raw), complete)['cla_report'], dict(status='direction-unreadable'))
        for status in ('missing', 'ambiguous', 'wrong-type', 'wrong-direction', 'direction-unreadable', 'unavailable'):
            evidence = (dict(status=status, names=['Full_Car_ClA', 'Full Car CLA']) if status == 'ambiguous' else
                        dict(status=status, name='Full_Car_ClA', direction_si=[1.0, 0.0, 0.0], frame_class='star.common.LabCoordinateSystem')
                        if status == 'wrong-direction' else dict(status=status))
            candidate, raw, complete = with_cla(evidence, dict(status=status))
            self.assertEqual(qualifier.qualify(candidate, encode(raw), complete)['cla_report'], dict(status=status))

    def test_altered_or_one_sided_records_are_refused(self):
        edits = (lambda c, r: c['cla_report'].update(value=5.0), lambda c, r: c['cla_report'].update(reference_area_m2=1.0),
                 lambda c, r: c['cla_report'].update(name='Full Car CLA'), lambda c, r: c['cla_report'].update(extra=1),
                 lambda c, r: (c['cla_report'].update(name='Full_Car_Cl'), r['cla_report'].update(name='Full_Car_Cl')),
                 lambda c, r: (c['cla_report'].update(value=float('nan')), r['cla_report'].update(value=float('nan'))),
                 lambda c, r: (c['cla_report'].update(reference_area_m2=0), r['cla_report'].update(reference_area_m2=0)),
                 lambda c, r: c.update(cla_report=dict(status='missing')), lambda c, r: r.update(cla_report=dict(status='missing')),
                 lambda c, r: r['cla_report'].update(status='odd'), lambda c, r: c.pop('cla_report'), lambda c, r: r.pop('cla_report'),
                 # A report used as whole-car ClA must be downforce in the native evidence (the Oct 15 +x report is not).
                 lambda c, r: r['cla_report'].update(direction_si=[1.0, 0.0, 0.0]),
                 lambda c, r: r['cla_report'].update(frame_class='star.common.CartesianCoordinateSystem'),
                 lambda c, r: r['cla_report'].pop('direction_si'), lambda c, r: r['cla_report'].update(direction_si=[0, 0, float('nan')]),
                 lambda c, r: (r['cla_report'].update(status='wrong-direction'), c.update(cla_report=dict(status='wrong-direction'))),
                 # The parts comparison must match the native evidence exactly.
                 lambda c, r: c['cla_report'].update(parts='differ'), lambda c, r: r['cla_report'].update(parts='differ'),
                 lambda c, r: (c['cla_report'].update(parts='same'), r['cla_report'].update(parts='differ')),
                 lambda c, r: (c['cla_report'].update(parts='odd'), r['cla_report'].update(parts='odd')))
        for edit in edits:
            with self.subTest(edit=edit):
                candidate, raw, complete = with_cla(*available())
                edit(candidate, raw)
                candidate['definition_sha256'] = hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaises((AssertionError, KeyError, TypeError)):
                    qualifier.qualify(candidate, encode(raw), complete)


def website(snapshot):
    script = '''import {readFileSync} from 'node:fs';
import {validateEngineeringResults,deriveEngineeringResults} from MODULE;
const snapshot=validateEngineeringResults(JSON.parse(readFileSync(0,'utf8')),'65441349');
console.log(JSON.stringify({cla_report:snapshot.cla_report??null,vertical:deriveEngineeringResults(snapshot).vertical}));'''.replace('MODULE', json.dumps(MODULE))
    result = subprocess.run(['node', '--input-type=module', '-e', script], input=json.dumps(snapshot), text=True, encoding='utf-8', capture_output=True)
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads(result.stdout)


class WebsiteTests(unittest.TestCase):
    def qualified(self, evidence, row, domain=None):
        candidate, raw, complete = with_cla(evidence, row)
        if domain:
            candidate['domain'] = domain
        snapshot = qualifier.qualify(candidate, encode(raw), complete)
        snapshot['qualification'] = dict(version=1, package_inspection_digest='9' * 64, evidence_sha256=snapshot['definition_sha256'])
        return snapshot

    def test_report_value_is_the_whole_car_cla_as_is(self):
        derived = website(self.qualified(*available(value=2.5, area=.5)))
        vertical = derived['vertical']
        self.assertEqual(vertical['whole_car_cla_m2'], 2.5)
        self.assertEqual(vertical['cla_source'], 'full-car-cla-report')
        self.assertEqual(vertical['cla_report'], dict(name='Full_Car_ClA', reference_area_m2=.5))
        self.assertEqual(vertical['cla_check'], dict(status='match', expected_area_m2=.5))
        self.assertEqual(vertical['whole_car_factor'], 2)   # the geometry still drives CdA and force comparisons
        self.assertEqual(vertical['domain_cla_m2'], 1)      # the synthetic Cl x area, unchanged

    def test_mismatch_warns_and_never_changes_the_value(self):
        vertical = website(self.qualified(*available(value=5.0, area=1.0)))['vertical']
        self.assertEqual(vertical['whole_car_cla_m2'], 5.0)
        self.assertEqual(vertical['cla_check'], dict(status='mismatch', expected_area_m2=.5, warning=
            'Full Car CLA reference area is 1 m², but the setup has a symmetry plane on y=0 (half car: 0.5 m² expected). The value is shown as the report gives it.'))

    def test_parts_differ_warns_and_never_changes_the_value(self):
        evidence, row = available(value=2.5, area=.5)
        vertical = website(self.qualified(dict(evidence, parts='differ'), dict(row, parts='differ')))['vertical']
        self.assertEqual(vertical['whole_car_cla_m2'], 2.5)
        self.assertEqual(vertical['cla_source'], 'full-car-cla-report')
        self.assertEqual(vertical['cla_parts_warning'], 'The Full Car CLA report does not cover the same parts as Full_Car_Cl. The value is shown as the report gives it.')
        same = website(self.qualified(dict(evidence, parts='same'), dict(row, parts='same')))['vertical']
        self.assertNotIn('cla_parts_warning', same)

    def test_oct15_plus_x_report_is_refused_and_the_fallback_says_why(self):
        evidence = dict(status='wrong-direction', name='Full_Car_ClA', direction_si=[1.0, 0.0, 0.0], frame_class='star.common.LabCoordinateSystem')
        vertical = website(self.qualified(evidence, dict(status='wrong-direction')))['vertical']
        self.assertEqual(vertical['whole_car_cla_m2'], 2)
        self.assertEqual(vertical['cla_source'], 'fallback')
        self.assertEqual(vertical['cla_fallback'], 'the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used')

    def test_fallback_keeps_the_derivation_and_says_why(self):
        vertical = website(self.qualified(dict(status='missing'), dict(status='missing')))['vertical']
        self.assertEqual(vertical['whole_car_cla_m2'], 2)   # 2 x the synthetic half-domain Cl x area, as before
        self.assertEqual(vertical['cla_source'], 'fallback')
        self.assertEqual(vertical['cla_fallback'], 'no Full Car CLA report in this file')

    def test_older_snapshot_derivation_is_unchanged(self):
        candidate, raw, complete = synthetic_fixture()
        snapshot = qualifier.qualify(candidate, encode(raw), complete)
        snapshot['qualification'] = dict(version=1, package_inspection_digest='9' * 64, evidence_sha256=snapshot['definition_sha256'])
        derived = website(snapshot)
        self.assertIsNone(derived['cla_report'])
        self.assertEqual(set(derived['vertical']), {'status', 'cl', 'domain_cla_m2', 'dynamic_pressure_pa', 'whole_car_cla_m2', 'whole_car_factor', 'scope'})
        self.assertEqual(derived['vertical']['whole_car_cla_m2'], 2)


if __name__ == '__main__':
    unittest.main()
