"""cp-sweep target: contract, package and the macro's STAR-free helpers. No STAR, network or Fir."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import builder

SOURCE = {"job_id": "6430019", "path": "/scratch/cfdops/aero/desktop-5dc9bb1b/results/6430019/result.sim",
          "sha256": "a" * 64, "bytes": 27767643063, "iteration": 2500, "cells": 94389205}
JAVA = (builder.TEMPLATES / "ExportResultSweep4K.java").read_text(encoding="utf-8")
HELPERS = JAVA[JAVA.index("  // Cp sweep helpers"):JAVA.index("  // End Cp sweep helpers")]
MODEL = Path(__file__).resolve().parents[3] / "postprocess/shared/cp-sweep-model.mjs"
JDK = shutil.which("javac") and shutil.which("java")


def run_helpers(root, main, extra=""):
    source = "import java.util.*;\npublic class CpHelpers {\n" + HELPERS + extra + "  public static void main(String[] args){\n" + main + "  }\n}\n"
    root.mkdir(parents=True, exist_ok=True)
    (root / "CpHelpers.java").write_text(source, encoding="utf-8")
    subprocess.run(["javac", "-d", str(root), str(root / "CpHelpers.java")], check=True, capture_output=True)
    return subprocess.run(["java", "-cp", str(root), "CpHelpers"], check=True, capture_output=True, text=True).stdout.splitlines()


class CpSweepTargetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_contract_binds_builder_policy_and_macro_constants(self):
        contract = json.loads((builder.TEMPLATES / "contracts/cp-sweep.json").read_text())
        self.assertEqual(contract["sweep_id"], "cp-sweep")
        for key, value in builder.CP_SWEEP_POLICY.items():
            self.assertEqual(contract[key], value, key)
        stations, quant, outputs = contract["stations"], contract["quant"], contract["outputs"]
        for name, value in (("CP_DY", stations["dy_m"]), ("CP_EDGE_INSET", stations["edge_inset_m"]),
                            ("CP_QUANT_X", quant["x_m"]), ("CP_QUANT_VALUE", quant["value"])):
            found = re.findall(r"\b%s=([-0-9.e]+)[,;]" % name, JAVA)
            self.assertEqual(len(found), 1, name)
            self.assertEqual(float(found[0]), value, name)
        self.assertIn("CP_MAX_STATIONS=%d," % stations["max_stations"], JAVA)
        self.assertIn('CP_STATIONS_FILE="%s"' % outputs["stations"], JAVA)
        self.assertIn('CP_REFERENCE_FILE="%s"' % outputs["reference"], JAVA)
        self.assertIn('CP_MANIFEST="%s"' % outputs["manifest"], JAVA)
        self.assertIn('CP_PARAMETER="%s"' % contract["parameter"]["name"], JAVA)
        # The website decoder uses the same quantisation.
        model = MODEL.read_text(encoding="utf-8")
        self.assertIn("DEFAULT_QUANT = Object.freeze({x_m: 1e-4, value: 1e-3})", model)

    def test_package_is_automatic_encoder_free_and_inside_the_media_job_cap(self):
        plan = builder.prepare(SOURCE, "cp-sweep", self.root / "pkg", auto=True)
        self.assertIsNone(plan["encoder"])
        self.assertTrue(plan["auto_accept"])
        manifest = json.loads((self.root / "pkg/manifest.json").read_text())
        self.assertFalse(manifest["video_encoder"])
        self.assertNotIn("preview_indices", manifest)
        self.assertEqual(manifest["outputs"], builder.CP_SWEEP_POLICY["outputs"])
        job = (self.root / "pkg/job.sh").read_text()
        # Pipeline job 6619047 on this 94 M cell half car took 7.2 min (7.64 core-h): 15 min, 16 core-h at most.
        for line in ("--cpus-per-task=64", "--mem=240G", "--time=00:15:00"):
            self.assertIn(line, job)
        allocation = builder.render_allocation("cp-sweep", auto=True, cells=SOURCE["cells"])
        self.assertEqual((allocation["kind"], allocation["mpi_ranks"], allocation["minutes"]), ("cp-sweep", 40, 15))
        self.assertAlmostEqual(allocation["core_hour_cap"], 64 * 15 / 60)
        # A larger source (a 200 M cell full domain sweeps both sides, each station slower) gets 30 min, 32 core-h at most.
        large = builder.render_allocation("cp-sweep", auto=True, cells=200_000_000)
        self.assertEqual((large["minutes"], large["runner_deadline"]), (30, 30 * 60 - 60))
        self.assertAlmostEqual(large["core_hour_cap"], 64 * 30 / 60)
        self.assertEqual(builder.render_allocation("cp-sweep", auto=True, cells=builder.CP_SWEEP_LARGE_CELLS)["minutes"], 15)
        self.assertIn("--time=00:30:00", (builder.prepare(dict(SOURCE, cells=200_000_000), "cp-sweep", self.root / "large", auto=True) and
                                          (self.root / "large/job.sh").read_text()))
        for each in (allocation, large):
            self.assertLessEqual(each["core_hour_cap"], builder.MEDIA_JOB_CAP_CORE_HOURS)
        # The macro dispatches the target before any car, scene or region contract is read.
        dispatch = JAVA.index('if(env("AERO_SWEEP_ID").equals(CP_SWEEP)){exportCpSweep(')
        self.assertLess(dispatch, JAVA.index("CarParts parts=carParts(regions);List<NamedObject> car=parts.surfaces;Region fluid=parts.region;"))

    def test_builder_refuses_a_cp_contract_with_another_policy(self):
        original = (builder.TEMPLATES / "contracts/cp-sweep.json").read_text()
        contract = json.loads(original)
        contract["stations"]["dy_m"] = 0.02
        try:
            (builder.TEMPLATES / "contracts/cp-sweep.json").write_text(json.dumps(contract, indent=2) + "\n")
            with self.assertRaisesRegex(ValueError, "Cp sweep contract differs"):
                builder.prepare(SOURCE, "cp-sweep", self.root / "bad", auto=True)
        finally:
            (builder.TEMPLATES / "contracts/cp-sweep.json").write_text(original, newline="\n")

    def test_macro_skips_cleanly_and_never_saves(self):
        method = JAVA[JAVA.index("  private void exportCpSweep("):JAVA.index("  private String cpConfig(")]
        self.assertIn('config.putAll(map("status","skipped","reason",skip));', method)
        self.assertIn("cpFinish(out,mode,config,null,null,iteration,volume,sim);\n      return;", method)
        # Origins are restored and the two temporary reports removed; nothing in the macro saves a sim.
        self.assertIn("sim.getReportManager().removeObjects(lowReport,highReport);", method)
        self.assertIn("p.getOriginCoordinate().setCoordinate(metres,metres,metres,new DoubleVector(origins.get(p)));", method)
        self.assertNotRegex(JAVA, r"\.saveState\(|\.save\(")
        finish = JAVA[JAVA.index("  private void cpFinish("):JAVA.index("  // Velocity sweep look:")]
        self.assertLess(finish.index("acceptedConfig(out,fingerprint);"), finish.index("CP_MANIFEST"))
        self.assertLess(finish.index("CP_MANIFEST"), finish.index('mode+"-complete"'))

    @unittest.skipUnless(JDK, "JDK not installed")
    def test_station_grid_domain_and_bounds(self):
        main = "".join([
            # A half car from -0.705 m to the symmetry plane, saved plane at -0.39 m.
            'long[] h=cpStations(-0.705,-2E-6,CP_DY,CP_EDGE_INSET,-0.39,Double.NaN);',
            'System.out.println(h.length+" "+h[0]+" "+h[h.length-1]);',
            # A full domain sweeps both sides, through the centreline.
            'long[] f=cpStations(-0.705,0.705,CP_DY,CP_EDGE_INSET,-0.39,-0.3955);',
            'System.out.println(f.length+" "+f[0]+" "+f[f.length-1]+" "+Arrays.binarySearch(f,0L)+" "+(Arrays.binarySearch(f,-395500L)>=0));',
            # -50 mm and -10 mm lie within the 0.5 mm inset of the -50.3 mm and -9.8 mm edges, so are left out.
            'long[] e=cpStations(-0.0503,-0.0098,CP_DY,CP_EDGE_INSET);System.out.println(Arrays.toString(e));',
            'System.out.println(cpDomain(-0.705,-2e-6,CP_SIDE_TOLERANCE)+" "+cpDomain(-0.7,0.7,CP_SIDE_TOLERANCE)+" "+cpDomain(2e-6,0.7,CP_SIDE_TOLERANCE)+" "+cpDomain(-0.7,-0.2,CP_SIDE_TOLERANCE));',
            'for(double[] bad:new double[][]{{0,0,0.01},{Double.NaN,1,0.01},{-1,1,1e-4},{-3,3,0.01}}){',
            '  try{cpStations(bad[0],bad[1],bad[2],CP_EDGE_INSET);System.out.println("accepted");}catch(IllegalStateException x){System.out.println("refused");}}',
        ])
        lines = run_helpers(self.root / "grid", main)
        self.assertEqual(lines[0], "70 -700000 -10000")
        count, first, last, zero, parameter = lines[1].split()
        self.assertEqual((count, first, last, parameter), ("142", "-700000", "700000", "true"))
        self.assertGreaterEqual(int(zero), 0)
        self.assertEqual(lines[2], "[-40000, -30000, -20000]")
        self.assertEqual(lines[3], "half full half one-side")
        self.assertEqual(lines[4:], ["refused", "refused", "refused", "refused"])

    @unittest.skipUnless(JDK, "JDK not installed")
    def test_only_a_streamwise_x_axis_qualifies_and_a_stale_cp_plot_y_falls_back(self):
        # Review of PR #290, items 5 and 6. On f9b8dc8 a saved Cp vs z plot qualified, and Cp_Plot_Y = 0 on a half car became the
        # first station, on the degenerate symmetry plane.
        main = "".join([
            'System.out.println(cpStreamwise("DIRECTION",new double[]{1,0,0}));',
            'System.out.println(cpStreamwise("DIRECTION",new double[]{2,0,0}));',
            'System.out.println(cpStreamwise("DIRECTION",new double[]{0,0,1}));',
            'System.out.println(cpStreamwise("DIRECTION",new double[]{-1,0,0}));',
            'System.out.println(cpStreamwise("SCALAR",new double[]{1,0,0}));',
            'System.out.println(cpStreamwise("DIRECTION",null));',
            # Half car (-0.705 m to the symmetry plane): 0 and anything inside the 0.5 mm inset fall back; full domain keeps 0.
            'for(double y:new double[]{0,-0.0004,-0.0006,-0.39,-0.7044,-0.71,Double.NaN})System.out.print(cpParameterUsable(y,-0.705,-2e-6,CP_EDGE_INSET)+" ");',
            'System.out.println();System.out.println(cpParameterUsable(0,-0.705,0.705,CP_EDGE_INSET));',
        ])
        lines = run_helpers(self.root / "axes", main)
        self.assertEqual(lines[0], "null")
        self.assertEqual(lines[1], "null")
        self.assertIn("not the streamwise [1, 0, 0]", lines[2])
        self.assertIn("not the streamwise [1, 0, 0]", lines[3])
        self.assertIn("not a position along a direction", lines[4])
        self.assertEqual(lines[5], "x axis has no direction")
        self.assertEqual(lines[6].split(), ["false", "false", "true", "true", "true", "false", "false"])
        self.assertEqual(lines[7], "true")
        method = JAVA[JAVA.index("  private static Map<String,Object> cpSeries("):JAVA.index("  // Writes the skip or the sweep.")]
        self.assertIn('String streamwise=cpStreamwise((String)s.get("x_mode"),(double[])s.get("x_direction"));', method)
        sweep = JAVA[JAVA.index("  private void exportCpSweep("):JAVA.index("  private String cpConfig(")]
        self.assertLess(sweep.index("cpParameterUsable(parameterY,lowY,highY,CP_EDGE_INSET)"), sweep.index("long[] stations=cpStations("))

    @unittest.skipUnless(JDK, "JDK not installed")
    def test_star_csv_padding_nulls_and_labels(self):
        csv = ('"Cp Plot Plane FOR RW: Direction [1,0,0] (m)","Cp Plot Plane FOR RW: Pressure Coefficient",'
               '"Cp Plot Plane FOR UT: Direction [1,0,0] (m)","Cp Plot Plane FOR UT: Pressure Coefficient",'
               '"Plane for Cp outline: Direction [1,0,0] (m)","Plane for Cp outline: Scaled Position for Cp Plot"\\n'
               '-1.45,0.74,null,null,-1.45,-2.5\\n-1.46,0.75,null,null,-1.46,-2.51\\n-1.46,0.75,null,null,-1.47,-2.52\\n-1.46,0.75,null,null,-1.48,-2.53\\n')
        main = ('List<String> l=new ArrayList<>();List<Integer> p=new ArrayList<>();List<double[]> s=cpParseCsv("%s",l,p);'
                'System.out.println(l);System.out.println(p);for(double[] a:s)System.out.println(Arrays.toString(a));'
                'try{cpParseCsv("\\"a: x\\",\\"a: Cp\\"\\n0.1,abc\\n",new ArrayList<>(),new ArrayList<>());System.out.println("accepted");}'
                'catch(IllegalStateException x){System.out.println("refused");}' % csv.replace('"', '\\"'))
        lines = run_helpers(self.root / "csv", main)
        self.assertEqual(lines[0], "[Cp Plot Plane FOR RW, Cp Plot Plane FOR UT, Plane for Cp outline]")
        self.assertEqual(lines[1], "[2, 0, 0]")
        self.assertEqual(lines[2], "[-1.45, 0.74, -1.46, 0.75]")
        self.assertEqual(lines[3], "[]")
        self.assertEqual(lines[4], "[-1.45, -2.5, -1.46, -2.51, -1.47, -2.52, -1.48, -2.53]")
        self.assertEqual(lines[5], "refused")

    @unittest.skipUnless(JDK and shutil.which("node"), "JDK or Node.js not installed")
    def test_macro_packing_is_byte_identical_to_the_website_decoder(self):
        points = [-1.7123456789, 0.81, 0.8765432198, -2.3499, 0.00005, -0.0005, 3.2766, 32.766, -3.2767, -32.767]
        literal = ",".join(repr(p) for p in points)
        java = run_helpers(self.root / "pack", 'System.out.println(cpPack(new double[]{%s},CP_QUANT_X,CP_QUANT_VALUE));'
                                               'for(double v:new double[]{3.2768,Double.NaN}){try{cpPack(new double[]{v,0},CP_QUANT_X,CP_QUANT_VALUE);System.out.println("accepted");}'
                                               'catch(IllegalStateException x){System.out.println("refused");}}' % literal)
        script = ("import {packPoints, unpackPoints} from %s;\n"
                  "const p = %s; const b = packPoints(p); console.log(b); console.log(JSON.stringify(Array.from(unpackPoints(b))));\n"
                  % (json.dumps(MODEL.as_uri()), json.dumps(points)))
        (self.root / "pack.mjs").write_text(script, encoding="utf-8")
        node = subprocess.run(["node", str(self.root / "pack.mjs")], check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(java[0], node[0])
        decoded = json.loads(node[1])
        for i, (value, back) in enumerate(zip(points, decoded)):
            self.assertLessEqual(abs(value - back), (1e-4 if i % 2 == 0 else 1e-3) / 2 + 1e-12)
        self.assertEqual(java[1:], ["refused", "refused"])

    @unittest.skipUnless(JDK, "JDK not installed")
    def test_cp_pack_clips_and_counts_out_of_range_cp_values_without_clipping_x(self):
        main = (
            'int[] c = new int[1];'
            'String b = cpPack(new double[]{0.5, 75.125, 0.6, -50.123, 0.7, 1.25}, CP_QUANT_X, CP_QUANT_VALUE, c);'
            'byte[] raw = Base64.getDecoder().decode(b);'
            'java.nio.ByteBuffer buf = java.nio.ByteBuffer.wrap(raw).order(java.nio.ByteOrder.LITTLE_ENDIAN);'
            'System.out.println(c[0]);'
            'for (int i = 0; i < 6; i++) System.out.print(buf.getShort() + " ");'
            'System.out.println();'
            'try { cpPack(new double[]{4.0, 0.5}, CP_QUANT_X, CP_QUANT_VALUE, c); System.out.println("x-accepted"); }'
            'catch (IllegalStateException e) { System.out.println("x-refused"); }'
            # Extreme values saturating Math.round() to Long.MIN_VALUE / Long.MAX_VALUE must not overflow Math.abs (#316).
            'int[] extremeClipped = new int[1];'
            'String eb = cpPack(new double[]{0.1, -1e16, 0.2, 1e16, 0.3, -1e30, 0.4, 1e30}, CP_QUANT_X, CP_QUANT_VALUE, extremeClipped);'
            'java.nio.ByteBuffer ebuf = java.nio.ByteBuffer.wrap(Base64.getDecoder().decode(eb)).order(java.nio.ByteOrder.LITTLE_ENDIAN);'
            'System.out.println(extremeClipped[0]);'
            'for (int i = 0; i < 8; i++) System.out.print(ebuf.getShort() + " ");'
            'System.out.println();'
            'for (double ex : new double[]{-1e16, 1e16, -1e30, 1e30}) {'
            '  try { cpPack(new double[]{ex, 0.0}, CP_QUANT_X, CP_QUANT_VALUE, extremeClipped); System.out.println("ex-accepted"); }'
            '  catch (IllegalStateException e) { System.out.println("ex-refused"); }'
            '}'
        )
        lines = run_helpers(self.root / "clip", main)
        self.assertEqual(lines[0], "2")
        self.assertEqual(lines[1].split(), ["5000", "32767", "6000", "-32767", "7000", "1250"])
        self.assertEqual(lines[2], "x-refused")
        self.assertEqual(lines[3], "4")
        self.assertEqual(lines[4].split(), ["1000", "-32767", "2000", "32767", "3000", "-32767", "4000", "32767"])
        self.assertEqual(lines[5:], ["ex-refused", "ex-refused", "ex-refused", "ex-refused"])
        sweep = JAVA[JAVA.index("  private void exportCpSweep("):JAVA.index("  private String cpConfig(")]
        self.assertIn('"clipped_values",totalClipped', sweep)
        self.assertIn('"clipped_values",clipped', sweep)

    @unittest.skipUnless(JDK, "JDK not installed")
    def test_cp_sweep_never_swallows_failed_reads_or_skips_ambiguous_plots(self):
        # Reflection failures (other than NoSuchMethodException) must fail the job, not masquerade as empty data sets (#308).
        refl = JAVA[JAVA.index("  private static List<Object> cpDataSets("):JAVA.index("  private static void cpExportPlot(")]
        self.assertIn("catch(NoSuchMethodException", refl)
        self.assertIn('throw new IllegalStateException("Failed to read data sets', refl)
        self.assertIn('throw new IllegalStateException("Failed to read "+name', refl)
        self.assertNotIn("catch(ReflectiveOperationException e){}", refl)
        self.assertNotIn("catch(ReflectiveOperationException e){return null;}", refl)
        series_method = JAVA[JAVA.index("  private static Map<String,Object> cpSeries("):JAVA.index("  // Writes the skip or the sweep.")]
        self.assertIn("List<Object> parts=cpPartGroupObjects(ds);", series_method)
        # Unreadable plot selectors / null part groups must fail rather than silently writing a terminal skip (#308).
        extra = (
            '  public static class NoPartGroup {}\n'
            '  public static class NullPartGroup { public Object getPartGroup() { return null; } }\n'
            '  public static class ThrowingPartGroup { public Object getPartGroup() { throw new RuntimeException(\"rpc\"); } }\n'
            '  public static class BadSelectorNoMethod {}\n'
            '  public static class NullObjectsSelector { public Object getObjects() { return null; } }\n'
            '  public static class NonCollectionSelector { public Object getObjects() { return \"not-a-collection\"; } }\n'
            '  public static class ThrowingSelector { public Object getObjects() { throw new RuntimeException(\"rpc\"); } }\n'
            '  public static class GoodSelector { public Collection<Object> getObjects() { return List.of(\"secA\"); } }\n'
            '  public static class DsWithSelector { private final Object s; public DsWithSelector(Object s) { this.s = s; } public Object getPartGroup() { return s; } }\n'
        )
        selector_main = (
            'System.out.println(cpPartGroupObjects(new NoPartGroup()));'
            'System.out.println(cpPartGroupObjects(new DsWithSelector(new GoodSelector())));'
            'for (Object bad : new Object[]{null, new NullPartGroup(), new ThrowingPartGroup(), '
            '    new DsWithSelector(new BadSelectorNoMethod()), new DsWithSelector(new NullObjectsSelector()), '
            '    new DsWithSelector(new NonCollectionSelector()), new DsWithSelector(new ThrowingSelector())}) {'
            '  try { cpPartGroupObjects(bad); System.out.println("accepted"); }'
            '  catch (IllegalStateException e) { System.out.println("threw"); }'
            '}'
            'try { cpObjects(null); System.out.println("null-sel-accepted"); }'
            'catch (IllegalStateException e) { System.out.println("null-sel-threw"); }'
        )
        sel_lines = run_helpers(self.root / "selector", selector_main, extra=extra)
        self.assertEqual(sel_lines, ["[]", "[secA]", "threw", "threw", "threw", "threw", "threw", "threw", "threw", "null-sel-threw"])
        # Multiple qualifying plots without a unique Cp title must throw, not write a permanent terminal skip (#308).
        main = (
            'System.out.println(cpSelectPlot(List.of(), List.of()));'
            'System.out.println(cpSelectPlot(List.of("Plot A"), List.of("Anything")));'
            'System.out.println(cpSelectPlot(List.of("Plot A", "Plot B"), List.of("Other", "Cp vs x")));'
            'try { cpSelectPlot(List.of("Cp 1", "Cp 2"), List.of("Cp", "Cp")); System.out.println("accepted"); }'
            'catch (IllegalStateException e) { System.out.println("ambiguous-threw"); }'
            'try { cpSelectPlot(List.of("Plot 1", "Plot 2"), List.of("Pressure", "Pressure")); System.out.println("accepted"); }'
            'catch (IllegalStateException e) { System.out.println("untitled-threw"); }'
        )
        lines = run_helpers(self.root / "select", main)
        self.assertEqual(lines, ["-1", "0", "1", "ambiguous-threw", "untitled-threw"])


if __name__ == "__main__":
    unittest.main()
