"""Full-domain sims and the fluid attitude label: offline checks of the macro's pure helpers and the builder policy.

No STAR, scheduler or network use. The encoder's full-domain validation is covered in test_contracts.py.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import builder
from test_requested_renders import run_java, stills_helpers

JAVA = (builder.TEMPLATES / "ExportResultSweep4K.java").read_text()
MESH_JAVA = (Path(__file__).resolve().parent.parent / "mesh" / "templates" / "ExportMeshGallerySweep.java").read_text()
ASPECT = 3840 / 2160
JDK = shutil.which("javac") and shutil.which("java")


def sweep_camera(axis, car_lower, car_upper):
    """Independent reference for the sweep crop and camera (export(): crop padding, scale, focal shift)."""
    lower = [car_lower[0] - .15, car_lower[1] - .15, car_lower[2] - .10]
    upper = [car_upper[0] + .50, car_upper[1] + .15, car_upper[2] + .20]
    u, v = (1 if axis == 0 else 0), (1 if axis == 2 else 2)
    scale = .5 * max((upper[v] - lower[v]) / .74, (upper[u] - lower[u]) / (ASPECT * .72))
    focal = [(a + b) / 2 for a, b in zip(lower, upper)]
    focal[u] += scale * ASPECT * .12
    focal[v] -= scale * .10
    return lower, upper, focal, scale


def jarr(values):
    return "new double[]{%s}" % ",".join(repr(float(x)) for x in values)


# UC27-like car bounds (m): half car cut on y=0, and the same car whole.
HALF_CAR = ([-0.3, -0.718, 0.0], [2.9, 0.0, 1.2])
FULL_CAR = ([-0.3, -0.718, 0.0], [2.9, 0.718, 1.2])


@unittest.skipUnless(JDK, "JDK not installed")
class FullDomainMacroTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic-full-domain-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_main(self, main):
        return run_java(self.root, {"FullDomain": stills_helpers(JAVA, "FullDomain", main)})["FullDomain"].splitlines()

    def test_attitude_text_all_subset_and_none(self):
        main = r'''
    Map<String,Object> yaw=attitudeEntry("Yaw","Yaw_Angle",8.0,"deg"),pitch=attitudeEntry("Pitch","Pitch_Angle",0.0,"deg"),roll=attitudeEntry("Roll","Roll_Angle",-0.0,"deg");
    System.out.println(sweepLabelLine("half","+Y","+Z",attitudeText(List.of())));
    System.out.println(String.format(Locale.ROOT,"Raw half-domain | spatial sweep | +%s right / %s up","Y","+Z"));
    System.out.println(sweepLabelLine("full","+Y","+Z",attitudeText(List.of(yaw,pitch,roll))));
    System.out.println(sweepLabelLine("full","+X","+Z",attitudeText(List.of(yaw))));
    System.out.println(sweepLabelLine("full","+X","+Y",attitudeText(List.of(yaw,attitudeEntry("Roll","Roll_Angle",-2.5,"deg")))));
    System.out.println(sweepLabelLine("full","+Y","+Z",attitudeText(List.of())));
    System.out.println(json(attitudeEntry("Yaw","Yaw_Angle",8,"")));
    System.out.println(json(attitudeEntry("Yaw","Yaw_Angle",0.14,"radian")));
    for(double v:new double[]{8,7.5,7.456,7.999999999999999,-0.004,12.0,0.1+0.2,-3.25})System.out.println(attitudeValue(v));
    for(double v:new double[]{Double.NaN,Double.POSITIVE_INFINITY})System.out.println(attitudeValue(v)+" "+attitudeEntry("Yaw","Yaw_Angle",v,"deg"));
    System.out.println(Arrays.deepToString(ATTITUDE_PARAMETERS));
'''
        out = self.run_main(main)
        # None: the historical second line exactly.
        self.assertEqual(out[0], "Raw half-domain | spatial sweep | +Y right / +Z up")
        self.assertEqual(out[0], out[1])
        # All three, evaluated and compactly formatted.
        self.assertEqual(out[2], "Raw full domain | spatial sweep | +Y right / +Z up | Yaw 8 deg | Pitch 0 deg | Roll 0 deg")
        # Subsets: only the parameters the sim has, in yaw, pitch, roll order.
        self.assertEqual(out[3], "Raw full domain | spatial sweep | +X right / +Z up | Yaw 8 deg")
        self.assertEqual(out[4], "Raw full domain | spatial sweep | +X right / +Y up | Yaw 8 deg | Roll -2.5 deg")
        # The first full-domain run has no attitude parameters: the domain wording alone.
        self.assertEqual(out[5], "Raw full domain | spatial sweep | +Y right / +Z up")
        self.assertEqual(json.loads(out[6]), {"label": "Yaw", "parameter": "Yaw_Angle", "value": "8", "units": "deg",
                                              "units_source": "dimensionless parameter; degrees by convention"})
        self.assertEqual(json.loads(out[7])["units"], "radian")
        self.assertEqual(out[8:16], ["8", "7.5", "7.46", "8", "0", "12", "0.3", "-3.25"])
        self.assertEqual(out[16:18], ["null null", "null null"])
        self.assertEqual(out[18], "[[Yaw, Yaw_Angle, deg, 2], [Pitch, Pitch_Angle, deg, 2], [Roll, Roll_Angle, deg, 2], "
                                  "[Ride height, Ride_Height, , 4], [Steer, Steer_Angle, deg, 2]]")

    def test_attitude_reader_evaluates_and_warns_instead_of_failing(self):
        # Compile the real fluidAttitude against tiny SDK substitutes: an expression evaluates, odd parameters warn, none fail.
        reader = JAVA[JAVA.index("  // The fluid volume's attitude (ATTITUDE_PARAMETERS)"):JAVA.index("  private void exportBottom(")]
        pure = JAVA[JAVA.index("  // Fluid-volume attitude in a full-domain sweep"):JAVA.index("  // Second line of the sweep's lower third")]
        helpers = (reader + pure + next(line for line in JAVA.splitlines() if line.startswith("  private static Map<String,Object> map(")) + "\n" +
                   JAVA[JAVA.index("  private static String json("):JAVA.index("  private Object named(")])
        harness = r"""
import java.util.*;
public class AttitudeReader {
  static class NamedObject {}
  static class Units { String name;double conversion,offset; Units(String n,double c,double o){name=n;conversion=c;offset=o;}
    String getPresentationName(){return name;} double getConversion(){return conversion;} double getOffset(){return offset;}
    double convertOutput(double si){return si/conversion-offset;} double convertInput(double value){return (value+offset)*conversion;} }
  static class ScalarPhysicalQuantity { String definition;double si;Units units;RuntimeException error;
    ScalarPhysicalQuantity(String d,double s,Units u){definition=d;si=s;units=u;}
    String getDefinition(){return definition;} Units getUnits(){return units;} double getSIValue(){if(error!=null)throw error;return si;} }
  static class ScalarGlobalParameter extends NamedObject { ScalarPhysicalQuantity q; ScalarGlobalParameter(ScalarPhysicalQuantity q){this.q=q;} ScalarPhysicalQuantity getQuantity(){return q;} }
  static class VectorGlobalParameter extends NamedObject {}
  static class GlobalParameterManager { Map<String,NamedObject> m=new HashMap<>(); boolean has(String n){return m.containsKey(n);} NamedObject getObject(String n){return m.get(n);} }
  static class Simulation { GlobalParameterManager g=new GlobalParameterManager(); <T> T get(Class<T> c){return c.cast(g);} }
  static final Units DEG=new Units("deg",Math.PI/180,0),NONE=new Units("",1,0);
HELPERS
  public static void main(String[] args){
    Simulation sim=new Simulation();
    System.out.println(json(fluidAttitude(sim)));
    sim.g.m.put("Yaw_Angle",new ScalarGlobalParameter(new ScalarPhysicalQuantity("2 * 4",8*Math.PI/180,DEG)));
    sim.g.m.put("Roll_Angle",new ScalarGlobalParameter(new ScalarPhysicalQuantity("1.25",1.25,NONE)));
    System.out.println(json(fluidAttitude(sim)));
    sim.g.m.put("Pitch_Angle",new VectorGlobalParameter());
    ScalarPhysicalQuantity broken=new ScalarPhysicalQuantity("${Missing}",0,DEG);broken.error=new IllegalStateException("cannot evaluate");
    sim.g.m.put("Roll_Angle",new ScalarGlobalParameter(broken));
    System.out.println(json(fluidAttitude(sim)));
    sim.g.m.put("Roll_Angle",new ScalarGlobalParameter(new ScalarPhysicalQuantity("1/0",Double.POSITIVE_INFINITY,NONE)));
    System.out.println(json(fluidAttitude(sim)));
    Units shifted=new Units("offset deg",Math.PI/180,100);sim.g.m.clear();
    sim.g.m.put("Yaw_Angle",new ScalarGlobalParameter(new ScalarPhysicalQuantity("8",shifted.convertInput(8),shifted)));
    System.out.println(json(fluidAttitude(sim)));
  }
}
""".replace("HELPERS", helpers)
        out = [json.loads(line) for line in run_java(self.root, {"AttitudeReader": harness})["AttitudeReader"].splitlines()]
        self.assertEqual(out[0], {"entries": [], "warnings": []})
        self.assertEqual([(e["label"], e["value"], e["units"], e["definition"]) for e in out[1]["entries"]],
                         [("Yaw", "8", "deg", "2 * 4"), ("Roll", "1.25", "deg", "1.25")])
        self.assertEqual(out[1]["warnings"], [])
        self.assertEqual([e["label"] for e in out[2]["entries"]], ["Yaw"])
        self.assertEqual(len(out[2]["warnings"]), 2)
        self.assertTrue(out[2]["warnings"][0].startswith("Pitch_Angle is VectorGlobalParameter, not a scalar parameter"), out[2])
        self.assertTrue(out[2]["warnings"][1].startswith("Roll_Angle could not be read (IllegalStateException: cannot evaluate)"), out[2])
        self.assertEqual(out[3]["warnings"][-1], "Roll_Angle does not evaluate to a finite number; left out of the label")
        # A unit with an offset: STAR's own SI-to-unit conversion gives back the value as set.
        self.assertEqual([(e["value"], e["units"]) for e in out[4]["entries"]], [("8", "offset deg")])
        self.assertIn("double value=units==null?si:units.convertOutput(si);", reader)

    def test_ride_height_and_steer_join_the_attitude_line(self):
        # the team, 2026-11-25: Ride_Height and Steer_Angle go in the lower third like the others, in their own units.
        main = r"""
    Map<String,Object> yaw=attitudeEntry("Yaw","Yaw_Angle",8.0,"deg"),pitch=attitudeEntry("Pitch","Pitch_Angle",0.0,"deg"),roll=attitudeEntry("Roll","Roll_Angle",-0.0,"deg");
    Map<String,Object> rideMm=attitudeEntry("Ride height","Ride_Height",30.0,"mm","",4),steer=attitudeEntry("Steer","Steer_Angle",2.5,"deg","deg",2);
    System.out.println(sweepLabelLine("full","+Y","+Z",attitudeText(List.of(yaw,pitch,roll,rideMm,steer))));
    System.out.println(sweepLabelLine("full","+Y","+Z",attitudeText(List.of(attitudeEntry("Ride height","Ride_Height",0.035,"m","",4)))));
    System.out.println(sweepLabelLine("full","+X","+Z",attitudeText(List.of(yaw,attitudeEntry("Steer","Steer_Angle",-12.5,"","deg",2)))));
    System.out.println(json(attitudeEntry("Ride height","Ride_Height",42.0,"","",4)));
    System.out.println(json(attitudeEntry("Ride height","Ride_Height",0.0355,"m","",4)));
    System.out.println(json(attitudeEntry("Steer","Steer_Angle",3,"","deg",2)));
    System.out.println(attitudeEntry("Ride height","Ride_Height",Double.NaN,"mm","",4));
    System.out.println(sweepLabelLine("half","+Y","+Z",attitudeText(List.of())));
    // The longest plausible caption line: every parameter, long values and the widest sweep axis wording.
    Map<String,Object> wide=attitudeEntry("Yaw","Yaw_Angle",-12.25,"deg"),widePitch=attitudeEntry("Pitch","Pitch_Angle",-1.25,"deg"),wideRoll=attitudeEntry("Roll","Roll_Angle",-1.25,"deg");
    System.out.println(sweepLabelLine("full","+Y","+Z",attitudeText(List.of(wide,widePitch,wideRoll,attitudeEntry("Ride height","Ride_Height",0.0355,"m","",4),attitudeEntry("Steer","Steer_Angle",-12.25,"deg","deg",2)))));
    System.out.println(sweepLabelLine("full","+Y","+Z",attitudeText(List.of(wide,widePitch,wideRoll,attitudeEntry("Ride height","Ride_Height",112.5,"mm","",4),attitudeEntry("Steer","Steer_Angle",-12.25,"deg","deg",2)))));
    System.out.println(SWEEP_CAPTION_CHARS+" "+Arrays.toString(SWEEP_CAPTION_BOX));
"""
        out = self.run_main(main)
        self.assertEqual(out[0], "Raw full domain | spatial sweep | +Y right / +Z up | Yaw 8 deg | Pitch 0 deg | Roll 0 deg | "
                                 "Ride height 30 mm | Steer 2.5 deg")
        # A length in metres keeps the value as entered; steer alone still follows yaw, pitch, roll order.
        self.assertEqual(out[1], "Raw full domain | spatial sweep | +Y right / +Z up | Ride height 0.035 m")
        self.assertEqual(out[2], "Raw full domain | spatial sweep | +X right / +Z up | Yaw 8 deg | Steer -12.5 deg")
        # A dimensionless ride height is never called degrees; a dimensionless steer angle is, like the other angles.
        self.assertEqual(json.loads(out[3]), {"label": "Ride height", "parameter": "Ride_Height", "value": "42", "units": "",
                                              "units_source": "dimensionless parameter; shown without units"})
        self.assertEqual(json.loads(out[4])["value"], "0.0355")
        self.assertEqual(json.loads(out[5]), {"label": "Steer", "parameter": "Steer_Angle", "value": "3", "units": "deg",
                                              "units_source": "dimensionless parameter; degrees by convention"})
        self.assertEqual(out[6], "null")
        self.assertEqual(out[7], "Raw half-domain | spatial sweep | +Y right / +Z up")
        # One line still fits the reserved caption area (about .006 of the width per character from x .02); no third line.
        chars, box = out[10].split(" ", 1)
        box = [float(x) for x in box.strip("[]").split(",")]
        for line in out[8:10]:
            self.assertLessEqual(len(line), float(chars), line)
        self.assertLessEqual(0.02 + float(chars) * 0.006, box[1] + 1e-9)
        self.assertEqual(box, builder.FULL_DOMAIN_SWEEP["reserved_x0_x1_y0_y1"]["caption"])
        # The wider caption stays below the legend's band and inside the frame margin.
        self.assertLessEqual(box[3], builder.FULL_DOMAIN_SWEEP["label_band_top"])
        self.assertLessEqual(box[1], 1 - builder.FULL_DOMAIN_SWEEP["frame_margin"])

    def test_ride_height_and_steer_reader_uses_the_parameter_units(self):
        reader = JAVA[JAVA.index("  // The fluid volume's attitude (ATTITUDE_PARAMETERS)"):JAVA.index("  private void exportBottom(")]
        pure = JAVA[JAVA.index("  // Fluid-volume attitude in a full-domain sweep"):JAVA.index("  // Second line of the sweep's lower third")]
        helpers = (reader + pure + next(line for line in JAVA.splitlines() if line.startswith("  private static Map<String,Object> map(")) + "\n" +
                   JAVA[JAVA.index("  private static String json("):JAVA.index("  private Object named(")])
        harness = r"""
import java.util.*;
public class SetupReader {
  static class NamedObject {}
  static class Units { String name;double conversion; Units(String n,double c){name=n;conversion=c;}
    String getPresentationName(){return name;} double convertOutput(double si){return si/conversion;} }
  static class ScalarPhysicalQuantity { String definition;double si;Units units;
    ScalarPhysicalQuantity(String d,double s,Units u){definition=d;si=s;units=u;}
    String getDefinition(){return definition;} Units getUnits(){return units;} double getSIValue(){return si;} }
  static class ScalarGlobalParameter extends NamedObject { ScalarPhysicalQuantity q; ScalarGlobalParameter(ScalarPhysicalQuantity q){this.q=q;} ScalarPhysicalQuantity getQuantity(){return q;} }
  static class GlobalParameterManager { Map<String,NamedObject> m=new HashMap<>(); boolean has(String n){return m.containsKey(n);} NamedObject getObject(String n){return m.get(n);} }
  static class Simulation { GlobalParameterManager g=new GlobalParameterManager(); <T> T get(Class<T> c){return c.cast(g);} }
  static final Units DEG=new Units("deg",Math.PI/180),MM=new Units("mm",.001),M=new Units("m",1),NONE=new Units("",1);
  static ScalarGlobalParameter p(String d,double si,Units u){return new ScalarGlobalParameter(new ScalarPhysicalQuantity(d,si,u));}
HELPERS
  @SuppressWarnings("unchecked")
  public static void main(String[] args){
    Simulation sim=new Simulation();
    sim.g.m.put("Yaw_Angle",p("8",8*Math.PI/180,DEG));sim.g.m.put("Pitch_Angle",p("0",0,DEG));sim.g.m.put("Roll_Angle",p("0",0,DEG));
    sim.g.m.put("Ride_Height",p("30.5",.0305,MM));sim.g.m.put("Steer_Angle",p("2.5",2.5*Math.PI/180,DEG));
    Map<String,Object> all=fluidAttitude(sim);System.out.println(json(all));
    System.out.println(attitudeText((List<Map<String,Object>>)all.get("entries")));
    sim.g.m.clear();sim.g.m.put("Ride_Height",p("0.035",.035,M));sim.g.m.put("Steer_Angle",p("-3",-3,NONE));
    System.out.println(attitudeText((List<Map<String,Object>>)fluidAttitude(sim).get("entries")));
    sim.g.m.clear();sim.g.m.put("Ride_Height",p("40",40,NONE));
    System.out.println(json(fluidAttitude(sim)));
  }
}
""".replace("HELPERS", helpers)
        out = run_java(self.root, {"SetupReader": harness})["SetupReader"].splitlines()
        first = json.loads(out[0])
        self.assertEqual(first["warnings"], [])
        self.assertEqual([(e["label"], e["parameter"], e["value"], e["units"], e["definition"]) for e in first["entries"]],
                         [("Yaw", "Yaw_Angle", "8", "deg", "8"), ("Pitch", "Pitch_Angle", "0", "deg", "0"),
                          ("Roll", "Roll_Angle", "0", "deg", "0"), ("Ride height", "Ride_Height", "30.5", "mm", "30.5"),
                          ("Steer", "Steer_Angle", "2.5", "deg", "2.5")])
        self.assertEqual(out[1], "Yaw 8 deg | Pitch 0 deg | Roll 0 deg | Ride height 30.5 mm | Steer 2.5 deg")
        self.assertEqual(out[2], "Ride height 0.035 m | Steer -3 deg")
        last = json.loads(out[3])["entries"]
        self.assertEqual([(e["value"], e["units"], e["units_source"]) for e in last],
                         [("40", "", "dimensionless parameter; shown without units")])

    def test_setup_parameter_names_live_in_one_place(self):
        root = Path(__file__).resolve().parent.parent
        for name in ("Ride_Height", "Steer_Angle"):
            self.assertEqual(JAVA.count('"%s"' % name), 1, name)
            for path in root.rglob("*"):
                if path.suffix in (".py", ".java", ".json", ".sh") and not path.name.startswith("test_"):
                    self.assertTrue(path.name == "ExportResultSweep4K.java" or name not in path.read_text(encoding="utf-8"), path)

    def test_attitude_names_live_in_one_place_and_only_full_domain_reads_them(self):
        root = Path(__file__).resolve().parent.parent
        for name in ("Yaw_Angle", "Pitch_Angle", "Roll_Angle"):
            self.assertEqual(JAVA.count('"%s"' % name), 1, name)
            for path in root.rglob("*"):
                if path.suffix in (".py", ".java", ".json", ".sh") and not path.name.startswith("test_"):
                    self.assertTrue(path.name == "ExportResultSweep4K.java" or name not in path.read_text(encoding="utf-8"), path)
        sweep = JAVA[JAVA.index("  private void export()"):]
        # A half-car sweep never reads the parameters; its label and config fields stay byte for byte.
        self.assertEqual(JAVA.count("fluidAttitude(sim)"), 1)
        self.assertIn('Map<String,Object> attitude=fullDomain?fluidAttitude(sim):map("entries",List.of(),"warnings",List.of());', sweep)
        self.assertIn("sweepLabelLine(simulated,right,upName,attitudeLabel)", sweep)
        self.assertIn('if(!attitudeEntries.isEmpty())domainConfig+=",\\"fluid_attitude\\":"+json(attitudeEntries);', sweep)
        self.assertIn('if(!attitudeWarnings.isEmpty())domainConfig+=",\\"fluid_attitude_warnings\\":"+json(attitudeWarnings);', sweep)
        self.assertIn('String domainConfig=fullDomain?', sweep)
        reader = JAVA[JAVA.index("  private static Map<String,Object> fluidAttitude("):JAVA.index("  private void exportBottom(")]
        self.assertNotIn("throw ", reader)

    def test_domain_kind_from_symmetry_and_bounds(self):
        main = r'''
    System.out.println(domainKind(1,0,-.718,0,-10,0));          // UC27 half car on its y=0 Sym Plane
    System.out.println(domainKind(0,0,-.718,.718,-10,10));       // full domain, no symmetry boundary
    System.out.println(domainKind(0,0,-.718,.718,-11.2,9.8));    // yawed tunnel, off-plane slip side walls
    System.out.println(domainKind(1,0,-.718,.006,-10,.006));     // scenario A: half car 6 mm past y=0 with its Sym Plane
    System.out.println(domainKind(0,0,-.718,.006,-10,.006));     // scenario B: the same without a symmetry-type boundary
    System.out.println(domainKind(0,0,-.718,.002,-10,0));        // half car whose y=0 boundary is not a symmetry type
    System.out.println(domainKind(1,0,-.718,.718,-10,10));       // contradictory: symmetry on y=0 beside a whole car
    System.out.println(domainKind(0,1,-.718,.718,-10,10));       // a symmetry boundary of unknown extent
    System.out.println(domainKind(0,0,-.718,.718,-1.60,10));     // extended former half tunnel: 0.88 m of fluid on one side
    System.out.println(domainKind(0,0,-.718,.718,-.72,10));      // 3 mm of fluid beside the car: within tolerance
    System.out.println(domainKind(0,0,-.05,.718,-10,10));        // car only 5 cm past y=0
    System.out.println(domainKind(0,0,Double.NaN,.718,-10,10));  // unreadable bounds
    System.out.println(domainKind(0,0,-.718,.718,Double.NaN,Double.NaN));
    System.out.println(dataDomain("half"));System.out.println(dataDomain("full"));
    System.out.println(symmetryOnY0(0,0)+" "+symmetryOnY0(-.005,.005)+" "+symmetryOnY0(-.006,0)+" "+symmetryOnY0(-12,-12));
    System.out.println(domainHalfReason(0,0,-.718,.006,-10,.006));
    System.out.println(domainHalfReason(0,0,-.718,.718,-.72,10));
'''
        out = self.run_main(main)
        self.assertEqual(out[:13], ["half", "full", "full", "half", "half", "half", "half", "half", "full", "half", "half", "half", "half"])
        self.assertEqual(out[13:15], ["actual simulated half-domain, no mirroring", "actual simulated full domain, no mirroring"])
        self.assertEqual(out[15], "true true false false")
        self.assertEqual(out[16:18], ["car does not reach 0.1 m to each side of y=0", "fluid does not extend beyond the car on both sides in y"])

    def test_domain_reader_falls_back_to_half_on_any_read_failure_and_logs_the_decision(self):
        # The real simulatedDomain and its pure helpers against tiny SDK substitutes; each read can be made to throw.
        reader = JAVA[JAVA.index("  // Reads what domainKind needs from the solved sim"):JAVA.index("  // The fluid volume's attitude (ATTITUDE_PARAMETERS)")]
        pure = JAVA[JAVA.index("  // Simulated domain (pure;"):JAVA.index("  static String dataDomain(")]
        helpers = (reader + pure + next(line for line in JAVA.splitlines() if line.startswith("  private static Map<String,Object> map(")) + "\n" +
                   JAVA[JAVA.index("  private static String json("):JAVA.index("  private Object named(")])
        harness = r"""
import java.util.*;
public class DomainReader {
  static Set<String> failing=new HashSet<>();
  static void maybeFail(String what){if(failing.contains(what))throw new IllegalStateException("injected "+what);}
  static class NamedObject { String name; NamedObject(String n){name=n;} String getPresentationName(){return name;} }
  static class SymmetryBoundary {} static class WallBoundary {}
  static class Boundary extends NamedObject { boolean symmetry;double[] y; Boundary(String n,boolean s,double[] y){super(n);symmetry=s;this.y=y;}
    Object getBoundaryType(){maybeFail("type");return symmetry?new SymmetryBoundary():new WallBoundary();} }
  static class Region extends NamedObject { List<Boundary> rows=new ArrayList<>();double[] y; Region(String n,double[] y){super(n);this.y=y;}
    Region getBoundaryManager(){return this;} List<Boundary> getObjects(){return rows;} }
  static class Bounds3D { double[] y; Bounds3D(double[] y){this.y=y;} boolean verifyInitialized(){return y!=null;}
    double getLower(int a){return y[0];} double getUpper(int a){return y[1];} }
  static class Scene { Bounds3D computeBoundsForParts(List<NamedObject> parts){
    NamedObject first=parts.get(0);
    if(first instanceof Region r){maybeFail("fluid");return new Bounds3D(r.y);}
    maybeFail("symmetry");return new Bounds3D(((Boundary)first).y);} }
HELPERS
  static void run(String label,Region region,double[] car){
    Map<String,Object> d=simulatedDomain(new Scene(),List.of(region),new Bounds3D(car));
    System.out.println(label+" "+d.get("kind")+" | "+domainLogLine(d));
  }
  public static void main(String[] args){
    Region half=new Region("Region 1",new double[]{-10,0});half.rows.add(new Boundary("Sym Plane",true,new double[]{0,0}));half.rows.add(new Boundary("Ground",false,null));
    Region full=new Region("External Flow",new double[]{-1.6,10});full.rows.add(new Boundary("Former Sym Plane",false,null));full.rows.add(new Boundary("Sky",true,new double[]{-1.6,10}));
    double[] halfCar={-.718,0},fullCar={-.718,.718};
    run("half",half,halfCar);run("full",full,fullCar);
    for(String what:new String[]{"symmetry","type","fluid"}){failing.clear();failing.add(what);run("half-"+what,half,halfCar);run("full-"+what,full,fullCar);}
    failing.clear();run("control",full,fullCar);
  }
}
""".replace("HELPERS", helpers)
        lines = run_java(self.root, {"DomainReader": harness})["DomainReader"].splitlines()
        result = {line.split(" ", 1)[0]: line.split(" ", 2)[1:] for line in lines}
        self.assertEqual(result["half"][0], "half")
        self.assertEqual(result["half"][1], "| AERO_DOMAIN_KIND=half car_y=[-0.718, 0.0] fluid_y=[-10.0, 0.0] symmetry_on_y0=1 symmetry_unknown=0 reason=1 symmetry boundary(ies) on y=0")
        self.assertEqual(result["full"][0], "full")
        self.assertEqual(result["full"][1], "| AERO_DOMAIN_KIND=full car_y=[-0.718, 0.718] fluid_y=[-1.6, 10.0] symmetry_on_y0=0 symmetry_unknown=0 reason=all full-domain conditions hold")
        for what in ("symmetry", "type", "fluid"):
            for kind in ("half", "full"):
                kind_out, log = result[kind + "-" + what]
                self.assertEqual(kind_out, "half", (kind, what))
                self.assertIn("AERO_DOMAIN_KIND=half car_y=unknown fluid_y=unknown symmetry_on_y0=unknown", log)
                self.assertIn("reason=domain detection failed (IllegalStateException: injected %s)" % what, log)
        self.assertEqual(result["control"][0], "full")  # the full fixture reads normally again once nothing fails
        # Every sweep and streamline-stills job logs the decision; half sources still record nothing new.
        self.assertEqual(JAVA.count("sim.println(domainLogLine(domain));"), 2)

    def layouts(self, cars, axes=(0, 1, 2)):
        """Run sweepFullLayout for each car and axis and return (layout, old camera's section, check) per case."""
        cases, lines = [], []
        for car in cars:
            for axis in axes:
                lower, upper, focal, scale = sweep_camera(axis, *car)
                cases.append((car, axis, lower, upper))
                lines.append('    {Map<String,Object> L=sweepFullLayout(%d,%s,%s);System.out.println(json(L));'
                             'System.out.println(json(sweepSceneFrame(%d,%s,%s,%s,%r)));'
                             'System.out.println(json(sweepSceneFrame(%d,%s,%s,(double[])L.get("camera_focal"),(Double)L.get("parallel_scale"))));'
                             'System.out.println(String.valueOf(sweepFullLayoutProblem((Double)L.get("legend_x"),(double[])L.get("section_x0_x1_y0_y1"))));'
                             'System.out.println(json(Arrays.asList(sweepLegendBoxes((Double)L.get("legend_x")))));}'
                             % (axis, jarr(lower), jarr(upper), axis, jarr(lower), jarr(upper), jarr(focal), scale, axis, jarr(lower), jarr(upper)))
        out = self.run_main("\n".join(lines) + "\n")
        return [(case, json.loads(out[5*k]), json.loads(out[5*k+1]), json.loads(out[5*k+2]), out[5*k+3], json.loads(out[5*k+4]))
                for k, case in enumerate(cases)]

    def test_full_domain_section_fills_the_free_frame_with_the_legend_beside_it(self):
        policy = builder.FULL_DOMAIN_SWEEP
        margin, gap, reserved = policy["frame_margin"], policy["legend_gap"], list(policy["reserved_x0_x1_y0_y1"].values())
        lead = 30 * 0.0052 / 2 - 0.025
        overlaps = lambda a, b: a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]
        tall = ([-0.3, -0.718, 0.0], [2.9, 0.718, 2.6])   # a tall car: the height binds on every axis
        results = self.layouts([FULL_CAR, tall])
        for (car, axis, lower, upper), layout, old, camera, problem, boxes in results:
            with self.subTest(car=car, axis=axis):
                section = layout["section_x0_x1_y0_y1"]
                self.assertEqual(problem, "null")
                # The camera reproduces the planned section, at the crop's own aspect ratio (no stretching).
                for a, b in zip(camera, section):
                    self.assertAlmostEqual(a, b, places=9)
                u, v = (1 if axis == 0 else 0), (1 if axis == 2 else 2)
                self.assertAlmostEqual((section[1] - section[0]) / (section[3] - section[2]),
                                       (upper[u] - lower[u]) / (upper[v] - lower[v]) * 2160 / 3840, places=9)
                # Inside the margin, clear of the caption, triad and watermark; the legend just right of the section, in frame.
                self.assertTrue(margin - 1e-9 <= section[0] and section[1] <= 1 - margin + 1e-9 and
                                margin - 1e-9 <= section[2] and section[3] <= 1 - margin + 1e-9, section)
                self.assertFalse(any(overlaps(section, r) for r in reserved))
                self.assertAlmostEqual(layout["legend_x"], section[1] + gap + lead, places=9)
                self.assertAlmostEqual(boxes[1][0], section[1] + gap, places=9)       # the title starts one gap after the section
                # Section and legend are centred together across the window (flush with both sides when the width binds).
                right_edge = max(b[1] for b in boxes)
                self.assertLessEqual(right_edge, 1 - margin + 1e-9)
                self.assertAlmostEqual(section[0] - layout["window_x0_x1_y0_y1"][0], 1 - margin - right_edge, places=9)
                # Never smaller than the historical camera's section.
                self.assertGreaterEqual(section[3] - section[2], old[3] - old[2] - 1e-9)
        (_, x_layout, x_old, *_), (_, y_layout, y_old, *_), (_, z_layout, z_old, *_) = results[:3]
        # UC27 full domain: X grows by about 17% in height; Y and Z by about 9% (their old framing left the width unused).
        growth = [(l["section_x0_x1_y0_y1"][3] - l["section_x0_x1_y0_y1"][2]) / (o[3] - o[2])
                  for l, o in ((x_layout, x_old), (y_layout, y_old), (z_layout, z_old))]
        self.assertGreater(growth[0], 1.10)
        self.assertTrue(all(1.05 < g < 1.12 for g in growth[1:]), growth)
        self.assertEqual([round(v, 4) for v in x_layout["section_x0_x1_y0_y1"]], [0.265, 0.804, 0.126, 0.954])
        self.assertAlmostEqual(x_layout["legend_x"], 0.877, places=9)

    def test_real_aspect_ratio_takes_the_largest_section_clear_of_the_watermark(self):
        # An X crop drawn 1100 x 880 px at 1920 x 1080, whose slice once covered the watermark's "+" (x .241).
        width = 1.7
        lower, upper = [0, -width / 2, 0], [1, width / 2, width * 880 / 1100]
        out = self.run_main("    System.out.println(json(sweepFullLayout(0,%s,%s)));\n" % (jarr(lower), jarr(upper)))
        layout = json.loads(out[0]); section = layout["section_x0_x1_y0_y1"]
        self.assertEqual([round(v, 4) for v in section], [0.1922, 0.7618, 0.1, 0.91])
        self.assertAlmostEqual(layout["legend_x"], 0.8348, places=4)
        watermark = builder.FULL_DOMAIN_SWEEP["reserved_x0_x1_y0_y1"]["watermark"]
        self.assertTrue(section[1] <= watermark[0] or section[3] <= watermark[2] - 0.02 + 1e-9 or section[0] >= watermark[1] + 0.02 - 1e-9)
        # Independent brute force over placements: no legal section of this aspect ratio is taller.
        policy = builder.FULL_DOMAIN_SWEEP; margin = policy["frame_margin"]
        boxes = [[b[0] - margin, b[1] + margin, b[2] - margin, b[3] + margin] for b in policy["reserved_x0_x1_y0_y1"].values()]
        span = policy["legend_gap"] + 2 * (30 * 0.0052 / 2)
        ratio = (section[1] - section[0]) / (section[3] - section[2])
        overlaps = lambda a, b: a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]
        best = 0.0
        for i in range(121):
            for j in range(121):
                x0, y0, low, high = i / 120, j / 120, 0.0, 1.0
                for _ in range(30):
                    h = (low + high) / 2; r = [x0, x0 + h * ratio, y0, y0 + h]
                    legal = (r[0] >= margin - 1e-12 and r[1] + span <= 1 - margin + 1e-12 and r[2] >= margin - 1e-12 and
                             r[3] <= 1 - margin + 1e-12 and not any(overlaps(r, b) for b in boxes))
                    low, high = (h, high) if legal else (low, h)
                best = max(best, low)
        self.assertLessEqual(best, section[3] - section[2] + 1e-6)

    def test_half_car_x_legend_keeps_its_approved_position(self):
        def frame(car):
            lower, upper, focal, scale = sweep_camera(0, *car)
            return "sweepSceneFrame(0,%s,%s,%s,%r)" % (jarr(lower), jarr(upper), jarr(focal), scale)
        main = "\n".join([
            "    System.out.println(String.valueOf(sweepLegendProblem(.64,%s)));" % frame(HALF_CAR),
            "    System.out.println(String.valueOf(sweepLegendProblem(.64,%s)));" % frame(FULL_CAR),
            "    System.out.println(String.valueOf(sweepLegendProblem(.95,new double[]{.1,.2,.3,.4})));", ""])
        out = self.run_main(main)
        self.assertEqual(out[0], "null")      # a half-car X section ends at y=0, left of the r3 legend at .64
        self.assertTrue(out[1].startswith("Sweep legend at x 0.64 overlaps the section"), out[1])  # why a full domain moves it
        self.assertTrue(out[2].startswith("Sweep legend leaves the image"), out[2])

    def test_sweep_applies_domain_before_the_legend_and_the_config(self):
        sweep = JAVA[JAVA.index("  private void export()"):]
        # The half-car X legend is unchanged; a full domain moves it before the clipping record and the legend are written.
        self.assertIn("double legendX=axis==0?.64:.85;", sweep)
        moved = sweep.index('if(fullDomain){fullLayout=sweepFullLayout(axis,lower,upper);legendX=(Double)fullLayout.get("legend_x");}')
        self.assertLess(sweep.index("Map<String,Object> domain=simulatedDomain(scene,sectionRegions,bounds);"), moved)
        self.assertLess(moved, sweep.index('"legend_position",Arrays.asList(legendX,.24)'))
        self.assertLess(moved, sweep.index("new double[]{legendX,.24}"))
        self.assertLess(sweep.index("upper=new double[]{bounds.getUpper(0)+.50"), moved)
        # A full domain takes the layout's camera before the eye is placed; the half-car camera lines are unchanged.
        camera = sweep.index('if(fullLayout!=null){scale=(Double)fullLayout.get("parallel_scale");focal=((double[])fullLayout.get("camera_focal")).clone();}')
        self.assertLess(sweep.index("focal[u]+=scale*(WIDTH/(double)HEIGHT)*.12;focal[v]-=scale*.10;"), camera)
        self.assertLess(camera, sweep.index("double[] eye=focal.clone()"))
        self.assertIn("String legendProblem=fullDomain?sweepFullLayoutProblem(legendX,sectionFrame,labelWidth):null;", sweep)
        # The layout check fails before render-config.json and any frame.
        check = sweep.index("if(legendProblem!=null)throw new IllegalStateException(legendProblem);")
        self.assertLess(check, sweep.index('String config="{'))
        self.assertLess(check, sweep.index("scene.printAndWait("))
        self.assertIn('\\"data_domain\\":"+q(dataDomain(simulated))+domainConfig+"', sweep)
        self.assertIn('String domainConfig=fullDomain?",\\"simulated_domain\\":"+json(domain)', sweep)
        self.assertIn("target.id(),fullDomain?FULL_DOMAIN:HALF_DOMAIN));", sweep)
        self.assertNotIn("actual simulated half-domain", sweep)
        stills = JAVA[JAVA.index("  private void exportStills("):JAVA.index("  private void export()")]
        self.assertIn('"data_domain",dataDomain((String)domain.get("kind"))', stills)
        self.assertIn('if(domain.get("kind").equals("full"))config.put("simulated_domain",domain);', stills)
        # The mirror rule of the bottom stills is untouched: a car spanning y=0 is drawn whole, not mirrored.
        bottom = JAVA[JAVA.index("  private void exportBottom("):JAVA.index("  private void exportStills(")]
        self.assertNotIn("simulatedDomain(", bottom)

    def test_policy_constants_bind_builder_and_contracts(self):
        self.assertIn('DOMAIN_RULE="%s";' % builder.DOMAIN_RULE, JAVA)
        self.assertIn('FULL_DOMAIN="%s";' % builder.FULL_DOMAIN_SWEEP["frame_data_domain"], JAVA)
        constant = lambda name: float(re.search(r"\b%s=([0-9.]+)[,;]" % name, JAVA).group(1))
        self.assertEqual(constant("DOMAIN_Y0_TOLERANCE_M"), builder.FULL_DOMAIN_STILLS["tolerance_m"])
        self.assertEqual(constant("DOMAIN_FULL_CAR_SIDE_M"), builder.FULL_DOMAIN_STILLS["car_side_m"])
        self.assertNotIn("fluid_margin_m", builder.FULL_DOMAIN_STILLS)
        self.assertEqual(constant("SWEEP_MARGIN"), builder.FULL_DOMAIN_SWEEP["frame_margin"])
        self.assertEqual(constant("SWEEP_LEGEND_GAP"), builder.FULL_DOMAIN_SWEEP["legend_gap"])
        self.assertEqual(constant("SWEEP_LEGEND_Y"), builder.FULL_DOMAIN_SWEEP["legend_y"])
        self.assertNotIn("legend_position", builder.FULL_DOMAIN_SWEEP)
        boxes = {name: [float(x) for x in re.search(r"%s=\{([0-9.,]+)\}" % java, JAVA).group(1).split(",")]
                 for name, java in (("axis_triad", "SWEEP_TRIAD_BOX"), ("caption", "SWEEP_CAPTION_BOX"), ("watermark", "SWEEP_WATERMARK_BOX"))}
        self.assertEqual(boxes, builder.FULL_DOMAIN_SWEEP["reserved_x0_x1_y0_y1"])
        self.assertIn("return new double[][]{SWEEP_TRIAD_BOX,SWEEP_CAPTION_BOX,SWEEP_WATERMARK_BOX};", JAVA)
        self.assertEqual(constant("SWEEP_LABEL_TOP"), builder.FULL_DOMAIN_SWEEP["label_band_top"])
        self.assertEqual(builder.FULL_DOMAIN_SWEEP["data_domain"], builder.FULL_DOMAIN_SWEEP["frame_data_domain"] + ", no mirroring")
        for target in builder.TARGETS:
            contract = json.loads((builder.TEMPLATES / "contracts" / (target + ".json")).read_text())
            expected = builder.FULL_DOMAIN_SWEEP if target in builder.SWEEPS else builder.FULL_DOMAIN_STILLS if target in builder.STILLS else None
            self.assertEqual(contract.get("full_domain"), expected, target)
            if target in builder.CP_SWEEP:
                self.assertEqual(contract["data_domain"], builder.CP_SWEEP_POLICY["data_domain"])
            elif target not in builder.BOTTOM_STILLS + builder.REAR_WING_STILLS + builder.RADIATOR_STILLS:
                self.assertEqual(contract["data_domain"], "actual simulated half-domain, no mirroring")

    def test_builder_refuses_a_contract_with_another_full_domain_policy(self):
        # Works on a private copy of the templates; the shared contract is never rewritten, so a concurrent build is unaffected.
        source = dict(job_id="72000123", path="/scratch/cfdreader/aero/coarse/results/72000123/result.sim",
                      sha256="c" * 64, bytes=123456789, iteration=1500, cells=35200427)
        shared = (builder.TEMPLATES / "contracts" / "pressure-x.json").read_bytes()
        templates = self.root / "templates"
        shutil.copytree(builder.TEMPLATES, templates)
        path = templates / "contracts" / "pressure-x.json"
        with patch.object(builder, "TEMPLATES", templates):
            builder.prepare(source, "pressure-x", self.root / "package-copy")
            for wrong in (dict(builder.FULL_DOMAIN_SWEEP, legend_position=[0.64, 0.24]), dict(builder.FULL_DOMAIN_SWEEP, tolerance_m=0.5), None):
                contract = json.loads(shared)
                if wrong is None:
                    del contract["full_domain"]
                else:
                    contract["full_domain"] = wrong
                path.write_text(json.dumps(contract), encoding="utf-8", newline="\n")
                with self.assertRaisesRegex(ValueError, "full-domain policy"):
                    builder.prepare(source, "pressure-x", self.root / ("package-%d" % len(list(self.root.iterdir()))))
        self.assertEqual((builder.TEMPLATES / "contracts" / "pressure-x.json").read_bytes(), shared)

    def test_former_symmetry_plane_wall_is_tunnel_not_car(self):
        # the team's first full-domain run: External Flow keeps the car and the old y=0 boundary as a slip wall, beside radiator/fan.
        helpers = JAVA[JAVA.index("  // Car parts. CAR_NAMES"):JAVA.index("  // The mirror for a half-car bottom still.")]
        helpers += next(line for line in JAVA.splitlines() if line.startswith("  private static Map<String,Object> map(")) + "\n"
        helpers += JAVA[JAVA.index("  private static String json("):JAVA.index("  private Object named(")]
        harness = r"""
import java.util.*;
public class TunnelWalls {
  static class NamedObject { String name; NamedObject(String n){name=n;} String getPresentationName(){return name;} }
  static class WallBoundary {}
  static class Boundary extends NamedObject { Boundary(String n){super(n);} Object getBoundaryType(){return new WallBoundary();} }
  static class FluidRegion {} static class PorousRegion {}
  static class Region extends NamedObject { Object type; List<Boundary> rows=new ArrayList<>(); Region(String n,Object t,String... b){super(n);type=t;for(String x:b)rows.add(new Boundary(x));}
    Region getBoundaryManager(){return this;} List<Boundary> getObjects(){return rows;} Object getRegionType(){return type;} }
HELPERS
  public static void main(String[] args){
    List<String> names=new ArrayList<>(CAR_NAMES);names.addAll(List.of("Inlet","Outlet","Ground","Sky","Far Wall","Former Sym Plane"));
    Region flow=new Region("External Flow",new FluidRegion(),names.toArray(new String[0]));
    CarParts parts=carParts(List.of(flow,new Region("Radiator",new PorousRegion()),new Region("Fan",new PorousRegion())));
    System.out.println(parts.extras+" "+parts.surfaces.size()+" "+parts.jsonField().isEmpty());
    flow.rows.add(new Boundary("Port Side Wall"));parts=carParts(List.of(flow));
    System.out.println(nonCarBounds(parts));
  }
}
""".replace("HELPERS", helpers)
        out = run_java(self.root, {"TunnelWalls": harness})["TunnelWalls"].splitlines()
        self.assertEqual(out[0], "[] 13 true")
        self.assertTrue(out[1].startswith("Non-car bounds; extra car surfaces [Port Side Wall] are framed with the car"), out[1])

    def test_mesh_x_sweep_uses_this_domain_rule_byte_for_byte(self):
        # The mesh X sweep renders a full domain too (the team, 2026-11-25); it must never disagree with this macro on full or half.
        # mesh/test_full_domain.py runs both copies on the same cases; this side pins the copy from the field.
        shared = (JAVA[JAVA.index("  static final double DOMAIN_Y0_TOLERANCE_M"):JAVA.index("  static String dataDomain(")]
                  + JAVA[JAVA.index("  static List<Region> fluidRegions("):JAVA.index("  static List<String> regionNames(")]
                  + JAVA[JAVA.index("  private static Map<String,Object> simulatedDomain("):JAVA.index("  // The fluid volume's attitude (ATTITUDE_PARAMETERS)")])
        begin, end = "  // Begin shared domain rule\n", "  // End shared domain rule\n"
        self.assertEqual(MESH_JAVA[MESH_JAVA.index(begin) + len(begin):MESH_JAVA.index(end)], shared)
        decide = MESH_JAVA.index("Map<String,Object> domain=simulatedDomain(gallery,fluidRegions(regions),car);")
        self.assertLess(decide, MESH_JAVA.index('throw new IllegalStateException("Unexpected physical half-car bounds")'))
        self.assertLess(decide, MESH_JAVA.index("printAndWait(", MESH_JAVA.index("  private void export()")))


if __name__ == "__main__":
    unittest.main()
