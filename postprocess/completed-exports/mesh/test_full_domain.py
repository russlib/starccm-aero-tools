"""Mesh X sweep of a full-domain source: offline checks of the macro's domain rule, framing and the validator.

No STAR, scheduler or network use. The domain rule is the field pipeline's, copied byte for byte; these tests pin the copy.
"""
import csv
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import builder
from test_builder import load, source

MESH_JAVA = (builder.TEMPLATES / "ExportMeshGallerySweep.java").read_text(encoding="utf-8")
FIELD_ROOT = Path(__file__).resolve().parent.parent / "field"
FIELD_JAVA = (FIELD_ROOT / "templates" / "ExportResultSweep4K.java").read_text(encoding="utf-8")
JDK = shutil.which("javac") and shutil.which("java")
ASPECT = 3840 / 2160
# UC27-like car bounds (m): the whole car of a full-domain sim; its sweep crop pads y by 0.15 and z by -0.10/+0.20.
FULL_CAR_Y, FULL_CAR_Z = (-0.718, 0.718), (0.0, 1.2)


def between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def field_domain_block():
    return (between(FIELD_JAVA, "  static final double DOMAIN_Y0_TOLERANCE_M", "  static String dataDomain(")
            + between(FIELD_JAVA, "  static List<Region> fluidRegions(", "  static List<String> regionNames(")
            + between(FIELD_JAVA, "  private static Map<String,Object> simulatedDomain(", "  // The fluid volume's attitude (ATTITUDE_PARAMETERS)"))


def mesh_domain_block():
    return between(MESH_JAVA, "  // Begin shared domain rule\n", "  // End shared domain rule\n")[len("  // Begin shared domain rule\n"):]


def helper_line(java, prefix):
    return next(line for line in java.splitlines() if line.startswith(prefix)) + "\n"


def run_java(root, sources):
    for name, text in sources.items():
        (root / f"{name}.java").write_text(text, encoding="utf-8")
    result = subprocess.run(["javac", "-d", str(root)] + [str(root / f"{n}.java") for n in sources], capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(result.stderr)
    out = {}
    for name in sources:
        run = subprocess.run(["java", "-cp", str(root), name], capture_output=True, text=True)
        if run.returncode:
            raise AssertionError(run.stderr)
        out[name] = run.stdout
    return out


DOMAIN_HARNESS = r"""
import java.util.*;
public class CLASS {
  static Set<String> failing=new HashSet<>();
  static void maybeFail(String what){if(failing.contains(what))throw new IllegalStateException("injected "+what);}
  static class NamedObject { String name; NamedObject(String n){name=n;} String getPresentationName(){return name;} }
  static class SymmetryBoundary {} static class WallBoundary {} static class FluidRegion {} static class PorousRegion {} static class SolidRegion {}
  static class Boundary extends NamedObject { boolean symmetry;double[] y; Boundary(String n,boolean s,double[] y){super(n);symmetry=s;this.y=y;}
    Object getBoundaryType(){maybeFail("type");return symmetry?new SymmetryBoundary():new WallBoundary();} }
  static class Region extends NamedObject { List<Boundary> rows=new ArrayList<>();double[] y;Object type; Region(String n,Object t,double[] y){super(n);type=t;this.y=y;}
    Region getBoundaryManager(){return this;} List<Boundary> getObjects(){return rows;} Object getRegionType(){return type;} }
  static class Bounds3D { double[] y; Bounds3D(double[] y){this.y=y;} boolean verifyInitialized(){return y!=null;}
    double getLower(int a){return y[0];} double getUpper(int a){return y[1];} }
  static class Scene { Bounds3D computeBoundsForParts(List<NamedObject> parts){
    double low=Double.POSITIVE_INFINITY,high=Double.NEGATIVE_INFINITY;
    for(NamedObject part:parts){double[] y;if(part instanceof Region r){maybeFail("fluid");y=r.y;}else{maybeFail("symmetry");y=((Boundary)part).y;}if(y==null)return new Bounds3D(null);low=Math.min(low,y[0]);high=Math.max(high,y[1]);}
    return new Bounds3D(new double[]{low,high});} }
HELPERS
  static void run(String label,List<Region> regions,double[] car){
    Map<String,Object> d=simulatedDomain(new Scene(),fluidRegions(regions),new Bounds3D(car));
    System.out.println(label+" "+d.get("kind")+" | "+domainLogLine(d));
  }
  static Region region(String name,Object type,double[] y,Object... rows){Region r=new Region(name,type,y);for(int i=0;i<rows.length;i+=3)r.rows.add(new Boundary((String)rows[i],(Boolean)rows[i+1],(double[])rows[i+2]));return r;}
  public static void main(String[] args){
    double[] halfCar={-.718,0},fullCar={-.718,.718};
    Region half=region("Region 1",new FluidRegion(),new double[]{-10,0},"Sym Plane",true,new double[]{0,0},"Ground",false,null);
    // Job 6012719's layout: External Flow keeps the car and the old y=0 boundary as an ordinary slip wall, beside the porous
    // Radiator and Fan regions; the tunnel is rotated, so its side walls (symmetry type here) sit well off y=0.
    Region flow=region("External Flow",new FluidRegion(),new double[]{-11.2,9.8},"Former Sym Plane",false,new double[]{-11.2,9.8},"Far Wall",true,new double[]{-11.2,-8.1},"Sky",true,new double[]{-11.2,9.8});
    Region radiator=region("Radiator",new PorousRegion(),new double[]{-.5,-.3}),fan=region("Fan",new PorousRegion(),new double[]{-.5,-.3});
    Region solid=region("Heat Sink",new SolidRegion(),new double[]{-40,40});
    run("half",List.of(half),halfCar);
    run("full",List.of(flow,radiator,fan),fullCar);
    run("full-with-solid",List.of(flow,radiator,fan,solid),fullCar);
    run("half-car-6mm",List.of(region("Region 1",new FluidRegion(),new double[]{-10,.006})),new double[]{-.718,.006});
    run("contradictory",List.of(region("Air",new FluidRegion(),new double[]{-10,10},"Sym Plane",true,new double[]{0,0})),fullCar);
    run("unknown-extent",List.of(region("Air",new FluidRegion(),new double[]{-10,10},"Side",true,null)),fullCar);
    run("no-fluid-beyond",List.of(region("Air",new FluidRegion(),new double[]{-.72,10})),fullCar);
    run("car-5cm",List.of(region("Air",new FluidRegion(),new double[]{-10,10})),new double[]{-.05,.718});
    for(String what:new String[]{"symmetry","type","fluid"}){failing.clear();failing.add(what);run("full-fails-"+what,List.of(flow,radiator,fan),fullCar);}
    failing.clear();
    try{fluidRegions(List.of(solid));System.out.println("no-fluid accepted");}catch(IllegalStateException e){System.out.println("no-fluid "+e.getMessage());}
  }
}
"""


@unittest.skipUnless(JDK, "JDK not installed")
class MeshFullDomainMacroTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic-mesh-full-domain-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def validator(self):
        package = self.root / "validator-package"
        if not package.exists():
            builder.prepare(source(), "mesh-x", package)
        for name in ("source_guard", "validate_output"):
            prior = sys.modules.get(name)
            self.addCleanup(lambda n=name, old=prior: sys.modules.pop(n, None) if old is None else sys.modules.__setitem__(n, old))
        load("source_guard", package / "source_guard.py")
        return load("validate_output", package / "validate_output.py")

    def domain_harness(self, name, java, block):
        helpers = block + helper_line(java, "  private static Map<String,Object> map(") + between(java, "  private static String json(", "\n  private ")
        return DOMAIN_HARNESS.replace("CLASS", name).replace("HELPERS", helpers + "\n")

    def test_domain_rule_is_the_field_pipelines_byte_for_byte(self):
        self.assertEqual(mesh_domain_block(), field_domain_block())
        self.assertEqual(MESH_JAVA.count("  // Begin shared domain rule\n"), 1)
        # The labels' wording comes from the same constants.
        half = re.search(r'HALF_DOMAIN="([^"]+)",FULL_DOMAIN="([^"]+)"', FIELD_JAVA)
        self.assertIn('String dataDomain(){return fullDomain?"%s":"%s";}' % (half.group(2), half.group(1)), MESH_JAVA)

    def test_both_pipelines_decide_alike_on_every_case(self):
        sources = {"FieldDomain": self.domain_harness("FieldDomain", FIELD_JAVA, field_domain_block()),
                   "MeshDomain": self.domain_harness("MeshDomain", MESH_JAVA, mesh_domain_block())}
        out = run_java(self.root, sources)
        self.assertEqual(out["FieldDomain"], out["MeshDomain"])
        result = {line.split(" ", 1)[0]: line.split(" ", 2)[1:] for line in out["MeshDomain"].splitlines()}
        kinds = {label: value[0] for label, value in result.items()}
        self.assertEqual(kinds, {"half": "half", "full": "full", "full-with-solid": "full", "half-car-6mm": "half",
                                 "contradictory": "half", "unknown-extent": "half", "no-fluid-beyond": "half", "car-5cm": "half",
                                 "full-fails-symmetry": "half", "full-fails-type": "half", "full-fails-fluid": "half",
                                 "no-fluid": "No"})
        # Former Sym Plane is a wall, not a symmetry boundary; the off-plane tunnel walls do not count either.
        self.assertIn("symmetry_on_y0=0 symmetry_unknown=0 reason=all full-domain conditions hold", result["full"][1])
        self.assertIn("fluid_y=[-11.2, 9.8]", result["full"][1])

    def layout(self, crops):
        helpers = (between(MESH_JAVA, "  static final double SWEEP_MARGIN=", "  public void execute()")
                   + helper_line(MESH_JAVA, "  private static Map<String,Object> map(") + between(MESH_JAVA, "  private static String json(", "\n  private "))
        lines = []
        for crop in crops:
            jcrop = "new double[]{%s}" % ",".join(repr(float(v)) for v in crop)
            lines.append('    {Map<String,Object> L=sweepFullLayout(%r,%r);double[] s=(double[])L.get("section_x0_x1_y0_y1");double scale=(Double)L.get("parallel_scale_m");'
                         'double cy=(%r+%r)/2,cz=(%r+%r)/2,fy=cy-((s[0]+s[1])/2-.5)*2*scale*WIDTH/(double)HEIGHT,fz=cz-((s[2]+s[3])/2-.5)*2*scale;'
                         'System.out.println(json(L));System.out.println(json(sweepSceneFrame(%s,fy,fz,scale)));System.out.println(String.valueOf(sweepFullLayoutProblem(sweepSceneFrame(%s,fy,fz,scale))));}'
                         % (crop[1] - crop[0], crop[3] - crop[2], crop[0], crop[1], crop[2], crop[3], jcrop, jcrop))
        harness = ("import java.util.*;\npublic class MeshLayout {\n  static final int WIDTH=3840,HEIGHT=2160;\n" + helpers
                   + "\n  public static void main(String[] args){\n" + "\n".join(lines)
                   + '\n    System.out.println(String.valueOf(sweepFullLayoutProblem(new double[]{.3,.8,.1,.9})));'
                   + '\n    System.out.println(String.valueOf(sweepFullLayoutProblem(new double[]{.2,.8,.05,.9})));\n  }\n}\n')
        out = run_java(self.root, {"MeshLayout": harness})["MeshLayout"].splitlines()
        return [(json.loads(out[3 * k]), json.loads(out[3 * k + 1]), out[3 * k + 2]) for k in range(len(crops))], out[-2:]

    @staticmethod
    def crop(car_y, car_z):
        return [car_y[0] - .15, car_y[1] + .15, car_z[0] - .10, car_z[1] + .20]

    def test_full_domain_section_is_centred_and_as_large_as_fits(self):
        reserved = list(self.validator().FULL_LAYOUT["reserved_x0_x1_y0_y1"].values())
        overlaps = lambda a, b: a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]
        crops = [self.crop(FULL_CAR_Y, FULL_CAR_Z), self.crop(FULL_CAR_Y, (0.0, 2.6)), self.crop((-1.4, 1.4), FULL_CAR_Z), self.crop((-0.75, 0.70), (0.0, 1.25))]
        results, problems = self.layout(crops)
        for crop, (layout, frame, problem) in zip(crops, results):
            with self.subTest(crop=crop):
                section = layout["section_x0_x1_y0_y1"]
                self.assertEqual(problem, "null")
                for a, b in zip(frame, section):
                    self.assertAlmostEqual(a, b, places=9)        # the camera reproduces the planned section
                self.assertAlmostEqual((section[0] + section[1]) / 2, 0.5, places=12)   # whole car width centred
                self.assertAlmostEqual((section[1] - section[0]) / (section[3] - section[2]), (crop[1] - crop[0]) / (crop[3] - crop[2]) / ASPECT, places=9)
                self.assertTrue(0.02 - 1e-9 <= section[0] and section[1] <= 0.98 + 1e-9 and 0.02 - 1e-9 <= section[2] and section[3] <= 0.98 + 1e-9)
                self.assertFalse(any(overlaps(section, box) for box in reserved))
                # Independent brute force: no taller centred section of this aspect ratio is legal anywhere in the frame.
                ratio = (section[1] - section[0]) / (section[3] - section[2])
                boxes = [[b[0] - .02, b[1] + .02, b[2] - .02, b[3] + .02] for b in reserved]
                best = 0.0
                for j in range(201):
                    y0, low, high = j / 200, 0.0, 1.0
                    for _ in range(30):
                        h = (low + high) / 2
                        r = [.5 - h * ratio / 2, .5 + h * ratio / 2, y0, y0 + h]
                        legal = r[0] >= .02 - 1e-12 and r[1] <= .98 + 1e-12 and r[2] >= .02 - 1e-12 and r[3] <= .98 + 1e-12 and not any(overlaps(r, b) for b in boxes)
                        low, high = (h, high) if legal else (low, h)
                    best = max(best, low)
                self.assertLessEqual(best, section[3] - section[2] + 1e-6)
        # UC27 full domain: the section runs y 0.10-0.91 (below the watermark, above the caption), x centred 0.236-0.764,
        # taller than the half car's historical 0.78 of the frame height, so mesh lines are drawn at least as large.
        uc27 = results[0][0]["section_x0_x1_y0_y1"]
        self.assertEqual([round(v, 4) for v in uc27], [0.2363, 0.7637, 0.1, 0.91])
        self.assertGreater(uc27[3] - uc27[2], 0.78)
        self.assertTrue(problems[0].startswith("Mesh section is not centred"), problems[0])
        self.assertTrue(problems[1].startswith("Mesh section overlaps a reserved area"), problems[1])

    def test_mesh_caption_fits_its_reserved_area(self):
        chars = float(re.search(r"MESH_CAPTION_CHARS=([0-9.]+);", MESH_JAVA).group(1))
        box = [float(v) for v in re.search(r"MESH_CAPTION_BOX=\{([0-9.,]+)\}", MESH_JAVA).group(1).split(",")]
        lines = ["X = -10.123456 m | Volume Mesh | job 123456789012345678",
                 "New linear physical-extent sweep | iteration 0, uninitialized | actual full domain",
                 "New linear physical-extent sweep | iteration 0, uninitialized | actual half-domain"]
        self.assertTrue(all(len(line) <= chars for line in lines))
        self.assertLessEqual(0.02 + chars * 0.006, box[1] + 1e-9)
        self.assertIn('"X = %.6f m | Volume Mesh | job @@SOURCE_JOB@@\\nNew linear physical-extent sweep | iteration 0, uninitialized | %s",x,parts.fullDomain?"actual full domain":"actual half-domain"', MESH_JAVA)

    def test_layout_constants_mirror_the_field_and_the_validator(self):
        number = lambda java, name: float(re.search(r"\b%s=([0-9.]+)[,;]" % name, java).group(1))
        boxes = lambda java, names: {key: [float(v) for v in re.search(r"%s=\{([0-9.,]+)\}" % name, java).group(1).split(",")] for key, name in names}
        mesh = boxes(MESH_JAVA, (("axis_triad", "SWEEP_TRIAD_BOX"), ("caption", "MESH_CAPTION_BOX"), ("watermark", "SWEEP_WATERMARK_BOX")))
        field = boxes(FIELD_JAVA, (("axis_triad", "SWEEP_TRIAD_BOX"), ("watermark", "SWEEP_WATERMARK_BOX")))
        self.assertEqual({k: mesh[k] for k in field}, field)
        self.assertEqual(number(MESH_JAVA, "SWEEP_MARGIN"), number(FIELD_JAVA, "SWEEP_MARGIN"))
        validator = self.validator()
        self.assertEqual(mesh, validator.FULL_LAYOUT["reserved_x0_x1_y0_y1"])
        self.assertEqual(validator.FULL_LAYOUT["frame_margin"], number(MESH_JAVA, "SWEEP_MARGIN"))
        self.assertEqual(validator.DOMAIN_TOLERANCE_M, number(MESH_JAVA, "DOMAIN_Y0_TOLERANCE_M"))
        self.assertEqual(validator.DOMAIN_CAR_SIDE_M, number(MESH_JAVA, "DOMAIN_FULL_CAR_SIDE_M"))
        half = re.search(r'HALF_DOMAIN="([^"]+)",FULL_DOMAIN="([^"]+)"', MESH_JAVA)
        self.assertEqual((validator.HALF_DOMAIN, validator.FULL_DOMAIN), half.groups())
        self.assertIn("ymin=car.getLower(1)-.15;ymax=car.getUpper(1)+.15;", MESH_JAVA)
        self.assertEqual(validator.CROP_PAD_Y_M, 0.15)

    def test_export_decides_the_domain_before_any_output_and_keeps_the_half_car_camera(self):
        export = MESH_JAVA[MESH_JAVA.index("  private void export()"):]
        decide = export.index("Map<String,Object> domain=simulatedDomain(gallery,fluidRegions(regions),car);sim.println(domainLogLine(domain));")
        self.assertLess(export.index("Bounds3D car=bounds(gallery,parts.surfaces());"), decide)
        for later in ("context=contextBoundaries(parts);", "Files.write(out.resolve(\"render-config.json\")", "printAndWait("):
            self.assertLess(decide, export.index(later), later)
        # The half-car checks and camera are unchanged; only a full domain takes the layout's scale and focal point.
        self.assertIn('else if(size[0]<1||size[0]>15||size[1]<.1||size[1]>5||size[2]<.1||size[2]>5||car.getUpper(1)>1e-5||car.getLower(1)>=-.1)throw new IllegalStateException("Unexpected physical half-car bounds");', export)
        self.assertIn("scale=.5*Math.max((zmax-zmin)/.78,(ymax-ymin)/(WIDTH/(double)HEIGHT*.86));", export)
        self.assertIn("double focalY=cy,focalZ=cz-scale*.10;", export)
        self.assertIn("v.setInput(new DoubleVector(new double[]{cx,focalY,focalZ}),new DoubleVector(new double[]{cx+size[0]*2,focalY,focalZ}),new DoubleVector(new double[]{0,0,1}),scale,1,30.0);", export)
        full = export.index("if(parts.fullDomain){\n      fullLayout=sweepFullLayout(ymax-ymin,zmax-zmin);")
        self.assertLess(full, export.index("CurrentView v=slice.getCurrentView();"))
        check = export.index("if(problem!=null)throw new IllegalStateException(problem);")
        self.assertLess(check, export.index('Files.write(out.resolve("render-config.json")'))
        # A full domain appends its records after the historical sweep fields; a half car's config is the same map as before.
        self.assertIn('if(parts.fullDomain){sweep.put("simulated_domain",domain);sweep.put("full_domain_layout",fullLayout);}', export)
        self.assertIn('"data_domain",parts.dataDomain(),"plane_regions",regionNames);', export)
        self.assertNotIn('"actual simulated half-domain"', export.replace('"data_domain","actual simulated half-domain","mesh_edges"', ""))
        # The context view refuses a full domain through the recorded failure path, so the seven component views still publish.
        context = MESH_JAVA[MESH_JAVA.index("  private Map<String,Boundary> contextBoundaries(CarParts parts){"):]
        self.assertTrue(context.split("\n", 2)[1].startswith('    if(parts.fullDomain)throw new IllegalStateException("full-car-context validation: full-domain source;'))
        self.assertNotIn("Full-domain source:", MESH_JAVA)
        # Mesh X stays on request only: no new target and no automatic media change here.
        self.assertEqual(builder.TARGETS, ("mesh-x",))


class MeshFullDomainValidatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        package = self.root / "package"
        builder.prepare(source(), "mesh-x", package)
        for name in ("source_guard", "validate_output"):
            prior = sys.modules.get(name)
            self.addCleanup(lambda n=name, old=prior: sys.modules.pop(n, None) if old is None else sys.modules.__setitem__(n, old))
        self.guard = load("source_guard", package / "source_guard.py")
        self.validator = load("validate_output", package / "validate_output.py")

    def png(self, width, height):
        v = self.validator
        pixels = (b"\0" + b"\x55" * (width * 3)) * height
        return (v.SIGNATURE + v.png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                + v.png_chunk(b"IDAT", v.zlib.compress(pixels)) + v.png_chunk(b"IEND", b""))

    @staticmethod
    def full_sweep():
        """The sweep record the macro writes for the UC27-like full domain (layout as test_full_domain_section_... pins)."""
        car_y, crop = list(FULL_CAR_Y), [FULL_CAR_Y[0] - .15, FULL_CAR_Y[1] + .15, FULL_CAR_Z[0] - .10, FULL_CAR_Z[1] + .20]
        height = 0.81
        ratio = (crop[1] - crop[0]) / ((crop[3] - crop[2]) * ASPECT)
        section = [.5 - height * ratio / 2, .5 + height * ratio / 2, 0.10, 0.91]
        scale = (crop[3] - crop[2]) / (2 * height)
        cy, cz = (crop[0] + crop[1]) / 2, (crop[2] + crop[3]) / 2
        focal = [1.3, cy, cz - ((section[2] + section[3]) / 2 - .5) * 2 * scale]
        evidence = dict(kind="full", reason="all full-domain conditions hold", rule="r", tolerance_m=0.005, car_side_m=0.1,
                        car_y_m=car_y, fluid_y_m=[-11.2, 9.8], y0_symmetry_boundaries=0, unknown_symmetry_boundaries=0,
                        symmetry_boundaries=[dict(region="External Flow", boundary="Sky", y_m=[-11.2, 9.8], on_y0=False)])
        layout = dict(band_y0_y1=[0.10, 0.91], section_x0_x1_y0_y1=section, parallel_scale_m=scale, frame_margin=0.02,
                      reserved_x0_x1_y0_y1={"axis_triad": [0, 0.13, 0, 0.24], "caption": [0, 0.53, 0, 0.08], "watermark": [0, 0.245, 0.93, 1]},
                      rule="whole car width centred")
        return dict(frames=450, width=3840, height=2160, preview_indices=[0, 112, 225, 337, 449], screen_right="+Y", screen_up="+Z",
                    projection="parallel", mirrored=False, body_visible=False, idealizations=False, direction="upper-X to lower-X",
                    x_start_m=3, x_end_m=0, crop_yz_m=crop, camera_focal_m=focal, parallel_scale_m=scale,
                    data_domain="actual simulated full domain", plane_regions=["External Flow", "Radiator", "Fan"],
                    simulated_domain=evidence, full_domain_layout=layout)

    def write_output(self, name, sweep, context_failed=True, row_domain=None):
        v, guard = self.validator, self.guard
        output = self.root / name
        (output / "gallery").mkdir(parents=True)
        (output / "frames").mkdir()
        volume = dict(name="Volume Mesh", **{"class": "star.common.FvRepresentation"})
        regions = sweep["plane_regions"]
        saved = dict(source_sha256=guard.SHA, representation=volume,
                     representation_resolution=dict(status="resolved", resolved_to_volume_mesh=True, resolved=volume, chain=[volume]),
                     plane=dict(region_volume_input_verified=True, input_parts=[dict(name=n, **{"class": "star.common.Region"}) for n in regions]))
        (output / "saved-plane-metadata.json").write_text(json.dumps(saved))
        (output / "executed-package.sha256").write_bytes(b"fixture package")
        runtime_hash = v.digest(b"fixture package")
        gallery = [dict(id=id, boundary=id, width=1920, height=1080, region=regions[0], representation="Volume Mesh",
                        mirrored=False, idealizations=False, camera=dict(view_up=[0, 0, 1], projection="parallel")) for id in v.IDS]
        if context_failed:
            gallery[-1] = dict(id="full-car-context", status="failed", selected_boundary_names=[],
                               validation_error="java.lang.IllegalStateException: full-car-context validation: full-domain source; the full-car context view is drawn only for a half car on the y=0 Sym Plane")
        else:
            gallery[-1].update(selected_boundary_names=sorted(v.CONTEXT), excluded_boundary_names=[], data_domain="actual simulated half-domain",
                               mesh_edges=True, symmetry_surface=False, symmetry_y_bounds_m=[0, 0])
        config = dict(source_job=guard.JOB, source_path=str(guard.SOURCE), source_sha256=guard.SHA, source_bytes=guard.SIZE,
                      cells=guard.CELLS, iteration=0, initialized=False, sweep_id="mesh-x", macro_sha256="b" * 64,
                      runtime_package_sha256=runtime_hash, saved_plane_metadata_sha256=v.digest((output / "saved-plane-metadata.json").read_bytes()),
                      gallery_contract=2, gallery=gallery, sweep=sweep)
        (output / "render-config.json").write_text(json.dumps(config))
        fingerprint = v.digest((output / "render-config.json").read_bytes())
        (output / "render-config.sha256").write_text(fingerprint)
        ids = v.LEGACY_IDS if context_failed else v.IDS
        (output / "preview-complete").write_text(f"{len(ids)} gallery images; 5 mesh frames; unchanged iteration/initialization/cells; config {fingerprint}")
        frame_png, gallery_png = self.png(3840, 2160), self.png(1920, 1080)
        with (output / "frame-metadata.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["frame", "x_m", "job", "iteration", "initialized", "representation", "domain"])
            for index in v.PREVIEW:
                writer.writerow([index, 3 - 3 * index / 449, guard.JOB, 0, "false", "Volume Mesh", row_domain or sweep["data_domain"]])
                (output / "frames" / f"frame-{index:04d}.png").write_bytes(frame_png)
        for id in ids:
            (output / "gallery" / f"{id}.png").write_bytes(gallery_png)
        return output, runtime_hash

    def validate(self, output, runtime_hash):
        with patch.dict("os.environ", AERO_MACRO_SHA256="b" * 64, AERO_RUNTIME_PACKAGE_SHA256=runtime_hash):
            return self.validator.validate(output, "preview")

    def test_full_domain_preview_validates_with_full_domain_wording(self):
        output, runtime = self.write_output("full", self.full_sweep())
        report = self.validate(output, runtime)
        self.assertEqual([f["id"] for f in report["gallery_failures"]], ["full-car-context"])
        entries = json.loads((output / "gallery-view-entries.json").read_text())
        self.assertEqual([e["id"] for e in entries], list(self.validator.LEGACY_IDS))
        self.assertTrue(all("actual simulated full domain; review required." in e["caption"] for e in entries))

    def test_full_domain_mixes_and_bad_framing_fail_before_any_viewer_output(self):
        def broken(change):
            sweep = self.full_sweep()
            change(sweep)
            return sweep
        cases = {
            "half-rows": (self.full_sweep(), dict(row_domain="actual simulated half-domain"), "Frame position/provenance mismatch"),
            "context-drawn": (self.full_sweep(), dict(context_failed=False), "full-car context view as not drawn"),
            "off-centre": (broken(lambda s: s["camera_focal_m"].__setitem__(1, 0.05)), {}, "differs from the recorded crop and camera"),
            "off-centre-recorded": (broken(lambda s: (s["camera_focal_m"].__setitem__(1, 0.05),
                                                      s["full_domain_layout"].__setitem__("section_x0_x1_y0_y1", self.frame(s)))), {}, "off centre"),
            "covers-caption": (broken(lambda s: (s["camera_focal_m"].__setitem__(2, s["camera_focal_m"][2] + 0.2),
                                                 s["full_domain_layout"].__setitem__("section_x0_x1_y0_y1", self.frame(s)))), {}, "covers the caption"),
            "crop-not-car": (broken(lambda s: s["simulated_domain"].__setitem__("car_y_m", [-0.8, 0.718])), {}, "car bounds differ from the recorded crop"),
            "half-car-evidence": (broken(lambda s: s["simulated_domain"].__setitem__("car_y_m", [-0.718, 0.05])), {}, "differs from the detection rule"),
            "y0-symmetry": (broken(lambda s: s["simulated_domain"].__setitem__("y0_symmetry_boundaries", 1)), {}, "differs from the detection rule"),
            "symmetry-on-y0": (broken(lambda s: s["simulated_domain"]["symmetry_boundaries"].append(dict(region="External Flow", boundary="Sym Plane", y_m=[0, 0], on_y0=False))), {}, "differs from the detection rule"),
            "no-layout": (broken(lambda s: s.pop("full_domain_layout")), {}, "lacks its domain evidence or layout"),
            "other-reserved": (broken(lambda s: s["full_domain_layout"]["reserved_x0_x1_y0_y1"].__setitem__("caption", [0, 0.3, 0, 0.08])), {}, "differs from the recorded crop and camera"),
            "half-with-records": (broken(lambda s: s.__setitem__("data_domain", "actual simulated half-domain")), {}, "carries full-domain records"),
            "unknown-domain": (broken(lambda s: s.__setitem__("data_domain", "actual simulated quarter-domain")), {}, "Unknown mesh sweep data domain"),
        }
        for name, (sweep, options, message) in cases.items():
            with self.subTest(case=name):
                output, runtime = self.write_output(name, sweep, **options)
                with self.assertRaisesRegex(ValueError, message):
                    self.validate(output, runtime)
                self.assertFalse((output / "viewer-images").exists())

    @staticmethod
    def frame(sweep):
        crop, focal, scale = sweep["crop_yz_m"], sweep["camera_focal_m"], sweep["parallel_scale_m"]
        return [.5 + (crop[0] - focal[1]) / (2 * scale * ASPECT), .5 + (crop[1] - focal[1]) / (2 * scale * ASPECT),
                .5 + (crop[2] - focal[2]) / (2 * scale), .5 + (crop[3] - focal[2]) / (2 * scale)]

    def test_encoder_takes_the_domain_from_the_shared_validator(self):
        encoder = (builder.TEMPLATES / "encode_video.py").read_text(encoding="utf-8")
        self.assertIn("output_gallery, sweep_domain", encoder)
        self.assertIn('domain = sweep_domain(sweep, config.get("gallery", []) if contract == 2 else [])', encoder)
        self.assertIn('_require(sweep.get("data_domain") == domain, "Unexpected mesh sweep data_domain")', encoder)
        self.assertIn('row.get("domain") == domain', encoder)
        self.assertNotIn('"data_domain": "actual simulated half-domain"', encoder)
        # A legacy (contract 1) receipt is a half car only.
        self.assertEqual(self.validator.sweep_domain({"data_domain": "actual simulated half-domain"}, []), "actual simulated half-domain")
        with self.assertRaisesRegex(ValueError, "not drawn"):
            self.validator.sweep_domain(self.full_sweep(), [])


if __name__ == "__main__":
    unittest.main()
