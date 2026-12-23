"""Compile/run the macro's actual pure-Java discovery helper without STAR."""
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE=Path(__file__).resolve().parent


class DiscoveryTests(unittest.TestCase):
    def test_javac_name_discovery_success_missing_ambiguous_and_exact_override(self):
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        helper=text[text.index('final class NameDiscovery {'):]
        probe='''import java.util.*;
public class DiscoveryProbe {
  public static void main(String[] args){
    var names=Arrays.asList("UC27 Floor", "Front Wheels", "Ground");
    if(!NameDiscovery.choose(names,x->x,"front",null,"Front Tires","Front Wheels").equals("Front Wheels"))throw new AssertionError();
    if(!NameDiscovery.choose(names,x->x,"ground","UC27 Floor","Ground").equals("UC27 Floor"))throw new AssertionError();
    try{NameDiscovery.choose(names,x->x,"symmetry",null,"Sym Plane");throw new AssertionError();}
    catch(IllegalStateException e){if(!e.getMessage().contains("Required symmetry name")||!e.getMessage().contains("found 0")||!e.getMessage().contains("target.names.symmetry")||!e.getMessage().contains("available="))throw new AssertionError(e);}
    try{NameDiscovery.choose(Arrays.asList("Ground","Floor"),x->x,"ground",null,"Ground","Floor");throw new AssertionError();}
    catch(IllegalStateException e){if(!e.getMessage().contains("found 2"))throw new AssertionError(e);}
    String[] aliases={"Region 1","Fluid","Fluid Domain","Domain"};
    // Single region: unchanged alias rule, whatever owns the car boundaries.
    if(!NameDiscovery.mainRegion(List.of("Region 1"),x->x,List.of("Region 1"),null,aliases).equals("Region 1"))throw new AssertionError();
    try{NameDiscovery.mainRegion(List.of("Air"),x->x,List.of("Air"),null,aliases);throw new AssertionError();}
    catch(IllegalStateException e){if(!e.getMessage().contains("Required region name"))throw new AssertionError(e);}
    // Multi-region (porous radiator/fan): the one region owning the car boundaries, any name or order.
    var multi=List.of("Radiator","Air","Fan");
    if(!NameDiscovery.mainRegion(multi,x->x,List.of("Air","Air","Air"),null,aliases).equals("Air"))throw new AssertionError();
    if(!NameDiscovery.mainRegion(List.of("Radiator","Region 1"),x->x,List.of("Region 1"),null,aliases).equals("Region 1"))throw new AssertionError();
    if(!NameDiscovery.mainRegion(List.of("Radiator","Fluid"),x->x,List.of(),null,aliases).equals("Fluid"))throw new AssertionError("no owners falls back to aliases");
    if(!NameDiscovery.mainRegion(multi,x->x,List.of("Air"),"Radiator",aliases).equals("Radiator"))throw new AssertionError("exact override wins");
    try{NameDiscovery.mainRegion(multi,x->x,List.of("Air","Radiator"),null,aliases);throw new AssertionError();}
    catch(IllegalStateException e){if(!e.getMessage().contains("exactly one region")||!e.getMessage().contains("[Air, Radiator]")||!e.getMessage().contains("target.names.region"))throw new AssertionError(e);}
    try{NameDiscovery.mainRegion(multi,x->x,List.of(),null,aliases);throw new AssertionError();}
    catch(IllegalStateException e){if(!e.getMessage().contains("found 0"))throw new AssertionError(e);}
    System.out.println("javac discovery helper: exact/alias/missing/ambiguous checks passed");
  }
}'''
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'NameDiscovery.java').write_text('import java.util.*;\nimport java.util.function.Function;\n'+helper)
            (root/'DiscoveryProbe.java').write_text(probe)
            compile_result=subprocess.run(['javac','-d',str(root),str(root/'NameDiscovery.java'),str(root/'DiscoveryProbe.java')],capture_output=True,text=True)
            self.assertEqual(compile_result.returncode,0,compile_result.stderr)
            result=subprocess.run(['java','-cp',str(root),'DiscoveryProbe'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_javac_cooling_rows_kinds_labels_units_and_bounds(self):
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        helper=text[text.index('final class CoolingReports {'):text.index('/** Pure name selection;')]
        probe='''import java.util.*;
public class CoolingProbe {
  static void check(boolean ok,String message){if(!ok)throw new AssertionError(message);}
  static boolean near(Object actual,double expected){return Math.abs((Double)actual-expected)<=1e-12*Math.max(1,Math.abs(expected));}
  static Map<String,Object> flow(String name,double value,Map<String,Object> evidence){return CoolingReports.row(name,"star.flow.MassFlowReport",1,-1,value,"kg/s",1,0,null,evidence);}
  public static void main(String[] args){
    double[][] bounds={{-.65,-.52,.06},{-.65,-.34,.35}};
    Map<String,Object> evidence=new LinkedHashMap<>();
    Map<String,Object> flow=CoolingReports.row("Radiator Upstream Mass Flow","star.flow.MassFlowReport",1,-1,420,"g/s",.001,0,bounds,evidence);
    check(flow.get("kind").equals("mass-flow")&&flow.get("si_unit").equals("kg/s")&&flow.get("unit").equals("g/s"),"mass flow kind/units");
    check((Double)flow.get("value")==420&&near(flow.get("si_value"),.42)&&flow.get("parts_bounds_m")==bounds,"values are kept, never scaled");
    check(evidence.get("status").equals("available")&&evidence.get("row")==flow,"evidence row");
    Map<String,Object> drop=CoolingReports.row("Radiator Pressure Drop","star.energy.PressureDropReport",1,1,180,"Pa",1,0,null,new HashMap<>());
    check(drop.get("kind").equals("pressure-drop")&&drop.get("si_unit").equals("Pa")&&drop.get("parts_bounds_m")==null,"pressure drop");
    // Unit conversion from non-SI saved units, through the same expression the macro uses (STAR's (v+offset)*conversion).
    check(near(CoolingReports.row("R","star.flow.MassFlowReport",1,-1,25.2,"kg/min",1.0/60,0,null,new HashMap<>()).get("si_value"),.42),"kg/min");
    check(near(CoolingReports.row("R","star.flow.MassFlowReport",1,-1,55.5,"lb/min",0.45359237/60,0,null,new HashMap<>()).get("si_value"),55.5*0.45359237/60),"lb/min");
    check(near(CoolingReports.row("R","star.energy.PressureDropReport",1,1,.18,"kPa",1000,0,null,new HashMap<>()).get("si_value"),180),"kPa");
    check(near(CoolingReports.row("R","star.energy.PressureDropReport",1,1,.0261,"psi",6894.757293168,0,null,new HashMap<>()).get("si_value"),.0261*6894.757293168),"psi");
    check(near(CoolingReports.si(-2,1000,0),-2000)&&Double.isNaN(CoolingReports.si(1,1,273.15))&&Double.isNaN(CoolingReports.si(1,0,0))&&Double.isNaN(CoolingReports.si(1,Double.NaN,0)),"si expression");
    Map<String,Object> e=new HashMap<>();check(CoolingReports.row("R","star.flow.MassFlowReport",1,-1,1,"degC/s",1,273.15,null,e)==null&&e.get("reason").equals("unit-conversion"),"offset units refused");
    // An empty selection is refused rather than shown as a real 0: main selection, or a pressure drop's low-pressure side.
    for(int[] parts:new int[][]{{0,-1},{0,1},{1,0},{-1,-1}}){Map<String,Object> s=new HashMap<>();
      check(CoolingReports.row("R",parts[1]<0?"star.flow.MassFlowReport":"star.energy.PressureDropReport",parts[0],parts[1],0,"kg/s",1,0,null,s)==null
        &&s.get("reason").equals(parts[0]<0?"selection-unknown":"empty-selection"),"selection "+parts[0]+","+parts[1]);}
    String[][] refused={{"star.flow.ForceReport","Radiator","kg/s","1","unsupported-class"},{"star.flow.MassFlowReport","","kg/s","1","name"},
      {"star.flow.MassFlowReport","Bad\\nname","kg/s","1","name"},{"star.flow.MassFlowReport","x".repeat(81),"kg/s","1","name"},
      {"star.flow.MassFlowReport","Radiator","","1","unit"},{"star.flow.MassFlowReport","Radiator","u".repeat(17),"1","unit"},
      {"star.flow.MassFlowReport","Radiator","kg/s","NaN","non-finite"}};
    for(String[] r:refused){Map<String,Object> x=new HashMap<>();
      check(CoolingReports.row(r[1],r[0],1,-1,Double.parseDouble(r[3]),r[2],1,0,bounds,x)==null&&x.get("status").equals("unavailable")&&x.get("reason").equals(r[4]),r[4]);}
    check(CoolingReports.row("Radiator","star.flow.MassFlowReport",1,-1,1,"kg/s",1,0,new double[][]{{0,0,0},{0,-1,0}},new HashMap<>()).get("parts_bounds_m")==null,"inverted bounds dropped");
    check(flow("x".repeat(80),-0.1,new HashMap<>())!=null,"80 characters and a saved negative sign pass");
    // Sol's case: eight failing reports followed by one valid mass flow. The cap applies to emitted rows, not examination.
    List<Map<String,Object>> sol=new ArrayList<>();
    for(int i=0;i<8;i++){Map<String,Object> x=new HashMap<>();flow("Broken "+i,Double.NaN,x);sol.add(x);}
    Map<String,Object> last=new HashMap<>();Map<String,Object> valid=flow("Radiator Upstream Mass Flow",.42,last);sol.add(last);
    check(CoolingReports.emitted(sol).equals(List.of(valid))&&CoolingReports.omitted(sol,0)==0,"valid ninth report is emitted");
    // Successes win over failures; successes beyond the cap and unexamined reports are counted, never dropped silently.
    List<Map<String,Object>> many=new ArrayList<>();List<Object> expected=new ArrayList<>();
    for(int i=0;i<3;i++){Map<String,Object> x=new HashMap<>();flow("Broken "+i,Double.NaN,x);many.add(x);}
    for(int i=0;i<10;i++){Map<String,Object> x=new HashMap<>();Map<String,Object> row=flow("Flow "+i,i,x);many.add(x);if(i<8)expected.add(row);}
    check(CoolingReports.emitted(many).equals(expected)&&CoolingReports.omitted(many,0)==2&&CoolingReports.omitted(many,3)==5,"cap and omission count");
    check(CoolingReports.emitted(new ArrayList<>()).isEmpty()&&CoolingReports.omitted(new ArrayList<>(),4)==4,"only unexamined");
    check(CoolingReports.MAX==8&&CoolingReports.EXAMINE>CoolingReports.MAX&&CoolingReports.EXAMINE<=64,"bounds");
    System.out.println("javac cooling helper: kinds, labels, units, conversion, selection, cap and bounds checks passed");
  }
}'''
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'CoolingReports.java').write_text('import java.util.*;\n'+helper)
            (root/'CoolingProbe.java').write_text(probe)
            compile_result=subprocess.run(['javac','-d',str(root),str(root/'CoolingReports.java'),str(root/'CoolingProbe.java')],capture_output=True,text=True)
            self.assertEqual(compile_result.returncode,0,compile_result.stderr)
            result=subprocess.run(['java','-cp',str(root),'CoolingProbe'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_javac_domain_kind_half_full_reasons_record_and_log_line(self):
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        helper=text[text.index('final class DomainKind {'):text.index('/** Pure name selection;')]
        probe='''import java.util.*;
public class DomainProbe {
  static void check(boolean ok,String message){if(!ok)throw new AssertionError(message);}
  public static void main(String[] args){
    // UC27-like car: half car cut on y=0 with its symmetry boundary, and the whole car in a rotated tunnel.
    check("1 symmetry boundary(ies) on y=0".equals(DomainKind.halfReason(1,0,-.718,0,-16.5,0)),"half car");
    check(DomainKind.halfReason(0,0,-.718,.718,-16.5,16.5)==null,"full domain (job 6012719 layout: no symmetry boundary)");
    check("2 symmetry boundary(ies) of unknown extent".equals(DomainKind.halfReason(0,2,-.718,.718,-16.5,16.5)),"unknown extent");
    check("car does not reach 0.1 m to each side of y=0".equals(DomainKind.halfReason(0,0,-.718,.004,-16.5,16.5)),"car a few mm past y=0");
    check("fluid does not extend beyond the car on both sides in y".equals(DomainKind.halfReason(0,0,-.718,.718,-16.5,.72)),"fluid ends at the car");
    check("car or fluid y bounds unreadable".equals(DomainKind.halfReason(0,0,Double.NaN,.718,-16.5,16.5)),"unreadable");
    check(DomainKind.symmetryOnY0(-.004,.004)&&!DomainKind.symmetryOnY0(-16.5,16.5)&&!DomainKind.symmetryOnY0(16.5,16.5),"y=0 plane test; a slip side wall does not count");
    List<Object> walls=new ArrayList<>();
    Map<String,Object> full=DomainKind.record(0,0,-.718,.718,-16.5,16.5,walls);
    check(full.get("kind").equals("full")&&full.get("reason").equals(DomainKind.FULL_REASON)&&full.get("rule").equals(DomainKind.RULE),"full record");
    check(Arrays.equals((double[])full.get("car_y_m"),new double[]{-.718,.718})&&full.get("symmetry_boundaries")==walls,"full evidence");
    Map<String,Object> half=DomainKind.record(1,0,Double.NaN,0,-16.5,0,walls);
    check(half.get("kind").equals("half")&&half.get("car_y_m")==null&&half.get("fluid_y_m")!=null,"unreadable bounds are null, never NaN");
    Map<String,Object> failed=DomainKind.failed("IllegalStateException");
    check(failed.get("kind").equals("half")&&failed.get("reason").equals("domain detection failed (IllegalStateException)")&&!failed.containsKey("car_y_m"),"failed read is a half car");
    check(DomainKind.failed("").get("reason").equals("domain detection failed (RuntimeException)")&&DomainKind.failed("a.b c").get("reason").equals("domain detection failed (RuntimeException)"),"only a plain class name is recorded");
    System.out.println(DomainKind.logLine(full));
    System.out.println(DomainKind.logLine(failed));
  }
}'''
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'DomainKind.java').write_text('import java.util.*;\n'+helper)
            (root/'DomainProbe.java').write_text(probe)
            compile_result=subprocess.run(['javac','-d',str(root),str(root/'DomainKind.java'),str(root/'DomainProbe.java')],capture_output=True,text=True)
            self.assertEqual(compile_result.returncode,0,compile_result.stderr)
            result=subprocess.run(['java','-cp',str(root),'DomainProbe'],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            lines=result.stdout.splitlines()
            self.assertEqual(lines[0],'AERO_DOMAIN_KIND=full car_y=[-0.718, 0.718] fluid_y=[-16.5, 16.5] symmetry_on_y0=0 symmetry_unknown=0 reason=all full-domain conditions hold')
            self.assertEqual(lines[1],'AERO_DOMAIN_KIND=half car_y=unknown fluid_y=unknown symmetry_on_y0=unknown symmetry_unknown=unknown reason=domain detection failed (IllegalStateException)')

    def test_domain_rule_is_the_slice_video_rule(self):
        """The slice videos (PR #280) and these results must never disagree about half and full."""
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        sweep=(HERE.parent/'completed-exports/field/templates/ExportResultSweep4K.java').read_text()
        helper=text[text.index('final class DomainKind {'):text.index('/** Pure name selection;')]
        def body(source,signature):
            start=source.index(signature);return source[start+len(signature):source.index('\n  }\n',start)]
        rename=lambda s:s.replace('DOMAIN_Y0_TOLERANCE_M','Y0_TOLERANCE_M').replace('DOMAIN_FULL_CAR_SIDE_M','FULL_CAR_SIDE_M')
        self.assertIn('static final double DOMAIN_Y0_TOLERANCE_M=.005,DOMAIN_FULL_CAR_SIDE_M=.1;',sweep)
        self.assertIn('static final double Y0_TOLERANCE_M=.005,FULL_CAR_SIDE_M=.1;',helper)
        self.assertEqual(body(helper,'static String halfReason('),rename(body(sweep,'static String domainHalfReason(')))
        self.assertIn(rename('static boolean symmetryOnY0(double lowY,double highY){return Math.abs(lowY)<=DOMAIN_Y0_TOLERANCE_M&&Math.abs(highY)<=DOMAIN_Y0_TOLERANCE_M;}'),helper)
        self.assertIn(sweep[sweep.index('    return "AERO_DOMAIN_KIND="'):sweep.index('\n  }\n',sweep.index('    return "AERO_DOMAIN_KIND="'))],helper)
        self.assertIn('"kind",reason==null?"full":"half","reason",reason==null?"all full-domain conditions hold":reason',sweep)
        self.assertIn('FULL_REASON="all full-domain conditions hold"',helper)
        # The decision text is identical; only the consequence differs (a half car needs its symmetry boundary here).
        rule=lambda s:s[s.index('RULE="full only when'):].split('"')[1]
        self.assertEqual(rule(helper).split('; anything else')[0],rule(sweep).split('; anything else')[0])
        # The sweep's fluid regions and symmetry reads are the ones used here.
        self.assertIn('if(!region.getRegionType().getClass().getSimpleName().contains("Solid"))fluid.add(region);',sweep)
        self.assertIn('if(!region.getRegionType().getClass().getSimpleName().contains("Solid"))fluid.add(region);',text)
        self.assertIn('if(!(boundary.getBoundaryType() instanceof SymmetryBoundary))continue;',text)

    def test_only_a_full_domain_drops_the_symmetry_role(self):
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        block=text[text.index('Map<String,Object> domain=simulatedDomain('):text.index('raw.put("discovery"')]
        # The decision comes first, is logged and recorded, and only "full" skips symmetry discovery.
        self.assertIn('sim.println(DomainKind.logLine(domain));raw.put("simulated_domain",domain);',block)
        self.assertIn('boolean fullDomain="full".equals(domain.get("kind"));',block)
        self.assertIn('Boundary symmetry=fullDomain?null:discover(boundaries,"symmetry","Sym Plane","Symmetry","Symmetry Plane");',block)
        # A half car keeps the unchanged four-role and SymmetryBoundary checks (a missing name still fails in discover()).
        self.assertIn('require(new HashSet<Boundary>(Arrays.asList(ground,symmetry,front,rear)).size()==4,"Required boundary roles must name four distinct saved boundaries");',block)
        self.assertIn('require(symmetry.getBoundaryType().getClass().getName().equals("star.common.SymmetryBoundary"),"Required symmetry boundary has unsupported type: "+symmetry.getPresentationName());',block)
        self.assertIn('if(fullDomain)require(new HashSet<Boundary>(Arrays.asList(ground,front,rear)).size()==3,',block)
        self.assertIn('require(!fullDomain||System.getenv("AERO_NAME_SYMMETRY")==null,',block)
        self.assertNotIn('Former',block)  # a full domain's old y=0 wall is never a symmetry alias
        # The kind and reason reach the candidate; the evidence keeps the full decision record.
        self.assertIn('"domain",map("kind",domain.get("kind"),"reason",domain.get("reason")),"cl",clData,',text)
        self.assertIn('"symmetry",symmetry==null?null:symmetry.getPresentationName(),',text)
        self.assertLess(text.index('raw.put("simulated_domain",domain);'),text.index('Files.write(out.resolve("native-evidence.json")'))
        # A failed read records only the exception class, never its message.
        self.assertIn('return DomainKind.failed(error.getClass().getSimpleName());',text)

    def test_cooling_reports_are_read_only_isolated_bounded_and_published(self):
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        block=text[text.index('// Saved cooling reports'):text.index('raw.put("cooling_reports",coolingEvidence);')]
        # Evaluation only: no report is created or changed, and any failure stays inside this report's catch.
        for forbidden in ('createReport','.set','removeObjects'):self.assertNotIn(forbidden,block)
        self.assertIn('catch(Exception e){evidence.put("status","unavailable");evidence.put("reason","evaluation-failed");}',block)
        # The website cap never stops examination; only the hard EXAMINE bound does, and it is counted.
        self.assertNotIn('CoolingReports.MAX',block)
        self.assertIn('if(coolingEvidence.size()>=CoolingReports.EXAMINE){coolingUnexamined++;continue;}',block)
        # The conversion uses the tested pure expression, and an empty selection is never evaluated.
        self.assertIn('u.getConversion(),u.getOffset()',block);self.assertNotIn('convertInput',block)
        self.assertIn('CoolingReports.selectionReason(selectedParts,lowPressureParts)==null?report.getReportMonitorValue():Double.NaN',block)
        self.assertLess(text.index('raw.put("cooling_reports",coolingEvidence);'),text.index('Files.write(out.resolve("native-evidence.json")'))
        self.assertIn('"geometry",null,"cooling_reports",cooling,"cooling_reports_omitted",coolingOmitted);',text)

    def test_macro_never_solves_or_saves_and_uses_dynamic_reference_velocity(self):
        text=(HERE/'ExtractEngineeringResults.java').read_text()
        for forbidden in ('saveState(', 'initializeSolution(', 'clearSolution(', '.step(', '.run(', 'setReferenceVelocity', 'setReferenceArea'):
            self.assertNotIn(forbidden,text)
        self.assertIn('cl.getReferenceVelocity().getSIValue()',text)
        self.assertIn('cl.getReferenceDensity().getSIValue()',text)
        self.assertIn('Independent origin pitching moment disagrees',text)
        self.assertNotIn('65094690',text)
        self.assertIn('"discovery"',text)
        # The main region is chosen by car-boundary ownership, not by a "Region 1" name.
        self.assertIn('if(part instanceof Boundary b)carOwners.add(b.getRegion());',text)
        self.assertIn('Region fluid=NameDiscovery.mainRegion(regions,',text)


if __name__=='__main__':unittest.main()
