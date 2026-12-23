"""Create-only packages and offline guard proof; never runs STAR or connects to Fir."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import builder
from test_contracts import load_module


SOURCE = dict(job_id="72000123", path="/scratch/cfdreader/aero/coarse/results/72000123/result.sim",
              sha256="c"*64, bytes=123456789, iteration=1500, cells=35200427)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="synthetic-field-builder-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_star_core_binding_is_off_inside_a_partial_node_cpuset(self):
        # Render jobs take part of a node; STAR's own binding stacked ranks there (job 1816638).
        destination = self.root/"package"
        builder.prepare(SOURCE, "pressure-x", destination)
        shell = (destination/"job.sh").read_text()
        select = ('cpus_allowed="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)"\n'
                  'cpus_online="$(getconf _NPROCESSORS_ONLN)"\nstar_cpubind=bandwidth\n'
                  'if test "$cpus_allowed" -lt "$cpus_online"; then star_cpubind=off; fi\n')
        launch = shell.index('run_render.py" starccm+')
        self.assertEqual(shell.count(select), 1)
        self.assertLess(shell.index(select), launch)
        self.assertEqual(shell.count("-cpubind"), 1)
        self.assertIn(' -np "$RANKS" -mpi openmpi40 -cpubind "$star_cpubind" -machinefile ', shell[launch:])

    def test_identity_is_coherent_and_full_runtime_closure_is_hashed(self):
        for source in (SOURCE, dict(SOURCE, job_id="82000456",
                path="/scratch/cfdreader/aero/fine/results/82000456/result.sim", sha256="f"*64,
                bytes=98765432101, iteration=1000, cells=254574767)):
            for target in builder.SWEEPS:
                with self.subTest(job=source["job_id"], target=target):
                    destination = self.root/(source["job_id"]+"-"+target)
                    plan = builder.prepare(source, target, destination)
                    self.assertEqual(plan, json.loads((destination/"export-plan.json").read_text()))
                    self.assertEqual((plan["schema"], plan["kind"], plan["target"], plan["source"]), (1,"field",target,source))
                    runtime = {path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()} - {"export-plan.json"}
                    self.assertEqual(runtime, {record["name"] for record in plan["files"]})
                    self.assertEqual(len(runtime), 9)
                    for record in plan["files"]:
                        path = destination/record["name"]
                        self.assertEqual(record["bytes"], path.stat().st_size)
                        self.assertEqual(record["sha256"], digest(path))
                        self.assertNotIn(b"\r", path.read_bytes())
                        self.assertNotIn(b"@@", path.read_bytes())
                        self.assertNotIn(b"65094690", path.read_bytes())
                        self.assertNotIn(b"b51f5d2a56ab14cd416c6377004edd5c3e7c65e717f48734bbe2db04e571f9c5", path.read_bytes())
                    encoder = load_module(destination/"encode_video.py")
                    guard = load_module(destination/"source_guard.py")
                    self.assertEqual(encoder.SOURCE, dict(job=source["job_id"], **{k:v for k,v in source.items() if k!="job_id"}))
                    self.assertEqual((guard.SOURCE.as_posix(), guard.SIZE, guard.SHA), (source["path"], source["bytes"], source["sha256"]))
                    java=(destination/"ExportResultSweep4K.java").read_text()
                    for expected in (f'iteration!={source["iteration"]}', f'volume.getCellCount()!={source["cells"]}L',
                                     f'Files.size(staged)!={source["bytes"]}L', f'job {source["job_id"]} | iteration {source["iteration"]}',
                                     f'%s,{source["job_id"]},{source["iteration"]},%s', f'equals("{target}")'):
                        self.assertIn(expected, java)
                    self.assertEqual(plan["output_prefixes"], {"preview":"preview-", "render":"render-"})
                    self.assertTrue(plan["encoder"]["separate_allocation"])
                    self.assertFalse(plan["encoder"]["preview_encodable"])
                    self.assertEqual(plan["encoder"]["variants"], [target+"-4k.mp4",target+"-1080p.mp4"])

    def test_existing_destination_refused_and_originals_unchanged(self):
        destination=self.root/"package"
        builder.prepare(SOURCE,"pressure-x",destination)
        before={p.relative_to(destination):digest(p) for p in destination.rglob("*") if p.is_file()}
        with self.assertRaises(FileExistsError):builder.prepare(SOURCE,"pressure-y",destination)
        after={p.relative_to(destination):digest(p) for p in destination.rglob("*") if p.is_file()}
        self.assertEqual(before,after)
        incomplete=self.root/"incomplete";incomplete.mkdir()
        with self.assertRaises(FileExistsError):builder.prepare(SOURCE,"pressure-x",incomplete)

    def test_malformed_source_or_target_rejected_before_destination_creation(self):
        invalid=[dict(SOURCE, job_id=value) for value in (True, 123, "", "0", "01", "1;echo", "1"*19)]
        invalid += [dict(SOURCE, **{key:value}) for key in ("bytes","iteration","cells") for value in (True,0,-1,1.2,"2",2**63)]
        invalid += [dict(SOURCE, sha256=value) for value in (None,"", "A"*64,"a"*63,"z"*64)]
        invalid += [dict(SOURCE,path=value) for value in ("relative/result.sim", "/tmp/results/72000123/result.sim",
            "/scratch/a/results/999/result.sim", "/scratch/a/../a/results/72000123/result.sim",
            "/scratch//a/results/72000123/result.sim", "/scratch/a/results/72000123/result.sim/",
            "/scratch/a/results/72000123/result.sim\n", "/scratch/a'bad/results/72000123/result.sim",
            "/scratch/a$(whoami)/results/72000123/result.sim", "/scratch/a/results/72000123/checkpoint.sim")]
        invalid += [{k:v for k,v in SOURCE.items() if k!="cells"},dict(SOURCE,extra="unknown"),None]
        for i,source in enumerate(invalid):
            with self.subTest(source=source):
                destination=self.root/f"invalid-{i}"
                with self.assertRaises(ValueError):builder.prepare(source,"pressure-x",destination)
                self.assertFalse(destination.exists())
        for target in (None,"pressure-a","mesh-x","pressure-x;ls"):
            with self.assertRaises(ValueError):builder.prepare(SOURCE,target,self.root/"invalid-target")
        with self.assertRaises(TypeError):builder.prepare(SOURCE,"pressure-x",str(self.root/"string"))

    def test_template_token_site_drift_is_rejected(self):
        import shutil
        temporary_templates=self.root/"templates"
        shutil.copytree(builder.TEMPLATES,temporary_templates)
        path=temporary_templates/"source_guard.py"
        path.write_text(path.read_text()+"\n# @@SOURCE_JOB@@\n",encoding="utf-8",newline="\n")
        with patch.object(builder,"TEMPLATES",temporary_templates):
            with self.assertRaisesRegex(ValueError,"Audited token"):builder.prepare(SOURCE,"pressure-x",self.root/"invalid")
        self.assertFalse((self.root/"invalid").exists())

    def test_geometry_preview_immutability_and_resource_contracts_are_preserved(self):
        destination=self.root/"package";builder.prepare(SOURCE,"pressure-x",destination)
        java=(destination/"ExportResultSweep4K.java").read_text()
        shell=(destination/"job.sh").read_text()
        contract=json.loads((destination/"contracts/pressure-x.json").read_text())
        self.assertEqual(contract["legend_position"],[.64,.24])
        self.assertEqual((contract["saved_displayer"], contract["saved_input"], contract["screen_right"], contract["screen_up"], contract["camera_from_axis"]),
                         ("X Plane","X Normal Velocity Plane","+Y","+Z","+X"))
        self.assertEqual(contract["saved_input_names"],["X Normal Velocity Plane","X Normal Plane"])
        for expected in ('new Target(id,0,"X Plane",X_INPUTS,','X_INPUTS=List.of("X Normal Velocity Plane","X Normal Plane");',
                'FRAMES=210, FPS=30, WIDTH=3840, HEIGHT=2160','new int[]{0,FRAMES/4,FRAMES/2,3*FRAMES/4,FRAMES-1}',
                'Arrays.equals(expected,configBytes)','CarParts parts=carParts(regions);List<NamedObject> car=parts.surfaces;Region fluid=parts.region;','List<Region> sectionRegions=fluidRegions(regions);',
                'planeOnRegions&=input instanceof Region','createConstrainedPlaneImplicitPart(new Vector<Region>(sectionRegions),',
                'computeBoundsForParts(new ArrayList<NamedObject>(sectionRegions))',r'\"saved_region\":"+q(fluid.getPresentationName())',
                'resolution.get("resolved_to_volume_mesh")','depth<8','seen.add(cursor)',
                'getDimensions().isDimensionless()','root.getComponentFunction(componentIndex)',
                'double start=upper[axis],end=lower[axis]','eye[axis]+=(axis==1?-1:1)',
                'if(!target.vorticity()) {','clippedInterval(end,start,fluidLower[axis],fluidUpper[axis])',
                'legend.setScaleMode(LutScale.LINEAR)','double legendX=axis==0?.64:.85;',
                '"legend_position",Arrays.asList(legendX,.24)', 'new double[]{legendX,.24}'):
            self.assertIn(expected,java)
        self.assertIsNone(re.search(r'\.(?:run|step|saveState|clearSolution|initializeSolution|generateVolumeMesh|executeOperations|generateMesh|clearGeneratedMeshes)\s*\(',java))
        for expected in ('--cpus-per-task=192','--mem=725G','RANKS=168','RENDER_THREADS=16','CLIENT_RESERVE=8',
                         'sha256sum -c package.sha256','source.before.json','source.after.json','staged-copy.after.json',
                         'AERO_APPROVED_CONFIG_SHA256','${AERO_EXPORT_MODE}-${SLURM_JOB_ID}'):
            self.assertIn(expected,shell)
        encode=(destination/"encode.sh").read_text()
        self.assertIn('ENCODER_FILES=(encode.sh encode_video.py manifest.json contracts/pressure-x.json)',encode)
        self.assertIn('exec bash "$PRIVATE_ENCODER/encode.sh"',encode)

    def test_region_selection_executes_offline_for_single_and_multi_region(self):
        # Compile the real car-part resolution and fluidRegions/regionNames against tiny SDK substitutes, never STAR.
        java = (builder.TEMPLATES / "ExportResultSweep4K.java").read_text()
        helpers = java[java.index("  // Car parts. CAR_NAMES"):java.index("  // The mirror for a half-car bottom still.")]
        helpers += next(line for line in java.splitlines() if line.startswith("  private static Map<String,Object> map(")) + "\n"
        helpers += java[java.index("  private static String json("):java.index("  private Object named(")]
        harness = r"""
import java.util.*;
public class RegionContract {
  static class NamedObject { String name; NamedObject(String n){name=n;} String getPresentationName(){return name;} }
  static class Boundary extends NamedObject { Boundary(String n){super(n);} Object getBoundaryType(){return new Object();} }
  static class WallBoundary {} static class InterfaceBoundary extends Boundary { InterfaceBoundary(String n){super(n);} }
  static Boundary wall(String n){return new Boundary(n){Object getBoundaryType(){return new WallBoundary();}};}
  static Boundary face(String n){return new InterfaceBoundary(n){};}
  static class FluidRegion {} static class PorousRegion {} static class SolidRegion {}
  static class Region extends NamedObject { Object type; List<Boundary> rows=new ArrayList<>(); Region(String n,Object t,String... b){super(n);type=t;for(String x:b)rows.add(new Boundary(x));}
    Region getBoundaryManager(){return this;} List<Boundary> getObjects(){return rows;} Object getRegionType(){return type;} Region add(Boundary b){rows.add(b);return this;} }
HELPERS
  static Region main(String name,String... extra){List<String> b=new ArrayList<>(CAR_NAMES);b.addAll(Arrays.asList(extra));b.addAll(List.of("Ground","Sym Plane","Inlet"));return new Region(name,new FluidRegion(),b.toArray(new String[0]));}
  static void reject(List<Region> regions,String message){try{carParts(regions);throw new AssertionError("accepted "+message);}catch(IllegalStateException e){if(!e.getMessage().contains(message))throw new AssertionError(e);}}
  static List<String> names(List<NamedObject> parts){List<String> n=new ArrayList<>();for(NamedObject p:parts)n.add(p.getPresentationName());return n;}
  static Set<NamedObject> set(Collection<? extends NamedObject> parts){return new HashSet<>(parts);}
  // The teammate's radiator case (boundary lists from the sim, plus Sym Plane). Which shared names are interfaces is
  // decided by STAR at runtime, so two readings are exercised: shared and "X [X]" names as interfaces, or all as walls.
  static final String[] EXTERNAL={"Bodywork","Chassis","Cooling System.Fan.Rad to Fan (MIGHT BREAK THINGS)","Fan Downstream","Fan Shroud","Fan Shroud [Fan Shroud]","Far Wall","Flow Conditioning","Front Tires","Front Wing","Ground","Inlet","Nose Cone","Outlet","Percy","Radiator Downstream","Radiator Shroud","Radiator Shroud [Radiator Shroud]","Radiator Upstream","Rear Tires","Rear Wing","Sidepods","Sky","UC22 Powertrain","UC26 Suspention","Undertray","Wing Mounting","Sym Plane"};
  static final String[] RADIATOR={"Radiator Downstream","Radiator Shroud","Radiator Shroud [Radiator Shroud]","Radiator Upstream","Radiator to Fan"};
  static final String[] FAN={"Fan Downstream","Fan Interface to Radiator","Fan Shroud","Fan Shroud [Fan Shroud]"};
  static final Set<String> FACES=new TreeSet<>(Arrays.asList("Fan Downstream","Fan Shroud [Fan Shroud]","Radiator Downstream","Radiator Shroud [Radiator Shroud]","Radiator Upstream","Radiator to Fan","Fan Interface to Radiator"));
  static List<Region> radiatorCase(boolean asInterfaces){
    List<Region> regions=new ArrayList<>();String[][] lists={EXTERNAL,RADIATOR,FAN};String[] regionNames={"External Flow","Radiator","Fan"};
    for(int i=0;i<3;i++){Region r=new Region(regionNames[i],i==0?new FluidRegion():new PorousRegion());for(String n:lists[i])r.add(n.equals("Sym Plane")?new Boundary(n):asInterfaces&&FACES.contains(n)?face(n):wall(n));regions.add(r);}
    return regions;
  }
  public static void main(String[] args){
    // Classic single region: the only region and the same manager-ordered 13 car boundaries; nothing new recorded.
    Region only=main("Region 1");CarParts parts=carParts(List.of(only));
    if(parts.region!=only||parts.canonical.size()!=13||!parts.surfaces.equals(parts.canonical)||!parts.canonical.get(0).getPresentationName().equals("Bodywork")
       ||!names(parts.canonical).equals(new ArrayList<>(CAR_NAMES))||!parts.record().isEmpty()||!parts.jsonField().isEmpty())throw new AssertionError("single region");
    if(!fluidRegions(List.of(only)).equals(List.of(only))||!regionNames(List.of(only)).equals(List.of("Region 1")))throw new AssertionError("single section");
    // Classic saved-source rule: exactly the 13 boundaries, as the former inputs.equals(car).
    Set<NamedObject> canonical=set(parts.canonical);List<NamedObject> fewer=new ArrayList<>(parts.canonical);fewer.remove(0);List<NamedObject> more=new ArrayList<>(parts.canonical);more.add(only.rows.get(13));
    if(!savedCarInputs(set(parts.canonical),canonical,parts.surfaces)||savedCarInputs(set(fewer),canonical,parts.surfaces)||savedCarInputs(set(more),canonical,parts.surfaces))throw new AssertionError("classic saved source");
    // Multi-region: porous radiator and fan regions beside a main region of any name, in any order.
    Region radiator=new Region("Radiator",new PorousRegion(),"Radiator Inlet","Radiator Outlet"),fan=new Region("Fan",new PorousRegion(),"Fan Wall");
    Region solid=new Region("Radiator Tanks",new SolidRegion(),"Tank Wall"),air=main("Air").add(face("Radiator Interface"));
    parts=carParts(List.of(radiator,air,fan,solid));
    if(parts.region!=air||parts.canonical.size()!=13||parts.surfaces.size()!=13||!parts.record().isEmpty())throw new AssertionError("car region among several");
    if(!fluidRegions(List.of(radiator,air,fan,solid)).equals(List.of(radiator,air,fan)))throw new AssertionError("fluid section regions");
    if(!regionNames(fluidRegions(List.of(air,radiator,fan))).equals(List.of("Air","Radiator","Fan")))throw new AssertionError("names");
    try{fluidRegions(List.of(solid));throw new AssertionError("no fluid accepted");}catch(IllegalStateException expected){}
    Region split=main("Air");split.rows.removeIf(b->b.name.equals("Front Wing"));radiator.rows.add(new Boundary("Front Wing"));
    reject(List.of(split,radiator),"span 2 regions");radiator.rows.removeIf(b->b.name.equals("Front Wing"));
    radiator.rows.add(new Boundary("Bodywork"));reject(List.of(main("Air"),radiator),"Bodywork occurs more than once");radiator.rows.removeIf(b->b.name.equals("Bodywork"));
    // A canonical name on an interface (e.g. a porous-region contact) is not a car part.
    radiator.add(face("Bodywork"));if(carParts(List.of(main("Air"),radiator)).canonical.size()!=13)throw new AssertionError("interface counted as car");radiator.rows.removeIf(b->b.name.equals("Bodywork"));
    Region missing=main("Air");missing.rows.removeIf(b->b.name.equals("Percy"));reject(List.of(missing,radiator),"missing [Percy]");
    reject(List.of(radiator,fan),"Expected car boundaries missing [Bodywork, Chassis, Front Wing, Percy, Rear Wing, UC26 Suspention, Undertray]");
    // A missing non-core part is recorded, not refused.
    missing=main("Air");missing.rows.removeIf(b->b.name.equals("Nose Cone"));parts=carParts(List.of(missing));
    if(!parts.missing.equals(List.of("Nose Cone"))||parts.canonical.size()!=12||!parts.jsonField().equals(",\"car_parts\":{\"missing_car_boundary_names\":[\"Nose Cone\"]}"))throw new AssertionError("missing non-core: "+parts.jsonField());
    // Replacement part: Wing Mounting fills the Rear Wing Mounting slot, recorded with the STAR name; the classic name wins.
    Region renamed=main("Air");renamed.rows.removeIf(b->b.name.equals("Rear Wing Mounting"));Boundary wing=wall("Wing Mounting");renamed.add(wing);parts=carParts(List.of(renamed));
    if(!parts.canonical.contains(wing)||parts.canonical.size()!=13||!parts.missing.isEmpty()||!parts.extras.isEmpty()||!parts.renamed.equals(Map.of("Rear Wing Mounting","Wing Mounting")))throw new AssertionError("alias");
    parts=carParts(List.of(main("Air").add(wall("Wing Mounting"))));
    if(!parts.renamed.isEmpty()||!parts.extras.equals(List.of("Wing Mounting"))||parts.surfaces.size()!=14)throw new AssertionError("exact name wins");
    // Extra car walls are drawn with the car; interfaces, tunnel/ground names and non-walls are not.
    Region extra=main("Air").add(wall("Sidepods")).add(face("Radiator Shroud [Radiator Shroud]")).add(wall("Sky")).add(new Boundary("Mystery Patch"));
    parts=carParts(List.of(extra));
    if(!parts.extras.equals(List.of("Sidepods"))||parts.surfaces.size()!=14||!parts.unclassified.equals(List.of("Mystery Patch"))||parts.canonical.size()!=13)throw new AssertionError("extras");
    if(!savedCarInputs(set(parts.canonical),set(parts.canonical),parts.surfaces)||!savedCarInputs(set(parts.surfaces),set(parts.canonical),parts.surfaces)||savedCarInputs(set(more),set(parts.canonical),parts.surfaces))throw new AssertionError("saved source with extras");
    if(!parts.jsonField().equals(",\"car_parts\":{\"extra_car_boundary_names\":[\"Sidepods\"],\"unclassified_boundary_names\":[\"Mystery Patch\"]}"))throw new AssertionError(parts.jsonField());
    // Diagnostics for an unmatched saved source: the car parts it lacks and its inputs beyond the car, sorted and bounded.
    if(!carInputDiagnostics(set(parts.canonical),parts.canonical,parts.surfaces).isEmpty()||!carInputDiagnostics(set(parts.surfaces),parts.canonical,parts.surfaces).isEmpty())throw new AssertionError("matching source diagnosed");
    List<NamedObject> odd=new ArrayList<>(parts.canonical);odd.removeIf(b->b.getPresentationName().equals("Percy")||b.getPresentationName().equals("Bodywork"));odd.add(extra.rows.get(14));odd.add(extra.rows.get(13));
    String diagnosed=json(carInputDiagnostics(odd,parts.canonical,parts.surfaces));
    if(!diagnosed.equals("{\"lacks_car_boundary_names\":[\"Bodywork\",\"Percy\"],\"outside_car_boundary_names\":[\"Ground\",\"Sym Plane\"]}"))throw new AssertionError(diagnosed);
    List<NamedObject> many=new ArrayList<>();for(int i=44;i>=0;i--)many.add(new Boundary(String.format("P%02d",i)));
    Map<String,Object> bounded=carInputDiagnostics(many,parts.canonical,parts.surfaces);List<?> outside=(List<?>)bounded.get("outside_car_boundary_names");
    if(outside.size()!=CAR_DIAGNOSTIC_NAMES+1||!outside.get(0).equals("P00")||!outside.get(CAR_DIAGNOSTIC_NAMES-1).equals("P39")||!outside.get(CAR_DIAGNOSTIC_NAMES).equals("... 5 more")||((List<?>)bounded.get("lacks_car_boundary_names")).size()!=13)throw new AssertionError("bounded diagnostics "+bounded);
    // The radiator case, both readings: car region External Flow, every car part resolved, extras drawn and listed.
    for(boolean asInterfaces:new boolean[]{true,false}){
      List<Region> rad=radiatorCase(asInterfaces);parts=carParts(rad);
      Set<String> extras=new TreeSet<>(List.of("Cooling System.Fan.Rad to Fan (MIGHT BREAK THINGS)","Fan Shroud","Radiator Shroud","Sidepods"));
      if(!asInterfaces)extras.addAll(List.of("Fan Downstream","Fan Shroud [Fan Shroud]","Radiator Downstream","Radiator Shroud [Radiator Shroud]","Radiator Upstream"));
      if(parts.region!=rad.get(0)||parts.canonical.size()!=13||!parts.missing.isEmpty()||!new TreeSet<>(parts.extras).equals(extras)||!parts.unclassified.isEmpty()
         ||parts.surfaces.size()!=13+extras.size()||!parts.renamed.equals(Map.of("Rear Wing Mounting","Wing Mounting")))throw new AssertionError("radiator case "+asInterfaces+": "+parts.extras);
      System.out.println("RADIATOR_CAR_PARTS="+parts.jsonField().substring(1));
    }
  }
}
""".replace("HELPERS", helpers)
        path = self.root / "RegionContract.java"; path.write_text(harness)
        result = subprocess.run(["javac", str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run(["java", "-cp", str(self.root), "RegionContract"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        records = [json.loads("{" + line.split("=", 1)[1] + "}")["car_parts"] for line in result.stdout.splitlines() if line.startswith("RADIATOR_CAR_PARTS=")]
        self.assertEqual(len(records), 2)
        for record in records:
            self.assertEqual(record["renamed_car_boundaries"], {"Rear Wing Mounting": "Wing Mounting"})
            self.assertEqual(record["extra_car_boundary_names"], sorted(record["extra_car_boundary_names"]))
            self.assertNotIn("missing_car_boundary_names", record)
        self.assertEqual(records[0]["extra_car_boundary_names"], ["Cooling System.Fan.Rad to Fan (MIGHT BREAK THINGS)", "Fan Shroud", "Radiator Shroud", "Sidepods"])
        # The sweeps, both stills families and the radiator still resolve the car parts once each; no region name is assumed.
        self.assertNotIn('"Region 1"', java)
        self.assertEqual(java.count("CarParts parts=carParts(regions);"), 4)
        self.assertEqual(java.count("config.putAll(parts.record());"), 3)
        self.assertIn('\\"car_boundary_count\\":13"+parts.jsonField()+",', java)
        self.assertIn("bottomMirror(sim,scene,carRegion,shownCar)", java)
        # Diagnostics go into saved-scene-metadata.txt only when no saved source matched, before it is written.
        diagnose = "for(Map.Entry<Map<String,Object>,Set<NamedObject>> e:rowInputs.entrySet())e.getKey().putAll(carInputDiagnostics(e.getValue(),carSet,car));"
        bottom = java[java.index("  private void exportBottom("):java.index("  private void exportStills(")]
        stills = java[java.index("  private void exportStills("):]
        self.assertEqual(bottom.count("if(candidates.isEmpty())" + diagnose), 1)
        self.assertEqual(stills.count("if(candidates.isEmpty()&&!velocityOnly)" + diagnose), 1)
        for body in (bottom, stills):
            self.assertLess(body.index("rowInputs.put(row,inputs);"), body.index(diagnose))
            self.assertLess(body.index(diagnose), body.index('Files.writeString(out.resolve("saved-scene-metadata.txt")'))

    def test_source_bytes_hash_and_regular_file_guard(self):
        destination=self.root/"package";builder.prepare(SOURCE,"pressure-x",destination)
        guard=load_module(destination/"source_guard.py")
        original=self.root/"source.sim";original.write_bytes(b"synthetic sim only")
        with patch.object(guard,"SIZE",original.stat().st_size),patch.object(guard,"SHA",digest(original)):
            identity=guard.identity(original)
            self.assertEqual(identity["source_job"],SOURCE["job_id"])
            self.assertEqual(identity["source_path"],SOURCE["path"])
            self.assertEqual(identity["iteration"],SOURCE["iteration"])
            self.assertEqual(identity["cells"],SOURCE["cells"])
            original.write_bytes(b"synthetic sim onlz")
            with self.assertRaisesRegex(SystemExit,"SHA-256"):guard.identity(original)
        with self.assertRaisesRegex(SystemExit,"size mismatch"):guard.identity(original)
        with self.assertRaisesRegex(SystemExit,"regular"):guard.identity(self.root)


class ResourceGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix="synthetic-field-resources-")
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.package=self.root/"package"
        builder.prepare(SOURCE,"pressure-x",self.package)
        resources=load_module(self.package/"resource_usage.py");self.resources=resources
        with patch.dict(sys.modules,{"resource_usage":resources}):
            self.runner=load_module(self.package/"run_render.py")

    def test_required_telemetry_rejects_missing_invalid_and_bool_memory(self):
        valid=dict(available=True,current_bytes=1,sampled_peak_bytes=1,kernel_peak_bytes=None,working_bytes=1,sampled_peak_working_bytes=1)
        self.assertTrue(self.runner.telemetry_available(valid))
        for sample in ({},dict(valid,available=False),dict(valid,current_bytes=None),dict(valid,current_bytes=True),
                       dict(valid,sampled_peak_bytes=None),dict(valid,current_bytes=-1),dict(valid,sampled_peak_bytes=0),
                       dict(valid,working_bytes=None),dict(valid,working_bytes=True),dict(valid,working_bytes=-1),dict(valid,working_bytes=2),
                       dict(valid,sampled_peak_working_bytes=None),dict(valid,sampled_peak_working_bytes=0)):
            self.assertFalse(self.runner.telemetry_available(sample),sample)
        limit=650*1024**3
        self.assertFalse(self.runner.memory_exceeded(dict(valid,working_bytes=limit-1,sampled_peak_working_bytes=limit-1)))
        self.assertTrue(self.runner.memory_exceeded(dict(valid,working_bytes=limit,sampled_peak_working_bytes=limit)))
        self.assertTrue(self.runner.memory_exceeded(dict(valid,sampled_peak_working_bytes=limit)))
        # The cgroup total and kernel peak include the reclaimable cached copy of the staged .sim: never the guard.
        self.assertFalse(self.runner.memory_exceeded(dict(valid,current_bytes=limit,sampled_peak_bytes=limit,kernel_peak_bytes=limit)))

    def test_sampler_reports_non_file_memory_from_memory_stat(self):
        cgroup=self.root/"cgroup";cgroup.mkdir();output=self.root/"out";(output/"monitoring").mkdir(parents=True)
        sampler=self.resources.ResourceUsage(output)
        sampler.directory,sampler.current_name,sampler.peak_name=cgroup,"memory.current","memory.peak"
        gib=1024**3
        (cgroup/"memory.current").write_text(str(160*gib));(cgroup/"memory.peak").write_text(str(160*gib))
        (cgroup/"memory.stat").write_text("anon %d\nfile %d\nactive_file %d\ninactive_file %d\nshmem 0\n"%(90*gib,70*gib,30*gib,40*gib))
        sample=sampler.sample()
        self.assertEqual((sample["current_bytes"],sample["working_bytes"],sample["sampled_peak_working_bytes"]),(160*gib,90*gib,90*gib))
        self.assertTrue(self.runner.telemetry_available(sample))
        (cgroup/"memory.current").write_text(str(150*gib))
        (cgroup/"memory.stat").write_text("active_file %d\ninactive_file %d\n"%(50*gib,30*gib))
        sample=sampler.sample()
        self.assertEqual((sample["working_bytes"],sample["sampled_peak_working_bytes"],sample["sampled_peak_bytes"]),(70*gib,90*gib,160*gib))
        # cgroup v1 names the hierarchical totals; a missing or invalid field leaves the sample unavailable (fail closed).
        sampler.file_keys=("total_active_file","total_inactive_file")
        self.assertFalse(sampler.sample()["available"])
        (cgroup/"memory.stat").write_text("total_active_file 1\ntotal_inactive_file x\n")
        self.assertFalse(sampler.sample()["available"])
        (cgroup/"memory.stat").write_text("total_active_file %d\ntotal_inactive_file %d\n"%(gib,gib))
        self.assertEqual(sampler.sample()["working_bytes"],148*gib)

    def test_unavailable_initial_telemetry_never_starts_child(self):
        env=dict(AERO_RENDER_OUTPUT=str(self.root),LM_PROJECT="synthetic-license",CDLMD_LICENSE_FILE="synthetic-address")
        with patch.dict(os.environ,env),patch.object(self.runner,"ResourceUsage") as sampler,patch.object(self.runner.subprocess,"Popen") as child:
            sampler.return_value.sample.return_value=dict(available=False)
            with self.assertRaisesRegex(SystemExit,"telemetry unavailable"):self.runner.run(["never-execute"])
            child.assert_not_called()
        record=json.loads((self.root/"monitoring/resource-guard.json").read_text())
        self.assertFalse(record["available"]);self.assertEqual(record["status"],"unavailable")

    @unittest.skipUnless(os.name=="posix", "Local process group proof requires POSIX/WSL")
    def test_telemetry_loss_and_limit_abort_harmless_child(self):
        for failed in ('dict(available=False)', 'dict(available=True,current_bytes=650*1024**3,sampled_peak_bytes=650*1024**3,working_bytes=650*1024**3,sampled_peak_working_bytes=650*1024**3)'):
            output=self.root/("lost" if "False" in failed else "limit");output.mkdir()
            env=dict(os.environ,AERO_RENDER_OUTPUT=str(output),LM_PROJECT="synthetic-license",CDLMD_LICENSE_FILE="synthetic-address")
            script=('import sys,run_render as r; '
                'S=type("Sampler",(),{"sample":lambda self: '+failed+' if getattr(self,"done",False) else (setattr(self,"done",True) or dict(available=True,current_bytes=1,sampled_peak_bytes=1,working_bytes=1,sampled_peak_working_bytes=1))}); '
                'r.ResourceUsage=lambda output:S(); r.SAMPLE_SECONDS=.01; '
                'raise SystemExit(r.run([sys.executable,"-c","import os,time; print(os.getpid(),flush=True); time.sleep(30)"]))')
            result=subprocess.run([sys.executable,"-c",script],cwd=self.package,env=env,capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,137,result.stdout+result.stderr)
            child=int(result.stdout.strip())
            with self.assertRaises(ProcessLookupError):os.kill(child,0)


if __name__=="__main__":unittest.main()
