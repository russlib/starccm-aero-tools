import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFile, mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const templates = fileURLToPath(new URL('../templates/', import.meta.url));
function python(program, args = []) {
  const result = spawnSync(process.platform === 'win32' ? 'py' : 'python3',
    [...(process.platform === 'win32' ? ['-3'] : []), '-c', program, templates, ...args],
    { encoding: 'utf8', windowsHide: true, timeout: 30000 });
  assert.equal(result.status, 0, result.stderr);
  return result.stdout.trim();
}

test('one declaration drives macro names, units and raw component monitoring without crowding residuals', () => {
  python(`import sys,os,json,tempfile
sys.path.insert(0,sys.argv[1])
from pathlib import Path
import run_job
from monitoring import Collector, REPORT_DEFINITIONS, RESIDUALS
os.environ['FIR_REPORT_ALLOWLIST']='invented-report'
assert run_job.report_environment()['FIR_REPORT_ALLOWLIST'].splitlines()==list(REPORT_DEFINITIONS)
assert len(run_job.FORCE_COLUMNS)==len(REPORT_DEFINITIONS)==8
assert 'Full_Car_ClA' not in REPORT_DEFINITIONS
with tempfile.TemporaryDirectory() as root:
    c=Collector(root,'123',forces=run_job.FORCE_COLUMNS)
    c.set_domain(dict(kind='half', reason='1 symmetry boundary(ies) on y=0'))
    residuals=sorted(RESIDUALS)
    c.row(['Iteration']+residuals,['1']+['.1']*len(residuals))
    for name,definition in REPORT_DEFINITIONS.items():
        assert definition['quantity']==('force' if definition['unit']=='N' else 'coefficient')
        c.consume('FIR_REPORT: iteration=100 name='+name+' value=-12.5D+00')
    for name in ['Unknown_Drag','downforce_Front_Wing','Full_Car_ClA']:
        c.consume('FIR_REPORT: iteration=100 name='+name+' value=999')
    c.publish()
    raw=json.loads((Path(root)/'monitoring/status.json').read_text())
    series={s['name']:s for s in raw['series'] if s['kind']=='force'}
    assert set(series)==set(REPORT_DEFINITIONS)
    assert len(raw['series'])==len(RESIDUALS)+8
    for name,definition in REPORT_DEFINITIONS.items():
        assert series[name]['unit']==definition['unit']
        assert series[name]['points']==[[100,-12.5]]
    assert any('Half-domain forces remain half-domain' in w for w in raw['warnings'])
    # Absent reports produce neither fabricated zeros nor empty series.
    empty=Collector(Path(root)/'empty','124',forces=run_job.FORCE_COLUMNS)
    empty.consume('FIR_REPORT: iteration=1 name=Downforce_Front_Wing value=NaN')
    empty.consume('FIR_REPORT: iteration=1 name=Downforce_Front_Wing value=1e999')
    assert not empty.series
    empty.consume('FIR_REPORT_FAILED: Downforce_Rear_Wing')
    assert empty.status['warnings']==['Report sample unavailable: Downforce_Rear_Wing.']
`);
});

test('actual Java sampling isolates optional failures, preserves exact case and keeps core totals fail-fast', async t => {
  const available = spawnSync('java', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (available.error?.code === 'ENOENT') return t.skip('Java source launcher unavailable');
  assert.equal(available.status, 0, available.stderr);
  const compiler = spawnSync('javac', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (compiler.error?.code === 'ENOENT') return t.skip('Java compiler unavailable');
  assert.equal(compiler.status, 0, compiler.stderr);
  const source = await readFile(path.join(templates, 'FirRun.java'), 'utf8');
  const method = source.slice(source.indexOf('  private static final Set<String> CORE_REPORTS'), source.indexOf('  private void finiteFlow('))
    .replaceAll('star.base.report.Report', 'Report');
  assert.ok(method.includes('FIR_REPORT_ALLOWLIST'));
  assert.match(source, /finiteFlow\(mesh\);slot=1-slot;save\(/);
  assert.match(source, /private void executeChecked\(\) throws Exception \{\s*unavailableReports\.clear\(\);/);
  const directory = await mkdtemp(path.join(tmpdir(), 'fir-report-method-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const harness = path.join(directory, 'SampleReportsHarness.java');
  await writeFile(harness, `import java.util.*;
class SampleReportsHarness {
  static class Report {
    final String name; double value;
    Report(String name,double value){this.name=name;this.value=value;}
    String getPresentationName(){return name;}
    double getReportMonitorValue(){if(value==999)throw new IllegalStateException("PRIVATE floating point exception");return value;}
  }
  static class Sim {
    final Map<String,Report> reports=new HashMap<>();
    int iteration=100; String lookupFailure="";
    Sim getReportManager(){return this;} Sim getSimulationIterator(){return this;}
    int getCurrentIteration(){return iteration;}
    Report getReport(String name){
      if(name.equals(lookupFailure))throw new IllegalArgumentException("PRIVATE lookup");
      if(reports.containsKey(name))return reports.get(name);
      // Model STAR's potentially case-insensitive fallback, including aliases.
      for(Report report:reports.values())if(report.name.equalsIgnoreCase(name))return report;
      return null;
    }
    void println(String line){System.out.println(line);}
    void put(String name,double value){reports.put(name,new Report(name,value));}
  }
  final Sim sim=new Sim();
${method}
  public static void main(String[] args){
    SampleReportsHarness h=new SampleReportsHarness();
    for(String name:CORE_REPORTS)h.sim.put(name,2.5);
    h.sim.put("Downforce_Front_Wing",-12.5);
    h.sim.put("Downforce_Undertray",8);
    h.sim.put("Downforce_undertray",9);
    h.sim.put("invented-report",42);
    String mode=args[0];
    if(mode.equals("optional-exception"))h.sim.put("Downforce_Front_Wing",999);
    if(mode.equals("optional-nan"))h.sim.put("Downforce_Front_Wing",Double.NaN);
    if(mode.equals("optional-infinity"))h.sim.put("Downforce_Front_Wing",Double.POSITIVE_INFINITY);
    if(mode.equals("optional-lookup"))h.sim.lookupFailure="Downforce_Front_Wing";
    if(mode.equals("optional-both")){h.sim.put("Downforce_Front_Wing",999);h.sim.put("Downforce_Rear_Wing",Double.NaN);}
    if(mode.equals("upper-only"))h.sim.reports.remove("Downforce_undertray");
    if(mode.equals("lower-only"))h.sim.reports.remove("Downforce_Undertray");
    if(mode.equals("core-nan"))h.sim.put(args[1],Double.NaN);
    if(mode.equals("core-exception"))h.sim.put(args[1],999);
    for(int checkpoint=0;checkpoint<2;checkpoint++){
      h.sampleReports();
      h.sim.println("FIR_SAVE_COMPLETE: checkpoint-"+checkpoint+".sim");
      h.sim.iteration+=100;
    }
  }
}`);
  const names = JSON.parse(python(`import sys,json;sys.path.insert(0,sys.argv[1]);from monitoring import REPORT_DEFINITIONS;print(json.dumps(list(REPORT_DEFINITIONS)))`));
  const compiled = spawnSync('javac', [harness], { encoding: 'utf8', windowsHide: true, timeout: 30000 });
  assert.equal(compiled.status, 0, compiled.stderr);
  const run = args => spawnSync('java', ['-cp', directory, 'SampleReportsHarness', ...args], {
    env: { ...process.env, FIR_REPORT_ALLOWLIST: names.join('\n') },
    encoding: 'utf8', windowsHide: true, timeout: 30000,
  });
  const result = run(['normal']);
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /name=Downforce_Front_Wing value=-12\.5/);
  assert.match(result.stdout, /name=Downforce_Undertray value=8\.0/);
  assert.match(result.stdout, /name=Downforce_undertray value=9\.0/);
  assert.doesNotMatch(result.stdout, /invented-report|Downforce_Rear_Wing/);
  for (const [mode, reason] of [['optional-exception', 'evaluation-failed'], ['optional-nan', 'non-finite'],
    ['optional-infinity', 'non-finite'], ['optional-lookup', 'lookup-failed']]) {
    const optional = run([mode]);
    assert.equal(optional.status, 0, optional.stderr);
    const markers = optional.stdout.split(/\r?\n/).filter(line => line.startsWith('FIR_REPORT_UNAVAILABLE:'));
    assert.deepEqual(markers, [`FIR_REPORT_UNAVAILABLE: Downforce_Front_Wing ${reason}`]);
    assert.ok(reason.length <= 80);
    assert.doesNotMatch(optional.stdout, /PRIVATE|floating point exception/);
    assert.equal(optional.stdout.match(/FIR_SAVE_COMPLETE:/g)?.length, 2);
    assert.doesNotMatch(optional.stdout, /name=Downforce_Front_Wing /);
    // Consume the actual Java output through the real template collector.
    const log = path.join(directory, `${mode}.log`);
    await writeFile(log, optional.stdout);
    python(`import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from monitoring import Collector
from run_job import FORCE_COLUMNS
root=Path(sys.argv[3]); root.mkdir()
for slot in (0,1): (root/('checkpoint-'+str(slot)+'.sim')).write_bytes(b'fixture')
c=Collector(root,'123',forces=FORCE_COLUMNS)
for line in Path(sys.argv[2]).read_text().splitlines(): c.consume(line)
c.publish()
assert c.status['checkpoint']['name']=='checkpoint-1.sim'
assert c.status['errors']==[] and c.status['state']=='running'
assert sum(w.startswith('Report sample unavailable: Downforce_Front_Wing') for w in c.status['warnings'])==1
assert ('force','Downforce_Front_Wing') not in c.series
`, [log, path.join(directory, `monitor-${mode}`)]);
  }
  for (const [mode, present, absent] of [['upper-only', 'Downforce_Undertray', 'Downforce_undertray'],
    ['lower-only', 'Downforce_undertray', 'Downforce_Undertray']]) {
    const alias = run([mode]);
    assert.equal(alias.status, 0, alias.stderr);
    assert.ok(alias.stdout.includes(`name=${present} `));
    assert.ok(!alias.stdout.includes(`name=${absent} `));
    assert.doesNotMatch(alias.stdout, /FIR_REPORT_UNAVAILABLE/);
  }
  const both = run(['optional-both']);
  assert.equal(both.status, 0, both.stderr);
  assert.deepEqual(both.stdout.split(/\r?\n/).filter(line => line.startsWith('FIR_REPORT_UNAVAILABLE:')), [
    'FIR_REPORT_UNAVAILABLE: Downforce_Front_Wing evaluation-failed',
    'FIR_REPORT_UNAVAILABLE: Downforce_Rear_Wing non-finite',
  ]);
  assert.equal(both.stdout.match(/FIR_SAVE_COMPLETE:/g)?.length, 2);
  const core = ['Full_Car_Downforce', 'Total_Car_Drag', 'Full_Car_Cl', 'Full_Car_Cd'];
  for (const mode of ['core-nan', 'core-exception']) for (const name of core) {
    const invalid = run([mode, name]);
    assert.notEqual(invalid.status, 0, `${mode}: ${name}`);
    assert.doesNotMatch(invalid.stdout, /FIR_SAVE_COMPLETE:|FIR_REPORT_UNAVAILABLE:/);
    assert.match(invalid.stderr, mode === 'core-nan' ? /Non-finite saved force report/ : /IllegalStateException/);
  }
});

test('real wrapper passes only the declared names into the STAR child environment', () => {
  python(`import sys,os,json,tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
import run_job
class Resources:
    def __init__(self,*args): pass
    def sample(self): pass
with tempfile.TemporaryDirectory() as root:
    root=Path(root)
    (root/'plan.json').write_text(json.dumps(dict(mode='solve',source=dict(size_bytes=10),resources=dict(hours=1))))
    def child(*args,**kwargs):
        assert kwargs['env']['FIR_REPORT_ALLOWLIST'].splitlines()==list(run_job.REPORT_DEFINITIONS)
        assert kwargs['env']['LM_PROJECT']=='fixture-only'
        raise OSError('fixture launch blocked')
    with patch.dict(os.environ,dict(FIR_RESULTS=str(root),LM_PROJECT='fixture-only',CDLMD_LICENSE_FILE='fixture-only',FIR_REPORT_ALLOWLIST='invented-report')), \
         patch.object(run_job,'__file__',str(root/'run_job.py')), \
         patch.object(run_job,'ResourceUsage',Resources), \
         patch.object(run_job.subprocess,'Popen',side_effect=child) as launch:
        try: run_job.run(['never-started'])
        except SystemExit: pass
        else: raise AssertionError('fixture must not launch')
        assert launch.call_count==1
`);
});


test('region reports are new private-copy telemetry; saved reports and collisions are untouched', async t => {
  const source = await readFile(path.join(templates, 'FirRun.java'), 'utf8');
  assert.ok(source.indexOf('Isolated private input required') < source.indexOf('      prepareTelemetry();'));
  assert.equal(source.match(/      prepareTelemetry\(\);/g).length, 1);
  assert.match(source, /if\(!mode.equals\("mesh-only"\)\) \{\s*FvRepresentation mesh=volume\(\);\s*prepareTelemetry\(\);/);
  const methods = source.slice(source.indexOf('  private boolean matchingRegionReport('), source.indexOf('  private void finiteFlow('))
    .replaceAll('star.base.report.Report', 'Report').replaceAll('star.flow.ForceCoefficientReport', 'CoefficientReport')
    .replaceAll('star.flow.ForceReportForceOption.Type', 'ForceType').replaceAll('star.flow.ForceReport', 'ForceReport');
  const directory = await mkdtemp(path.join(tmpdir(), 'fir-regions-'));
  t.after(() => rm(directory, {recursive:true, force:true}));
  const harness = path.join(directory, 'RegionHarness.java');
  await writeFile(harness, `import java.util.*;
class RegionHarness {
  enum ForceType {PRESSURE_AND_SHEAR}
  static class Units {}
  static class Report {
    String name; boolean existing; double value=7;
    Report(String n){name=n;existing=true;} Report(){existing=false;}
    String getPresentationName(){return name;}
    void setPresentationName(String n){if(existing)throw new AssertionError("existing modified");name=n;}
    double getReportMonitorValue(){return value;}
  }
  static class Quantity {void setValue(double v){value=v;}double value; Quantity(double v){value=v;} double getSIValue(){return value;}}
  static class CoefficientReport extends Report {
    Quantity area=new Quantity(.6); CoefficientReport(){super("Full_Car_Cl");}
    Quantity getReferenceArea(){return area;}
  }
  static class Direction {double[] xyz; void setComponents(double x,double y,double z){xyz=new double[]{x,y,z};}Direction getSIVector(){return this;}double[] toDoubleArray(){return xyz;}}
  static class Force {ForceType type;void setSelected(ForceType t){type=t;}ForceType getSelectedElement(){return type;}}
  static class Parts {List<Boundary> boundaries=new ArrayList<>();int calls;boolean collection;
    void setObjects(Boundary b){calls++;boundaries=Arrays.asList(b);}
    void setObjects(Collection<Boundary> b){calls++;collection=true;boundaries=new ArrayList<>(b);}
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
  static class Regions {Region region=new Region();List<Region> extra=new ArrayList<>();
    Collection<Region> getRegions(){List<Region> all=new ArrayList<>();all.add(region);all.addAll(extra);return all;}}
  static class Reports {
    List<Report> values=new ArrayList<>();List<Report> getObjects(){return values;}
    Report getReport(String n){return values.stream().filter(r->n.equals(r.name)).findFirst().orElse(null);}
    ForceReport createReport(Class<ForceReport> c){ForceReport r=new ForceReport();values.add(r);return r;}
    void removeObjects(Report r){if(r.existing||!values.remove(r))throw new AssertionError("Wrong removal");}
  }
  static class Sim {
    Reports reports=new Reports();Regions regions=new Regions();Units units=new Units();Object lab=new Object();List<String> lines=new ArrayList<>();
    Reports getReportManager(){return reports;}Regions getRegionManager(){return regions;}
    Sim getCoordinateSystemManager(){return this;}Object getLabCoordinateSystem(){return lab;}
    Sim getUnitsManager(){return this;}Units getObject(String n){if(!n.equals("N"))throw new AssertionError();return units;}
    Sim getSimulationIterator(){return this;}int getCurrentIteration(){return 100;}
    void println(String s){lines.add(s);}
  }
  Object volume(){return sim;}
  Sim sim=new Sim();
  ${methods}
  static void require(boolean condition){if(!condition)throw new AssertionError();}
  public static void main(String[] args){
    RegionHarness h=new RegionHarness();
    String[] car={"Bodywork","Chassis","Flow Conditioning","Front Tires","Front Wing","Nose Cone","Percy","Rear Tires","Rear Wing","Rear Wing Mounting","Undertray","UC22 Powertrain","UC26 Suspention","Ground","Side Walls","Symmetry","Inlet","Outlet"};
    for(String b:car)h.sim.regions.region.boundaries.values.add(new Boundary(b));
    CoefficientReport cl=new CoefficientReport();h.sim.reports.values.add(cl);
    for(String n:new String[]{"Downforce_Front_Wing","Downforce_Rear_Wing","Downforce_undertray","Full_Car_ClA"})h.sim.reports.values.add(new Report(n));
    Report collision=new Report("Aero_Region_Downforce__Bodywork");h.sim.reports.values.add(collision);
    if(args[0].equals("unknown-area"))cl.area.value=Double.NaN;
    if(args[0].equals("missing-front"))h.sim.reports.values.removeIf(r->r.name.equals("Downforce_Front_Wing"));
    // Multi-region: porous radiator/fan regions, plus a car boundary split across two regions.
    boolean multi=args[0].equals("multi-region");
    Boundary splitChassis=new Boundary("Chassis");
    if(multi){
      Region radiator=new Region();
      for(String b:new String[]{"Radiator Inlet","Radiator Outlet","Fan Interface"})radiator.boundaries.values.add(new Boundary(b));
      radiator.boundaries.values.add(splitChassis);
      h.sim.regions.extra.add(radiator);
    }
    h.prepareTelemetry();
    require(h.regionReports.size()==(args[0].equals("missing-front")?10:9));
    require(h.sim.reports.values.size()==15);
    require(h.sim.reports.getReport(collision.name)==collision);
    require(h.sim.lines.contains("FIR_REGION_REPORTS_UNAVAILABLE: 1 name-collision"));
    for(Report r:h.sim.reports.values)if(r instanceof ForceReport f){
      require(!f.existing&&!f.ideal&&f.units==h.sim.units&&f.frame==h.sim.lab);
      require(Arrays.equals(f.direction.xyz,new double[]{0,0,-1}));
      require(f.force.type==ForceType.PRESSURE_AND_SHEAR);
      require(f.parts.calls==1&&!f.parts.boundaries.isEmpty());
      for(Boundary b:f.parts.boundaries){
        require(f.name.equals("Aero_Region_Downforce__"+b.name));
        require(!Arrays.asList("Ground","Side Walls","Symmetry","Inlet","Outlet","Rear Wing","Undertray","Radiator Inlet","Radiator Outlet","Fan Interface").contains(b.name));
      }
      boolean split=multi&&f.name.equals("Aero_Region_Downforce__Chassis");
      // Single-region selection keeps the original one-boundary call exactly.
      require(f.parts.boundaries.size()==(split?2:1)&&f.parts.collection==split);
      if(split)require(f.parts.boundaries.contains(splitChassis));
      // A saved report with this exact selection is recognised on resume; a subset is not.
      require(h.matchingRegionReport(f,f.name,f.parts.boundaries));
      if(split)require(!h.matchingRegionReport(f,f.name,Arrays.asList(splitChassis)));
    }
    h.sampleReports();
    require(h.sim.lines.stream().anyMatch(s->s.contains("name=Aero_Region_Downforce__Flow Conditioning value=7.0")));
    require(h.sim.lines.stream().noneMatch(s->s.contains("name="+collision.name+" ")||s.contains("name=Full_Car_ClA ")));
    require(h.sim.lines.contains(args[0].equals("unknown-area")?"FIR_CL_REFERENCE_AREA_UNAVAILABLE":"FIR_CL_REFERENCE_AREA_M2: 0.6"));
    System.out.println("passed");
  }
}`);
  const compiled = spawnSync('javac', [harness], {encoding:'utf8', windowsHide:true, timeout:30000});
  assert.equal(compiled.status, 0, compiled.stderr);
  for (const mode of ['normal', 'unknown-area', 'missing-front', 'multi-region']) {
    const result = spawnSync('java', ['-cp', directory, 'RegionHarness', mode], {encoding:'utf8', windowsHide:true, timeout:30000,
      env:{...process.env,FIR_REPORT_ALLOWLIST:'Full_Car_Cl'}});
    assert.equal(result.status, 0, result.stderr);
  }
});

test('dynamic region parsing is strict and ClA uses only this run reference area', () => {
  python(`import sys,tempfile,math
sys.path.insert(0,sys.argv[1])
from monitoring import Collector, CAR_BOUNDARIES, REGION_PREFIX, CLA_NAME, region_report
from run_job import FORCE_COLUMNS
with tempfile.TemporaryDirectory() as root:
    c=Collector(root,'123',forces=FORCE_COLUMNS)
    for name in CAR_BOUNDARIES:
        c.consume('FIR_REPORT: iteration=100 name='+REGION_PREFIX+name+' value=-12.5')
    for bad in ['Ground','Side Walls','Symmetry','Inlet','Outlet','Flow_Conditioning','Flow Conditioning/secret','Front Wing\\nsecret','Bodywork..','Bodywork  ','A'*100]:
        assert not region_report(REGION_PREFIX+bad)
        c.consume('FIR_REPORT: iteration=100 name='+REGION_PREFIX+bad+' value=999')
    assert len(c.series)==13
    assert all(s['unit']=='N' and s['points']==[[100,-12.5]] for s in c.series.values())
    c.consume('FIR_REPORT_UNAVAILABLE: '+REGION_PREFIX+'Bodywork name-collision')
    c.consume('FIR_REPORT_UNAVAILABLE: '+REGION_PREFIX+'Ground name-collision')
    assert sum('name-collision' in w for w in c.status['warnings'])==1
    c.consume('FIR_REPORT: iteration=100 name=Full_Car_Cl value=3')
    assert ('force',CLA_NAME) not in c.series
    assert any('Whole-car ClA unavailable' in w for w in c.status['warnings'])
    c.consume('FIR_CL_REFERENCE_AREA_M2: .6')
    c.set_domain(dict(kind='half', reason='1 symmetry boundary(ies) on y=0'))
    c.consume('FIR_REPORT: iteration=200 name=Full_Car_Cl value=3')
    c.consume('FIR_REPORT: iteration=300 name=Full_Car_Cl value=-2')
    c.consume('FIR_REPORT: iteration=300 name=Full_Car_ClA value=999')
    derived=c.series['force',CLA_NAME]
    assert derived['unit']=='m^2' and derived['points']==[[200,3.5999999999999996],[300,-2.4]]
    assert not any(s['name']=='Full_Car_ClA' for s in c.series.values())
    for area in ['NaN','Infinity','0','-1','1e999']:
        empty=Collector(root+'/empty'+area,'124',forces=FORCE_COLUMNS)
        empty.consume('FIR_CL_REFERENCE_AREA_M2: '+area)
        empty.set_domain(dict(kind='half', reason='1 symmetry boundary(ies) on y=0'))
        empty.consume('FIR_REPORT: iteration=1 name=Full_Car_Cl value=3')
        assert ('force',CLA_NAME) not in empty.series
`);
});
