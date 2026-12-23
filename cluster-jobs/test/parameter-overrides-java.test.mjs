import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp, mkdir, writeFile, readFile, rm, link} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import path from 'node:path';
import os from 'node:os';

test('real override helper validates private identity, canonical hash, exact units and raw/SI readback against Java stubs', async t => {
  if (spawnSync('javac', ['-version'], {windowsHide:true}).error?.code === 'ENOENT') { t.skip('JDK unavailable'); return; }
  const root = await mkdtemp(path.join(os.tmpdir(), 'fir-overrides-')); t.after(() => rm(root,{recursive:true,force:true}));
  const sources = {};
  const add = (pkg,name,body) => sources[`${pkg.replaceAll('.','/')}/${name}.java`] = `package ${pkg}; ${body}`;
  add('star.base.neo','DoubleVector', 'public class DoubleVector {double[] a; public DoubleVector(double[] v){a=v.clone();} public int size(){return a.length;} public double get(int i){return a[i];}}');
  add('star.common','Dimensions', 'public class Dimensions {public boolean equals(Object o){return o instanceof Dimensions;}public static Builder Builder(){return new Builder();}public static class Builder{public Builder velocity(int i){return this;}public Dimensions build(){return new Dimensions();}}}');
  add('star.common','Units', 'public class Units {String u;public Units(String s){u=s;}public String getSuffix(){return " ("+u+")";}public double convertInput(double x){return u.equals("kph")?x/3.6:u.equals("mm")?x/1000:x;}public Dimensions getDimensions(){return new Dimensions();}}');
  add('star.common','ScalarPhysicalQuantity', `public class ScalarPhysicalQuantity {
    double v=20;String definition="20",unit;Units units;
    public ScalarPhysicalQuantity(String u){unit=u;units=new Units(u);}public String getDefinition(){return definition;}public Units getUnits(){return units;}
    public double getRawValue(){return definition.startsWith("mag(")?Math.abs(Simulation.active.air.q.v[0])/3.6:v;}
    public double getSIValue(){if(Simulation.scenario("tiny-bad-si")&&Simulation.mutations>0&&unit.equals("mm"))return 0;return definition.startsWith("mag(")?getRawValue():units.convertInput(v);}
    public void evaluate(){}public void setValueAndUnits(double n,Units u){Simulation.mutations++;v=Simulation.scenario("bad-scalar")?n+1:Simulation.scenario("tiny-bad-raw")?0:Simulation.scenario("tiny-roundoff")?Math.nextUp(n):n;definition=Double.toString(v);units=u;}
    public void setDefinition(String d){Simulation.mutations++;definition=d;}
  }`);
  add('star.common','VectorPhysicalQuantity', `public class VectorPhysicalQuantity {
    public double[] v={-100,0,0};Units u=new Units("kph");String definition="[-100,0,0]";
    public String getDefinition(){return definition;}public Units getUnits(){return u;}public void evaluate(){}
    public star.base.neo.DoubleVector getRawVector(){double[] a=v.clone();if(Simulation.scenario("tiny-vector-bad-raw")&&Simulation.mutations>0)a[0]=0;return new star.base.neo.DoubleVector(a);}
    public star.base.neo.DoubleVector getSIVector(){double[] a=v.clone();for(int i=0;i<3;i++)a[i]=u.convertInput(a[i]);if(Simulation.scenario("bad-si")&&v[0]==-80)a[0]=123;if(Simulation.scenario("tiny-vector-bad-si")&&Simulation.mutations>0)a[0]=0;return new star.base.neo.DoubleVector(a);}
    public void setVectorAndUnits(star.base.neo.DoubleVector a,Units units){Simulation.mutations++;for(int i=0;i<3;i++)v[i]=a.get(i);u=units;definition="changed";}
  }`);
  add('star.common','ScalarGlobalParameter','public class ScalarGlobalParameter {public ScalarPhysicalQuantity q=new ScalarPhysicalQuantity("mm");public ScalarPhysicalQuantity getQuantity(){return q;}}');
  add('star.common','VectorGlobalParameter','public class VectorGlobalParameter {public VectorPhysicalQuantity q=new VectorPhysicalQuantity();public VectorPhysicalQuantity getQuantity(){return q;}}');
  add('star.common','GlobalParameterManager','public class GlobalParameterManager {public Object getObject(String n){return n.equals("Air_Speed")?Simulation.active.air:n.equals("Length")?Simulation.active.length:null;}}');
  add('star.flow','ForceCoefficientReport',`public class ForceCoefficientReport {
    star.common.ScalarPhysicalQuantity reference=new star.common.ScalarPhysicalQuantity("m/s"),area=new star.common.ScalarPhysicalQuantity("m2"),density=new star.common.ScalarPhysicalQuantity("kg/m3");star.common.VectorPhysicalQuantity direction=new star.common.VectorPhysicalQuantity();
    public star.common.ScalarPhysicalQuantity getReferenceVelocity(){return reference;}public star.common.ScalarPhysicalQuantity getReferenceArea(){return area;}public star.common.ScalarPhysicalQuantity getReferenceDensity(){return density;}public star.common.VectorPhysicalQuantity getDirection(){return direction;}public Named getCoordinateSystem(){return new Named();}public Parts getParts(){return new Parts();}
    public static class Named{public String getPresentationName(){return "Lab";}}public static class Parts{public java.util.List<Object> getObjects(){return new java.util.ArrayList<>();}}
    public double getReportMonitorValue(){throw new AssertionError("Report result prohibited");}
  }`);
  add('star.common','Simulation',`public class Simulation {
    public static int mutations;public static Simulation active=new Simulation();public VectorGlobalParameter air=new VectorGlobalParameter();public ScalarGlobalParameter length=new ScalarGlobalParameter();
    public static boolean scenario(String s){return s.equals(System.getenv("SCENARIO"));}public String getSessionPath(){return System.getenv(scenario("wrong-session")?"FIR_PACKAGE_INPUT":"FIR_STAGED_INPUT");}
    public <T>T get(Class<T> c){try{return c.getDeclaredConstructor().newInstance();}catch(Exception e){throw new RuntimeException(e);}}
    public static class Iterator{public int getCurrentIteration(){return 0;}}public Iterator getSimulationIterator(){return new Iterator();}public static class Solution{public boolean isInitialized(){return false;}}public Solution getSolution(){return new Solution();}
    public static class Reports{java.util.Map<String,star.flow.ForceCoefficientReport> reports=new java.util.HashMap<>();public Object getReport(String n){if(scenario("missing-report"))return null;return reports.computeIfAbsent(n,k->new star.flow.ForceCoefficientReport());}}public Reports getReportManager(){return new Reports();}public void println(String s){System.out.println(s);}
  }`);
  sources['Harness.java'] = `public class Harness{public static void main(String[] a)throws Exception{java.util.Properties p=new java.util.Properties();try(java.io.Reader r=java.nio.file.Files.newBufferedReader(java.nio.file.Paths.get(a[0]))){p.load(r);}try{ParameterOverrides.apply(star.common.Simulation.active,p,java.nio.file.Paths.get(System.getenv("FIR_RESULTS")));}finally{System.out.println("MUTATIONS="+star.common.Simulation.mutations);}}}`;
  sources['ParameterOverrides.java'] = await readFile(new URL('../ParameterOverrides.java',import.meta.url),'utf8');
  for (const [name, source] of Object.entries(sources)) { const file=path.join(root,name); await mkdir(path.dirname(file),{recursive:true}); await writeFile(file,source); }
  const compiled=spawnSync('javac',['-d',root,...Object.keys(sources).map(n=>path.join(root,n))],{encoding:'utf8',windowsHide:true,timeout:30000});assert.equal(compiled.status,0,compiled.stderr);
  const input=Buffer.from('private case fixture'),sha=createHash('sha256').update(input).digest('hex');
  const overrides=[{kind:'vector',name:'Air_Speed',units:'kph',value:[-80,0,0]},{kind:'scalar',name:'Length',units:'mm',value:30}];
  const accepted=['valid','correction','tiny-correct','tiny-roundoff','zero','equal-base'];
  const numericFailures=['bad-si','bad-scalar','tiny-bad-raw','tiny-bad-si','tiny-vector-bad-raw','tiny-vector-bad-si'];
  for (const scenario of [...accepted,'wrong-session','wrong-units','wrong-kind','missing','hash','canonical','existing','hardlink','wrong-source',...numericFailures,'missing-report','vector-length','duplicate']) {
    const work=path.join(root,scenario),original=path.join(work,'package','input.sim'),tmp=path.join(work,'tmp'),staged=path.join(tmp,'private','input.sim'),out=path.join(work,'results','12345');
    for(const d of [path.dirname(original),path.dirname(staged),out])await mkdir(d,{recursive:true});await writeFile(original,input);if(scenario==='hardlink')await link(original,staged);else await writeFile(staged,scenario==='wrong-source'?Buffer.alloc(input.length,0):input);
    const selected=structuredClone(overrides);if(scenario.startsWith('tiny-')){selected[0].value=[-5e-10,0,0];selected[1].value=5e-10;}if(scenario==='zero'){selected[0].value=[0,0,0];selected[1].value=0;}if(scenario==='equal-base'){selected[0].value=[-100,0,0];selected[1].value=20;}if(scenario==='wrong-units')selected[0].units='m/s';if(scenario==='wrong-kind')selected[0]={kind:'scalar',name:'Air_Speed',units:'kph',value:2};if(scenario==='missing')selected[0].name='Unknown';if(scenario==='vector-length')selected[0].value=[1,2];if(scenario==='duplicate')selected[1]=selected[0];
    const canonical=JSON.stringify(selected),hash=createHash('sha256').update(canonical).digest('hex'),b64=s=>Buffer.from(s).toString('base64');
    let props=`id=12345678-1234-4234-8234-123456789012\nstudy_id=87654321-4321-4321-8321-210987654321\nsource.sha256=${sha}\nsource.bytes=${input.length}\nparameters_sha256=${scenario==='hash'?'a'.repeat(64):hash}\nparameters.canonical.base64=${b64(scenario==='canonical'?'[]':canonical)}\nparameter.count=${selected.length}\ncoefficient.reference.velocity.correct=${['correction','missing-report'].includes(scenario)}\n`;
    for(const [i,c] of selected.entries())props+=`parameter.${i}.name.base64=${b64(c.name)}\nparameter.${i}.kind=${c.kind}\nparameter.${i}.units.base64=${b64(c.units)}\nparameter.${i}.value=${JSON.stringify(c.value)}\n`;
    const properties=path.join(work,'run.properties');await writeFile(properties,props);if(scenario==='existing')await writeFile(path.join(out,'preparation.json'),'preserved');
    const ran=spawnSync('java',['-cp',root,'Harness',properties],{encoding:'utf8',windowsHide:true,timeout:10000,env:{...process.env,SCENARIO:scenario,SLURM_JOB_ID:'12345',FIR_STAGED_INPUT:staged,FIR_PACKAGE_INPUT:original,SLURM_TMPDIR:tmp,FIR_RESULTS:out}});
    const success=accepted.includes(scenario);assert.equal(ran.status===0,success,scenario+' '+ran.stderr);const mutations=scenario==='correction'?6:success||numericFailures.includes(scenario)?2:0;assert.match(ran.stdout,new RegExp(`MUTATIONS=${mutations}(?:\\r?\\n|$)`),scenario+' '+ran.stdout+' '+ran.stderr);
    if(numericFailures.includes(scenario))assert.match(ran.stderr,/Override numeric readback mismatch/,scenario);
    assert.deepEqual(await readFile(original),input);if(success){const receipt=JSON.parse(await readFile(path.join(out,'preparation.json'),'utf8'));assert.equal(receipt.parameters_sha256,hash);assert.equal(receipt.study_id,'87654321-4321-4321-8321-210987654321');assert.equal(receipt.changed_settings.length,mutations);assert.deepEqual(receipt.changed_settings[0].after.value,selected[0].value);assert.deepEqual(receipt.changed_settings[0].after.si_value,selected[0].value.map(v=>v/3.6));if(scenario==='tiny-roundoff'){assert.ok(receipt.changed_settings[1].after.value>selected[1].value);assert.ok(Math.abs(receipt.changed_settings[1].after.si_value/selected[1].value*1000-1)<1e-12);}else{assert.equal(receipt.changed_settings[1].after.value,selected[1].value);assert.equal(receipt.changed_settings[1].after.si_value,selected[1].value/1000);}assert.equal(receipt.engineering_accepted,false);}
    else if(scenario==='existing')assert.equal(await readFile(path.join(out,'preparation.json'),'utf8'),'preserved');else await assert.rejects(readFile(path.join(out,'preparation.json')),{code:'ENOENT'});
  }
});
