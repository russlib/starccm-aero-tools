import star.common.*;
import star.base.neo.*;
import star.base.report.*;
import star.flow.*;
import star.vis.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.function.Function;
import java.lang.reflect.*;

/** Evaluate existing solution in an immutable-file, private, disposable session. */
public class ExtractEngineeringResults extends StarMacro {
  static final String SOURCE_SHA=env("AERO_SOURCE_SHA256");
  static final long SOURCE_BYTES=Long.parseLong(env("AERO_SOURCE_BYTES"));
  static <T extends NamedObject> T discover(Collection<T> objects,String role,String... aliases){
    return NameDiscovery.choose(objects,NamedObject::getPresentationName,role,System.getenv("AERO_NAME_"+role.toUpperCase(Locale.ROOT)),aliases);
  }
  static void expected(String key,long actual){String value=System.getenv(key);if(value!=null)require(actual==Long.parseLong(value),"Checkpoint mismatch: "+key+" expected "+value+"; actual "+actual);}

  static Map<String,Object> map(Object... pairs){Map<String,Object> m=new LinkedHashMap<>();for(int i=0;i<pairs.length;i+=2)m.put((String)pairs[i],pairs[i+1]);return m;}
  static String sha(byte[] b)throws Exception{StringBuilder s=new StringBuilder();for(byte v:MessageDigest.getInstance("SHA-256").digest(b))s.append(String.format("%02x",v&255));return s.toString();}
  static String env(String n){String s=System.getenv(n);if(s==null||s.isBlank())throw new IllegalStateException("Missing "+n);return s;}
  static String json(Object v){
    if(v==null)return "null";
    if(v instanceof Number){if(!Double.isFinite(((Number)v).doubleValue()))throw new IllegalStateException("Nonfinite JSON");return v.toString();}
    if(v instanceof Boolean)return v.toString();
    if(v instanceof Map){List<String>a=new ArrayList<>();for(var e:((Map<?,?>)v).entrySet())a.add(json(e.getKey().toString())+":"+json(e.getValue()));return "{"+String.join(",",a)+"}";}
    if(v instanceof Collection){List<String>a=new ArrayList<>();for(Object e:(Collection<?>)v)a.add(json(e));return "["+String.join(",",a)+"]";}
    if(v instanceof Object[])return json(Arrays.asList((Object[])v));
    if(v instanceof double[]){List<Double>a=new ArrayList<>();for(double e:(double[])v)a.add(e);return json(a);}
    StringBuilder s=new StringBuilder("\"");for(char c:v.toString().toCharArray()){switch(c){case '\\':s.append("\\\\");break;case '"':s.append("\\\"");break;case '\n':s.append("\\n");break;case '\r':s.append("\\r");break;case '\t':s.append("\\t");break;default:if(c<32)s.append(String.format("\\u%04x",(int)c));else s.append(c);}}return s.append('"').toString();
  }
  static Object named(NamedObject n){return map("name",n.getPresentationName(),"class",n.getClass().getName());}
  static Object read(Object o,String name){try{return o.getClass().getMethod(name).invoke(o);}catch(Exception e){return null;}}
  // Fixed, bounded getter allowlist. No generic method execution or input scripts.
  static Object details(Object o,int depth){
    if(o==null||o instanceof Number||o instanceof Boolean||o instanceof String)return o;
    if(o instanceof DoubleVector)return ((DoubleVector)o).toDoubleArray();
    if(o instanceof Vector3)return ((Vector3)o).toArray();
    if(o.getClass().isEnum())return o.toString();
    if(o instanceof Units u)return map("suffix",u.getSuffix(),"conversion",u.getConversion(),"offset",u.getOffset(),"dimensions",u.getDimensions().toString());
    if(depth>2)return o instanceof NamedObject?named((NamedObject)o):o.getClass().getName();
    Map<String,Object> m=map("class",o.getClass().getName());if(o instanceof NamedObject)m.put("name",((NamedObject)o).getPresentationName());
    for(String n:new String[]{"getDefinition","getSIVector","getUnits","getSelectedElement","getCoordinateSystem","getOriginVector","getBasis0","getBasis1","getBasis2"}){
      // getValue() is allowed only on quantities/options; avoid hidden report evaluations.
      if(n.equals("getValue")&&!(o instanceof ScalarPhysicalQuantity)&&!(o instanceof Coordinate)&&!(o instanceof VectorPhysicalQuantity))continue;
      Object r=read(o,n);if(r!=null&&r!=o)m.put(n,details(r,depth+1));
    }return m;
  }
  static List<Object> selection(AnalysisReport r){List<Object>a=new ArrayList<>();for(NamedObject n:r.getParts().getObjects()){
    Map<String,Object> p=map("object",named(n));if(n instanceof Boundary b){List<Object>s=new ArrayList<>();for(NamedObject x:b.getPartSurfaceGroup().getObjects())s.add(named(x));s.sort(Comparator.comparing(ExtractEngineeringResults::json));p.put("surfaces",s);p.put("boundary_type",b.getBoundaryType().getClass().getName());}a.add(p);
  }a.sort(Comparator.comparing(ExtractEngineeringResults::json));return a;}
  static Object reportDefinition(AnalysisReport r){
    Map<String,Object> m=map("report",named(r),"units",details(r.getUnits(),0),"representation",details(r.getRepresentation(),3),"selection",selection(r),"smooth",r.getSmooth());
    for(String n:new String[]{"getCoordinateSystem","getDirection","getForceOption","getPressureOptionEnum","getReferencePressure","getReferenceDensity","getReferenceVelocity","getReferenceArea","getUseIdealization","getNumberOfBands","getLocationOption","getLoadsOutput","getForceUnits","getMomentUnits","getLabNormal","getLabViewUp"}){
      Object v=read(r,n);if(v!=null)m.put(n,details(v,0));
    }if(r instanceof CenterOfLoadsReport c){ReferencePlaneDefinition p=c.getReferencePlane();m.put("reference_plane",map("coordinate_system",details(p.getCoordinateSystem(),0),"origin_si",p.getOriginCoordinate().getSIValue().toDoubleArray(),"normal_si",p.getNormalCoordinate().getSIValue().toDoubleArray()));}return m;
  }
  static void require(boolean b,String m){if(!b)throw new IllegalStateException(m);}
  static void finite(double v){require(Double.isFinite(v),"Nonfinite evaluated value");}
  static double[] si(Vector3 v,Units u){require(u.getOffset()==0,"Nonzero unit offset");double[] a=v.toArray();for(int i=0;i<3;i++){a[i]=u.convertInput(a[i]);finite(a[i]);}return a;}
  static void lab(CoordinateSystem c){require(c instanceof LabCoordinateSystem,"Report requires laboratory frame");LabCoordinateSystem l=(LabCoordinateSystem)c;require(Arrays.equals(l.getOriginVector().toDoubleArray(),new double[]{0,0,0})&&Arrays.equals(l.getBasis0().toDoubleArray(),new double[]{1,0,0})&&Arrays.equals(l.getBasis1().toDoubleArray(),new double[]{0,1,0})&&Arrays.equals(l.getBasis2().toDoubleArray(),new double[]{0,0,1}),"Laboratory identity required");}
  public void execute(){try{extract();}catch(Exception e){throw new RuntimeException(e);}}
  void extract()throws Exception{
    Simulation sim=getActiveSimulation();Path tmp=Paths.get(env("SLURM_TMPDIR")).toRealPath(),session=Paths.get(env("AERO_PRIVATE_SESSION")).toRealPath(),input=Paths.get(env("AERO_STAGED_INPUT")).toRealPath();
    require(SOURCE_SHA.matches("[0-9a-f]{64}"),"Runtime source SHA required");require(session.startsWith(tmp)&&!session.equals(tmp)&&session.getFileName().toString().equals("engineering-session-"+env("SLURM_JOB_ID")),"Private session");
    Path original=Paths.get(env("AERO_SOURCE_PATH")).toRealPath();
    require(Paths.get(sim.getSessionPath()).toRealPath().equals(input)&&input.getParent().equals(session)&&input.getFileName().toString().equals("input.sim")&&!Files.isSameFile(input,original)&&!Files.isSymbolicLink(Paths.get(env("AERO_STAGED_INPUT")))&&Files.size(input)==SOURCE_BYTES,"Private input required");
    int iter=sim.getSimulationIterator().getCurrentIteration();Representation volumeObject=discover(new ArrayList<Representation>(sim.getRepresentationManager().getObjects()),"volume","Volume Mesh");
    require(volumeObject instanceof FvRepresentation,"Required volume representation must be FvRepresentation: "+volumeObject.getPresentationName());
    FvRepresentation volume=(FvRepresentation)volumeObject;long cells=volume.getCellCount();require(iter>0&&cells>0,"Completed nonempty solution required");expected("AERO_EXPECTED_ITERATION",iter);expected("AERO_EXPECTED_CELLS",cells);
    AutoSave a=sim.getSimulationIterator().getAutoSave();a.setAutoSaveBatch(false);a.setAutoSaveMesh(false);a.setCheckpoint(false);a.setEnabled(false);a.getStarUpdate().setEnabled(false);for(AutoSaveFileSet f:a.getAutoSaveFileSetManager().getObjects()){f.setEnabled(false);f.getStarUpdate().setEnabled(false);require(!f.getEnabled()&&!f.getStarUpdate().getEnabled(),"Autosave file set");}require(!a.getAutoSaveBatch()&&!a.getAutoSaveMesh()&&!a.getCheckpoint()&&!a.getEnabled()&&!a.getStarUpdate().getEnabled(),"Autosave");
    Path out=Paths.get(env("AERO_RENDER_OUTPUT"));Map<String,Object> raw=map("source_sha256",SOURCE_SHA,"iteration",iter,"cells",volume.getCellCount(),"read_only_file_policy","private disposable copy; no solve, initialize, clear, mesh, save or monitor samples");List<Object> roster=new ArrayList<>();for(Report r:sim.getReportManager().getObjects())roster.add(named(r));raw.put("saved_report_roster",roster);
    Report clObject=discover(new ArrayList<Report>(sim.getReportManager().getObjects()),"cl","Full_Car_Cl","Total_Car_Cl","Car_Cl");
    require(clObject instanceof ForceCoefficientReport,"Required cl report must be ForceCoefficientReport: "+clObject.getPresentationName());
    ForceCoefficientReport cl=(ForceCoefficientReport)clObject;
    String areaExpression=cl.getReferenceArea().getDefinition();
    require(areaExpression.matches("\\$\\{[^{}]+\\}"),"Required frontal area report reference must be exactly ${<saved report name>}; actual="+areaExpression);
    String areaName=areaExpression.substring(2,areaExpression.length()-1);
    Report areaObject=NameDiscovery.choose(new ArrayList<Report>(sim.getReportManager().getObjects()),NamedObject::getPresentationName,"area",areaName);
    require(areaObject instanceof FrontalAreaReport,"Required area reference must name a FrontalAreaReport: "+areaName);
    FrontalAreaReport area=(FrontalAreaReport)areaObject;
    require(cl!=null&&area!=null,"Existing Cl and area reports required");require(cl.getUnits().getConversion()==1&&cl.getUnits().getOffset()==0,"Dimensionless coefficient units required");lab(cl.getCoordinateSystem());require(Arrays.equals(cl.getDirection().getSIVector().toDoubleArray(),new double[]{0,0,-1})&&!cl.getUseIdealization(),"Vertical domain Cl required");
    require(cl.getPressureOptionEnum()==FluidLoadsReportPressureOption.SP_UC,"Only stored uncorrected static pressure supported");
    require(cl.getReferenceArea().getDefinition().equals("${"+area.getPresentationName()+"}"),"Exact saved area reference required");
    raw.put("cl_definition",reportDefinition(cl));raw.put("area_definition",reportDefinition(area));Files.writeString(out.resolve("native-evidence.partial.json"),json(raw));
    double areaReport=area.getReportMonitorValue(),clValue=cl.getReportMonitorValue(),refArea=cl.getReferenceArea().getSIValue(),rho=cl.getReferenceDensity().getSIValue(),speed=cl.getReferenceVelocity().getSIValue();finite(areaReport);finite(clValue);require(refArea>0&&Double.isFinite(refArea)&&rho>0&&Double.isFinite(rho)&&speed>0&&Double.isFinite(speed),"Invalid reference evaluation");
    double areaSI=area.getUnits().convertInput(areaReport);require(Math.abs(areaSI-refArea)<1e-9*Math.max(1,refArea),"Reference area evaluation differs");
    raw.put("evaluated_cl",clValue);raw.put("evaluated_area_report_m2",areaSI);raw.put("reference_area_m2",refArea);raw.put("reference_density_kg_m3",rho);raw.put("reference_velocity_m_s",speed);
    String selectionSha=sha(json(selection(cl)).getBytes(StandardCharsets.UTF_8));
    Map<String,Object> clData=map("value",clValue,"area_m2",refArea,"rho_kg_m3",rho,"velocity_m_s",speed,"direction",new double[]{0,0,-1},"idealization",false,"selection_sha256",selectionSha);
    // SceneManager returns SceneBase objects in STAR 20.04; only full Scenes can compute part bounds.
    List<Scene> scenes=new ArrayList<Scene>();for(Object object:sim.getSceneManager().getObjects())if(object instanceof Scene)scenes.add((Scene)object);
    Scene boundsScene=discover(scenes,"scene","Total Pressure Coefficient","Pressure Coefficient","Pressure");
    require(boundsScene!=null,"Existing bounds scene required");
    // Main region (ground, symmetry and tyre boundaries, volume bounds). Multi-region sims add porous radiator/fan
    // regions with any names; the main region is then the one region owning the saved Cl report's boundaries (the car).
    // Forces are not re-aggregated here: Cl, CoP and moment keep the saved Cl report's own part selection, so a porous
    // region contributes only if that saved report selects it. target.names.region still overrides.
    List<Region> regions=new ArrayList<Region>(sim.getRegionManager().getRegions());List<Region> carOwners=new ArrayList<Region>();
    for(NamedObject part:cl.getParts().getObjects())if(part instanceof Boundary b)carOwners.add(b.getRegion());
    Region fluid=NameDiscovery.mainRegion(regions,NamedObject::getPresentationName,carOwners,System.getenv("AERO_NAME_REGION"),"Region 1","Fluid","Fluid Domain","Domain");
    List<Object> regionRoster=new ArrayList<>();for(Region r:regions)regionRoster.add(named(r));raw.put("region_roster",regionRoster);
    List<Boundary> boundaries=new ArrayList<Boundary>(fluid.getBoundaryManager().getBoundaries());
    // Half car or full domain, from the solved sim by the slice-video pipeline's rule (DomainKind). Only a full domain
    // drops the symmetry role; anything else, including a failed read, is a half car and still requires the symmetry
    // boundary exactly as before. Values are never scaled here in either case.
    Map<String,Object> domain=simulatedDomain(boundsScene,fluidRegions(regions),new ArrayList<NamedObject>(cl.getParts().getObjects()));
    sim.println(DomainKind.logLine(domain));raw.put("simulated_domain",domain);
    boolean fullDomain="full".equals(domain.get("kind"));
    require(!fullDomain||System.getenv("AERO_NAME_SYMMETRY")==null,"target.names.symmetry is set but the sim is a full domain ("+domain.get("reason")+"); remove target.names.symmetry");
    Boundary ground=discover(boundaries,"ground","Ground","Floor","Road");
    Boundary symmetry=fullDomain?null:discover(boundaries,"symmetry","Sym Plane","Symmetry","Symmetry Plane");
    Boundary front=discover(boundaries,"front","Front Tires","Front Tyres","Front Wheels","Front Wheel","Front Tire");
    Boundary rear=discover(boundaries,"rear","Rear Tires","Rear Tyres","Rear Wheels","Rear Wheel","Rear Tire");
    if(fullDomain)require(new HashSet<Boundary>(Arrays.asList(ground,front,rear)).size()==3,"Required boundary roles must name three distinct saved boundaries");
    else{
    require(new HashSet<Boundary>(Arrays.asList(ground,symmetry,front,rear)).size()==4,"Required boundary roles must name four distinct saved boundaries");
    require(symmetry.getBoundaryType().getClass().getName().equals("star.common.SymmetryBoundary"),"Required symmetry boundary has unsupported type: "+symmetry.getPresentationName());
    }
    raw.put("discovery",map("cl",cl.getPresentationName(),"area",area.getPresentationName(),"scene",boundsScene.getPresentationName(),"volume",volume.getPresentationName(),"region",fluid.getPresentationName(),"ground",ground.getPresentationName(),"symmetry",symmetry==null?null:symmetry.getPresentationName(),"front",front.getPresentationName(),"rear",rear.getPresentationName()));
    Files.writeString(out.resolve("native-evidence.partial.json"),json(raw));
    Bounds3D gb=boundsScene.computeBoundsForParts(Collections.<NamedObject>singletonList(ground));require(gb.verifyInitialized(),"Ground bounds required");double groundFlatness=gb.getUpper(2)-gb.getLower(2);require(groundFlatness>=0&&groundFlatness<=1e-3,"Flat lab-z ground required (within 1 mm); deviation m: "+groundFlatness);double groundZ=gb.getLower(2);raw.put("ground_flatness_m",groundFlatness);
    // Create an explicitly named, transient analysis report ONLY in the disposable
    // session. It inherits force settings/parts from saved Cl, not its normalization.
    CenterOfLoadsReport cop=sim.getReportManager().createReport(CenterOfLoadsReport.class);cop.setPresentationName("Disposable_Qualified_Load_Center");cop.setCoordinateSystem(cl.getCoordinateSystem());cop.setRepresentation(cl.getRepresentation());cop.setSmooth(cl.getSmooth());cop.setObjects(new ArrayList<NamedObject>(cl.getParts().getObjects()));cop.setDirectionInput(cl.getDirectionInput());cop.getDirection().setComponents(1,0,0);cop.setForce(cl.getForce());cop.setReferencePressureInput(cl.getReferencePressureInput());cop.setPressureOption(cl.getPressureOptionEnum());cop.setUseIdealization(false);cop.setLocationOption(CenterOfLoadsLocationOption.ReferencePlane);cop.getReferencePlane().setCoordinateSystem(cl.getCoordinateSystem());Units metres=(Units)sim.getUnitsManager().getObject("m");cop.getReferencePlane().getOriginCoordinate().setCoordinate(metres,metres,metres,new DoubleVector(new double[]{0,0,groundZ}));cop.getReferencePlane().setNormal(new DoubleVector(new double[]{0,0,1}));
    require(selectionSha.equals(sha(json(selection(cop)).getBytes(StandardCharsets.UTF_8))),"Load selection mismatch");lab(cop.getCoordinateSystem());
    require(Arrays.equals(cl.getDirection().getSIVector().toDoubleArray(),new double[]{0,0,-1})&&Arrays.equals(cop.getDirection().getSIVector().toDoubleArray(),new double[]{1,0,0}),"Direction input aliasing");
    require(Arrays.equals(cop.getReferencePlane().getOriginCoordinate().getSIValue().toDoubleArray(),new double[]{0,0,groundZ}),"Plane SI origin mismatch");
    double copScalar=cop.getReportMonitorValue();double[] f=si(cop.getNetForce(),cop.getForceUnits()),r=si(cop.getNetLocation(),cop.getUnits()),m=si(cop.getNetResidualMoment(),cop.getMomentUnits());
    require(Math.abs(r[2]-groundZ)<=1e-6*Math.max(1,Math.abs(groundZ)),"Load center not on ground reference plane");
    double myOrigin=m[1]+r[2]*f[0]-r[0]*f[2];
    MomentReport moment=sim.getReportManager().createReport(MomentReport.class);moment.setPresentationName("Disposable_Qualified_Origin_Pitch_Moment");moment.setCoordinateSystem(cl.getCoordinateSystem());moment.setRepresentation(cl.getRepresentation());moment.setSmooth(cl.getSmooth());moment.setObjects(new ArrayList<NamedObject>(cl.getParts().getObjects()));moment.setDirectionInput(cl.getDirectionInput());moment.getDirection().setComponents(0,1,0);moment.getOrigin().setComponents(0,0,0);moment.setForce(cl.getForce());moment.setReferencePressureInput(cl.getReferencePressureInput());moment.setPressureOption(cl.getPressureOptionEnum());moment.setUseIdealization(false);
    require(Arrays.equals(cl.getDirection().getSIVector().toDoubleArray(),new double[]{0,0,-1})&&Arrays.equals(moment.getDirection().getSIVector().toDoubleArray(),new double[]{0,1,0}),"Moment direction aliasing");
    require(selectionSha.equals(sha(json(selection(moment)).getBytes(StandardCharsets.UTF_8))),"Moment selection mismatch");require(moment.getUnits().getOffset()==0,"Moment unit offset");
    double independentMy=moment.getUnits().convertInput(moment.getReportMonitorValue());finite(independentMy);require(Math.abs(independentMy-myOrigin)<=1e-6*Math.max(1,Math.max(Math.abs(independentMy),Math.abs(myOrigin))),"Independent origin pitching moment disagrees");
    raw.put("independent_moment_definition",reportDefinition(moment));raw.put("independent_origin_pitch_moment_nm",independentMy);raw.put("reconstructed_origin_pitch_moment_nm",myOrigin);raw.put("ground_z_m",groundZ);
    double fromCl=clValue*refArea*.5*rho*speed*speed;require(Math.abs(fromCl+f[2])<=1e-7*Math.max(1,Math.abs(fromCl)),"Cl and net vertical force disagree");
    raw.put("transient_cop_definition",reportDefinition(cop));raw.put("transient_cop_scalar",copScalar);raw.put("force_n",f);raw.put("location_m",r);raw.put("residual_moment_nm",m);raw.put("cl_force_crosscheck_n",fromCl);
    Map<String,Object> savedCopData=null;Report saved=null;for(Report possible:sim.getReportManager().getObjects())if(possible.getPresentationName().equals("Full_Car_CoP"))saved=possible;if(saved instanceof CenterOfLoadsReport old){raw.put("saved_cop_definition",reportDefinition(old));try{raw.put("saved_cop_scalar",old.getReportMonitorValue());double[] savedLocation=si(old.getNetLocation(),old.getUnits());raw.put("saved_cop_location_m",savedLocation);lab(old.getCoordinateSystem());require(!old.getUseIdealization()&&Arrays.equals(old.getDirection().getSIVector().toDoubleArray(),new double[]{1,0,0}),"Saved CoP convention unsupported");String oldSelectionSha=sha(json(selection(old)).getBytes(StandardCharsets.UTF_8));require(oldSelectionSha.equals(selectionSha),"Saved CoP selection differs");double savedValue=old.getUnits().convertInput(((Number)raw.get("saved_cop_scalar")).doubleValue());require(Math.abs(savedValue-savedLocation[0])<1e-9*Math.max(1,Math.abs(savedValue)),"Saved CoP position projection differs");savedCopData=map("name","Full_Car_CoP","value_m",savedValue,"location_m",savedLocation,"location_option",old.getLocationOption().toString(),"direction",new double[]{1,0,0},"report_frame_origin_m",new double[]{0,0,0},"idealization",false,"selection_sha256",oldSelectionSha);}catch(Exception e){raw.put("saved_cop_evaluation","unavailable");}}
    Map<String,Object> copData=map("location_m",r,"force_n",f,"residual_moment_nm",m,"direction",new double[]{1,0,0},"report_frame_origin_m",new double[]{0,0,0},"reference_plane_origin_m",new double[]{0,0,groundZ},"reference_plane_normal",new double[]{0,0,1},"independent_pitch_moment_nm",independentMy,"location_option","ReferencePlane","report_basis","derived-transient-report","idealization",false,"selection_sha256",selectionSha);
    raw.put("geometry_evidence",GeometryEvidence.collect(sim,boundsScene,new ArrayList<NamedObject>(cl.getParts().getObjects()),fluid,ground,symmetry,front,rear));
    // Saved cooling reports (radiator mass flow / pressure drop in multi-region sims), when present. Evaluated read-only
    // like Cl and area: never created, changed or doubled. A failure is recorded per report and never blocks CoP/ClA.
    // Every such report is examined up to a hard work bound (EXAMINE); the website cap (MAX) applies only to the
    // successful rows emitted, and anything not emitted or not examined is counted, never silently dropped.
    List<Map<String,Object>> coolingEvidence=new ArrayList<>();int coolingUnexamined=0;
    for(Report report:sim.getReportManager().getObjects()){
      if(CoolingReports.kind(report.getClass().getName())==null)continue;
      if(coolingEvidence.size()>=CoolingReports.EXAMINE){coolingUnexamined++;continue;}
      Map<String,Object> evidence=map("report",named(report));coolingEvidence.add(evidence);
      try{
        Units u=report.getUnits();evidence.put("units",details(u,0));
        // Both report classes are AnalysisReports (STAR 20.04 javap). getParts() is the selection (a PressureDropReport's
        // high-pressure side); a PressureDropReport also has getLowPressureParts(). An empty side is refused, not evaluated.
        int selectedParts=-1,lowPressureParts=-1;double[][] partsBounds=null;
        if(report instanceof AnalysisReport analysis){List<NamedObject> selected=new ArrayList<NamedObject>(analysis.getParts().getObjects());selectedParts=selected.size();
          if(!selected.isEmpty()){List<String> names=new ArrayList<>();for(NamedObject n:selected)names.add(n.getPresentationName());
            // Selection bounds only label the value (clear of the symmetry plane or not); the value itself is never scaled.
            Map<String,Object> b=GeometryEvidence.bounds(boundsScene,selected);evidence.put("parts",names);evidence.put("parts_bounds",b);
            if(b.get("lower_xyz_m") instanceof double[] lo&&b.get("upper_xyz_m") instanceof double[] hi)partsBounds=new double[][]{lo,hi};}}
        Object low=read(report,"getLowPressureParts"),lowObjects=low==null?null:read(low,"getObjects");
        if(lowObjects instanceof Collection<?> c)lowPressureParts=c.size();
        double value=CoolingReports.selectionReason(selectedParts,lowPressureParts)==null?report.getReportMonitorValue():Double.NaN;
        CoolingReports.row(report.getPresentationName(),report.getClass().getName(),selectedParts,lowPressureParts,value,u.getSuffix(),u.getConversion(),u.getOffset(),partsBounds,evidence);
      }catch(Exception e){evidence.put("status","unavailable");evidence.put("reason","evaluation-failed");}
    }
    List<Object> cooling=CoolingReports.emitted(coolingEvidence);int coolingOmitted=CoolingReports.omitted(coolingEvidence,coolingUnexamined);
    raw.put("cooling_reports",coolingEvidence);raw.put("cooling_reports_unexamined",coolingUnexamined);
    // The saved Full Car CLA report: the team's whole-car ClA (reference area 0.5 m^2 for a half car against y=0, 1 m^2 for a
    // full domain), evaluated as saved and never created, changed or scaled. Optional: missing, ambiguous, another class or
    // a failed evaluation is recorded here and the website keeps the Cl x area derivation, labelled as the fallback.
    // Same name rule as the launcher (cluster-jobs/InspectSetup.java ClaReport).
    Map<String,Object> claData=null,claEvidence;
    try{
      List<Report> claMatches=new ArrayList<>();
      for(Report claCandidate:sim.getReportManager().getObjects())if(ClaReportName.matches(claCandidate.getPresentationName()))claMatches.add(claCandidate);
      if(claMatches.size()!=1){List<String> names=new ArrayList<>();for(Report claCandidate:claMatches)names.add(claCandidate.getPresentationName());claEvidence=map("status",claMatches.isEmpty()?"missing":"ambiguous","names",names);}
      else if(!(claMatches.get(0) instanceof ForceCoefficientReport))claEvidence=map("status","wrong-type","name",claMatches.get(0).getPresentationName(),"class",claMatches.get(0).getClass().getName());
      else{
        ForceCoefficientReport claReport=(ForceCoefficientReport)claMatches.get(0);
        // Only a downforce report is whole-car ClA: its saved force direction must be laboratory -z (same rule as the launcher).
        double[] claDirection=null;String claFrame=null;
        try{claDirection=claReport.getDirection().getSIVector().toDoubleArray();claFrame=claReport.getCoordinateSystem().getClass().getName();}catch(Exception unreadable){claDirection=null;}
        String claDirectionStatus=ClaReportName.direction(claFrame,claDirection);
        // The evidence JSON refuses NaN/Infinity: a non-finite direction is recorded as null (still direction-unreadable).
        if(claDirectionStatus!=null)claEvidence=map("status",claDirectionStatus,"name",claReport.getPresentationName(),"direction_si",ClaReportName.finiteOrNull(claDirection),"frame_class",claFrame);
        else{
        double claValue=claReport.getReportMonitorValue(),claArea=claReport.getReferenceArea().getSIValue();
        if(!Double.isFinite(claValue)||!Double.isFinite(claArea)||claArea<=0||claArea>1e6)claEvidence=map("status","unavailable","name",claReport.getPresentationName(),"reason","non-finite");
        else{
          claEvidence=map("status","available","name",claReport.getPresentationName(),"value",claValue,"reference_area_m2",claArea,"direction_si",claDirection,"frame_class",claFrame,"definition",reportDefinition(claReport));
          claData=map("name",claReport.getPresentationName(),"value",claValue,"reference_area_m2",claArea);
          // Warning only: its part selection against the saved Full_Car_Cl's; not recorded when either is unreadable.
          String claParts=null;
          try{claParts=ClaReportName.partKeys(claReport.getParts().getObjects()).equals(ClaReportName.partKeys(cl.getParts().getObjects()))?"same":"differ";}catch(Exception unreadable){claParts=null;}
          if(claParts!=null){claEvidence.put("parts",claParts);claData.put("parts",claParts);}
        }
        }
      }
    }catch(Exception unavailable){claEvidence=map("status","unavailable","reason",unavailable.getClass().getSimpleName());claData=null;}
    raw.put("cla_report",claEvidence);
    raw.put("cl_definition_after",reportDefinition(cl));require(json(raw.get("cl_definition")).equals(json(raw.get("cl_definition_after"))),"Saved Cl definition changed");require(iter==sim.getSimulationIterator().getCurrentIteration()&&volume.getCellCount()==cells,"Solution state changed");
    byte[] evidence=json(raw).getBytes(StandardCharsets.UTF_8);Files.write(out.resolve("native-evidence.json"),evidence);
    Map<String,Object> candidate=map("schema_version",1,"job_id",env("AERO_TARGET_JOB_ID"),"created_at",java.time.Instant.now().toString(),"source",map("sha256",SOURCE_SHA,"bytes",SOURCE_BYTES,"iteration",iter,"cells",cells),"extraction",map("job_id",env("SLURM_JOB_ID"),"macro_sha256",env("AERO_MACRO_SHA256"),"package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"original_unchanged",false,"private_copy_unchanged",false),"definition_sha256",sha(evidence),"frame","laboratory","domain",map("kind",domain.get("kind"),"reason",domain.get("reason")),"cl",clData,"cop",copData,"saved_report_cop",savedCopData,"geometry",null,"cooling_reports",cooling,"cooling_reports_omitted",coolingOmitted);
    // The evaluated report, or only why there is none (the website then labels the Cl x area derivation as the fallback).
    candidate.put("cla_report",claData!=null?claData:map("status",claEvidence.get("status")));
    // GEOMETRY_CANDIDATE
    Files.writeString(out.resolve("engineering-candidate.json"),json(candidate));Files.writeString(out.resolve("extraction-complete"),"source and copy AFTER guards still required\n");
  }
  // Fluid regions (main and porous); a solid region carries no flow. Same rule as ExportResultSweep4K.fluidRegions.
  static List<Region> fluidRegions(Collection<Region> regions){
    List<Region> fluid=new ArrayList<>();
    for(Region region:regions)if(!region.getRegionType().getClass().getSimpleName().contains("Solid"))fluid.add(region);
    return fluid;
  }
  // Reads what DomainKind needs from the solved sim (read only): the car's (saved Cl selection) and the fluid regions'
  // y bounds and every symmetry boundary of the fluid regions with its y extent. Same reads as
  // ExportResultSweep4K.simulatedDomain. Any failure leaves the source a half car with the reason (exception class only).
  static Map<String,Object> simulatedDomain(Scene scene,List<Region> fluid,List<NamedObject> car){
    try{
      require(!fluid.isEmpty(),"No fluid region");
      Bounds3D carBounds=scene.computeBoundsForParts(car),volume=scene.computeBoundsForParts(new ArrayList<NamedObject>(fluid));
      boolean carKnown=carBounds.verifyInitialized(),known=volume.verifyInitialized();
      List<Object> symmetries=new ArrayList<>();int onY0=0,unknown=0;
      for(Region region:fluid)for(Boundary boundary:region.getBoundaryManager().getBoundaries()){
        if(!(boundary.getBoundaryType() instanceof SymmetryBoundary))continue;
        Bounds3D extent=scene.computeBoundsForParts(Collections.<NamedObject>singletonList(boundary));boolean initialized=extent.verifyInitialized();
        boolean y0=initialized&&DomainKind.symmetryOnY0(extent.getLower(1),extent.getUpper(1));
        if(y0)onY0++;if(!initialized)unknown++;
        symmetries.add(map("region",region.getPresentationName(),"boundary",boundary.getPresentationName(),"y_m",initialized?new double[]{extent.getLower(1),extent.getUpper(1)}:null,"on_y0",y0));
      }
      double carLow=carKnown?carBounds.getLower(1):Double.NaN,carHigh=carKnown?carBounds.getUpper(1):Double.NaN,fluidLow=known?volume.getLower(1):Double.NaN,fluidHigh=known?volume.getUpper(1):Double.NaN;
      return DomainKind.record(onY0,unknown,carLow,carHigh,fluidLow,fluidHigh,symmetries);
    }catch(RuntimeException error){
      return DomainKind.failed(error.getClass().getSimpleName());
    }
  }
  static final class GeometryEvidence {
  static Map<String,Object> collect(Simulation sim, Scene scene, Collection<NamedObject> car, Region fluid, Boundary ground, Boundary symmetry, Boundary frontBoundary, Boundary rearBoundary) {
    Map<String,Object> out=new LinkedHashMap<>();
    out.put("method","existing Scene.computeBoundsForParts; LocalAxis.getModelPartValue getters");
    out.put("scene",scene.getPresentationName());
    out.put("scene_class",scene.getClass().getName());
    List<String> names=new ArrayList<>(); for(NamedObject n:car)names.add(n.getPresentationName());
    out.put("report_selection",names); out.put("report_selection_bounds",bounds(scene,car));
    List<Object> regions=new ArrayList<>(); List<Map<String,Object>> front=new ArrayList<>(),rear=new ArrayList<>();
    for(Region r:sim.getRegionManager().getRegions()) {
      if(r!=fluid)continue;
      Map<String,Object> region=new LinkedHashMap<>(); region.put("name",r.getPresentationName());
      region.put("bounds",bounds(scene,Collections.<NamedObject>singletonList(r)));
      List<Object> boundaries=new ArrayList<>();
      for(Boundary b:r.getBoundaryManager().getBoundaries()) {
        String n=b.getPresentationName();
        if(!Arrays.asList(ground,symmetry,frontBoundary,rearBoundary).contains(b))continue;
        Map<String,Object> row=new LinkedHashMap<>(); row.put("name",n); row.put("type",b.getBoundaryType().getClass().getName());
        row.put("bounds",bounds(scene,Collections.<NamedObject>singletonList(b)));
        List<String> surfaces=new ArrayList<>();for(Object s:b.getPartSurfaceGroup().getObjects())surfaces.add(label(s));
        row.put("surfaces",surfaces);
        List<Object> conditions=new ArrayList<>();for(Object c:b.getConditions().getObjects())conditions.add(safe(c));
        row.put("conditions",conditions);
        List<Object> values=new ArrayList<>();
        for(Object v:b.getValues().getObjects()) {
          values.add(safe(v));
          if(v instanceof LocalAxis la) {
            Map<String,Object> axis=localAxis(la); values.add(axis);
            if(b==frontBoundary)front.add(axis);if(b==rearBoundary)rear.add(axis);
          }
        }
        row.put("values",values); boundaries.add(row);
      }
      region.put("boundaries",boundaries);regions.add(region);
    }
    out.put("regions",regions);
    out.put("normalized_candidate",candidate(front,rear));
    out.put("scope_status","Raw one-sided bounds and saved axes do not independently establish complete half-car coverage or mirror equivalence");
    return out;
  }
  static Map<String,Object> candidate(List<Map<String,Object>> f,List<Map<String,Object>> r) {
    Map<String,Object> m=new LinkedHashMap<>();m.put("status","unavailable");
    if(f.size()!=1||r.size()!=1){m.put("reason","exactly_one_local_axis_per_tire_boundary_required");return m;}
    if(!Boolean.TRUE.equals(f.get(0).get("strict_lab_transform_chain"))||!Boolean.TRUE.equals(r.get(0).get("strict_lab_transform_chain"))){m.put("reason","strict_lab_transform_chain_required");return m;}
    double[] fo=(double[])f.get(0).get("origin_lab_si"),ro=(double[])r.get(0).get("origin_lab_si");
    double[] fa=(double[])f.get(0).get("axis_lab_unit"),ra=(double[])r.get(0).get("axis_lab_unit");
    if(!transverse(fa)||!transverse(ra)||Math.abs(fo[0]-ro[0])<1e-6){m.put("reason","distinct_longitudinal_origins_and_transverse_axes_required");return m;}
    m.put("status","saved_rotation_axis_origins_candidate");m.put("front_origin_lab_m",fo);m.put("rear_origin_lab_m",ro);
    m.put("axes_lab_unit",new double[][]{fa,ra});m.put("front_x_m",fo[0]);m.put("rear_x_m",ro[0]);
    m.put("physical_axle_validation",false);m.put("requires_local_rotation_rate_option",true);return m;
  }
  static boolean transverse(double[] a){return a!=null&&Math.abs(a[0])<1e-7&&Math.abs(a[2])<1e-7&&Math.abs(Math.abs(a[1])-1)<1e-7;}
  static Map<String,Object> localAxis(LocalAxis p) {
    Map<String,Object> m=new LinkedHashMap<>();m.put("parameter",label(p));
    try {
      LocalAxisLeaf leaf=p.getModelPartValue(); CoordinateSystem cs=leaf.getCoordinateSystem();
      m.put("leaf",label(leaf)); m.put("frame",frame(cs,new HashSet<Object>(),0));
      double[] o=leaf.getOriginVector().getSIVector().toDoubleArray(),a=leaf.getAxisVector().getSIVector().toDoubleArray();
      finite(o);finite(a);m.put("origin_local_si",o);m.put("axis_local_si",a);
      boolean cartesianChain=chain(cs,new HashSet<Object>(),0);
boolean cylindricalAxial=cs instanceof CylindricalCoordinateSystem
    && same(o,new double[]{0,0,0})
    && (same(a,new double[]{0,0,1}) || same(a,new double[]{0,0,-1}))
    && chain(((CylindricalCoordinateSystem)cs).getReferenceSystem(),new HashSet<Object>(),0);
boolean strict=cartesianChain||cylindricalAxial;
m.put("strict_cartesian_lab_chain",cartesianChain);
m.put("strict_cylindrical_axial_lab_chain",cylindricalAxial);
m.put("strict_lab_transform_chain",strict);
m.put("axis_transform_method",cylindricalAxial
    ?"native CylindricalCoordinateSystem.transformCoordinate; local origin zero and pure signed axial unit; Cartesian parent chain to identity Laboratory"
    :"native CartesianCoordinateSystem.transformCoordinate; Cartesian chain to identity Laboratory");
      if(strict) {
        double[] ol=cs.transformCoordinate(new Vector3(o)).toArray();
        double[] end=cs.transformCoordinate(new Vector3(new double[]{o[0]+a[0],o[1]+a[1],o[2]+a[2]})).toArray();
        double[] al=new double[]{end[0]-ol[0],end[1]-ol[1],end[2]-ol[2]};finite(ol);finite(al);
        double mag=Math.sqrt(al[0]*al[0]+al[1]*al[1]+al[2]*al[2]);if(!(mag>0))throw new IllegalStateException("zero axis");
        for(int i=0;i<3;i++)al[i]/=mag;m.put("origin_lab_si",ol);m.put("axis_lab_unit",al);
      }
    }catch(Exception e){m.put("status","unavailable");m.put("error",e.getClass().getSimpleName());}
    return m;
  }
  static boolean chain(CoordinateSystem cs,Set<Object> seen,int depth){
    if(cs==null||depth>8||!seen.add(cs))return false;
    if(cs instanceof LabCoordinateSystem lab){return same(lab.getOriginVector().toDoubleArray(),new double[]{0,0,0})&&same(lab.getBasis0().toDoubleArray(),new double[]{1,0,0})&&same(lab.getBasis1().toDoubleArray(),new double[]{0,1,0})&&same(lab.getBasis2().toDoubleArray(),new double[]{0,0,1});}
    return cs instanceof CartesianCoordinateSystem&&chain(((CartesianCoordinateSystem)cs).getReferenceSystem(),seen,depth+1);
  }
  static boolean same(double[] a,double[] b){if(a.length!=3)return false;for(int i=0;i<3;i++)if(!Double.isFinite(a[i])||Math.abs(a[i]-b[i])>1e-10)return false;return true;}
  static Map<String,Object> frame(CoordinateSystem cs,Set<Object> seen,int depth){
  Map<String,Object> m=new LinkedHashMap<>();
  m.put("identity",label(cs));
  if(cs==null||depth>8||!seen.add(cs)){m.put("status","bounded_or_cycle");return m;}
  m.put("origin_raw",cs.getOriginVector().toDoubleArray());
  if(cs instanceof LocalCoordinateSystem c){
    m.put("basis",new double[][]{c.getBasis0().toDoubleArray(),c.getBasis1().toDoubleArray(),c.getBasis2().toDoubleArray()});
    m.put("origin_definition",c.getOrigin().getDefinition());
    m.put("origin_si",c.getOrigin().getSIValue().toDoubleArray());
    m.put("origin_units",new String[]{c.getOrigin().getUnits0().getSuffix(),c.getOrigin().getUnits1().getSuffix(),c.getOrigin().getUnits2().getSuffix()});
    m.put("parent",frame(c.getReferenceSystem(),seen,depth+1));
  }else if(cs instanceof LabCoordinateSystem c){
    m.put("basis",new double[][]{c.getBasis0().toDoubleArray(),c.getBasis1().toDoubleArray(),c.getBasis2().toDoubleArray()});
  }
  return m;
}
  static Map<String,Object> bounds(Scene s,Collection<NamedObject> parts){Map<String,Object> m=new LinkedHashMap<>();try{Bounds3D b=s.computeBoundsForParts(parts);m.put("initialized",b.verifyInitialized());if(b.verifyInitialized()){double[] lo={b.getLower(0),b.getLower(1),b.getLower(2)},hi={b.getUpper(0),b.getUpper(1),b.getUpper(2)};finite(lo);finite(hi);m.put("lower_xyz_m",lo);m.put("upper_xyz_m",hi);}}catch(Exception e){m.put("status","unavailable");m.put("error",e.getClass().getSimpleName());}return m;}
  static void finite(double[] a){if(a.length!=3)throw new IllegalStateException("vector length");for(double x:a)if(!Double.isFinite(x))throw new IllegalStateException("nonfinite");}
  static String label(Object o){if(o==null)return "null";return (o instanceof NamedObject n?n.getPresentationName():o.getClass().getSimpleName())+" ["+o.getClass().getName()+"]";}
  // Bounded metadata only, never getValue/report monitor/evaluate/ensureReportExecuted.
  static Map<String,Object> safe(Object o){return walk(o,0,Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>()),new int[]{0});}
  static Map<String,Object> walk(Object o,int depth,Set<Object> seen,int[] count){
    Map<String,Object> m=new LinkedHashMap<>();m.put("identity",label(o));if(o==null||depth>4||count[0]++>48||!seen.add(o)){m.put("status","bounded_or_cycle");return m;}
    String[] getters={"getSelectedElement","getSelected","getMethod","getQuantity","getDefinition","getSIValue","getSIVector","getRawVector","getUnits","getUnits0","getUnits1","getUnits2","getCoordinateSystem","getReferenceFrame","getModelPartValue","getOriginVector","getAxisVector"};
    for(String n:getters)try{java.lang.reflect.Method method=o.getClass().getMethod(n);Object v=method.invoke(o);if(v==null||v instanceof Number||v instanceof Boolean||v instanceof String||v instanceof Enum<?>)m.put(n,v==null?null:String.valueOf(v));else if(v instanceof DoubleVector d)m.put(n,d.toDoubleArray());else if(v instanceof Units u)m.put(n,Map.of("suffix",u.getSuffix(),"conversion",u.getConversion(),"offset",u.getOffset()));else m.put(n,walk(v,depth+1,seen,count));}catch(NoSuchMethodException ignored){}catch(Exception e){m.put(n,Map.of("status","unavailable","error",e.getClass().getSimpleName()));}
    return m;
  }
}

}

/** Saved cooling report rows (multi-region radiator sims). Pure, so local javac tests cover it without STAR. */
final class CoolingReports {
  /** At most MAX rows reach the website; at most EXAMINE reports are evaluated, bounding the work in any sim. */
  static final int MAX=8,EXAMINE=64;
  /** Saved report class -> {kind, SI unit}. Values are never doubled: a pressure drop is intensive, and a mass flow keeps
   *  the saved report's own selection (job 4302776's radiator lies wholly in the simulated half). */
  static String[] kind(String className){
    if("star.flow.MassFlowReport".equals(className))return new String[]{"mass-flow","kg/s"};
    if("star.energy.PressureDropReport".equals(className))return new String[]{"pressure-drop","Pa"};
    return null;
  }
  /** Same rule as the website validator: 1..max UTF-16 units, no control characters. */
  static boolean label(String s,int max){if(s==null||s.isEmpty()||s.length()>max)return false;for(char c:s.toCharArray())if(c<32||c==127)return false;return true;}
  /** Selection part counts; -1 means not applicable (no low-pressure side) or, for the main selection, unknown. */
  static String selectionReason(int selectedParts,int lowPressureParts){
    return selectedParts<0?"selection-unknown":selectedParts==0||lowPressureParts==0?"empty-selection":null;
  }
  /** STAR 20.04 Units.convertInput bytecode is (value+offset)*conversion, saved units to SI. Offset units are refused. */
  static double si(double value,double conversion,double offset){
    return offset==0&&Double.isFinite(conversion)&&conversion>0?value*conversion:Double.NaN;
  }
  /** The website row, or null with a fixed categorical reason in evidence (never exception text). */
  static Map<String,Object> row(String name,String className,int selectedParts,int lowPressureParts,double value,String unit,
      double conversion,double offset,double[][] partsBounds,Map<String,Object> evidence){
    String[] k=kind(className);double siValue=si(value,conversion,offset);String selection=selectionReason(selectedParts,lowPressureParts);
    String reason=k==null?"unsupported-class":selection!=null?selection:!label(name,80)?"name":!label(unit,16)?"unit":
      !Double.isFinite(value)?"non-finite":!Double.isFinite(siValue)?"unit-conversion":null;
    if(partsBounds!=null){boolean box=partsBounds.length==2&&partsBounds[0].length==3&&partsBounds[1].length==3;
      for(int i=0;box&&i<3;i++)box=Double.isFinite(partsBounds[0][i])&&Double.isFinite(partsBounds[1][i])&&partsBounds[0][i]<=partsBounds[1][i];
      if(!box)partsBounds=null;}
    if(reason!=null){evidence.put("status","unavailable");evidence.put("reason",reason);return null;}
    Map<String,Object> row=new LinkedHashMap<>();row.put("name",name);row.put("kind",k[0]);row.put("value",value);row.put("unit",unit);
    row.put("si_value",siValue);row.put("si_unit",k[1]);row.put("parts_bounds_m",partsBounds);
    evidence.put("status","available");evidence.put("row",row);return row;
  }
  /** Successful rows in saved order, preferred over failures, capped at MAX. */
  static List<Object> emitted(List<Map<String,Object>> evidence){
    List<Object> rows=new ArrayList<>();
    for(Map<String,Object> e:evidence)if("available".equals(e.get("status"))&&rows.size()<MAX)rows.add(e.get("row"));
    return rows;
  }
  /** Successful rows beyond the cap plus reports never examined: what the website does not show. */
  static int omitted(List<Map<String,Object>> evidence,int unexamined){
    int available=0;for(Map<String,Object> e:evidence)if("available".equals(e.get("status")))available++;
    return Math.max(0,available-MAX)+unexamined;
  }
}

/** Half car or full domain (pure, so local javac tests cover it without STAR). The decision is ExportResultSweep4K's
 *  domainHalfReason (PR #280) unchanged, so the slice videos and these results never disagree; test_macro binds the
 *  constants, rule, reasons and log line to that file. A full-domain sim keeps the car fixed and rotates the whole
 *  tunnel (yaw, pitch, roll); its old y=0 "Former Sym Plane" is an ordinary wall, not a symmetry boundary. Here a half
 *  car (anything not proven full) still requires its saved symmetry boundary. No value is ever scaled by this choice. */
final class DomainKind {
  static final double Y0_TOLERANCE_M=.005,FULL_CAR_SIDE_M=.1;
  static final String FULL_REASON="all full-domain conditions hold";
  static final String RULE="full only when every symmetry boundary of the fluid regions has known extents and none lies on y=0 (both y ends within tolerance_m), the car reaches at least car_side_m to each side of y=0 and the fluid extends beyond the car by more than tolerance_m on each side in y; anything else, including a failed read, is a half car whose saved symmetry boundary is required";
  static boolean symmetryOnY0(double lowY,double highY){return Math.abs(lowY)<=Y0_TOLERANCE_M&&Math.abs(highY)<=Y0_TOLERANCE_M;}
  // Why a source is not a full domain, or null when it is.
  static String halfReason(int y0Symmetries,int unknownSymmetries,double carLowY,double carHighY,double fluidLowY,double fluidHighY){
    for(double value:new double[]{carLowY,carHighY,fluidLowY,fluidHighY})if(!Double.isFinite(value))return "car or fluid y bounds unreadable";
    if(y0Symmetries>0)return y0Symmetries+" symmetry boundary(ies) on y=0";
    if(unknownSymmetries>0)return unknownSymmetries+" symmetry boundary(ies) of unknown extent";
    if(!(carLowY<=-FULL_CAR_SIDE_M&&carHighY>=FULL_CAR_SIDE_M))return "car does not reach "+FULL_CAR_SIDE_M+" m to each side of y=0";
    if(!(fluidLowY<carLowY-Y0_TOLERANCE_M&&fluidHighY>carHighY+Y0_TOLERANCE_M))return "fluid does not extend beyond the car on both sides in y";
    return null;
  }
  /** The recorded decision with its evidence. Unreadable bounds are recorded as null (the evidence JSON refuses NaN). */
  static Map<String,Object> record(int y0Symmetries,int unknownSymmetries,double carLowY,double carHighY,double fluidLowY,double fluidHighY,List<Object> symmetries){
    String reason=halfReason(y0Symmetries,unknownSymmetries,carLowY,carHighY,fluidLowY,fluidHighY);
    Map<String,Object> m=new LinkedHashMap<>();m.put("kind",reason==null?"full":"half");m.put("reason",reason==null?FULL_REASON:reason);
    m.put("rule",RULE);m.put("tolerance_m",Y0_TOLERANCE_M);m.put("car_side_m",FULL_CAR_SIDE_M);
    m.put("car_y_m",pair(carLowY,carHighY));m.put("fluid_y_m",pair(fluidLowY,fluidHighY));
    m.put("y0_symmetry_boundaries",y0Symmetries);m.put("unknown_symmetry_boundaries",unknownSymmetries);m.put("symmetry_boundaries",symmetries);
    return m;
  }
  /** A failed read: a half car. Only the exception class is recorded, never its message. */
  static Map<String,Object> failed(String errorClass){
    String name=errorClass!=null&&errorClass.matches("[A-Za-z][A-Za-z0-9]{0,79}")?errorClass:"RuntimeException";
    Map<String,Object> m=new LinkedHashMap<>();m.put("kind","half");m.put("reason","domain detection failed ("+name+")");m.put("rule",RULE);return m;
  }
  static double[] pair(double low,double high){return Double.isFinite(low)&&Double.isFinite(high)?new double[]{low,high}:null;}
  // One job-log line with the evidence and the decision, for half and full alike (same wording as the slice videos).
  static String logLine(Map<String,Object> domain){
    return "AERO_DOMAIN_KIND="+domain.get("kind")+" car_y="+yPair(domain.get("car_y_m"))+" fluid_y="+yPair(domain.get("fluid_y_m"))
      +" symmetry_on_y0="+domain.getOrDefault("y0_symmetry_boundaries","unknown")+" symmetry_unknown="+domain.getOrDefault("unknown_symmetry_boundaries","unknown")+" reason="+domain.get("reason");
  }
  static String yPair(Object value){return value instanceof double[] pair?Arrays.toString(pair):"unknown";}
}

/** The Full Car CLA report's presentation name: "Full Car CLA" in any letter case, spaces or underscores between the words
 *  ("Full_Car_ClA" in the team's files). "Full_Car_Cl" does not match. Pure, so test_macro checks it with javac alone. */
final class ClaReportName {
  static boolean matches(String name){return name!=null&&name.matches("(?i)full[ _]{1,3}car[ _]{1,3}cla");}
  /** null for laboratory -z (unit direction within 1e-6), else "wrong-direction", or "direction-unreadable" without a finite
   *  3-vector and frame. Same rule as cluster-jobs/InspectSetup.java ClaReport and templates/FirRun.java claDirection. */
  static String direction(String frameClass,double[] v){
    if(frameClass==null||v==null||v.length!=3)return "direction-unreadable";
    double norm=Math.sqrt(v[0]*v[0]+v[1]*v[1]+v[2]*v[2]);
    if(!Double.isFinite(norm))return "direction-unreadable";
    if(!frameClass.equals("star.common.LabCoordinateSystem")||norm==0)return "wrong-direction";
    double dx=v[0]/norm,dy=v[1]/norm,dz=v[2]/norm+1;
    return Math.sqrt(dx*dx+dy*dy+dz*dz)<=1e-6?null:"wrong-direction";
  }
  /** The vector for the evidence JSON, or null unless it is a finite 3-vector (the JSON writer refuses NaN/Infinity). */
  static double[] finiteOrNull(double[] v){
    if(v==null||v.length!=3)return null;
    for(double x:v)if(!Double.isFinite(x))return null;
    return v;
  }
  /** Sorted class|region|name of each part (region through getRegion when the part has one), by reflection so this
   *  helper needs no STAR classes. Same rule as cluster-jobs/InspectSetup.java ClaReport.parts and FirRun.claParts. */
  static java.util.List<String> partKeys(java.util.Collection<?> parts) throws Exception {
    java.util.List<String> keys=new java.util.ArrayList<>();
    for(Object part:parts){
      if(part==null)throw new IllegalStateException("missing part");
      String region="";
      try{Object owner=part.getClass().getMethod("getRegion").invoke(part);region=String.valueOf(owner.getClass().getMethod("getPresentationName").invoke(owner));}catch(NoSuchMethodException none){region="";}
      keys.add(part.getClass().getSimpleName()+"|"+region+"|"+part.getClass().getMethod("getPresentationName").invoke(part));
    }
    java.util.Collections.sort(keys);
    return keys;
  }
}

/** Pure name selection; deliberately refuses missing or ambiguous matches. */
final class NameDiscovery {
  public static <T> T choose(Collection<T> objects, Function<T,String> name,
      String role, String requested, String... aliases) {
    List<T> matches=new ArrayList<>(); List<String> available=new ArrayList<>();
    Set<String> accepted=new HashSet<>();
    for(String alias:aliases)accepted.add(normalize(alias));
    for(T object:objects){String n=name.apply(object);available.add(n);
      if(requested!=null ? n.equals(requested) : accepted.contains(normalize(n)))matches.add(object);
    }
    Collections.sort(available);
    if(matches.size()!=1)throw new IllegalStateException("Required "+role+" name: expected exactly one match for "+
      (requested!=null?requested:Arrays.toString(aliases))+"; found "+matches.size()+"; available="+available+
      ". Set target.names."+role+" to the exact saved name.");
    return matches.get(0);
  }
  /** Main region: an exact requested name wins and a single-region sim keeps the alias rule. With several regions
   *  (porous radiator/fan regions beside the main fluid) it is the one region owning the car (saved Cl report)
   *  boundaries; with no boundary owners the alias rule applies, and several owners refuse. */
  public static <T> T mainRegion(Collection<T> regions, Function<T,String> name, Collection<T> carOwners,
      String requested, String... aliases) {
    if(requested!=null||regions.size()<=1)return choose(regions,name,"region",requested,aliases);
    Set<T> owners=new LinkedHashSet<>(carOwners);
    if(owners.isEmpty())return choose(regions,name,"region",null,aliases);
    if(owners.size()!=1||!regions.containsAll(owners)){List<String> names=new ArrayList<>();for(T owner:owners)names.add(String.valueOf(name.apply(owner)));Collections.sort(names);
      throw new IllegalStateException("Required region: the car report boundaries must lie in exactly one region; found "+names+". Set target.names.region to the exact saved name.");}
    return owners.iterator().next();
  }
  static String normalize(String s){return s.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]", "");}
}
