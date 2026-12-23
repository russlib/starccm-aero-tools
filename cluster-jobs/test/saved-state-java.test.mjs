// Real Java execution against explicit getter-only API stubs; not installed STAR verification.
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { STATE_HELPER_SOURCE } from '../lib/run-policy.mjs';

test('shared Java state capture is order-independent, rejects changed reviewed state, and never equates initialized=false with zero iterations', async t => {
  const check = spawnSync('javac', ['-version'], { encoding: 'utf8', windowsHide: true });
  if (check.error?.code === 'ENOENT') { t.skip('Local JDK unavailable; installed STAR compilation remains separate'); return; }
  assert.equal(check.status, 0, check.stderr);
  const root = await mkdtemp(path.join(os.tmpdir(), 'aero-java-contract-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const stub = path.join(root, 'star', 'common');
  await mkdir(stub, { recursive: true });
  const sources = {
    'Simulation.java': `package star.common;
      public class Simulation {
        public static Simulation active; public Simulation(){active=this;} public java.util.List<String> log=new java.util.ArrayList<>();
        public void println(String text){log.add(text);}
        public static class Items<T> { public java.util.List<T> items=new java.util.ArrayList<>(); public java.util.List<T> getObjects(){return items;} }
        public static class Regions { public java.util.List<Region> items=new java.util.ArrayList<>(); public java.util.List<Region> getRegions(){return items;} }
        public static class Iterator { public int getCurrentIteration(){return 1000;} }
        public static class Solution { public boolean isInitialized(){return false;} }
        public Items<Representation> representations=new Items<>(); public Items<Continuum> continuums=new Items<>();
        public Items<Object> solvers=new Items<>(); public Regions regions=new Regions();
        public Iterator getSimulationIterator(){return new Iterator();} public Solution getSolution(){return new Solution();}
        public Items<Representation> getRepresentationManager(){return representations;} public Items<Continuum> getContinuumManager(){return continuums;}
        public Items<Object> getSolverManager(){return solvers;} public Regions getRegionManager(){return regions;}
        public Items<Object> getSolverStoppingCriterionManager(){return new Items<>();} public Items<Object> getReportManager(){return new Items<>();}
        public Items<Object> getSceneManager(){return new Items<>();}
        public <T> T get(Class<T> type){try{return type.getDeclaredConstructor().newInstance();}catch(Exception e){throw new RuntimeException(e);}}
      }`,
    'StarMacro.java': 'package star.common; public class StarMacro { public Simulation getActiveSimulation(){return Simulation.active;} public void execute(){} }',
    'Representation.java': 'package star.common; public class Representation { public String getPresentationName(){return "Volume Mesh";} }',
    'FvRepresentation.java': 'package star.common; public class FvRepresentation extends Representation { public long getCellCount(){return 123;} }',
    'Continuum.java': `package star.common; public class Continuum { public String name; public Simulation.Items<Object> models=new Simulation.Items<>();
      public Continuum(String n){name=n;} public String getPresentationName(){return name;} public Simulation.Items<Object> getModelManager(){return models;} }`,
    'PhysicsContinuum.java': 'package star.common; public class PhysicsContinuum extends Continuum { public PhysicsContinuum(String n){super(n);} public boolean getIsActive(){return true;} public Object getInitialConditions(){return new Object();} public Object getReferenceValues(){return new Object();} }',
    'Region.java': `package star.common; public class Region { public String name; public PhysicsContinuum physics;
      public Region(String n,PhysicsContinuum p){name=n;physics=p;} public String getPresentationName(){return name;}
      public PhysicsContinuum getPhysicsContinuum(){return physics;} public Object getRegionType(){return "Fluid";}
      public Object getConditions(){return new Object();}public Object getValues(){return new Object();}
      public Boundary.Manager getBoundaryManager(){return new Boundary.Manager();} }`,
    'Boundary.java': `package star.common; public class Boundary {
      public static class Manager {public java.util.List<Boundary> getBoundaries(){return new java.util.ArrayList<>();}}
      public String getPresentationName(){return "Boundary";} public Object getBoundaryType(){return new Object();}
      public Simulation.Items<Object> getPartSurfaceGroup(){return new Simulation.Items<>();}
      public Object getConditions(){return new Object();}public Object getValues(){return new Object();}}`,
    'ScalarPhysicalQuantity.java': 'package star.common; public class ScalarPhysicalQuantity {}',
    'VectorPhysicalQuantity.java': 'package star.common; public class VectorPhysicalQuantity {}',
    'Coordinate.java': 'package star.common; public class Coordinate {}',
    'Units.java': 'package star.common; public class Units {public String getSuffix(){return "unit";}}',
    'GlobalParameterManager.java': 'package star.common; public class GlobalParameterManager {public java.util.List<Object> getObjects(){return new java.util.ArrayList<>();}}',
  };
  for (const [name, source] of Object.entries(sources)) await writeFile(path.join(stub, name), source);
  const meshStub = path.join(root, 'star', 'meshing'); await mkdir(meshStub);
  const meshSources = {
    'MeshOperation.java': 'package star.meshing; public class MeshOperation {public String name="Geometry";public String getPresentationName(){return name;}public boolean isDirty(){return false;}public boolean hasEmptyInput(){return false;}}',
    'MeshOperationManager.java': 'package star.meshing; public class MeshOperationManager {public static java.util.List<MeshOperation> items=new java.util.ArrayList<>();public java.util.List<MeshOperation> getOrderedOperations(){return items;}}',
    'AutoMeshOperation.java': `package star.meshing; public class AutoMeshOperation extends MeshOperation {
      public static class Option {public String getSelectedElement(){return "Parallel";}}
      public star.common.Simulation.Items<Object> meshers=new star.common.Simulation.Items<>();
      public Option getMesherParallelModeOption(){return new Option();}public star.common.Simulation.Items<Object> getMeshers(){return meshers;}
      public Object getDefaultValues(){return new Object();}public star.common.Simulation.Items<CustomMeshControl> getCustomMeshControls(){return new star.common.Simulation.Items<>();}}`,
    'CustomMeshControl.java': `package star.meshing; public class CustomMeshControl {
      public boolean getEnableControl(){return true;}public boolean isEmpty(){return true;}
      public star.common.Simulation.Items<Object> getGeometryObjects(){return new star.common.Simulation.Items<>();}
      public Object getCustomConditions(){return new Object();}public Object getCustomValues(){return new Object();}}`,
  };
  for (const [name, source] of Object.entries(meshSources)) await writeFile(path.join(meshStub, name), source);
  await writeFile(path.join(root, 'SavedStateContract.java'), STATE_HELPER_SOURCE);
  await writeFile(path.join(root, 'InspectSetup.java'), await readFile(new URL('../InspectSetup.java', import.meta.url), 'utf8'));
  await writeFile(path.join(root, 'ContractHarness.java'), `
    import star.common.*; import java.util.*;
    public class ContractHarness {
      static final class ModelA {} static final class ModelB {} static final class SolverA {}
      static final class TrimmerAutoMesher {}
      static final class CoupledFlowModel {} static class SegregatedFlowModel {}
      static final class NotSegregatedFlowModel {} static final class SegregatedFlowModelVariant extends SegregatedFlowModel {}
      public static void main(String[] args) throws Exception {
        Simulation sim=new Simulation(); sim.representations.items.add(new FvRepresentation());
        PhysicsContinuum a=new PhysicsContinuum("Flow \\\"A\\\""), b=new PhysicsContinuum("Flow B");
        a.models.items.add(new ModelA()); a.models.items.add(new ModelB()); b.models.items.add(new ModelA());
        sim.continuums.items.add(a); sim.continuums.items.add(b); sim.solvers.items.add(new SolverA());
        Region region=new Region("Region A",a); sim.regions.items.add(region);
        SavedStateContract.State first=SavedStateContract.capture(sim);
        Collections.reverse(sim.continuums.items); Collections.reverse(a.models.items);
        SavedStateContract.State reordered=SavedStateContract.capture(sim);
        if(!first.compatibility.equals(reordered.compatibility))throw new AssertionError("Ordering changed hash");
        Properties p=new Properties(); p.setProperty("state.schema","1");p.setProperty("star.build",SavedStateContract.STAR_BUILD);
        p.setProperty("state.iteration","1000");p.setProperty("state.cells","123");p.setProperty("state.representation.class",first.representationClass);
        p.setProperty("state.representation.name",first.representationName);p.setProperty("state.compatibility.sha256",first.compatibility);p.setProperty("state.physics.ready","true");
        SavedStateContract.requireReviewed(first,p);
        for(String key:new String[]{"state.schema","state.iteration","state.cells","state.compatibility.sha256","star.build","state.representation.name","state.representation.class","state.physics.ready"}) {
          String old=p.getProperty(key);p.setProperty(key,key.equals("state.iteration")||key.equals("state.cells")?"999":"changed");
          try { SavedStateContract.requireReviewed(first,p);throw new AssertionError("Accepted changed "+key); } catch(IllegalStateException expected) {}
          p.setProperty(key,old);
        }
        region.physics=b;
        if(first.compatibility.equals(SavedStateContract.capture(sim).compatibility))throw new AssertionError("Changed mapping accepted");
        region.physics=null;sim.continuums.items.clear();sim.solvers.items.clear();
        SavedStateContract.State absent=SavedStateContract.capture(sim);
        if(absent.physicsReady||absent.rows.size()!=3||!absent.json().contains("\\\"physics_ready\\\":false"))throw new AssertionError("Explicit absence not represented");
        star.meshing.AutoMeshOperation volume=new star.meshing.AutoMeshOperation();volume.name="Volume";volume.meshers.items.add(new TrimmerAutoMesher());
        star.meshing.MeshOperationManager.items.add(new star.meshing.MeshOperation());star.meshing.MeshOperationManager.items.add(volume);
        new InspectSetup().execute();
        if(!sim.log.contains("AERO_INSPECT_END")||sim.log.stream().noneMatch(line->line.startsWith("AERO_INSPECT\\tSaved contract\\tContract\\t")&&line.contains("\\\"physics_ready\\\":false")))
          throw new AssertionError("Actual inspector aborted or omitted absent-physics contract");
        if(!sim.log.contains("AERO_INSPECT\\tMesh\\tGeometry.volume mesher\\tfalse")||!sim.log.contains("AERO_INSPECT\\tMesh\\tVolume.volume mesher\\ttrue")
          ||!sim.log.contains("AERO_INSPECT\\tMesh\\tVolume.class\\tstar.meshing.AutoMeshOperation"))throw new AssertionError("Operation classification metadata missing");
        // Flow solver: read from the model classes of the continua the regions use; no region physics is undetermined.
        if(!sim.log.contains("AERO_INSPECT\\tFlow solver\\tSolver\\tundetermined")||!sim.log.contains("AERO_INSPECT\\tFlow solver\\tReason\\tno flow model in the regions' physics")
          ||!sim.log.contains("AERO_INSPECT\\tFlow solver\\tEvidence\\tnone"))throw new AssertionError("Absent flow solver not undetermined");
        PhysicsContinuum coupledFlow=new PhysicsContinuum("Coupled Physics"),segregatedFlow=new PhysicsContinuum("Segregated Physics");
        coupledFlow.models.items.add(new ModelA());coupledFlow.models.items.add(new CoupledFlowModel());segregatedFlow.models.items.add(new SegregatedFlowModel());
        PhysicsContinuum unusedSegregated=new PhysicsContinuum("Unused");unusedSegregated.models.items.add(new SegregatedFlowModel());
        sim.continuums.items.add(coupledFlow);sim.continuums.items.add(segregatedFlow);sim.continuums.items.add(unusedSegregated);sim.solvers.items.add(new SolverA());
        region.physics=coupledFlow;Region second=new Region("Region B",coupledFlow);sim.regions.items.add(second);
        sim.log.clear();new InspectSetup().execute();
        if(!sim.log.contains("AERO_INSPECT\\tFlow solver\\tSolver\\tcoupled")||!sim.log.contains("AERO_INSPECT\\tFlow solver\\tReason\\tcoupled flow model in 1 region continuum(s)")
          ||!sim.log.contains("AERO_INSPECT\\tFlow solver\\tEvidence\\tCoupled Physics: CoupledFlowModel")||!sim.log.contains("AERO_INSPECT_END"))throw new AssertionError("Coupled flow solver not reported");
        second.physics=segregatedFlow;sim.log.clear();new InspectSetup().execute();
        if(!sim.log.contains("AERO_INSPECT\\tFlow solver\\tSolver\\tundetermined")||!sim.log.contains("AERO_INSPECT\\tFlow solver\\tReason\\tboth coupled and segregated flow models"))
          throw new AssertionError("Mixed flow solvers not undetermined");
        region.physics=segregatedFlow;sim.log.clear();new InspectSetup().execute();
        if(!sim.log.contains("AERO_INSPECT\\tFlow solver\\tSolver\\tsegregated")||!sim.log.contains("AERO_INSPECT\\tFlow solver\\tReason\\tsegregated flow model in 1 region continuum(s)"))
          throw new AssertionError("Segregated flow solver not reported");
        // A subclass of a same-named flow model counts; an unrelated class whose name only contains it does not.
        segregatedFlow.models.items.clear();segregatedFlow.models.items.add(new NotSegregatedFlowModel());sim.log.clear();new InspectSetup().execute();
        if(!sim.log.contains("AERO_INSPECT\\tFlow solver\\tSolver\\tundetermined"))throw new AssertionError("Unrelated model class read as a flow model");
        segregatedFlow.models.items.clear();segregatedFlow.models.items.add(new SegregatedFlowModelVariant());sim.log.clear();new InspectSetup().execute();
        if(!sim.log.contains("AERO_INSPECT\\tFlow solver\\tSolver\\tsegregated"))throw new AssertionError("Flow model subclass not read");
        sim.regions.items.remove(second);sim.continuums.items.removeAll(Arrays.asList(coupledFlow,segregatedFlow,unusedSegregated));sim.solvers.items.clear();region.physics=null;
        region.physics=new PhysicsContinuum("Missing");
        try {SavedStateContract.capture(sim);throw new AssertionError("Unknown mapping accepted");}catch(IllegalStateException expected){}
        region.physics=null;sim.representations.items.add(new FvRepresentation());
        try {SavedStateContract.capture(sim);throw new AssertionError("Ambiguous volume accepted");}catch(IllegalStateException expected){}
        sim.representations.items.remove(1);sim.continuums.items.add(a);a.models.items.clear();sim.solvers.items.add(new SolverA());region.physics=a;
        if(SavedStateContract.capture(sim).physicsReady)throw new AssertionError("No-model physics accepted for solving");
        for(String bad:new String[]{" leading","line\\nbreak","bad\\tlabel"})try {SavedStateContract.label(bad);throw new AssertionError("Bad label");}catch(IllegalArgumentException expected){}
        if(first.iteration!=1000||first.initialized)throw new AssertionError("False initialized lost saved iteration");
        System.out.println(first.json());for(String row:first.rows)System.out.println(row);
      }
    }`);
  const files = [...Object.keys(sources).map(name => path.join(stub, name)), ...Object.keys(meshSources).map(name => path.join(meshStub, name)),
    path.join(root, 'SavedStateContract.java'), path.join(root, 'InspectSetup.java'), path.join(root, 'ContractHarness.java')];
  const compiled = spawnSync('javac', ['-d', root, ...files], { encoding: 'utf8', windowsHide: true, timeout: 30_000 });
  assert.equal(compiled.status, 0, compiled.stderr);
  const ran = spawnSync('java', ['-cp', root, 'ContractHarness'], { encoding: 'utf8', windowsHide: true, timeout: 10_000 });
  assert.equal(ran.status, 0, ran.stderr);
  const [stateLine, ...rows] = ran.stdout.trim().split(/\r?\n/);
  const state = JSON.parse(stateLine);
  const digest = createHash('sha256').update('AERO_SAVED_COMPATIBILITY_V1\n' + rows.sort().join('\n') + '\n').digest('hex');
  assert.equal(state.compatibility_sha256, digest);
  assert.equal(state.saved_iteration, 1000);
  assert.equal(state.initialized, false);
  assert.equal(state.cells, 123);
  assert.equal(state.physics_ready, true);
});
