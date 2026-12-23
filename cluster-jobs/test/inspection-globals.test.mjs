import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { parseInspectionLog } from '../lib/parser.mjs';

const scalar = { name: 'Length', kind: 'scalar', units: 'mm', value: 20, si_value: 0.02, status: 'resolved' };
const vector = { name: 'Air_Speed', kind: 'vector', units: 'kph', value: [-100, 0, 0], si_value: [-100 / 3.6, 0, 0], status: 'resolved' };
const log = rows => ['AERO_INSPECT_BEGIN', 'AERO_INSPECT\tSaved state\tIteration\t0',
  ...rows.map(row => `AERO_INSPECT\tGlobal parameters\tParameter\t${typeof row === 'string' ? row : JSON.stringify(row)}`), 'AERO_INSPECT_END'].join('\n');

test('inspection parser exposes only complete unique scalar/vector globals and preserves legacy reports', () => {
  assert.deepEqual(parseInspectionLog(log([])).global_parameters, []);
  const unresolved = { ...scalar, name: 'Unresolved', status: 'unresolved', value: null, si_value: null };
  assert.deepEqual(parseInspectionLog(log([scalar, vector, unresolved])).global_parameters, [scalar, vector, unresolved]);
  const bad = [
    '{', 'null', '[]', { ...scalar, extra: true }, { ...scalar, kind: 'text' },
    { ...scalar, status: 'definition-only' }, { ...scalar, name: '' }, { ...scalar, name: 'x'.repeat(161) },
    { ...scalar, name: 'C:/private/source.sim' }, { ...scalar, name: 'access_token' },
    { ...scalar, units: 'x'.repeat(41) }, { ...scalar, units: '/home/private/file' },
    { ...scalar, name: 'line\nbreak' }, { ...scalar, value: null }, { ...scalar, si_value: null },
    { ...scalar, value: '20' }, { ...scalar, value: true }, { ...scalar, value: [20] },
    { ...vector, value: [1, 2] }, { ...vector, si_value: [1, 2, null] },
    { ...unresolved, value: 20 }, { ...unresolved, si_value: 20 },
    '{"name":"Overflow","kind":"scalar","units":"","value":1e999,"si_value":1,"status":"resolved"}',
    '{"name":"First","name":"Second","kind":"scalar","units":"","value":1,"si_value":1,"status":"resolved"}',
  ];
  for (const row of bad) assert.throws(() => parseInspectionLog(log([row])), /Global parameter/);
  assert.throws(() => parseInspectionLog(log([scalar, { ...vector, name: scalar.name }])), /ambiguous/);
  assert.throws(() => parseInspectionLog(log([scalar]).replace('\tParameter\t', '\tOther\t')), /Global parameter/);
});

test('production global inventory executes with getter-only stubs, finite SI, normalized units and private metadata exclusion', async t => {
  const check = spawnSync('javac', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (check.error?.code === 'ENOENT') { t.skip('Local JDK unavailable; installed STAR verification remains separate'); return; }
  assert.equal(check.status, 0, check.stderr);
  const root = await mkdtemp(path.join(os.tmpdir(), 'inspection-globals-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const source = await readFile(new URL('../InspectSetup.java', import.meta.url), 'utf8');
  // Execute the exact production inventory methods. saved-state-java separately compiles the whole macro.
  const methods = source.slice(source.indexOf('  // Global sweep choices'), source.indexOf('  private void selected('));
  assert.ok(methods.includes('private void globalParameters()'));
  assert.doesNotMatch(methods, /\.evaluate\(|\.set[A-Z]\w*\(|\.create[A-Z]\w*\(|\.saveState\(/);
  const sources = {};
  const add = (pkg, name, body) => sources[`${pkg.replaceAll('.', '/')}/${name}.java`] = `package ${pkg}; ${body}`;
  add('star.common', 'Simulation', `public class Simulation {
    public GlobalParameterManager globals=new GlobalParameterManager();
    public <T>T get(Class<T> type){return type.cast(globals);}
  }`);
  add('star.common', 'GlobalParameterManager', 'public class GlobalParameterManager {public java.util.List<Object> items=new java.util.ArrayList<>();public java.util.List<Object> getObjects(){return items;}}');
  add('star.common', 'Units', 'public class Units {String value;public Units(String s){value=s;}public String getSuffix(){return value;}}');
  add('star.common', 'ScalarPhysicalQuantity', `public class ScalarPhysicalQuantity {
    String definition,units;double raw,si;boolean fail;
    public ScalarPhysicalQuantity(String d,String u,double r,double s,boolean f){definition=d;units=u;raw=r;si=s;fail=f;}
    public String getDefinition(){return definition;}public Units getUnits(){return new Units(units);}
    public double getRawValue(){if(fail)throw new IllegalStateException("Unavailable");return raw;}public double getSIValue(){return si;}
    public double evaluate(){throw new AssertionError("Forbidden evaluation");}public void setValue(double n){throw new AssertionError("Forbidden setter");}
  }`);
  add('star.common', 'ScalarGlobalParameter', `public class ScalarGlobalParameter {
    String name;Object quantity;public ScalarGlobalParameter(String n,Object q){name=n;quantity=q;}
    public String getPresentationName(){return name;}public Object getQuantity(){return quantity;}
  }`);
  add('star.common', 'VectorGlobalParameter', `public class VectorGlobalParameter {
    String name;Object quantity;public VectorGlobalParameter(String n,Object q){name=n;quantity=q;}
    public String getPresentationName(){return name;}public Object getQuantity(){return quantity;}
  }`);
  add('star.common', 'VectorPhysicalQuantity', `public class VectorPhysicalQuantity {
    double[] raw,si;public VectorPhysicalQuantity(double[] r,double[] s){raw=r;si=s;}
    public String getDefinition(){return "[-100,0,0]";}public Units getUnits(){return new Units(" (kph) ");}
    public star.base.neo.DoubleVector getRawVector(){return new star.base.neo.DoubleVector(raw);}
    public star.base.neo.DoubleVector getSIVector(){return new star.base.neo.DoubleVector(si);}
    public Object evaluate(){throw new AssertionError("Forbidden evaluation");}
  }`);
  add('star.base.neo', 'DoubleVector', 'public class DoubleVector {double[] v;public DoubleVector(double[] a){v=a;}public int size(){return v.length;}public double get(int i){return v[i];}}');
  sources['InspectSetup.java'] = `import star.common.*;import java.lang.reflect.*;import java.util.*;
    public class InspectSetup {private Simulation sim;private String section;
      public InspectSetup(Simulation s){sim=s;}private void out(String label,String value){System.out.println("AERO_INSPECT\\t"+section+"\\t"+label+"\\t"+value);}
      public void capture(){globalParameters();}${methods}}
  `;
  sources['GlobalsHarness.java'] = `import star.common.*;public class GlobalsHarness {
    public static class FilePathGlobalParameter {public String getPresentationName(){throw new AssertionError("Private name read");}public Object getQuantity(){throw new AssertionError("Private quantity read");}}
    static ScalarGlobalParameter scalar(String n,String d,String u,double r,double s,boolean f){return new ScalarGlobalParameter(n,new ScalarPhysicalQuantity(d,u,r,s,f));}
    public static void main(String[] args){Simulation sim=new Simulation();
      sim.globals.items.add(scalar("Length","20"," ( mm ) ",20,0.02,false));
      sim.globals.items.add(new VectorGlobalParameter("Air_Speed",new VectorPhysicalQuantity(new double[]{-100,0,0},new double[]{-100/3.6,0,0})));
      sim.globals.items.add(scalar("Expression","missing","m",0,0,true));
      sim.globals.items.add(scalar("BadRaw","NaN","",Double.NaN,0,false));
      sim.globals.items.add(scalar("BadSI","infinite","",1,Double.POSITIVE_INFINITY,false));
      sim.globals.items.add(new VectorGlobalParameter("BadVector",new VectorPhysicalQuantity(new double[]{1,2},new double[]{1,2,3})));
      sim.globals.items.add(scalar("PrivateDefinition","C:/private/source.sim","",20,1,false));
      sim.globals.items.add(scalar("C:/private/source.sim","1","",1,1,false));
      sim.globals.items.add(scalar("PrivateUnits","1","/home/private/file",1,1,false));
      sim.globals.items.add(scalar("x".repeat(161),"1","",1,1,false));
      sim.globals.items.add(new FilePathGlobalParameter());
      System.out.println("AERO_INSPECT_BEGIN");new InspectSetup(sim).capture();System.out.println("AERO_INSPECT_END");
      sim.globals.items.add(scalar("Length","1","",1,1,false));
      try{new InspectSetup(sim).capture();throw new AssertionError("Duplicate names accepted");}catch(IllegalStateException expected){}
    }}
  `;
  for (const [name, content] of Object.entries(sources)) {
    const file = path.join(root, name); await mkdir(path.dirname(file), { recursive: true }); await writeFile(file, content);
  }
  const compiled = spawnSync('javac', ['-d', root, ...Object.keys(sources).map(name => path.join(root, name))], { encoding: 'utf8', windowsHide: true, timeout: 30_000 });
  assert.equal(compiled.status, 0, compiled.stderr);
  const ran = spawnSync('java', ['-cp', root, 'GlobalsHarness'], { encoding: 'utf8', windowsHide: true, timeout: 10_000 });
  assert.equal(ran.status, 0, ran.stderr);
  const rows = parseInspectionLog(ran.stdout).global_parameters;
  assert.deepEqual(rows.slice(0, 2), [scalar, vector]);
  assert.deepEqual(rows.slice(2).map(row => row.name), ['Expression', 'BadRaw', 'BadSI', 'BadVector', 'PrivateDefinition']);
  for (const row of rows.slice(2)) { assert.equal(row.status, 'unresolved'); assert.equal(row.value, null); assert.equal(row.si_value, null); }
  assert.doesNotMatch(ran.stdout, /C:\/private|source\.sim|\/home\/private/);
});
