"""Small offline metadata regressions; no STAR, FFmpeg, SSH or scheduler calls."""
import csv
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import shutil
import struct
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import builder


def source(job="65123456", cells=40976103):
    return dict(job_id=job, path=f"/scratch/cfdreader/aero/example/results/{job}/meshed.sim",
                sha256="a" * 64, bytes=1234, iteration=0, cells=cells, type="meshed")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class BuilderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_star_core_binding_is_off_inside_a_partial_node_cpuset(self):
        # STAR's own binding stacked ranks inside a partial-node cpuset (job 1816638).
        package = self.root / "binding"
        builder.prepare(source(), "mesh-x", package)
        shell = (package / "job.sh").read_text()
        select = ('cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"\n'
                  'cpus_online="$(getconf _NPROCESSORS_ONLN)"\nstar_cpubind=bandwidth\n'
                  'if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi\n')
        launch = shell.index('run_render.py" starccm+')
        self.assertEqual(shell.count(select), 1)
        self.assertLess(shell.index(select), launch)
        self.assertEqual(shell.count("-cpubind"), 1)
        self.assertIn(' -np "$RANKS" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile ', shell[launch:])

    def test_distinct_coarse_fine_identity_and_closed_plan(self):
        for index, metadata in enumerate((source(), source("65123457", 254574767), source("4302776", 99267951))):
            package = self.root / str(index)
            plan = builder.prepare(metadata, "mesh-x", package)
            self.assertEqual(plan, json.loads((package / "export-plan.json").read_text()))
            self.assertEqual((plan["schema"], plan["kind"], plan["target"]), (1, "mesh", "mesh-x"))
            self.assertEqual({f["name"] for f in plan["files"]}, set(builder.TOKEN_COUNTS))
            for record in plan["files"]:
                raw = (package / record["name"]).read_bytes()
                self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()), (record["bytes"], record["sha256"]))
                self.assertNotIn(b"@@", raw)
            java = (package / "ExportMeshGallerySweep.java").read_text()
            self.assertIn(f'CELLS={metadata["cells"]}L', java)
            self.assertIn(metadata["path"], java)
            self.assertNotIn("65091229", java)
            compile((package / "source_guard.py").read_bytes(), "source_guard.py", "exec")
            for name in ("run_render.py", "resource_usage.py", "validate_output.py", "encode_video.py"):
                compile((package / name).read_bytes(), name, "exec")

    def test_context_boundary_contract_executes_offline(self):
        java = (builder.TEMPLATES / 'ExportMeshGallerySweep.java').read_text()
        constants = '\n'.join(line for line in java.splitlines() if any('Set<String> ' + name + '=' in line for name in ('CAR', 'CORE', 'CONTEXT', 'EXCLUDED')) or 'String[][] COMPONENTS=' in line or 'Map<String,String> CAR_ALIASES=' in line)
        method = java[java.index('  private Map<String,Boundary> contextBoundaries'):java.index('  private Simulation sim;')]
        method += next(line for line in java.splitlines() if 'private static boolean cameraClose' in line)
        setup = java[java.index('    Scene full=null;'):java.index('    double x0=')]
        render = java[java.index('    gallery.initializeAndWait();'):java.index('    int[] indices=')]
        approval = next(line for line in java.splitlines() if 'Exact approved preview configuration mismatch' in line)
        serialization = java[java.index('  private static String json('):java.index('  private void write(')]
        # Compile the real selector against tiny SDK substitutes, never STAR.
        harness = r"""
import java.util.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
public class ContextContract {
CONSTANTS
METHOD
SERIALIZATION
  private Simulation sim=new Simulation();
  static class Simulation { Simulation getRegionManager(){return this;} List<Region> getRegions(){return Arrays.asList(new Region());} void println(String s){} }
  static class NamedObject {}
  static class Boundary extends NamedObject { String name; Boundary(String n){name=n;} String getPresentationName(){return name;} Object getBoundaryType(){return name.equals("Sym Plane")?new star.common.SymmetryBoundary():new Object();} }
  static Boundary wall(String n){return new Boundary(n){Object getBoundaryType(){return new star.common.WallBoundary();}};}
  static class Region { String name="Region 1"; List<Boundary> rows=new ArrayList<>(); Region getBoundaryManager(){return this;} List<Boundary> getObjects(){return rows;} String getPresentationName(){return name;} }
  static class Bounds3D { double lo,hi; Bounds3D(double l,double h){lo=l;hi=h;} boolean verifyInitialized(){return true;} double getLower(int i){return lo;} double getUpper(int i){return hi;} }
  List<String> printed=new ArrayList<>();List<?> runtimeFailures=Collections.emptyList();double symmetryY=0;String failure="";
  class Scene { boolean context;Scene(String name){context=name.contains("full-car");} void closeScene(){if(context&&failure.equals("close"))throw new RuntimeException("STAR close failure");} void initializeAndWait(){if(context&&failure.equals("initialize"))throw new RuntimeException("STAR initialize failure");} void printAndWait(String p,int a,int b,int c,boolean d,boolean e){if(context&&failure.equals("render")){try{Files.createDirectories(Paths.get(p).getParent());Files.writeString(Paths.get(p),"partial PNG");}catch(Exception ex){throw new AssertionError(ex);}throw new RuntimeException("STAR render failure");}printed.add(p);} }
  static class PartDisplayer { PartDisplayer getInputParts(){return this;} void setObjects(Object... parts){} void setSurface(boolean b){} }
  static class SimpleAnnotation { void setText(String s){} }
  Scene scene(String s){if(s.contains("full-car")&&failure.equals("setup"))throw new RuntimeException("STAR setup failure");return new Scene(s);} PartDisplayer mesh(Scene s,String n){return new PartDisplayer();} SimpleAnnotation label(Scene s){return new SimpleAnnotation();}
  Bounds3D bounds(Scene s,Collection<NamedObject> parts){return new Bounds3D(symmetryY,symmetryY);}
  Object camera(Scene s,Bounds3D b,double[] direction,int w,int h){if(direction[1]>=0)throw new AssertionError("camera on inside");if(s.context&&failure.equals("camera"))throw new RuntimeException("STAR camera failure");return map("direction",direction);}
  Object cameraConfig(Bounds3D b,double[] direction,int w,int h){return map("direction",direction);}
  void unchanged(){}
  void write(String name,Object value){if(!name.equals("gallery-failures.json"))throw new AssertionError(name);runtimeFailures=(List<?>)value;}
  static Map<String,Object> map(Object... pairs){Map<String,Object> m=new LinkedHashMap<>();for(int i=0;i<pairs.length;i+=2)m.put((String)pairs[i],pairs[i+1]);return m;}
  byte[] approvedConfig;String approvedHash;
  String env(String key){if(key.equals("AERO_APPROVED_CONFIG"))return "approved.json";if(key.equals("AERO_APPROVED_CONFIG_SHA256"))return approvedHash;throw new AssertionError(key);}
  List<Object> exercise(Region region)throws Exception{return exercise(region,"preview");}
  List<Object> exercise(Region region,String mode)throws Exception{return exercise(List.of(region),mode);}
  List<Object> exercise(List<Region> regions,String mode)throws Exception{
    CarParts parts=carParts(regions);Region region=parts.region;List<String> interfaces=parts.interfaces;Map<String,Boundary> boundaries=parts.car;
    printed.clear();runtimeFailures=Collections.emptyList();Bounds3D car=new Bounds3D(0,0);List<Object> views=new ArrayList<>();List<String> excluded=new ArrayList<>();Path out=Paths.get("fixture");
    Scene gallery=scene("components"),slice=scene("slice");PartDisplayer component=mesh(gallery,"component");SimpleAnnotation galleryLabel=label(gallery);
SETUP
    byte[] configBytes=(json(views)+"\n").getBytes(StandardCharsets.UTF_8);
    if(mode.equals("preview")){approvedConfig=configBytes.clone();approvedHash=sha(approvedConfig);Files.write(Paths.get("approved.json"),approvedConfig);}
APPROVAL
    List<Bounds3D> componentBounds=new ArrayList<>();for(String[] entry:COMPONENTS)componentBounds.add(car);
RENDER
    if(!Arrays.equals(approvedConfig,configBytes))throw new AssertionError("approved config changed");
    return views;
  }
  static Region valid(){ Region r=new Region();for(String n:CAR)r.rows.add(new Boundary(n));for(String n:CONTEXT)r.rows.add(new Boundary(n));for(String n:EXCLUDED)r.rows.add(new Boundary(n));return r; }
  static void reject(ContextContract c,Region r,String message){try{c.contextBoundaries(carParts(List.of(r)));throw new AssertionError("accepted "+message);}catch(IllegalStateException e){if(!e.getMessage().contains(message))throw new AssertionError(e);}}
  static List<String> classicSelection(){Set<String> s=new TreeSet<>(CAR);s.addAll(CONTEXT);return new ArrayList<>(s);}
  static Map<?,?> contextView(List<Object> views){Map<?,?> v=(Map<?,?>)views.get(views.size()-1);if(!"full-car-context".equals(v.get("id")))throw new AssertionError("no context view");return v;}
  static Region region(String name,String[] walls,String[] interfaces){Region r=new Region();r.name=name;for(String n:walls)r.rows.add(n.equals("Sym Plane")?new Boundary(n):wall(n));for(String n:interfaces)r.rows.add(interfaceBoundary(n));return r;}
  // The teammate's radiator case (boundary lists from the sim, plus Sym Plane). Which shared names are interfaces is
  // decided by STAR at runtime, so two readings are exercised: shared and "X [X]" names as interfaces, or all as walls.
  static final String[] EXTERNAL={"Bodywork","Chassis","Cooling System.Fan.Rad to Fan (MIGHT BREAK THINGS)","Fan Downstream","Fan Shroud","Fan Shroud [Fan Shroud]","Far Wall","Flow Conditioning","Front Tires","Front Wing","Ground","Inlet","Nose Cone","Outlet","Percy","Radiator Downstream","Radiator Shroud","Radiator Shroud [Radiator Shroud]","Radiator Upstream","Rear Tires","Rear Wing","Sidepods","Sky","UC22 Powertrain","UC26 Suspention","Undertray","Wing Mounting","Sym Plane"};
  static final String[] RADIATOR={"Radiator Downstream","Radiator Shroud","Radiator Shroud [Radiator Shroud]","Radiator Upstream","Radiator to Fan"};
  static final String[] FAN={"Fan Downstream","Fan Interface to Radiator","Fan Shroud","Fan Shroud [Fan Shroud]"};
  static final Set<String> RADIATOR_INTERFACES=new TreeSet<>(Arrays.asList("Fan Downstream","Fan Shroud [Fan Shroud]","Radiator Downstream","Radiator Shroud [Radiator Shroud]","Radiator Upstream","Radiator to Fan","Fan Interface to Radiator"));
  static List<Region> radiatorCase(boolean interfacesAsInterfaces){
    List<Region> regions=new ArrayList<>();String[][] lists={EXTERNAL,RADIATOR,FAN};String[] names={"External Flow","Radiator","Fan"};
    for(int i=0;i<3;i++){List<String> walls=new ArrayList<>(),faces=new ArrayList<>();for(String n:lists[i])(interfacesAsInterfaces&&RADIATOR_INTERFACES.contains(n)?faces:walls).add(n);regions.add(region(names[i],walls.toArray(new String[0]),faces.toArray(new String[0])));}
    return regions;
  }
  public static void main(String[] args)throws Exception{ContextContract c=new ContextContract();Region r=valid();
    if(!cameraClose(10.000005,10)||!cameraClose(5e-9,0)||cameraClose(10.001,10)||cameraClose(1e-5,0)||cameraClose(Double.NaN,1)||cameraClose(Double.POSITIVE_INFINITY,1))throw new AssertionError("camera tolerance");
    if(c.contextBoundaries(carParts(List.of(r))).size()!=CAR.size()+2)throw new AssertionError();
    for(String n:new String[]{"Ground","Sym Plane"}){r=valid();final String missing=n;r.rows.removeIf(b->b.name.equals(missing));reject(c,r,"missing required");}
    // A missing core part (one with its own component view) fails the whole export before any output.
    r=valid();r.rows.removeIf(b->b.name.equals("Bodywork"));rejectCar(List.of(r),"missing [Bodywork]");
    r=valid();r.rows.add(new Boundary("Ground"));reject(c,r,"duplicate");
    r=valid();r.rows.removeIf(b->b.name.equals("Sym Plane"));r.rows.add(new Boundary("Sym Plane"){Object getBoundaryType(){return new Object();}});reject(c,r,"must be a symmetry");
    r=valid();r.rows.removeIf(b->b.name.equals("Sym Plane"));r.rows.add(new Boundary("Symmetry Plane"));reject(c,r,"missing required boundary classes [Sym Plane]");
    c.symmetryBounds(new Bounds3D(-1e-6,1e-6));
    for(double y:new double[]{-.01,.01,Double.NaN,Double.POSITIVE_INFINITY}){try{c.symmetryBounds(new Bounds3D(y,y));throw new AssertionError("accepted off-plane bounds");}catch(IllegalStateException expected){}}
    List<Object> views=c.exercise(valid());if(c.printed.size()!=8)throw new AssertionError("valid context not rendered");
    // Classic car: exactly the context keys and selection of #255, no car-part records, so the approved config bytes are unchanged.
    Map<?,?> classic=contextView(views);
    if(!classic.keySet().equals(new LinkedHashSet<>(List.of("id","region","representation","width","height","camera","view_basis","selected_boundary_names","excluded_boundary_names","symmetry_y_bounds_m","data_domain","mesh_edges","symmetry_surface","idealizations","mirrored")))
       ||!classic.get("selected_boundary_names").equals(classicSelection()))throw new AssertionError("classic context view changed: "+classic);
    // A boundary that is neither car, context, tunnel, interface nor wall is recorded, not drawn, and no longer refuses.
    r=valid();r.rows.add(new Boundary("Unknown Patch"));views=c.exercise(r);Map<?,?> unknown=contextView(views);
    if(c.printed.size()!=8||!List.of("Unknown Patch").equals(unknown.get("unclassified_boundary_names"))||((List<?>)unknown.get("selected_boundary_names")).contains("Unknown Patch"))throw new AssertionError("unclassified boundary: "+unknown);
    c.symmetryY=.02;views=c.exercise(valid());Map<?,?> failed=(Map<?,?>)views.get(0);
    if(c.printed.size()!=7||!failed.get("validation_error").toString().contains("y=0"))throw new AssertionError("off-plane bounds not isolated");
    c.symmetryY=0;
    for(String phase:new String[]{"setup","initialize","camera","render"}){c.failure="";c.exercise(valid());c.failure=phase;views=c.exercise(valid(),"render");failed=(Map<?,?>)c.runtimeFailures.get(0);
      if(c.printed.size()!=7||!failed.get("status").equals("failed")||!failed.get("validation_error").toString().contains("STAR "+phase)||Files.exists(Paths.get("fixture/gallery/full-car-context.png")))throw new AssertionError("runtime failure not isolated: "+phase);
      if(((Map<?,?>)views.get(0)).containsKey("validation_error"))throw new AssertionError("failure replaced approved view: "+phase);
    }
    c.failure="";c.exercise(valid());Files.writeString(Paths.get("approved.json"),"forged");
    try{c.exercise(valid(),"render");throw new AssertionError("forged approval accepted");}catch(IllegalStateException expected){if(!expected.getMessage().contains("Exact approved"))throw expected;}
    if(!c.printed.isEmpty())throw new AssertionError("printed before exact approval");
    c.exercise(valid());byte[] changed=(new String(c.approvedConfig,StandardCharsets.UTF_8)+"\n").getBytes(StandardCharsets.UTF_8);Files.write(Paths.get("approved.json"),changed);c.approvedHash=sha(changed);
    try{c.exercise(valid(),"render");throw new AssertionError("different approved bytes accepted");}catch(IllegalStateException expected){if(!expected.getMessage().contains("Exact approved"))throw expected;}
    if(!c.printed.isEmpty())throw new AssertionError("printed with different approved bytes");
    c.exercise(valid());Files.delete(Paths.get("approved.json"));
    try{c.exercise(valid(),"render");throw new AssertionError("missing approval accepted");}catch(NoSuchFileException expected){}
    if(!c.printed.isEmpty())throw new AssertionError("printed without approval");
    c.failure="close";views=c.exercise(valid());if(c.printed.size()!=8||((Map<?,?>)views.get(0)).containsKey("validation_error"))throw new AssertionError("cleanup blocked rendered view");
    c.failure="";
    // Single region: no interface names are recorded, so the approved config is unchanged.
    views=c.exercise(valid());if(((Map<?,?>)views.get(0)).containsKey("interface_boundary_names")||!"Region 1".equals(((Map<?,?>)views.get(0)).get("region")))throw new AssertionError("single-region context view changed");
    // Multi-region: interfaces to porous regions are classified, recorded and not drawn; the car region keeps any name.
    r=valid();r.name="Air";r.rows.add(interfaceBoundary("Radiator Inlet Interface"));
    if(c.contextBoundaries(carParts(List.of(r))).size()!=CAR.size()+2)throw new AssertionError("interface boundary changed the context selection");
    views=c.exercise(r);Map<?,?> context=(Map<?,?>)views.get(0);
    if(c.printed.size()!=8||!List.of("Radiator Inlet Interface").equals(context.get("interface_boundary_names"))||!"Air".equals(context.get("region")))throw new AssertionError("multi-region context view: "+context);
    // Extra car walls (Sidepods, shrouds) are drawn with the car and listed; an interface wall is not.
    r=valid();r.rows.add(wall("Sidepods"));r.rows.add(wall("Radiator Shroud"));r.rows.add(interfaceBoundary("Radiator Shroud [Radiator Shroud]"));
    CarParts parts=carParts(List.of(r));
    if(!parts.extras.keySet().equals(new TreeSet<>(List.of("Radiator Shroud","Sidepods")))||parts.surfaces().size()!=CAR.size()+2||!parts.interfaces.equals(List.of("Radiator Shroud [Radiator Shroud]")))throw new AssertionError("extra car walls");
    views=c.exercise(r);context=contextView(views);
    if(c.printed.size()!=8||!List.of("Radiator Shroud","Sidepods").equals(context.get("extra_car_boundary_names"))||!((List<?>)context.get("selected_boundary_names")).containsAll(List.of("Radiator Shroud","Sidepods"))
       ||((List<?>)context.get("selected_boundary_names")).contains("Radiator Shroud [Radiator Shroud]"))throw new AssertionError("extra car walls in context: "+context);
    // Replacement part: "Wing Mounting" fills the Rear Wing Mounting slot (it covers front and rear mountings); views name the
    // STAR boundary and record the replacement.
    r=valid();r.rows.removeIf(b->b.name.equals("Rear Wing Mounting"));Boundary renamed=wall("Wing Mounting");r.rows.add(renamed);parts=carParts(List.of(r));
    if(parts.car.get("Wing Mounting")!=renamed||parts.car.containsKey("Rear Wing Mounting")||!parts.renamed.equals(Map.of("Rear Wing Mounting","Wing Mounting"))||!parts.extras.isEmpty()||!parts.missing.isEmpty())throw new AssertionError("alias");
    context=contextView(c.exercise(r));
    List<String> renamedSelection=new ArrayList<>(classicSelection());renamedSelection.remove("Rear Wing Mounting");renamedSelection.add("Wing Mounting");Collections.sort(renamedSelection);
    if(!context.get("selected_boundary_names").equals(renamedSelection)||!Map.of("Rear Wing Mounting","Wing Mounting").equals(context.get("renamed_car_boundaries")))throw new AssertionError("alias context: "+context);
    // The classic name as an interface beside its wall replacement: the replacement is drawn, the interface recorded.
    r=valid();r.rows.removeIf(b->b.name.equals("Rear Wing Mounting"));r.rows.add(interfaceBoundary("Rear Wing Mounting"));r.rows.add(wall("Wing Mounting"));parts=carParts(List.of(r));
    if(!parts.renamed.equals(Map.of("Rear Wing Mounting","Wing Mounting"))||!parts.interfaces.equals(List.of("Rear Wing Mounting"))||!parts.extras.isEmpty())throw new AssertionError("interface classic name");
    context=contextView(c.exercise(r));System.out.println("INTERFACE_RENAME_CONTEXT="+json(context));
    // Both names present: the exact name wins and the other is an ordinary extra wall.
    r=valid();r.rows.add(wall("Wing Mounting"));parts=carParts(List.of(r));
    if(!parts.renamed.isEmpty()||!parts.extras.keySet().equals(Set.of("Wing Mounting"))||!parts.car.containsKey("Rear Wing Mounting"))throw new AssertionError("exact name wins");
    // A missing non-core part is recorded; a missing core part refuses.
    r=valid();r.rows.removeIf(b->b.name.equals("Nose Cone"));context=contextView(c.exercise(r));
    if(c.printed.size()!=8||!List.of("Nose Cone").equals(context.get("missing_car_boundary_names"))||((List<?>)context.get("selected_boundary_names")).contains("Nose Cone"))throw new AssertionError("missing non-core: "+context);
    for(String[] entry:COMPONENTS)if(!CORE.contains(entry[1]))throw new AssertionError("component view of a non-core part "+entry[1]);
    if(CORE.size()!=COMPONENTS.length||!CAR.containsAll(CORE)||!CAR.contains(CAR_ALIASES.get("Wing Mounting")))throw new AssertionError("core/alias constants");
    // The radiator case, both readings: car region External Flow, every car part resolved, extras listed, interfaces kept out.
    for(boolean asInterfaces:new boolean[]{true,false}){
      List<Region> rad=radiatorCase(asInterfaces);parts=carParts(rad);
      Set<String> extras=new TreeSet<>(List.of("Cooling System.Fan.Rad to Fan (MIGHT BREAK THINGS)","Fan Shroud","Radiator Shroud","Sidepods"));
      if(!asInterfaces)extras.addAll(List.of("Fan Downstream","Fan Shroud [Fan Shroud]","Radiator Downstream","Radiator Shroud [Radiator Shroud]","Radiator Upstream"));
      Set<String> radCar=new TreeSet<>(CAR);radCar.remove("Rear Wing Mounting");radCar.add("Wing Mounting");
      if(parts.region!=rad.get(0)||!parts.car.keySet().equals(radCar)||!parts.missing.isEmpty()||!parts.extras.keySet().equals(extras)||!parts.unclassified.isEmpty()
         ||!parts.renamed.equals(Map.of("Rear Wing Mounting","Wing Mounting"))||!parts.excluded.equals(List.of("Far Wall","Inlet","Outlet","Sky")))throw new AssertionError("radiator case "+asInterfaces+": extras "+parts.extras.keySet()+" interfaces "+parts.interfaces);
      if(asInterfaces&&!parts.interfaces.equals(List.of("Fan Downstream","Fan Shroud [Fan Shroud]","Radiator Downstream","Radiator Shroud [Radiator Shroud]","Radiator Upstream")))throw new AssertionError("radiator interfaces "+parts.interfaces);
      views=c.exercise(rad,"preview");context=contextView(views);
      if(c.printed.size()!=8||!"External Flow".equals(context.get("region")))throw new AssertionError("radiator context not rendered");
      System.out.println("RADIATOR_CONTEXT="+json(context));
    }
    // The car region is the one region owning every car boundary, whatever the region names or order.
    Region porous=new Region();porous.name="Radiator";porous.rows.add(new Boundary("Radiator Inlet"));porous.rows.add(interfaceBoundary("Radiator Interface"));
    Region fan=new Region();fan.name="Fan";fan.rows.add(new Boundary("Fan Wall"));
    Region main=valid();main.name="Fluid";
    if(carParts(List.of(porous,main,fan)).region!=main||!carParts(List.of(porous,main,fan)).car.keySet().equals(CAR))throw new AssertionError("car region not found among several");
    if(!carParts(List.of(valid())).region.name.equals("Region 1")||carParts(List.of(valid())).car.size()!=CAR.size())throw new AssertionError("single region");
    main=valid();main.rows.removeIf(b->b.name.equals("Front Wing"));porous.rows.add(new Boundary("Front Wing"));rejectCar(List.of(main,porous),"span 2 regions");porous.rows.removeIf(b->b.name.equals("Front Wing"));
    main=valid();porous.rows.add(new Boundary("Bodywork"));rejectCar(List.of(main,porous),"Duplicate car boundary Bodywork");porous.rows.removeIf(b->b.name.equals("Bodywork"));
    main=valid();main.rows.removeIf(b->b.name.equals("Percy"));rejectCar(List.of(main,porous),"missing [Percy]");
  }
  // Mirrors STAR: an interface is a Boundary subclass; its BoundaryType is not what identifies it.
  static class InterfaceBoundary extends Boundary { InterfaceBoundary(String n){super(n);} }
  static Boundary interfaceBoundary(String n){return new InterfaceBoundary(n){};}
  static void rejectCar(List<Region> regions,String message){try{carParts(regions);throw new AssertionError("accepted "+message);}catch(IllegalStateException e){if(!e.getMessage().contains(message))throw new AssertionError(e);}}
}
"""
        stub = self.root / 'star/common/SymmetryBoundary.java'; stub.parent.mkdir(parents=True)
        stub.write_text('package star.common; public class SymmetryBoundary {}')
        wall = self.root / 'star/common/WallBoundary.java'
        wall.write_text('package star.common; public class WallBoundary {}')
        harness = harness.replace('CONSTANTS', constants).replace('METHOD', method).replace('SERIALIZATION', serialization).replace('SETUP', setup).replace('APPROVAL', approval).replace('RENDER', render)
        path = self.root / 'ContextContract.java'; path.write_text(harness)
        result = subprocess.run(['javac', '-cp', str(self.root), str(stub), str(wall), str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(['java', '-cp', str(self.root), 'ContextContract'], cwd=self.root, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        # The macro's own radiator-case context views pass the Python validator (both interface readings).
        package = self.root / 'package'; builder.prepare(source(), 'mesh-x', package)
        prior = sys.modules.get('source_guard')
        self.addCleanup(lambda: sys.modules.pop('source_guard', None) if prior is None else sys.modules.__setitem__('source_guard', prior))
        load('source_guard', package / 'source_guard.py')
        validator = load('radiator_validator', package / 'validate_output.py')
        contexts = [json.loads(line.split('=', 1)[1]) for line in result.stdout.splitlines() if line.startswith('RADIATOR_CONTEXT=')]
        self.assertEqual(len(contexts), 2)
        for context in contexts:
            self.assertEqual(validator.validate_gallery([dict(id=id) for id in validator.LEGACY_IDS] + [context], 2), list(validator.IDS))
            self.assertEqual(context['renamed_car_boundaries'], {'Rear Wing Mounting': 'Wing Mounting'})
            self.assertIn('Wing Mounting', context['selected_boundary_names'])
            self.assertNotIn('Rear Wing Mounting', context['selected_boundary_names'])
            self.assertTrue({'Sidepods', 'Fan Shroud', 'Radiator Shroud'} <= set(context['extra_car_boundary_names']) <= set(context['selected_boundary_names']))
        self.assertEqual(contexts[0]['interface_boundary_names'], ['Fan Downstream', 'Fan Shroud [Fan Shroud]', 'Radiator Downstream', 'Radiator Shroud [Radiator Shroud]', 'Radiator Upstream'])
        self.assertNotIn('interface_boundary_names', contexts[1])
        # Exporter metadata with the replaced classic name as an interface passes the validator.
        replaced = [json.loads(line.split('=', 1)[1]) for line in result.stdout.splitlines() if line.startswith('INTERFACE_RENAME_CONTEXT=')]
        self.assertEqual(len(replaced), 1)
        self.assertEqual((replaced[0]['interface_boundary_names'], replaced[0]['renamed_car_boundaries']), (['Rear Wing Mounting'], {'Rear Wing Mounting': 'Wing Mounting'}))
        self.assertEqual(validator.validate_gallery([dict(id=id) for id in validator.LEGACY_IDS] + replaced, 2), list(validator.IDS))

    def test_car_part_constants_match_across_macros_and_validator(self):
        import re
        field = (builder.TEMPLATES.parents[1] / 'field' / 'templates' / 'ExportResultSweep4K.java').read_text()
        mesh = (builder.TEMPLATES / 'ExportMeshGallerySweep.java').read_text()
        validator = (builder.TEMPLATES / 'validate_output.py').read_text()
        def java_set(text, name):
            line = next(l for l in text.splitlines() if re.search(r'Set<String> ' + name + r'=new TreeSet<>\(Arrays\.asList\(', l))
            return set(re.findall(r'"([^"]*)"', line))
        def java_map(text):
            line = next(l for l in text.splitlines() if 'Map<String,String> CAR_ALIASES=Map.of(' in l)
            values = re.findall(r'"([^"]*)"', line)
            return dict(zip(values[::2], values[1::2]))
        namespace = {}
        exec('\n'.join(l for l in validator.splitlines() if re.match(r'(CAR|CAR_ALIASES|CORE|GROUND_SYMMETRY|EXCLUDED) = ', l)), namespace)
        self.assertEqual(java_set(field, 'CAR_NAMES'), java_set(mesh, 'CAR'))
        self.assertEqual(java_set(mesh, 'CAR'), namespace['CAR'])
        self.assertEqual(java_set(field, 'CORE_CAR_NAMES'), java_set(mesh, 'CORE'))
        self.assertEqual(java_set(mesh, 'CORE'), namespace['CORE'])
        self.assertEqual(java_map(field), java_map(mesh))
        self.assertEqual(java_map(mesh), namespace['CAR_ALIASES'])
        self.assertEqual(java_set(field, 'NON_CAR_NAMES'), java_set(mesh, 'CONTEXT') | java_set(mesh, 'EXCLUDED'))
        self.assertEqual(java_set(mesh, 'CONTEXT') | java_set(mesh, 'EXCLUDED'), namespace['GROUND_SYMMETRY'] | namespace['EXCLUDED'])

    def test_gallery_metadata_new_and_legacy_contracts(self):
        package = self.root / 'package'; plan = builder.prepare(source(), 'mesh-x', package)
        self.assertEqual(plan['gallery_view_ids'][-1], 'full-car-context')
        prior = sys.modules.get('source_guard')
        self.addCleanup(lambda: sys.modules.pop('source_guard', None) if prior is None else sys.modules.__setitem__('source_guard', prior))
        load('source_guard', package / 'source_guard.py')
        validator = load('context_validator', package / 'validate_output.py')
        legacy = [dict(id=id) for id in validator.LEGACY_IDS]
        context = dict(id='full-car-context', selected_boundary_names=sorted(validator.CONTEXT), excluded_boundary_names=sorted(validator.EXCLUDED),
                       data_domain='actual simulated half-domain', mesh_edges=True, symmetry_surface=False, symmetry_y_bounds_m=[0, 0])
        self.assertEqual(len(validator.validate_gallery(legacy)), 7)
        with self.assertRaisesRegex(ValueError, 'require eight'):
            validator.validate_gallery(legacy, 2)
        self.assertEqual(len(validator.validate_gallery(legacy + [context], 2)), 8)
        with self.assertRaisesRegex(ValueError, 'Legacy exports require seven'):
            validator.validate_gallery(legacy + [context])
        for contract in (True, False, 1.0, 2.0, 0, 3, '2', None):
            with self.subTest(contract=contract), self.assertRaisesRegex(ValueError, 'Unknown gallery contract'):
                validator.validate_gallery(legacy + [context], contract)
        failed = dict(id='full-car-context', status='failed', validation_error='unclassified Region 1 boundary Unknown Wall', selected_boundary_names=[])
        self.assertEqual(validator.validate_gallery(legacy + [failed], 2), list(validator.LEGACY_IDS))
        for change in (dict(validation_error=None), dict(validation_error=1), dict(selected_boundary_names=['Ground']), dict(selected_boundary_names=None)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'failed view requires'):
                validator.validate_gallery(legacy + [{**failed, **change}], 2)
        for change in (dict(selected_boundary_names=['Ground', 'Sym Plane']), dict(excluded_boundary_names=['Bodywork']),
                       dict(data_domain='full car'), dict(mesh_edges=False), dict(symmetry_surface=True),
                       dict(symmetry_y_bounds_m=[0, .02]), dict(symmetry_y_bounds_m=[False, 0]),
                       dict(symmetry_y_bounds_m=[float('nan'), 0]), dict(symmetry_y_bounds_m=[1e-6, -1e-6])):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'full-car-context validation'):
                validator.validate_gallery(legacy + [{**context, **change}], 2)
        with self.assertRaises(ValueError): validator.validate_gallery(legacy[:-1] + [context])
        # Multi-region: the car region's interfaces to porous regions are optional, distinct and never context/excluded names.
        self.assertEqual(len(validator.validate_gallery(legacy + [{**context, 'interface_boundary_names': ['Radiator Interface']}], 2)), 8)
        for names in (['Ground'], ['Inlet'], ['A', 'A'], [''], 'Radiator', [1]):
            with self.subTest(interfaces=names), self.assertRaisesRegex(ValueError, 'region interface'):
                validator.validate_gallery(legacy + [{**context, 'interface_boundary_names': names}], 2)
        # Car parts: extra walls drawn and listed, a replacement part drawn under its STAR name, a missing non-core part recorded.
        drawn = (validator.CONTEXT - {'Rear Wing Mounting'}) | {'Wing Mounting'}
        evolved = {**context, 'extra_car_boundary_names': ['Sidepods'], 'renamed_car_boundaries': {'Rear Wing Mounting': 'Wing Mounting'},
                   'missing_car_boundary_names': ['Nose Cone'], 'unclassified_boundary_names': ['Unknown Patch'],
                   'selected_boundary_names': sorted((drawn - {'Nose Cone'}) | {'Sidepods'})}
        self.assertEqual(len(validator.validate_gallery(legacy + [evolved], 2)), 8)
        self.assertEqual(len(validator.validate_gallery(legacy + [{**evolved, 'interface_boundary_names': ['Radiator Upstream']}], 2)), 8)
        without_percy = sorted((drawn - {'Nose Cone', 'Percy'}) | {'Sidepods'})
        for change in (dict(selected_boundary_names=sorted(drawn | {'Sidepods'})),
                       dict(selected_boundary_names=sorted(drawn - {'Nose Cone'})),
                       dict(selected_boundary_names=sorted((validator.CONTEXT - {'Nose Cone'}) | {'Sidepods'})),
                       dict(selected_boundary_names=sorted((drawn - {'Nose Cone'}) | {'Sidepods', 'Rear Wing Mounting'})),
                       dict(missing_car_boundary_names=['Nose Cone', 'Percy'], selected_boundary_names=without_percy),
                       dict(missing_car_boundary_names=['Nose Cone', 'Rear Wing Mounting'],
                            selected_boundary_names=sorted((drawn - {'Nose Cone'}) | {'Sidepods'})),
                       dict(extra_car_boundary_names=['Ground'], selected_boundary_names=sorted(drawn - {'Nose Cone'})),
                       dict(extra_car_boundary_names=['Inlet'], selected_boundary_names=sorted((drawn - {'Nose Cone'}) | {'Inlet'})),
                       dict(extra_car_boundary_names=['Wing Mounting'], selected_boundary_names=sorted(drawn - {'Nose Cone'})),
                       dict(extra_car_boundary_names=[]), dict(extra_car_boundary_names='Sidepods'), dict(extra_car_boundary_names=['Sidepods', 'Sidepods']),
                       dict(renamed_car_boundaries={}), dict(renamed_car_boundaries=[['Rear Wing Mounting', 'Wing Mounting']]),
                       dict(renamed_car_boundaries={'Rear Wing': 'Wing Mounting'}), dict(renamed_car_boundaries={'Rear Wing Mounting': 'Mounting'}),
                       dict(renamed_car_boundaries={'Rear Wing Mounting': ['Wing Mounting']}),
                       dict(missing_car_boundary_names=[], selected_boundary_names=sorted(drawn | {'Sidepods'})),
                       dict(unclassified_boundary_names=['Sidepods']), dict(unclassified_boundary_names=['Inlet']), dict(unclassified_boundary_names=[''])):
            with self.subTest(car_parts=change), self.assertRaisesRegex(ValueError, 'full-car-context validation'):
                validator.validate_gallery(legacy + [{**evolved, **change}], 2)
        for names in (['Sidepods'], ['Unknown Patch'], ['Wing Mounting'], ['Bodywork'], ['Ground'], ['Inlet']):
            with self.subTest(interfaces=names), self.assertRaisesRegex(ValueError, 'region interface'):
                validator.validate_gallery(legacy + [{**evolved, 'interface_boundary_names': names}], 2)
        # A classic name that is not drawn (replaced or missing) may be an interface.
        for names in (['Rear Wing Mounting'], ['Nose Cone'], ['Nose Cone', 'Rear Wing Mounting']):
            with self.subTest(interfaces=names):
                self.assertEqual(len(validator.validate_gallery(legacy + [{**evolved, 'interface_boundary_names': names}], 2)), 8)
        # A drawn name (a used rename's STAR name, an extra) or any classic name is never unclassified.
        for names in (['Wing Mounting'], ['Sidepods'], ['Nose Cone'], ['Rear Wing Mounting'], ['Bodywork'], ['Sym Plane']):
            with self.subTest(unclassified=names), self.assertRaisesRegex(ValueError, 'full-car-context validation'):
                validator.validate_gallery(legacy + [{**evolved, 'unclassified_boundary_names': names}], 2)
        # An unused later name (classic name present) may be unclassified.
        classic_named = {**context, 'unclassified_boundary_names': ['Wing Mounting']}
        self.assertEqual(len(validator.validate_gallery(legacy + [classic_named], 2)), 8)
        region = lambda name: {'name': name, 'class': 'star.common.Region'}
        verified = validator.saved_plane_regions_verified
        self.assertTrue(verified(dict(region1_volume_input_verified=True, input_parts=[region('Region 1')])))
        self.assertTrue(verified(dict(region_volume_input_verified=True, input_parts=[region('Region 1')])))
        self.assertTrue(verified(dict(region_volume_input_verified=True, input_parts=[region('Air'), region('Radiator'), region('Fan')])))
        for plane in (dict(region1_volume_input_verified=True, input_parts=[region('Air')]),
                      dict(region1_volume_input_verified=True, input_parts=[region('Region 1'), region('Radiator')]),
                      dict(region_volume_input_verified=True, input_parts=[]),
                      dict(region_volume_input_verified=True, input_parts=[region('Air'), region('Air')]),
                      dict(region_volume_input_verified=True, input_parts=[region('Air'), {'name': 'Wing', 'class': 'star.common.Boundary'}]),
                      dict(region_volume_input_verified=False, input_parts=[region('Air')]),
                      dict(input_parts=[region('Region 1')])):
            with self.subTest(plane=plane):
                self.assertFalse(verified(plane))
        java = (package / 'ExportMeshGallerySweep.java').read_text()
        self.assertNotIn('"Region 1"', java)
        self.assertIn('createConstrainedPlaneImplicitPart(new Vector<Region>(regions),', java)
        self.assertIn('"plane_regions",regionNames', java)
        self.assertIn('camera(full,car,new double[]{1,-1,.65}', java)
        self.assertIn('full.initializeAndWait();camera(full,car,new double[]{1,-1,.65}', java)
        self.assertLess(java.index('Exact approved preview configuration mismatch'), java.index('full.initializeAndWait();'))
        self.assertIn('actualPosition=v.getPosition().toDoubleArray()', java)
        self.assertIn('actualScale=v.getParallelScale().getValue()', java)
        self.assertIn('Full car with ground and symmetry | Volume Mesh | job 65123456', java)
        self.assertIn('symmetry.setSurface(false)', java)
        self.assertIn('gallery/full-car-context.png', java)
        self.assertIn('"gallery_contract",2', java)

    def test_shared_original_is_narrowly_restricted(self):
        metadata = source("65070578")
        metadata.update(type="shared-coarse-input", path="/scratch/cfdreader/aero/full-car-fresh-benchmark-20261014-1730/input.sim")
        builder.prepare(metadata, "mesh-x", self.root / "shared")
        for key, value in (("job_id", "123"), ("cells", 254574767), ("path", metadata["path"] + ".bak")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                builder.validate_source({**metadata, key: value})

    def test_preview_validation_publishes_components_when_context_fails(self):
        package = self.root / 'package'
        builder.prepare(source(), 'mesh-x', package)
        for name in ('source_guard', 'validate_output'):
            prior = sys.modules.get(name)
            self.addCleanup(lambda n=name, old=prior: sys.modules.pop(n, None) if old is None else sys.modules.__setitem__(n, old))
        guard = load('source_guard', package / 'source_guard.py')
        validator = load('validate_output', package / 'validate_output.py')

        def png(width, height):
            pixels = (b'\0' + b'\x55' * (width * 3)) * height
            return (validator.SIGNATURE + validator.png_chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
                    + validator.png_chunk(b'IDAT', validator.zlib.compress(pixels)) + validator.png_chunk(b'IEND', b''))

        frame_png, gallery_png = png(3840, 2160), png(1920, 1080)
        failure = dict(id='full-car-context', status='failed', validation_error='unclassified Region 1 boundary Unknown Wall', selected_boundary_names=[])
        for case in ('ready', 'multi-region', 'radiator', 'config-failed', 'runtime-setup', 'runtime-initialize', 'runtime-camera', 'runtime-render'):
            complete = case in ('ready', 'multi-region', 'radiator')
            # Multi-region: a car region with any name, a saved plane cutting every region, interfaces recorded.
            regions = {'multi-region': ['Air', 'Radiator', 'Fan'], 'radiator': ['External Flow', 'Radiator', 'Fan']}.get(case, ['Region 1'])
            with self.subTest(case=case):
                output = self.root / case
                (output / 'gallery').mkdir(parents=True)
                (output / 'frames').mkdir()
                volume = dict(name='Volume Mesh', **{'class': 'star.common.FvRepresentation'})
                saved = dict(source_sha256=guard.SHA, representation=volume,
                             representation_resolution=dict(status='resolved', resolved_to_volume_mesh=True, resolved=volume, chain=[volume]),
                             plane=dict(region1_volume_input_verified=True, input_parts=[dict(name='Region 1', **{'class': 'star.common.Region'})]))
                if case in ('multi-region', 'radiator'):
                    saved['plane'] = dict(region_volume_input_verified=True, input_parts=[dict(name=n, **{'class': 'star.common.Region'}) for n in regions])
                (output / 'saved-plane-metadata.json').write_text(json.dumps(saved))
                (output / 'executed-package.sha256').write_bytes(b'fixture package')
                runtime_hash = validator.digest(b'fixture package')
                gallery = [dict(id=id, boundary=id, width=1920, height=1080, region=regions[0], representation='Volume Mesh',
                                mirrored=False, idealizations=False, camera=dict(view_up=[0, 0, 1.0000005], projection='parallel')) for id in validator.IDS]
                gallery[-1].update(selected_boundary_names=sorted(validator.CONTEXT), excluded_boundary_names=[],
                                   data_domain='actual simulated half-domain', mesh_edges=True, symmetry_surface=False, symmetry_y_bounds_m=[0, 0])
                if case in ('multi-region', 'radiator'):
                    gallery[-1]['interface_boundary_names'] = ['Radiator Interface']
                if case == 'radiator':
                    # Renamed and extra car parts are drawn, listed and carried into the validation receipt.
                    gallery[-1].update(extra_car_boundary_names=['Fan Shroud', 'Sidepods'], renamed_car_boundaries={'Rear Wing Mounting': 'Wing Mounting'},
                                       selected_boundary_names=sorted((validator.CONTEXT - {'Rear Wing Mounting'}) | {'Wing Mounting', 'Fan Shroud', 'Sidepods'}))
                if case == 'config-failed':
                    gallery[-1] = failure
                elif case.startswith('runtime-'):
                    failure = {**failure, 'validation_error': 'STAR ' + case.removeprefix('runtime-') + ' failure'}
                    (output / 'gallery-failures.json').write_text(json.dumps([failure]))
                config = dict(source_job=guard.JOB, source_path=str(guard.SOURCE), source_sha256=guard.SHA, source_bytes=guard.SIZE,
                              cells=guard.CELLS, iteration=0, initialized=False, sweep_id='mesh-x', macro_sha256='b' * 64,
                              runtime_package_sha256=runtime_hash, saved_plane_metadata_sha256=validator.digest((output / 'saved-plane-metadata.json').read_bytes()),
                              gallery_contract=2, gallery=gallery,
                              sweep=dict(frames=450, width=3840, height=2160, preview_indices=list(validator.PREVIEW), screen_right='+Y', screen_up='+Z',
                                         projection='parallel', mirrored=False, body_visible=False, idealizations=False, direction='upper-X to lower-X', x_start_m=3, x_end_m=0,
                                         plane_regions=regions))
                (output / 'render-config.json').write_text(json.dumps(config))
                fingerprint = validator.digest((output / 'render-config.json').read_bytes())
                (output / 'render-config.sha256').write_text(fingerprint)
                (output / 'preview-complete').write_text(f'{8 if complete else 7} gallery images; 5 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}')
                with (output / 'frame-metadata.csv').open('w', newline='') as stream:
                    writer = csv.writer(stream)
                    writer.writerow(['frame', 'x_m', 'job', 'iteration', 'initialized', 'representation', 'domain'])
                    for index in validator.PREVIEW:
                        writer.writerow([index, 3 - 3 * index / 449, guard.JOB, 0, 'false', 'Volume Mesh', 'actual simulated half-domain'])
                        (output / 'frames' / f'frame-{index:04d}.png').write_bytes(frame_png)
                ids = validator.IDS if complete else validator.LEGACY_IDS
                for id in ids:
                    (output / 'gallery' / f'{id}.png').write_bytes(gallery_png)
                with patch.dict('os.environ', AERO_MACRO_SHA256='b' * 64, AERO_RUNTIME_PACKAGE_SHA256=runtime_hash):
                    # A missing required component still fails before any viewer output.
                    component = output / 'gallery' / 'driver.png'
                    component.unlink()
                    with self.assertRaisesRegex(ValueError, 'Unexpected/missing gallery'):
                        validator.validate(output, 'preview')
                    self.assertFalse((output / 'viewer-images').exists())
                    component.write_bytes(gallery_png)
                    if case == 'ready':
                        # Macro accepts the lower additive boundary that math.isclose rejected.
                        gallery[0]['camera']['view_up'][2] = 0.999998985
                        (output / 'render-config.json').write_text(json.dumps(config))
                        (output / 'render-config.sha256').write_text(validator.digest((output / 'render-config.json').read_bytes()))
                        (output / 'preview-complete').write_text((output / 'render-config.sha256').read_text())
                        with self.assertRaisesRegex(ValueError, 'Invalid gallery convention'):
                            validator.validate(output, 'preview')
                        self.assertFalse((output / 'viewer-images').exists())
                        gallery[0]['camera']['view_up'][2] = 0.999998995
                        # A legacy receipt (no plane_regions) is only valid for the single "Region 1".
                        saved_regions = config['sweep'].pop('plane_regions')
                        for view in gallery:
                            view['region'] = 'Unrelated'
                        (output / 'render-config.json').write_text(json.dumps(config))
                        (output / 'render-config.sha256').write_text(validator.digest((output / 'render-config.json').read_bytes()))
                        (output / 'preview-complete').write_text((output / 'render-config.sha256').read_text())
                        with self.assertRaisesRegex(ValueError, 'Invalid gallery convention'):
                            validator.validate(output, 'preview')
                        self.assertFalse((output / 'viewer-images').exists())
                        for view in gallery:
                            view['region'] = regions[0]
                        config['sweep']['plane_regions'] = saved_regions
                        (output / 'render-config.json').write_text(json.dumps(config))
                        fingerprint = validator.digest((output / 'render-config.json').read_bytes())
                        (output / 'render-config.sha256').write_text(fingerprint)
                        (output / 'preview-complete').write_text(fingerprint)
                    report = validator.validate(output, 'preview')
                self.assertEqual(report['gallery_failures'], [] if complete else [failure])
                if case in ('multi-region', 'radiator'):
                    self.assertEqual(report['gallery_originals'][-1]['interface_boundary_names'], ['Radiator Interface'])
                if case == 'radiator':
                    self.assertEqual(report['gallery_originals'][-1]['extra_car_boundary_names'], ['Fan Shroud', 'Sidepods'])
                    self.assertEqual(report['gallery_originals'][-1]['renamed_car_boundaries'], {'Rear Wing Mounting': 'Wing Mounting'})
                elif complete:
                    self.assertFalse(set(validator.CAR_PART_KEYS) & set(report['gallery_originals'][-1]))
                self.assertEqual(len(report['gallery_originals']), len(ids))
                entries = json.loads((output / 'gallery-view-entries.json').read_text())
                self.assertEqual([view['id'] for view in entries], list(ids))
                self.assertTrue(all(view['status'] == 'ready' for view in entries))
                self.assertEqual(json.loads((output / 'artifact-validation.json').read_text()), report)
                self.assertEqual(validator.digest((output / 'render-config.json').read_bytes()), fingerprint)

    def test_camera_tolerance_matches_java_at_boundaries(self):
        package = self.root / 'package'
        builder.prepare(source(), 'mesh-x', package)
        prior = sys.modules.get('source_guard')
        self.addCleanup(lambda: sys.modules.pop('source_guard', None) if prior is None else sys.modules.__setitem__('source_guard', prior))
        load('source_guard', package / 'source_guard.py')
        validator = load('tolerance_validator', package / 'validate_output.py')
        java = (package / 'ExportMeshGallerySweep.java').read_text()
        predicate = next(line for line in java.splitlines() if 'private static boolean cameraClose' in line)
        harness = self.root / 'CameraTolerance.java'
        harness.write_text('public class CameraTolerance {\n' + predicate + '\n'
                           'public static void main(String[] args){for(int i=0;i<args.length;i+=2)'
                           'System.out.println(cameraClose(Double.parseDouble(args[i]),Double.parseDouble(args[i+1])));}}')
        result = subprocess.run(['javac', str(harness)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        cases = [(0.999998995, 1), (0.999998985, 1), (1.000001005, 1), (1.000001015, 1)]
        for expected in (0.0, 1.0, -1.0, 10.0):
            tolerance = 1e-8 + 1e-6 * abs(expected)
            for boundary in (expected - tolerance, expected + tolerance):
                cases.extend((actual, expected) for actual in (math.nextafter(boundary, -math.inf), boundary, math.nextafter(boundary, math.inf)))
        result = subprocess.run(['java', '-cp', str(self.root), 'CameraTolerance',
                                 *(str(value) for case in cases for value in case)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        outcomes = [validator.camera_close(actual, expected) for actual, expected in cases]
        self.assertEqual(outcomes[:4], [True, False, True, False])
        self.assertEqual(result.stdout.splitlines(), [str(value).lower() for value in outcomes])
        for invalid in (True, None, '1', math.nan, math.inf, -math.inf):
            self.assertFalse(validator.camera_close(invalid, 1))

    def test_untrusted_paths_and_metadata_fail_before_writing(self):
        metadata = source()
        invalid = [metadata["path"].replace("example/", "example/../"), metadata["path"].replace("aero/", "aero//"),
                   metadata["path"].replace("meshed.sim", "result.sim"), metadata["path"].replace("65123456", "999"),
                   metadata["path"] + ";touch /tmp/x", "relative/results/65123456/meshed.sim"]
        for path in invalid:
            with self.subTest(path=path), self.assertRaises(ValueError):
                builder.prepare({**metadata, "path": path}, "mesh-x", self.root / "bad")
        for key, value in (("iteration", 1), ("iteration", False), ("cells", True), ("cells", 0), ("cells", 10**12 + 1),
                           ("bytes", True), ("sha256", "A" * 64), ("type", "result")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                builder.prepare({**metadata, key: value}, "mesh-x", self.root / "bad")
        self.assertFalse((self.root / "bad").exists())

    def test_create_only_and_original_package_preserved(self):
        destination = self.root / "new"
        builder.prepare(source(), "mesh-x", destination)
        marker = destination / "keep.txt"
        marker.write_bytes(b"user-owned")
        with self.assertRaises(FileExistsError):
            builder.prepare(source("12345678"), "mesh-x", destination)
        self.assertEqual(marker.read_bytes(), b"user-owned")

    def test_template_identity_token_tamper_fails_closed(self):
        copied = self.root / "templates"
        shutil.copytree(builder.TEMPLATES, copied)
        p = copied / "source_guard.py"
        p.write_text(p.read_text().replace("@@SOURCE_JOB@@", "999"), newline="\n")
        with patch.object(builder, "TEMPLATES", copied), self.assertRaisesRegex(ValueError, "Audited token"):
            builder.prepare(source(), "mesh-x", self.root / "bad")
        self.assertFalse((self.root / "bad").exists())

    def test_runtime_rejects_stale_config_and_source_tamper(self):
        package = self.root / "package"
        builder.prepare(source(), "mesh-x", package)
        for name in ("source_guard", "validate_output", "mesh_encoder"):
            prior = sys.modules.get(name)
            self.addCleanup(lambda n=name, old=prior: sys.modules.pop(n, None) if old is None else sys.modules.__setitem__(n, old))
        guard = load("source_guard", package / "source_guard.py")
        load("validate_output", package / "validate_output.py")
        encoder = load("mesh_encoder", package / "encode_video.py")
        render = self.root / "render"
        render.mkdir()
        def write(name, data):
            (render / name).write_text(json.dumps(data), encoding="utf-8")
        volume = dict(name="Volume Mesh", **{"class": "star.common.FvRepresentation"})
        write("saved-plane-metadata.json", dict(source_sha256=guard.SHA, representation=volume,
              representation_resolution=dict(status="resolved", resolved_to_volume_mesh=True, resolved=volume, chain=[volume]),
              plane=dict(region1_volume_input_verified=True, input_parts=[dict(name="Region 1", **{"class": "star.common.Region"})],
                         coordinate_system={"class": "star.common.LabCoordinateSystem"}, normal_or_orientation=dict(si_value=[1, 0, 0]))))
        (render / "executed-package.sha256").write_bytes(b"synthetic-runtime-package-receipt\n")
        runtime_hash = encoder.sha256_file(render / "executed-package.sha256")
        config = dict(source_job=guard.JOB, source_path=encoder.SOURCE["path"], source_sha256=guard.SHA, source_bytes=guard.SIZE,
                      iteration=0, cells=guard.CELLS, initialized=False, sweep_id="mesh-x", runtime_package_sha256=runtime_hash, macro_sha256="b" * 64,
                      saved_plane_metadata_sha256=encoder.sha256_file(render / "saved-plane-metadata.json"),
                      sweep=dict(width=3840, height=2160, frames=450, fps=30, screen_up="+Z", screen_right="+Y", projection="parallel",
                                 mirrored=False, idealizations=False, body_visible=False, data_domain="actual simulated half-domain",
                                 direction="upper-X to lower-X", x_start_m=1, x_end_m=-2))
        receipt = dict(source_job=guard.JOB, source_path=encoder.SOURCE["path"], source_sha256=guard.SHA, source_bytes=guard.SIZE, iteration=0, cells=guard.CELLS)
        for name in ("source.before.json", "source.after.json", "staged-copy.json", "staged-copy.after.json"):
            write(name, receipt)
        with (render / "frame-metadata.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["frame", "x_m", "job", "iteration", "initialized", "representation", "domain"])
            for i in range(450):
                writer.writerow([i, f"{1 - 3*i/449:.9f}", guard.JOB, 0, "false", "Volume Mesh", "actual simulated half-domain"])
        write("render-config.json", config)
        fingerprint = encoder.sha256_file(render / "render-config.json")
        (render / "render-config.sha256").write_text(fingerprint)
        (render / "render-complete").write_text(f"7 gallery images; 450 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}")
        write("artifact-validation.json", dict(mode="render", source_sha256=guard.SHA, render_config_sha256=fingerprint, frames=[{}] * 450))
        write("job-complete", dict(**receipt, mode="render", sweep_id="mesh-x", runtime_package_sha256=runtime_hash, render_config_sha256=fingerprint,
              executed_macro_sha256="b" * 64, artifact_validation_sha256=encoder.sha256_file(render / "artifact-validation.json")))
        self.assertEqual(len(encoder._validate_contract(render)["coordinates"]), 450)
        # Contract 2 counts rendered views, including a seven-view fallback.
        config['gallery_contract'] = 2
        validator = sys.modules['validate_output']
        config['gallery'] = [dict(id=id) for id in validator.LEGACY_IDS] + [dict(
            id='full-car-context', selected_boundary_names=sorted(validator.CONTEXT), excluded_boundary_names=[],
            data_domain='actual simulated half-domain', mesh_edges=True, symmetry_surface=False, symmetry_y_bounds_m=[0, 0])]
        write('render-config.json', config)
        fingerprint = encoder.sha256_file(render / 'render-config.json')
        (render / 'render-config.sha256').write_text(fingerprint)
        (render / 'render-complete').write_text(f"8 gallery images; 450 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}")
        validation = json.loads((render / 'artifact-validation.json').read_text())
        validation['render_config_sha256'] = fingerprint; write('artifact-validation.json', validation)
        completion = json.loads((render / 'job-complete').read_text())
        completion.update(render_config_sha256=fingerprint, artifact_validation_sha256=encoder.sha256_file(render / 'artifact-validation.json'))
        write('job-complete', completion)
        self.assertEqual(len(encoder._validate_contract(render)["coordinates"]), 450)

        ready_context = config['gallery'][-1]
        config['gallery'][-1] = dict(id='full-car-context', status='failed', validation_error='STAR render failed', selected_boundary_names=[])
        write('render-config.json', config)
        fingerprint = encoder.sha256_file(render / 'render-config.json')
        (render / 'render-config.sha256').write_text(fingerprint)
        validation.update(render_config_sha256=fingerprint, gallery_failures=[config['gallery'][-1]])
        write('artifact-validation.json', validation)
        completion.update(render_config_sha256=fingerprint, artifact_validation_sha256=encoder.sha256_file(render / 'artifact-validation.json'))
        write('job-complete', completion)
        (render / 'render-complete').write_text(f"8 gallery images; 450 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}")
        with self.assertRaisesRegex(ValueError, 'completed mesh render marker'):
            encoder._validate_contract(render)
        (render / 'render-complete').write_text(f"7 gallery images; 450 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}")
        self.assertEqual(len(encoder._validate_contract(render)['coordinates']), 450)

        # A late STAR failure leaves approved config bytes intact and is bound
        # through the hashed image-validation receipt, including its error text.
        write('gallery-failures.json', [config['gallery'][-1]])
        config['gallery'][-1] = ready_context
        write('render-config.json', config)
        fingerprint = encoder.sha256_file(render / 'render-config.json')
        (render / 'render-config.sha256').write_text(fingerprint)
        (render / 'render-complete').write_text(f"7 gallery images; 450 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}")
        validation['render_config_sha256'] = fingerprint
        write('artifact-validation.json', validation)
        completion.update(render_config_sha256=fingerprint, artifact_validation_sha256=encoder.sha256_file(render / 'artifact-validation.json'))
        write('job-complete', completion)
        self.assertEqual(len(encoder._validate_contract(render)['coordinates']), 450)
        write('gallery-failures.json', [{**validation['gallery_failures'][0], 'validation_error': 'changed'}])
        with self.assertRaisesRegex(ValueError, 'Gallery failure validation receipt mismatch'):
            encoder._validate_contract(render)
        write('gallery-failures.json', [{**validation['gallery_failures'][0], 'id': 'driver'}])
        with self.assertRaisesRegex(ValueError, 'Invalid runtime gallery failure'):
            encoder._validate_contract(render)
        write('gallery-failures.json', validation['gallery_failures'])

        for contract in (True, False, 1.0, 2.0, 0, 3, '2', None):
            write('render-config.json', {**config, 'gallery_contract': contract})
            (render / 'render-config.sha256').write_text(encoder.sha256_file(render / 'render-config.json'))
            with self.subTest(contract=contract), self.assertRaisesRegex(ValueError, 'Unknown gallery contract'):
                encoder._validate_contract(render)
        write('render-config.json', config)
        (render / 'render-config.sha256').write_text(fingerprint)

        write("render-config.json", {**config, "cells": 254574767})
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            encoder._validate_contract(render)
        write("render-config.json", config)
        write("staged-copy.after.json", {**receipt, "source_job": "999"})
        with self.assertRaisesRegex(ValueError, "private copy receipt"):
            encoder._validate_contract(render)
        write("staged-copy.after.json", receipt)
        (render / "executed-package.sha256").write_bytes(b"changed-package\n")
        with self.assertRaisesRegex(ValueError, "Frozen runtime package identity"):
            encoder._validate_contract(render)
        (render / "executed-package.sha256").write_bytes(b"synthetic-runtime-package-receipt\n")
        (render / "preview-complete").write_text("preview")
        with self.assertRaisesRegex(ValueError, "Preview output"):
            encoder._validate_contract(render)


if __name__ == "__main__":
    unittest.main()
