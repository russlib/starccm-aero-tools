import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFile, mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseInspectionLog, validateSimulatedDomain } from '../lib/parser.mjs';
import { buildPackage } from '../lib/fir-package.mjs';
import { runFields } from './fixtures.mjs';

// Issue #284: whole-car ClA is 2 x Cl x area only for a half car (symmetry plane on y=0), Cl x area for a full domain,
// and a labelled simulated-domain value when undetermined. The decision is the engineering extraction's DomainKind,
// made by the desktop inspection before submission and carried in plan.json; nothing is queried on Fir.
const root = fileURLToPath(new URL('../', import.meta.url));
const templates = path.join(root, 'templates');
const extraction = fileURLToPath(new URL('../../postprocess/engineering-results-any/ExtractEngineeringResults.java', import.meta.url));
const HALF = { kind: 'half', reason: '1 symmetry boundary(ies) on y=0' };
const FULL = { kind: 'full', reason: 'all full-domain conditions hold' };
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
const inspectionLog = rows => ['AERO_INSPECT_BEGIN', 'AERO_INSPECT\tSaved state\tIteration\t0',
  ...rows.map(([label, value]) => `AERO_INSPECT\tSimulated domain\t${label}\t${value}`), 'AERO_INSPECT_END'].join('\n');
function plan(localInspection) {
  const source = { path: 'C:\\Cases\\original.sim', sha256: 'a'.repeat(64), size_bytes: 100 };
  return { id: randomUUID(), mode: 'solve', source, resources: { cores: 48, ram_gib: 256, hours: 2 }, target_iterations: 1000,
    mesh_operations: [], ...runFields('solve', source), ...(localInspection === undefined ? {} : { local_inspection: localInspection }) };
}

test('the Fir solve path gains no geometry query; the desktop inspection decides with the pinned extraction rule', async () => {
  const run = await readFile(path.join(templates, 'FirRun.java'), 'utf8');
  for (const query of ['computeBoundsForParts', 'getSceneManager', 'DefinitionDomain', 'DomainKind', 'FIR_DOMAIN_KIND'])
    assert.ok(!run.includes(query), `FirRun.java must not contain ${query}`);
  const inspect = await readFile(path.join(root, 'InspectSetup.java'), 'utf8');
  const extract = await readFile(extraction, 'utf8');
  assert.equal(block(inspect, 'final class DomainKind {', '\n}\n'), block(extract, 'final class DomainKind {', '\n}\n'));
  assert.equal(inspect.match(/    simulatedDomain\(\);/g).length, 1);
  assert.ok(inspect.indexOf('    simulatedDomain();') < inspect.indexOf('section="Inspection";out("State unchanged"'));
  const job = await readFile(path.join(templates, 'run_job.py'), 'utf8');
  assert.match(job, /collector\.set_domain\(plan\.get\('simulated_domain'\)\)/);
});

test('inspection rows reach the job plan only when valid and for the inspected source', () => {
  assert.deepEqual(parseInspectionLog(inspectionLog([['Kind', 'half'], ['Reason', HALF.reason], ['Evidence', 'AERO_DOMAIN_KIND=half ...']])).simulated_domain, HALF);
  assert.deepEqual(parseInspectionLog(inspectionLog([['Kind', 'full'], ['Reason', FULL.reason]])).simulated_domain, FULL);
  for (const rows of [[], [['Kind', 'full'], ['Reason', HALF.reason]], [['Kind', 'half'], ['Reason', FULL.reason]], [['Kind', 'half'], ['Reason', 'C:\\private']],
    [['Kind', 'half'], ['Kind', 'full'], ['Reason', FULL.reason]], [['Kind', 'side'], ['Reason', HALF.reason]]])
    assert.equal('simulated_domain' in parseInspectionLog(inspectionLog(rows)), false, JSON.stringify(rows));
  assert.equal(validateSimulatedDomain({ ...HALF, extra: 1 }).extra, undefined);
  // Undetermined outcomes keep their reason and the failing call; a legacy "half" with another reason is undetermined.
  const failed = { kind: 'undetermined', reason: 'domain detection failed (NeoException)', detail: 'wheel axes of the Full_Car_Cl boundaries: NeoException: no report' };
  assert.deepEqual(parseInspectionLog(inspectionLog([['Kind', failed.kind], ['Reason', failed.reason], ['Detail', failed.detail]])).simulated_domain, failed);
  assert.deepEqual(validateSimulatedDomain({ kind: 'half', reason: 'car or fluid y bounds unreadable' }), { kind: 'undetermined', reason: 'car or fluid y bounds unreadable' });
  for (const bad of [{ kind: 'undetermined', reason: HALF.reason }, { kind: 'undetermined', reason: FULL.reason }, { kind: 'full', reason: 'car or fluid y bounds unreadable' }])
    assert.equal(validateSimulatedDomain(bad), null, JSON.stringify(bad));
  assert.equal(validateSimulatedDomain({ ...failed, detail: 'x' + String.fromCharCode(10) + 'y' }).detail, undefined);
  assert.equal(validateSimulatedDomain({ ...failed, detail: 'x'.repeat(301) }).detail, undefined);
  const packaged = local => JSON.parse(buildPackage(plan(local))['plan.json']).simulated_domain;
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), simulated_domain: FULL }), FULL);
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), simulated_domain: HALF }), HALF);
  assert.equal(packaged({ source_sha256: 'b'.repeat(64), simulated_domain: FULL }), undefined);   // another file's inspection
  assert.equal(packaged({ source_sha256: 'a'.repeat(64), simulated_domain: { kind: 'full', reason: HALF.reason } }), undefined);
  assert.deepEqual(packaged({ source_sha256: 'a'.repeat(64), simulated_domain: failed }), failed);   // the detail reaches plan.json
  assert.equal(packaged(null), undefined);
  assert.equal(packaged(undefined), undefined);
});

test('monitor factor: half 2, full 1, undetermined or unrecorded gives a labelled simulated-domain value', () => {
  python(`import sys,tempfile
sys.path.insert(0,sys.argv[1])
from monitoring import Collector, CLA_NAME, CLA_FULL_NAME, CLA_DOMAIN_NAME, DOMAIN_NOTES
from run_job import FORCE_COLUMNS
NAMES=(CLA_NAME,CLA_FULL_NAME,CLA_DOMAIN_NAME)
def run(root, record, unset=False):
    c=Collector(root,'123',forces=FORCE_COLUMNS)
    if not unset: c.set_domain(record)
    c.consume('FIR_CL_REFERENCE_AREA_M2: .6')
    c.consume('FIR_REPORT: iteration=100 name=Full_Car_Downforce value=10')
    c.consume('FIR_REPORT: iteration=100 name=Full_Car_Cl value=3')
    c.publish()
    return c, {name:s['points'] for (kind,name),s in c.series.items() if name in NAMES}
with tempfile.TemporaryDirectory() as root:
    half,cla=run(root+'/h',dict(kind='half',reason='1 symmetry boundary(ies) on y=0'))
    assert cla=={CLA_NAME:[[100,2*3*.6]]}, cla
    assert half.status['domain']==dict(kind='half',reason='1 symmetry boundary(ies) on y=0',whole_car_factor=2)
    assert DOMAIN_NOTES[2] in half.status['warnings'] and not any(w.startswith('Whole-car ClA unavailable') for w in half.status['warnings'])
    full,cla=run(root+'/f',dict(kind='full',reason='all full-domain conditions hold'))
    assert cla=={CLA_FULL_NAME:[[100,3*.6]]}, cla
    assert full.status['domain']['whole_car_factor']==1 and DOMAIN_NOTES[1] in full.status['warnings']
    assert not any('Half-domain' in w for w in full.status['warnings'])
    assert full.series['force','Full_Car_Downforce']['points']==half.series['force','Full_Car_Downforce']['points']==[[100,10.0]]
    cases=[(dict(kind='half',reason=r),r) for r in ['car or fluid y bounds unreadable','2 symmetry boundary(ies) of unknown extent',
           'car does not reach 0.1 m to each side of y=0','fluid does not extend beyond the car on both sides in y',
           'domain detection failed (NoSuchMethodException)']]
    cases+=[(None,'domain not recorded'),(dict(kind='full',reason='1 symmetry boundary(ies) on y=0'),'domain record unreadable'),
            (dict(kind='half',reason='all full-domain conditions hold'),'domain record unreadable'),
            (dict(kind='half',reason='/private/path'),'domain record unreadable'),('full','domain record unreadable')]
    for i,(record,reason) in enumerate(cases):
        c,cla=run(root+'/u'+str(i),record)
        assert cla=={CLA_DOMAIN_NAME:[[100,3*.6]]}, (record,cla)
        assert c.status['domain']==dict(kind='undetermined',reason=reason,whole_car_factor=None), c.status['domain']
        assert 'Whole-car ClA unavailable: half car or full domain is undetermined ('+reason+').' in c.status['warnings']
        assert DOMAIN_NOTES[None] in c.status['warnings'] and not any('Half-domain' in w for w in c.status['warnings'])
        assert 'private' not in str(c.status)
    # A Collector nobody configured (older wrapper) is undetermined, never assumed half.
    c,cla=run(root+'/n',None,unset=True)
    assert set(cla)=={CLA_DOMAIN_NAME} and c.status['domain']['reason']=='domain not recorded'
    # A decision set after the first report sample replaces the note in place.
    late=Collector(root+'/l','125',forces=FORCE_COLUMNS)
    late.consume('FIR_REPORT: iteration=1 name=Full_Car_Downforce value=10')
    assert late.status['warnings']==[DOMAIN_NOTES[None]]
    late.set_domain(dict(kind='full',reason='all full-domain conditions hold'))
    assert late.status['warnings']==[DOMAIN_NOTES[1]]
`);
});

test('ClA factor: a full domain is not doubled, a half car is', () => {
  // Invented inputs. Expected ClA is Cl x area, doubled only for a half car.
  const out = python(`import sys,tempfile
sys.path.insert(0,sys.argv[1])
from monitoring import Collector, CLA_NAME, CLA_FULL_NAME
from run_job import FORCE_COLUMNS
def cla(root, record, cl, area):
    c=Collector(root,'1',forces=FORCE_COLUMNS)
    c.set_domain(record)
    c.consume('FIR_CL_REFERENCE_AREA_M2: '+area)
    c.consume('FIR_REPORT: iteration=2400 name=Full_Car_Cl value='+cl)
    return {name:s['points'][-1][1] for (kind,name),s in c.series.items() if name in (CLA_NAME,CLA_FULL_NAME)}
HALF=dict(kind='half',reason='1 symmetry boundary(ies) on y=0')
FULL=dict(kind='full',reason='all full-domain conditions hold')
with tempfile.TemporaryDirectory() as root:
    before=cla(root+'/a',HALF,'2.0','1.25')[CLA_NAME]
    after=cla(root+'/b',FULL,'2.0','1.25')[CLA_FULL_NAME]
    assert before==5.0, before
    assert after==2.5, after
    assert abs(before/after-2)<1e-12
    half=cla(root+'/c',HALF,'2.0','0.5')
    assert half=={CLA_NAME:2.0}, half
    print(before,after,half[CLA_NAME])
`);
  assert.match(out, /^5\.0 2\.5 2\.0$/);
});

test('InspectSetup decides from read-only definitions: half proven, full never claimed, failures undetermined with detail', async t => {
  const compiler = spawnSync('javac', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (compiler.error?.code === 'ENOENT') return t.skip('Local JDK unavailable');
  const inspect = await readFile(path.join(root, 'InspectSetup.java'), 'utf8');
  const classes = block(inspect, 'final class DefinitionDomain {', '\n}\n') + '\n' + block(inspect, 'final class DomainKind {', '\n}\n');
  // Nothing that STAR refuses in -readonly, or that ends the session, is called (see the real-file check in the PR).
  for (const call of ['computeBoundsForParts', 'getPartExtents', 'getRegionExtents', '"computeCentroids"', '"getBounds"', 'getSceneManager'])
    assert.ok(!classes.includes(call), `DefinitionDomain must not call ${call}`);
  const directory = await mkdtemp(path.join(tmpdir(), 'inspect-domain-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  // Stand-ins with STAR's method names only; DefinitionDomain reaches them by reflection.
  await writeFile(path.join(directory, 'DomainHarness.java'), `import java.util.*;
${classes}
public class DomainHarness {
  public static class Named {String name;Named(String n){name=n;}public String getPresentationName(){return name;}}
  public static class LabCoordinateSystem extends Named {LabCoordinateSystem(){super("Laboratory");}}
  public static class CartesianCoordinateSystem extends Named {CartesianCoordinateSystem(){super("Local");}}
  static final Object LAB=new LabCoordinateSystem();
  public static class Coordinate {List<Double> v;Object cs;Coordinate(Object cs,double... xyz){this.cs=cs;v=new ArrayList<>();for(double d:xyz)v.add(d);}
    public List<Double> getSIValue(){return v;}public Object getCoordinateSystem(){return cs;}}
  public static class Group {List<Object> items=new ArrayList<>();public List<Object> getObjects(){return items;}public List<Object> getRegions(){return items;}public List<Object> getBoundaries(){return items;}}
  public static class PartSurface extends Named {Object part;PartSurface(String n,Object p){super(n);part=p;}public Object getPart(){return part;}}
  public static class Patched extends Named {Map<Object,List<Integer>> patches=new HashMap<>();Patched(String n){super(n);}
    public List<Integer> getPartSurfacePatches(Object surface){return patches.getOrDefault(surface,new ArrayList<>());}}
  public static class SimpleBlockPart extends Patched {Coordinate c1,c2;int base;SimpleBlockPart(int base,double... c){super("Fluid Vol");this.base=base;c1=new Coordinate(LAB,c[0],c[1],c[2]);c2=new Coordinate(LAB,c[3],c[4],c[5]);}
    public Coordinate getCorner1(){return c1;}public Coordinate getCorner2(){return c2;}
    public int getMinXFace(){return base;}public int getMaxXFace(){return base+1;}public int getMinYFace(){return base+2;}
    public int getMaxYFace(){return base+3;}public int getMinZFace(){return base+4;}public int getMaxZFace(){return base+5;}}
  public static class Operation extends Named {Group inputs=new Group();Operation(String n){super(n);}public Group getInputGeometryObjects(){return inputs;}}
  public static class SubtractPartsOperation extends Operation {Object target;SubtractPartsOperation(String n){super(n);}public Object getTargetPart(){return target;}}
  public static class CadPart extends Patched {CadPart(String n){super(n);}}
  public static class PorousRegion {} public static class InterfaceBoundaryType {} public static class VelocityInletBoundary {}
  public static class RegionInterface extends Named {Object r0,r1;RegionInterface(Object a,Object b){super("Interface");r0=a;r1=b;}public Object getRegion0(){return r0;}public Object getRegion1(){return r1;}}
  public static class TransformPartsOperation extends Operation {Group transforms=new Group();TransformPartsOperation(){super("Yaw Rotation Fluid Vol");}public Group getTransforms(){return transforms;}}
  public static class RotationControl {Coordinate axis,origin;RotationControl(Coordinate a,Coordinate o){axis=a;origin=o;}public Coordinate getAxisVector(){return axis;}public Coordinate getOrigin(){return origin;}}
  public static class TranslationControl {}
  public static class MeshOperationPart extends Patched {Operation op;MeshOperationPart(Operation op){super(op.name);this.op=op;}public Operation getOperation(){return op;}}
  public static class SolidModelPart extends Named {SolidModelPart(String n){super(n);}}
  public static class SymmetryBoundary {} public static class WallBoundary {} public static class FluidRegion {} public static class SolidRegion {}
  public static class LocalAxis {Object cs;LocalAxis(Object cs){this.cs=cs;}public LocalAxis getModelPartValue(){return this;}public Object getCoordinateSystem(){return cs;}}
  public static class CylindricalCoordinateSystem extends Named {Coordinate origin;CylindricalCoordinateSystem(String n,Object parent,double y){super(n);origin=new Coordinate(parent,0,y,.22);}public Coordinate getOrigin(){return origin;}}
  public static class Boundary extends Named {Object type;Group surfaces=new Group(),values=new Group();Boundary(String n,Object t){super(n);type=t;}
    public Object getBoundaryType(){return type;}public Group getPartSurfaceGroup(){return surfaces;}public Group getValues(){return values;}}
  public static class Region extends Named {Object type;Group parts=new Group(),boundaries=new Group();Region(String n,Object t){super(n);type=t;}
    public Object getRegionType(){return type;}public Group getPartGroup(){return parts;}public Group getBoundaryManager(){return boundaries;}}
  public static class ForceCoefficientReport extends Named {Group parts=new Group();ForceCoefficientReport(){super("Full_Car_Cl");}public Group getParts(){return parts;}}
  public static class Reports {Object cl;public Object getReport(String n){if(cl==null)throw new IllegalStateException("Named object \\""+n+"\\" does not exist in manager");return cl;}}
  public static class Sim {Reports reports=new Reports();Group regions=new Group(),interfaces=new Group();public Reports getReportManager(){return reports;}public Group getRegionManager(){return regions;}public Group getInterfaceManager(){return interfaces;}}
  static Object[] build(String mode){
    List<Object> operations0=new ArrayList<>();
    boolean full=mode.startsWith("full");
    double yhi=mode.equals("full-narrow")?16.5:full?16.5:0, ylo=mode.equals("full-narrow")?-.5:-16.5;
    SimpleBlockPart block=new SimpleBlockPart(97209,-32,ylo,0,17.5,yhi,14);
    if(mode.equals("local-frame"))block.c2=new Coordinate(new CartesianCoordinateSystem(),17.5,yhi,14);
    SubtractPartsOperation subtract=new SubtractPartsOperation("Subtract");MeshOperationPart fluidPart=new MeshOperationPart(subtract);
    SolidModelPart body=new SolidModelPart("Body 2");
    if(mode.equals("imported-target")){
      // The reviewer's second fixture: a full-width imported domain is the subtraction target and the half block a cutter.
      CadPart domain=new CadPart("Imported Domain");subtract.inputs.items.add(domain);subtract.target=domain;
    }
    if(!mode.equals("no-block"))subtract.inputs.items.add(block);
    if(!mode.equals("imported-target"))subtract.target=mode.equals("no-block")?body:block;
    subtract.inputs.items.add(body);
    Sim sim=new Sim();Region fluid=new Region("External Flow",new FluidRegion());fluid.parts.items.add(fluidPart);sim.regions.items.add(fluid);
    sim.regions.items.add(new Region("Solid",new SolidRegion()));
    // The block's Y faces, as the Subtract output's surfaces with the block's patch ids.
    PartSurface sym=new PartSurface("Fluid Vol.Sym Plane",fluidPart),far=new PartSurface("Fluid Vol.Far Walls",fluidPart);
    fluidPart.patches.put(sym,List.of(block.getMaxYFace()));fluidPart.patches.put(far,List.of(block.getMinYFace()));
    String symFace=mode.equals("symmetry-far-wall")?"far":full||mode.equals("symmetry-unmapped")?"none":"sym";
    if(mode.equals("lineage-mismatch")){
      // A y=0 symmetry surface on a part that does not descend from the block, carrying the block's MaxY patch id.
      Operation imprint=new Operation("Imprint");imprint.inputs.items.add(body);MeshOperationPart other=new MeshOperationPart(imprint);
      fluid.parts.items.add(other);sym=new PartSurface("Other.Sym Plane",other);other.patches.put(sym,List.of(block.getMaxYFace()));
    }
    if(!symFace.equals("none")){Boundary b=new Boundary("Sym Plane",new SymmetryBoundary());b.surfaces.items.add(symFace.equals("sym")?sym:far);fluid.boundaries.items.add(b);}
    if(mode.equals("two-sided")||mode.equals("radiator-same-side")){
      // A second fluid region with its own block: across y=0 (the reviewer's two-region fixture) or a porous box below it.
      SimpleBlockPart second=mode.equals("two-sided")?new SimpleBlockPart(50000,-32,0,0,17.5,16.5,14):new SimpleBlockPart(50000,.5,-.9,.1,1,-.5,.5);
      Region other=new Region(mode.equals("two-sided")?"Other Flow":"Radiator",mode.equals("two-sided")?new FluidRegion():new PorousRegion());other.parts.items.add(second);sim.regions.items.add(other);
    }
    if(mode.equals("radiator-cutters")||mode.startsWith("cutter-")){
      // Expected real-file shape: imported radiator and fan volumes cut from the block by the same subtraction, each in its
      // own porous / fluid region with interface (and leftover wall) boundaries and an interface with the outer region.
      // cutter-*: the reviewer's imported passage (y -0.35 to +0.95 m, beyond the stubs' reach) reused as a porous region.
      String[] names=mode.equals("radiator-cutters")?new String[]{"Radiator","Fan"}:new String[]{"Passage"};
      for(String n:names){CadPart part=new CadPart(n+" Volume");subtract.inputs.items.add(part);
        Region r=new Region(n,n.equals("Fan")?new FluidRegion():new PorousRegion());r.parts.items.add(part);sim.regions.items.add(r);
        r.boundaries.items.add(new Boundary(n+" Interface",new InterfaceBoundaryType()));r.boundaries.items.add(new Boundary(n+" Shroud",new WallBoundary()));
        if(mode.equals("cutter-inlet"))r.boundaries.items.add(new Boundary(n+" Inlet",new VelocityInletBoundary()));
        if(!mode.equals("cutter-no-interface"))sim.interfaces.items.add(new RegionInterface(n.equals("Fan")?r:fluid,n.equals("Fan")?fluid:r));}
    }
    if(mode.equals("imported-plus-y")||mode.equals("independent-import")){
      // The reviewer's first fixture (an imported +Y fluid region beside the half block), and an imported fluid region with
      // no relation to the block even though it would sit on the fluid side: neither can be bounded read-only.
      Region r=new Region(mode.equals("imported-plus-y")?"Plus Y Flow":"Imported Flow",new FluidRegion());r.parts.items.add(new CadPart("Imported Volume"));sim.regions.items.add(r);
    }
    if(mode.equals("block-also-cutter")){SubtractPartsOperation other=new SubtractPartsOperation("Cut With Fluid Vol");other.inputs.items.add(body);other.inputs.items.add(block);other.target=body;operations0.add(other);}
    if(mode.equals("symmetry-unmapped")||mode.equals("half-plus-unmapped")){Boundary b=new Boundary("Side",new SymmetryBoundary());b.surfaces.items.add(new PartSurface("Other",fluidPart));fluid.boundaries.items.add(b);}
    Boundary tyres=new Boundary("Front Tires",new WallBoundary());fluid.boundaries.items.add(tyres);
    Object wheelFrame=mode.equals("axis-local")?new CartesianCoordinateSystem():LAB;
    double[] axes=mode.equals("full-narrow")||mode.equals("two-sided")||mode.equals("axes-both-sides")?new double[]{-.62,.62}
      // The reviewer's wind tunnel: a whole car centred at y=-8.25 m against nothing, the symmetry boundary on the y=0 wall.
      :mode.equals("wind-tunnel")?new double[]{-8.87,-7.63,-8.87,-7.63}:new double[]{-.62,-.6};
    if(!mode.equals("no-axes"))for(double y:axes)tyres.values.items.add(new LocalAxis(new CylindricalCoordinateSystem("Wheel",wheelFrame,y)));
    ForceCoefficientReport cl=new ForceCoefficientReport();cl.parts.items.add(tyres);if(!mode.equals("no-cl"))sim.reports.cl=cl;
    List<Object> operations=new ArrayList<>();operations.add(subtract);operations.addAll(operations0);
    if(full||mode.equals("half-rotated")||mode.equals("translated")||mode.equals("full-offset-rotation")){
      TransformPartsOperation yaw=new TransformPartsOperation();yaw.inputs.items.add(block);operations.add(yaw);
      if(mode.equals("translated"))yaw.transforms.items.add(new TranslationControl());
      else yaw.transforms.items.add(new RotationControl(new Coordinate(LAB,0,0,1),new Coordinate(LAB,0,mode.equals("full-offset-rotation")||mode.equals("half-rotated")?-2:0,0)));
    }
    if(mode.equals("translated-output")||mode.equals("car-transformed")){
      // A transform later in the chain: the Subtract output translated, or the car rotated.
      TransformPartsOperation move=new TransformPartsOperation();move.inputs.items.add(mode.equals("car-transformed")?body:fluidPart);operations.add(move);
      move.transforms.items.add(mode.equals("car-transformed")?new RotationControl(new Coordinate(LAB,0,0,1),new Coordinate(LAB,0,0,0)):new TranslationControl());
    }
    return new Object[]{sim,operations};
  }
  public static void main(String[] args){
    for(String mode:args){
      Object[] b=build(mode);
      @SuppressWarnings("unchecked") Map<String,Object> d=DefinitionDomain.read(b[0],(List<Object>)b[1]);
      System.out.println(mode+"|"+d.get("kind")+"|"+d.get("reason")+"|"+DomainKind.yPair(d.get("fluid_y_m"))+"|"+d.getOrDefault("detail","")+"|"+d.getOrDefault("fluid_parts",""));
    }
  }
}`);
  const compiled = spawnSync('javac', ['-d', directory, path.join(directory, 'DomainHarness.java')], { encoding: 'utf8', windowsHide: true, timeout: 60000 });
  assert.equal(compiled.status, 0, compiled.stderr);
  const modes = ['half', 'full-yaw', 'full-narrow', 'half-rotated', 'symmetry-far-wall', 'symmetry-unmapped', 'full-offset-rotation',
    'translated', 'no-cl', 'no-block', 'no-axes', 'local-frame', 'axis-local', 'two-sided', 'axes-both-sides', 'half-plus-unmapped',
    'translated-output', 'car-transformed', 'lineage-mismatch', 'radiator-same-side', 'radiator-cutters', 'imported-plus-y',
    'imported-target', 'independent-import', 'block-also-cutter', 'wind-tunnel', 'cutter-passage', 'cutter-no-interface', 'cutter-inlet'];
  const result = spawnSync('java', ['-cp', directory, 'DomainHarness', ...modes], { encoding: 'utf8', windowsHide: true, timeout: 60000 });
  assert.equal(result.status, 0, result.stderr);
  const parts = {};
  const decided = Object.fromEntries(result.stdout.trim().split(/\r?\n/).map(line => { const [mode, kind, reason, fluid, detail, fluidParts] = line.split('|'); parts[mode] = fluidParts; return [mode, { kind, reason, fluid, detail }]; }));
  const unreadable = 'car or fluid y bounds unreadable', failed = 'domain detection failed (IllegalStateException)';
  // Nov 21 shape: a symmetry boundary on the block's y=0 face is a half car.
  assert.deepEqual(decided.half, { kind: 'half', reason: HALF.reason, fluid: '[-16.5, 0.0]', detail: '' });
  // No-slots shape: yawed full-width block, no symmetry boundary. The car's extent is not readable, so never "full".
  assert.deepEqual(decided['full-yaw'], { kind: 'undetermined', reason: unreadable, fluid: '[-16.5, 16.5]', detail: '' });
  // Proven negative outcomes keep their reason: fluid that does not reach past a wheel axis.
  assert.deepEqual(decided['full-narrow'], { kind: 'undetermined', reason: 'fluid does not extend beyond the car on both sides in y', fluid: '[-0.5, 0.5]', detail: '' });
  // A moved face is never on y=0; a transform under a symmetry boundary is reported as the conflict.
  assert.deepEqual([decided['half-rotated'].kind, decided['half-rotated'].reason, decided['half-rotated'].detail],
    ['undetermined', 'domain detection failed (DomainEvidenceConflict)', 'half-car evidence: DomainEvidenceConflict: Yaw Rotation Fluid Vol moves Fluid Vol']);
  assert.equal(decided['symmetry-unmapped'].reason, '1 symmetry boundary(ies) of unknown extent');
  assert.deepEqual(decided['symmetry-far-wall'], { kind: 'undetermined', reason: unreadable, fluid: '[-16.5, 0.0]', detail: '' });
  assert.equal(decided['full-offset-rotation'].fluid, '[-16.5, 12.5]');   // inscribed band about (0,-2): radius 14.5
  for (const [mode, step] of [['translated', 'block transforms: IllegalStateException: block Fluid Vol has a TranslationControl'],
    ['no-cl', 'wheel axes of the Full_Car_Cl boundaries: IllegalStateException: Named object "Full_Car_Cl" does not exist in manager'],
    ['no-block', "fluid region geometry: IllegalStateException: no SimpleBlockPart in the fluid regions' geometry"],
    ['no-axes', 'wheel axes of the Full_Car_Cl boundaries: IllegalStateException: no local rotation axis on the Full_Car_Cl boundaries'],
    ['local-frame', 'fluid region geometry: IllegalStateException: block Fluid Vol corner is not in the laboratory frame'],
    ['axis-local', 'wheel axes of the Full_Car_Cl boundaries: IllegalStateException: wheel axis Front Tires is not defined in the laboratory frame']]) {
    assert.equal(decided[mode].kind, 'undetermined', mode);   // a failure is never a guessed half
    assert.equal(decided[mode].reason, failed, mode);
    assert.ok(decided[mode].detail.startsWith(step), `${mode}: ${decided[mode].detail}`);
  }
  // Review round: "half" needs all the evidence to agree; any contradiction is undetermined with the contradiction kept.
  const conflict = 'domain detection failed (DomainEvidenceConflict)';
  for (const [mode, detail] of [['two-sided', 'half-car evidence: DomainEvidenceConflict: 2 fluid blocks reach y=0'],
    // Closed world: fluid geometry the inspector cannot account for is undetermined, whichever side it would be on.
    ['imported-plus-y', 'half-car evidence: DomainEvidenceConflict: fluid part Imported Volume in region Plus Y Flow is neither a simple block nor a cutter of the fluid block'],
    ['independent-import', 'half-car evidence: DomainEvidenceConflict: fluid part Imported Volume in region Imported Flow is neither a simple block nor a cutter of the fluid block'],
    ['imported-target', 'half-car evidence: DomainEvidenceConflict: no fluid part is a subtraction whose target is a simple block'],
    ['block-also-cutter', 'half-car evidence: DomainEvidenceConflict: fluid block Fluid Vol is also an input of Cut With Fluid Vol'],
    // Final review: the wheel axes must be one side of a car against the plane, not a whole car beside a tunnel wall.
    ['wind-tunnel', 'half-car evidence: DomainEvidenceConflict: wheel axes at y -8.87 to -7.63 are not one side of a car against y=0'],
    // A cutter reused as a fluid region must be an enclosed volume touching the outer region.
    ['cutter-no-interface', 'half-car evidence: DomainEvidenceConflict: cutter region Passage has no interface with External Flow'],
    ['cutter-inlet', 'half-car evidence: DomainEvidenceConflict: boundary Passage Inlet of cutter region Passage is a VelocityInletBoundary'],
    ['axes-both-sides', 'half-car evidence: DomainEvidenceConflict: wheel axes at y -0.62 to 0.62 are not all on the fluid side of y=0'],
    ['half-plus-unmapped', 'half-car evidence: DomainEvidenceConflict: 1 symmetry boundary(ies) of unknown extent beside 1 on y=0'],
    ['car-transformed', 'half-car evidence: DomainEvidenceConflict: Yaw Rotation Fluid Vol moves Body 2']])
    assert.deepEqual({ kind: decided[mode].kind, reason: decided[mode].reason, detail: decided[mode].detail }, { kind: 'undetermined', reason: conflict, detail }, mode);
  // A translated Subtract output moves the block's faces: never y=0, reported as the conflict.
  assert.deepEqual(decided['translated-output'], { kind: 'undetermined', reason: conflict, fluid: 'unknown', detail: 'half-car evidence: DomainEvidenceConflict: Yaw Rotation Fluid Vol moves Subtract' });
  // A patch id that matches the block's y=0 face on a part not descended from the block is not that face.
  assert.equal(decided['lineage-mismatch'].kind, 'undetermined');
  assert.equal(decided['lineage-mismatch'].reason, '1 symmetry boundary(ies) of unknown extent');
  // A second fluid block entirely on the fluid side (a porous radiator box) keeps the half car.
  assert.deepEqual(decided['radiator-same-side'], { kind: 'half', reason: HALF.reason, fluid: '[-16.5, 0.0]', detail: '' });
  // Imported radiator and fan volumes that are cutters of the block's subtraction are inside it by construction.
  assert.deepEqual(decided['radiator-cutters'], { kind: 'half', reason: HALF.reason, fluid: '[-16.5, 0.0]', detail: '' });
  // Every fluid part's role is reported, with the cutters reused as fluid regions counted as unbounded.
  assert.equal(parts['radiator-cutters'], 'External Flow/Subtract: outer; Radiator/Radiator Volume: cutter; Fan/Fan Volume: cutter; unbounded_cutter_fluid_parts=2');
  assert.equal(parts.half, 'External Flow/Subtract: outer; unbounded_cutter_fluid_parts=0');
  assert.equal(parts['radiator-same-side'], 'External Flow/Subtract: outer; Radiator/Fluid Vol: simple-block; unbounded_cutter_fluid_parts=0');
  assert.equal(parts['independent-import'], 'External Flow/Subtract: outer; Imported Flow/Imported Volume: unaccounted; unbounded_cutter_fluid_parts=0');
  // Documented limit: an enclosed cutter region with an interface to the outer region cannot be bounded read-only, so the
  // reviewer's passage reaching y=+0.95 m still reads half, with the unbounded cutter counted in the evidence.
  assert.deepEqual(decided['cutter-passage'], { kind: 'half', reason: HALF.reason, fluid: '[-16.5, 0.0]', detail: '' });
  assert.match(parts['cutter-passage'], /Passage\/Passage Volume: cutter; unbounded_cutter_fluid_parts=1$/);
  // Inspection rows -> parser -> plan.json -> monitor factor: 2 for the half car, undetermined for everything else.
  const records = modes.map(mode => {
    const parsed = parseInspectionLog(inspectionLog([['Kind', decided[mode].kind], ['Reason', decided[mode].reason], ...(decided[mode].detail ? [['Detail', decided[mode].detail]] : [])])).simulated_domain;
    return JSON.parse(buildPackage(plan({ source_sha256: 'a'.repeat(64), simulated_domain: parsed }))['plan.json']).simulated_domain ?? null;
  });
  assert.equal(records[modes.indexOf('no-cl')].detail, decided['no-cl'].detail);
  // The fluid-part roles row reaches plan.json with the decision.
  const withParts = parseInspectionLog(inspectionLog([['Kind', 'half'], ['Reason', HALF.reason], ['Fluid parts', parts['radiator-cutters']]])).simulated_domain;
  assert.deepEqual(JSON.parse(buildPackage(plan({ source_sha256: 'a'.repeat(64), simulated_domain: withParts }))['plan.json']).simulated_domain,
    { ...HALF, fluid_parts: parts['radiator-cutters'] });
  assert.equal(validateSimulatedDomain({ ...HALF, fluid_parts: 'x'.repeat(301) }).fluid_parts, undefined);
  const factors = python(`import sys,json
sys.path.insert(0,sys.argv[1])
from monitoring import domain_record
print(json.dumps([domain_record(record)['whole_car_factor'] for record in json.loads(sys.argv[2])]))`, [JSON.stringify(records)]);
  assert.deepEqual(JSON.parse(factors), modes.map(mode => ['half', 'radiator-same-side', 'radiator-cutters', 'cutter-passage'].includes(mode) ? 2 : null));
});
