import star.common.*;
import star.meshing.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;

/** STAR 2506 bounded mesh/solve job; the original input is never opened. */
public class FirRun extends StarMacro {
  private Simulation sim;
  private final List<String> warnings = new ArrayList<>();

  private static String quote(String s) {
    StringBuilder b = new StringBuilder("\"");
    for (char c : s.toCharArray()) {
      if (c == '\\' || c == '"') b.append('\\').append(c);
      else if (c < 32) b.append(String.format("\\u%04x", (int)c));
      else b.append(c);
    }
    return b.append('"').toString();
  }
  private static String array(Collection<String> a) {
    List<String> q = new ArrayList<>(); for (String s : a) q.add(quote(s));
    return "[" + String.join(",", q) + "]";
  }
  private void stage(String text) { sim.println("MESH_STAGE:" + text); }
  private FvRepresentation volume() {
    for (Representation r : sim.getRepresentationManager().getObjects())
      if (r instanceof FvRepresentation && r.getPresentationName().equals("Volume Mesh"))
        return (FvRepresentation)r;
    return null;
  }
  private void requireFreshSolution() {
    if (sim.getSimulationIterator().getCurrentIteration() != 0 || sim.getSolution().isInitialized())
      throw new IllegalStateException("New mesh must be uninitialized at iteration zero.");
  }
  private boolean volumeMesher(AutoMeshOperation op) {
    for (Object m : op.getMeshers().getObjects()) {
      String n = m.getClass().getSimpleName();
      if (n.equals("TrimmerAutoMesher") || n.equals("DualAutoMesher") || n.equals("TetAutoMesher")) return true;
    }
    return false;
  }
  private void upstream(MeshOperation op, Set<String> alreadyPlanned, Set<String> visiting) {
    if (!visiting.add(op.getPresentationName())) throw new IllegalStateException("Cyclic geometry dependency");
    List<Object> inputs = new ArrayList<Object>(op.getInputGeometryObjects().getObjects());
    if (op instanceof AutoMeshOperation) {
      for (CustomMeshControl c : ((AutoMeshOperation)op).getCustomMeshControls().getObjects())
        if (c.getEnableControl()) inputs.addAll(c.getGeometryObjects().getObjects());
    }
    for (Object selectedInput : inputs) {
      Object input = selectedInput;
      if (input instanceof PartSurface) input = ((PartSurface)input).getPart();
      if (!(input instanceof MeshOperationPart)) continue;
      MeshOperationPart part = (MeshOperationPart)input;
      MeshOperation producer = part.getOperation();
      if (producer == null) throw new IllegalStateException("Unresolved geometry producer: " + part.getPresentationName());
      boolean planned = alreadyPlanned.contains(producer.getPresentationName());
      if (!planned && (producer.isDirty() || part.needsUpdate() || part.isPartEmpty()))
        throw new IllegalStateException("Upstream geometry needs rebuilding: " + producer.getPresentationName());
      if (!planned) upstream(producer, alreadyPlanned, visiting);
    }
    visiting.remove(op.getPresentationName());
  }
  private List<MeshOperation> preflight(List<String> names) {
    MeshOperationManager manager = sim.get(MeshOperationManager.class);
    List<MeshOperation> selected = new ArrayList<>();
    Set<String> previous = new HashSet<>();
    int index = -1, volumeOperations = 0;
    for (String name : names) {
      MeshOperation op = manager.getObject(name);
      if (op == null) throw new IllegalArgumentException("Mesh operation not found: " + name);
      if (!(op instanceof AutoMeshOperation) && !(op instanceof SubtractPartsOperation) && !(op instanceof star.surfacetools.OffsetPartsOperation))
        throw new IllegalArgumentException("Operation type is not supported by this launcher: " + op.getClass().getName());
      if (op.getIndex() <= index || !previous.add(name))
        throw new IllegalArgumentException("Operations must be unique and in the saved case order");
      index = op.getIndex();
      if (op.hasEmptyInput()) throw new IllegalArgumentException("Operation has no input geometry: " + name);
      Set<String> preceding = new HashSet<>(previous); preceding.remove(name);
      upstream(op, preceding, new HashSet<String>());
      if (op instanceof AutoMeshOperation) {
        AutoMeshOperation auto = (AutoMeshOperation)op;
        if (volumeMesher(auto)) volumeOperations++;
        sim.println("MESH_PREFLIGHT operation=" + name + " parallel=" + auto.getMesherParallelModeOption().getSelectedElement());
        for (CustomMeshControl c : auto.getCustomMeshControls().getObjects()) {
          if (c.getEnableControl() && c.isEmpty())
            warnings.add("Enabled control has no selected geometry: " + name + " / " + c.getPresentationName());
        }
      }
      selected.add(op);
    }
    if (volumeOperations != 1 || !(selected.get(selected.size()-1) instanceof AutoMeshOperation)
        || !volumeMesher((AutoMeshOperation)selected.get(selected.size()-1)))
      throw new IllegalArgumentException("This first launcher requires exactly one volume mesh operation, last in the plan");
    // Multi-region cases (e.g. porous radiator/fan regions) are supported: the volume
    // representation, mesh report, cell-volume gate and flow gate all span every region.
    if (sim.getRegionManager().getRegions().isEmpty())
      throw new IllegalArgumentException("This launcher requires at least one region");
    for (String w : warnings) sim.println("MESH_WARNING:" + w);
    sim.println("MESH_PREFLIGHT_OK operations=" + array(names));
    return selected;
  }
  private void atomicText(Path path, String text) throws Exception {
    Path temp = path.resolveSibling(path.getFileName() + ".pending");
    if (Files.exists(path)) throw new IllegalStateException("Output already exists: " + path.getFileName());
    Files.writeString(temp, text + "\n", StandardCharsets.UTF_8, StandardOpenOption.CREATE_NEW);
    Files.move(temp, path, StandardCopyOption.ATOMIC_MOVE);
  }
  public void execute() {
    sim = getActiveSimulation();
    try { executeChecked(); }
    catch (Exception ex) {
      if (nativePreflight && !preflightPassed && output != null) {
        try { atomicText(output.resolve("preflight.json"),"{\"schema\":1,\"state\":\"failed\",\"plan_id\":"+quote(planId==null?"":planId)+",\"explanation\":"+quote("Native saved-state validation failed ("+ex.getClass().getSimpleName()+"). No solution or mesh actions were started.")+"}"); }
        catch (Exception ignored) { sim.println("FIR_PREFLIGHT_FAILURE_EVIDENCE_UNAVAILABLE"); }
      }
      sim.println("MESH_FAILED:" + ex.getClass().getSimpleName());
      throw new RuntimeException("Fir package failed: " + ex.getMessage(), ex);
    }
  }
  private Path output;
  private String mode, planId, inputSha, jobId;
  private String solutionPolicy;
  private int target;
  private boolean nativePreflight, preflightPassed;
  // A mesh-solve job runs two STAR sessions (run_job.py, FIR_PHASE): "setup" meshes and prepares the solve exactly as a
  // single session did, saves checkpoint-0.sim and exits; "solve" is a new STAR process on the same allocation that
  // loads that file and iterates. Measured on 2 x 192 cores: a fresh session loading a saved full-car mesh iterated
  // 1.3-1.4x faster than the session that had generated it. Every other mode runs in one session with no phase.
  private String phase,attemptNonce;
  static final String HANDOFF_FILE="solve-handoff.properties",HANDOFF_STATE="checkpoint-0.sim";
  static final long FINGERPRINT_BYTES=16L*1024*1024;
  private String sha256(Path path) throws Exception {
    java.security.MessageDigest hash=java.security.MessageDigest.getInstance("SHA-256");
    try(java.io.InputStream stream=Files.newInputStream(path)) {
      byte[] block=new byte[1024*1024];int count;
      while((count=stream.read(block))!=-1)hash.update(block,0,count);
    }
    return HexFormat.of().formatHex(hash.digest());
  }
  private List<String> nativeMeshNames() {
    List<String> names=new ArrayList<>();
    for(MeshOperation op:sim.get(MeshOperationManager.class).getOrderedOperations()) {
      if(op.hasEmptyInput())continue;
      if(op.isDirty() || op instanceof AutoMeshOperation && volumeMesher((AutoMeshOperation)op))names.add(op.getPresentationName());
    }
    return names;
  }
  private String requestJson(String kind,int value) {
    return mode.equals("mesh-only")?"null":"{\"kind\":"+quote(kind)+",\"value\":"+value+"}";
  }
  private void recordPreflight(SavedStateContract.State reviewed, String helperSha, int start, int additional,
      String kind, int value, List<String> names) throws Exception {
    String state=reviewed.json();
    state=state.substring(0,state.length()-1)+",\"source_sha256\":"+quote(inputSha)+",\"star_build\":"+quote(SavedStateContract.STAR_BUILD)+",\"helper_sha256\":"+quote(helperSha)+"}";
    atomicText(output.resolve("preflight.json"),"{\"schema\":1,\"state\":\"passed\",\"plan_id\":"+quote(planId)+",\"input_sha256\":"+quote(inputSha)
      +",\"star_build\":"+quote(SavedStateContract.STAR_BUILD)+",\"helper_sha256\":"+quote(helperSha)+",\"saved_state\":"+state
      +",\"mode\":"+quote(mode)+",\"solution_policy\":"+quote(solutionPolicy)+",\"start_iteration\":"+start+",\"target_iterations\":"+target
      +",\"additional_iterations\":"+additional+",\"iteration_request\":"+requestJson(kind,value)+",\"mesh_operations\":"+array(names)+"}");
    preflightPassed=true;
    sim.println("FIR_NATIVE_PREFLIGHT_PASSED");
  }
  private void disableAutosave() {
    AutoSave a=sim.getSimulationIterator().getAutoSave();
    a.setAutoSaveBatch(false);a.setAutoSaveMesh(false);a.setCheckpoint(false);a.setEnabled(false);a.getStarUpdate().setEnabled(false);
    for(AutoSaveFileSet f:a.getAutoSaveFileSetManager().getObjects()){f.setEnabled(false);f.getStarUpdate().setEnabled(false);if(f.getEnabled()||f.getStarUpdate().getEnabled())throw new IllegalStateException("Autosave file set remains enabled");}
    if(a.getAutoSaveBatch()||a.getAutoSaveMesh()||a.getCheckpoint()||a.getEnabled()||a.getStarUpdate().getEnabled())throw new IllegalStateException("Autosave remains enabled");
  }
  private void captureVariables(Properties properties,SavedStateContract.State reviewed,int start) throws Exception {
    String expected="@@VARIABLES_HELPER_SHA256@@";
    Path helper=Paths.get(System.getenv("FIR_PACKAGE_INPUT")).toRealPath().getParent().resolve("RunVariables.java");
    if(expected==null||!expected.matches("[a-f0-9]{64}")||!sha256(helper).equals(expected))
      throw new IllegalStateException("Variables helper contract mismatch");
    String overrideSha="@@OVERRIDES_HELPER_SHA256@@";
    Path overrideHelper=helper.resolveSibling("ParameterOverrides.java");
    if(!overrideSha.matches("[a-f0-9]{64}")||!sha256(overrideHelper).equals(overrideSha))
      throw new IllegalStateException("Parameter override helper contract mismatch");
    ParameterOverrides.apply(sim,properties,output);
    RunVariables.write(sim,output,jobId,planId,inputSha,SavedStateContract.STAR_BUILD,
      mode,solutionPolicy,start,mode.equals("mesh-only")?null:Integer.valueOf(target),reviewed.cells,
      properties.getProperty("study_id"),properties.getProperty("parameters_sha256",ParameterOverrides.EMPTY_SHA256));
    sim.println("FIR_VARIABLES_CAPTURED");
  }
  private void save(String name) throws Exception {
    sim.println("FIR_SAVE_START: "+name);
    Path pending=output.resolve(name.replace(".sim",".pending.sim"));
    if(Files.exists(pending))throw new IllegalStateException("Incomplete save already exists");
    sim.saveState(pending.toString());
    if(!Files.isRegularFile(pending)||Files.size(pending)<1)throw new IllegalStateException("Save is missing");
    Files.move(pending,output.resolve(name),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
    sim.println("FIR_SAVE_COMPLETE: "+name);
  }
  private star.base.report.MinReport minimum(String label,FieldFunction field,FvRepresentation mesh) {
    star.base.report.MinReport r=sim.getReportManager().createReport(star.base.report.MinReport.class);
    r.setPresentationName(label);r.setRepresentation(mesh);r.setFieldFunction(field);r.getParts().setObjects(sim.getRegionManager().getRegions());return r;
  }
  private star.base.report.MaxReport maximum(String label,FieldFunction field,FvRepresentation mesh) {
    star.base.report.MaxReport r=sim.getReportManager().createReport(star.base.report.MaxReport.class);
    r.setPresentationName(label);r.setRepresentation(mesh);r.setFieldFunction(field);r.getParts().setObjects(sim.getRegionManager().getRegions());return r;
  }
  private double meshGate(FvRepresentation mesh) throws Exception {
    if(mesh==null||mesh.getCellCount()<=0||mesh.getVertexCount()<=0||mesh.getInteriorFaceCount()<0)throw new IllegalStateException("Empty or invalid mesh counts");
    FieldFunction cellVolume=sim.getFieldFunctionManager().getFunction("Volume");
    if(cellVolume==null||!cellVolume.getDimensions().equals(Dimensions.Builder().volume(1).build()))throw new IllegalStateException("Cell Volume field unavailable");
    double min=minimum("Fir minimum cell volume",cellVolume,mesh).getReportMonitorValue();
    double max=maximum("Fir maximum cell volume",cellVolume,mesh).getReportMonitorValue();
    if(!Double.isFinite(min)||!Double.isFinite(max)||min<=0||max<min)throw new IllegalStateException("Non-positive or non-finite cell volume");
    String report=String.valueOf(mesh.generateMeshReport(new ArrayList<Region>(sim.getRegionManager().getRegions())));
    if(report.isBlank()||report.matches("(?is).*\\b(?:NaN|[+-]?Infinity)\\b.*"))throw new IllegalStateException("Mesh report is empty or non-finite");
    atomicText(output.resolve("mesh-report.txt"),report);
    return min;
  }
  private star.base.report.MinReport flowPressureMin;
  private star.base.report.MaxReport flowPressureMax,flowSpeedMax;
  private boolean matchingRegionReport(star.base.report.Report existing,String name,List<Boundary> boundaries) {
    if(!name.equals(existing.getPresentationName()) || !(existing instanceof star.flow.ForceReport))return false;
    try {
      star.flow.ForceReport report=(star.flow.ForceReport)existing;
      return report.getRepresentation().equals(volume())
        && report.getReferencePressure().getSIValue()==0
        && report.getCoordinateSystem().equals(sim.getCoordinateSystemManager().getLabCoordinateSystem())
        && Arrays.equals(report.getDirection().getSIVector().toDoubleArray(),new double[]{0,0,-1})
        && report.getUnits().equals(sim.getUnitsManager().getObject("N"))
        && report.getForceOption().getSelectedElement()==star.flow.ForceReportForceOption.Type.PRESSURE_AND_SHEAR
        && !report.getUseIdealization() && report.getParts().getObjects().size()==boundaries.size()
        && report.getParts().getObjects().containsAll(boundaries);
    }catch(Exception unavailable){return false;}
  }
  private void prepareTelemetry() {
    // Called only after executeChecked has verified the isolated job copy.
    regionReports.clear();
    String[] car={"Bodywork","Chassis","Flow Conditioning","Front Tires","Front Wing","Nose Cone","Percy",
      "Rear Tires","Rear Wing","Rear Wing Mounting","Undertray","UC22 Powertrain","UC26 Suspention"};
    // A car boundary may live in any region of a multi-region case. Same-named
    // boundaries in several regions are integrated together in one report.
    List<Region> regions=new ArrayList<Region>(sim.getRegionManager().getRegions());
    for(String boundary:car) {
      String name="Aero_Region_Downforce__"+boundary;
      star.flow.ForceReport created=null;
      try {
        boolean saved=false,collision=false;
        star.base.report.Report reserved=null;
        for(star.base.report.Report existing:sim.getReportManager().getObjects()) {
          String label=existing.getPresentationName();
          if(label.equalsIgnoreCase(name)){collision=true;reserved=existing;}
          if(boundary.equals("Front Wing")&&label.equals("Downforce_Front_Wing")
              ||boundary.equals("Rear Wing")&&label.equals("Downforce_Rear_Wing")
              ||boundary.equals("Undertray")&&(label.equals("Downforce_Undertray")||label.equals("Downforce_undertray")))saved=true;
        }
        if(saved)continue;
        if(regions.isEmpty()){reportUnavailable(name,"region-count");continue;}
        List<Boundary> selected=new ArrayList<>();
        for(Region region:regions)
          for(Boundary candidate:region.getBoundaryManager().getObjects())
            if(boundary.equals(candidate.getPresentationName()))selected.add(candidate);
        if(collision){
          if(!selected.isEmpty() && matchingRegionReport(reserved,name,selected))regionReports.add(name);
          else reportUnavailable(name,"name-collision");
          continue;
        }
        if(selected.isEmpty()){reportUnavailable(name,"boundary-missing");continue;}
        star.flow.ForceReport report=sim.getReportManager().createReport(star.flow.ForceReport.class);
        created=report;
        report.setPresentationName(name);
        report.setRepresentation(volume());
        report.getReferencePressure().setValue(0);
        report.setCoordinateSystem(sim.getCoordinateSystemManager().getLabCoordinateSystem());
        report.getDirection().setComponents(0,0,-1);
        report.setUnits((Units)sim.getUnitsManager().getObject("N"));
        report.getForceOption().setSelected(star.flow.ForceReportForceOption.Type.PRESSURE_AND_SHEAR);
        report.setUseIdealization(false);
        if(selected.size()==1)report.getParts().setObjects(selected.get(0));
        else report.getParts().setObjects(selected);
        regionReports.add(name);
      }catch(Exception unavailable){
        if(created!=null)sim.getReportManager().removeObjects(created);
        reportUnavailable(name,"creation-failed");
      }
    }
    flushRegionUnavailable();
    try {
      star.base.report.Report saved=sim.getReportManager().getReport("Full_Car_Cl");
      if(!(saved instanceof star.flow.ForceCoefficientReport)||!saved.getPresentationName().equals("Full_Car_Cl"))
        throw new IllegalStateException("Cl reference unavailable");
      double area=((star.flow.ForceCoefficientReport)saved).getReferenceArea().getSIValue();
      if(!Double.isFinite(area)||area<=0)throw new IllegalStateException("Cl reference unavailable");
      sim.println("FIR_CL_REFERENCE_AREA_M2: "+area);
    }catch(Exception unavailable){sim.println("FIR_CL_REFERENCE_AREA_UNAVAILABLE");}
    // The live whole-car ClA source: the saved Full Car CLA report the desktop inspection named in plan.json (run_job.py
    // passes its exact name). Its value is sampled as STAR computes it, with the reference area it was saved with; the
    // area is printed once so the monitor can label and check it. Nothing is created, changed or scaled.
    String claName=System.getenv("FIR_CLA_REPORT");
    // A plan without an inspected record (no local inspection): find the report here by the same rule as InspectSetup
    // ClaReport, exactly one by name and a ForceCoefficientReport, and name it for the monitor.
    boolean claDiscover=(claName==null||claName.isEmpty())&&"1".equals(System.getenv("FIR_CLA_REPORT_DISCOVER"));
    if((claName!=null&&!claName.isEmpty())||claDiscover) {
      try {
        if(claDiscover){
          List<star.base.report.Report> matches=new ArrayList<>();
          for(star.base.report.Report r:sim.getReportManager().getObjects()){
            String n=r.getPresentationName();
            if(n!=null&&n.matches("(?i)full[ _]{1,3}car[ _]{1,3}cla"))matches.add(r);
          }
          if(matches.size()!=1){sim.println("FIR_CLA_REPORT_UNAVAILABLE: "+(matches.isEmpty()?"missing":"ambiguous"));return;}
          if(!(matches.get(0) instanceof star.flow.ForceCoefficientReport)){sim.println("FIR_CLA_REPORT_UNAVAILABLE: wrong-type");return;}
          claName=matches.get(0).getPresentationName();
          sim.println("FIR_CLA_REPORT_NAME: "+claName);
        }
        if(!claName.matches("(?i)full[ _]{1,3}car[ _]{1,3}cla"))throw new IllegalStateException("Full Car CLA report name");
        star.base.report.Report saved=sim.getReportManager().getReport(claName);
        if(!(saved instanceof star.flow.ForceCoefficientReport)||!claName.equals(saved.getPresentationName()))
          throw new IllegalStateException("Full Car CLA report unavailable");
        double area=((star.flow.ForceCoefficientReport)saved).getReferenceArea().getSIValue();
        if(!Double.isFinite(area)||area<=0)throw new IllegalStateException("Full Car CLA reference unavailable");
        // Only a downforce report is whole-car ClA: its saved force direction must be laboratory -z.
        String direction=claDirection(saved);
        if(direction!=null){sim.println("FIR_CLA_REPORT_UNAVAILABLE: "+direction);return;}
        // Warning only: a report over other parts than Full_Car_Cl's (both selections read from definitions).
        Object clSaved=null;
        try{clSaved=sim.getReportManager().getReport("Full_Car_Cl");}catch(Exception unreadable){clSaved=null;}
        if("differ".equals(claParts(saved,clSaved)))sim.println("FIR_CLA_PARTS_DIFFER");
        claReport=saved;
        sim.println("FIR_CLA_REFERENCE_AREA_M2: "+area);
      }catch(Exception unavailable){claReport=null;sim.println("FIR_CLA_REPORT_UNAVAILABLE: lookup-failed");}
    }
  }
  /** null when the report's saved force direction is laboratory -z (unit vector within 1e-6), else "wrong-direction",
   *  or "direction-unreadable" when it cannot be read. Read by reflection: definitions only, nothing evaluated or changed.
   *  Same rule as InspectSetup.java ClaReport and ExtractEngineeringResults.java. */
  static String claDirection(Object report) {
    try {
      Object frame=claCall(report,"getCoordinateSystem");
      boolean lab=false;
      for(Class<?> type=frame==null?null:frame.getClass();type!=null;type=type.getSuperclass())lab|=type.getSimpleName().equals("LabCoordinateSystem");
      Object vector=claCall(claCall(claCall(report,"getDirection"),"getSIVector"),"toDoubleArray");
      if(!(vector instanceof double[])||((double[])vector).length!=3)return "direction-unreadable";
      double[] v=(double[])vector;double norm=Math.sqrt(v[0]*v[0]+v[1]*v[1]+v[2]*v[2]);
      if(!Double.isFinite(norm))return "direction-unreadable";
      if(!lab||norm==0)return "wrong-direction";
      double dx=v[0]/norm,dy=v[1]/norm,dz=v[2]/norm+1;
      return Math.sqrt(dx*dx+dy*dy+dz*dz)<=1e-6?null:"wrong-direction";
    } catch(Exception|LinkageError unreadable) { return "direction-unreadable"; }
  }
  /** "same" or "differ" when both reports' part selections are readable from definitions (class, region and name of
   *  each part), else null: not checked. Same rule as InspectSetup.java ClaReport and ExtractEngineeringResults.java. */
  static String claParts(Object report,Object reference) {
    try { return claPartKeys(report).equals(claPartKeys(reference))?"same":"differ"; }
    catch(Exception|LinkageError unreadable) { return null; }
  }
  private static List<String> claPartKeys(Object report) throws Exception {
    Object objects=claCall(claCall(report,"getParts"),"getObjects");
    if(!(objects instanceof Collection))throw new IllegalStateException("parts are not a collection");
    List<String> keys=new ArrayList<>();
    for(Object part:(Collection<?>)objects){
      if(part==null)throw new IllegalStateException("missing part");
      String region="";
      try{region=String.valueOf(claCall(claCall(part,"getRegion"),"getPresentationName"));}catch(NoSuchMethodException none){region="";}
      keys.add(part.getClass().getSimpleName()+"|"+region+"|"+claCall(part,"getPresentationName"));
    }
    Collections.sort(keys);
    return keys;
  }
  private static Object claCall(Object target,String name) throws Exception {
    if(target==null)throw new IllegalStateException(name+" on a missing object");
    return target.getClass().getMethod(name).invoke(target);
  }
  private static final Set<String> CORE_REPORTS = new HashSet<>(Arrays.asList(
      "Full_Car_Downforce","Total_Car_Drag","Full_Car_Cl","Full_Car_Cd"));
  private final Set<String> regionReports = new LinkedHashSet<>();
  private final Set<String> unavailableReports = new HashSet<>();
  private star.base.report.Report claReport;
  private final Set<String> claFailures = new HashSet<>();
  private void sampleClaReport() {
    if(claReport==null)return;
    String failure;
    try{
      double value=claReport.getReportMonitorValue();
      if(Double.isFinite(value)){sim.println("FIR_CLA_REPORT: iteration="+sim.getSimulationIterator().getCurrentIteration()+" value="+value);return;}
      failure="non-finite";
    }catch(Exception unavailable){failure="evaluation-failed";}
    // Optional telemetry: never stops the solve; each fixed reason is reported once.
    if(claFailures.add(failure))sim.println("FIR_CLA_REPORT_UNAVAILABLE: "+failure);
  }
  private final Map<String,String> unavailableRegions = new LinkedHashMap<>();
  private int emittedRegionFailures;
  private void flushRegionUnavailable() {
    if(unavailableRegions.size()==emittedRegionFailures)return;
    Map<String,Integer> counts=new LinkedHashMap<>();
    for(String reason:unavailableRegions.values())counts.put(reason,counts.getOrDefault(reason,0)+1);
    List<String> summary=new ArrayList<>();
    for(Map.Entry<String,Integer> entry:counts.entrySet())summary.add(entry.getValue()+" "+entry.getKey());
    sim.println("FIR_REGION_REPORTS_UNAVAILABLE: "+String.join(", ",summary));
    emittedRegionFailures=unavailableRegions.size();
  }
  private void reportUnavailable(String name,String reason) {
    // Fixed categorical reasons only: never expose exception text or paths.
    if(name.startsWith("Aero_Region_Downforce__")){unavailableRegions.putIfAbsent(name,reason);return;}
    if(unavailableReports.add(name))sim.println("FIR_REPORT_UNAVAILABLE: "+name+" "+reason);
  }
  private void sampleReports() {
    // run_job.py supplies the exact names from its declared unit/quantity map.
    // Values retain the saved simulation-domain selection and sign; no 2x here.
    String declared=System.getenv("FIR_REPORT_ALLOWLIST");
    Set<String> names=new LinkedHashSet<>();
    if(declared!=null&&!declared.isEmpty())names.addAll(Arrays.asList(declared.split("\n")));
    names.addAll(regionReports);
    // First, so the whole-car ClA series is created before the region reports reach the monitor's 32-series limit.
    sampleClaReport();
    for(String name:names) {
      boolean core=CORE_REPORTS.contains(name);
      star.base.report.Report report;
      try{
        report=sim.getReportManager().getReport(name);
        // STAR lookup may ignore case. A returned alias is missing for this spelling.
        if(report==null||!name.equals(report.getPresentationName()))continue;
      }catch(Exception unavailable){if(!core)reportUnavailable(name,"lookup-failed");continue;}
      if(core){
        // Preserve the four existing physical-validity guards: evaluation errors
        // and non-finite totals must still prevent the next checkpoint.
        double value=report.getReportMonitorValue();
        if(!Double.isFinite(value))throw new IllegalStateException("Non-finite saved force report");
        sim.println("FIR_REPORT: iteration="+sim.getSimulationIterator().getCurrentIteration()+" name="+name+" value="+value);
      }else{
        try{
          double value=report.getReportMonitorValue();
          if(!Double.isFinite(value)){reportUnavailable(name,"non-finite");continue;}
          sim.println("FIR_REPORT: iteration="+sim.getSimulationIterator().getCurrentIteration()+" name="+name+" value="+value);
        }catch(Exception unavailable){reportUnavailable(name,"evaluation-failed");}
      }
    }
    flushRegionUnavailable();
  }
  private void finiteFlow(FvRepresentation mesh) {
    if(flowPressureMin==null){
      FieldFunction pressure=sim.getFieldFunctionManager().getFunction("Pressure");
      FieldFunction speed=sim.getFieldFunctionManager().getFunction("Velocity").getMagnitudeFunction();
      flowPressureMin=minimum("Fir flow pressure minimum",pressure,mesh);flowPressureMax=maximum("Fir flow pressure maximum",pressure,mesh);flowSpeedMax=maximum("Fir flow speed maximum",speed,mesh);
    }
    double pmin=flowPressureMin.getReportMonitorValue();
    double pmax=flowPressureMax.getReportMonitorValue();
    double vmax=flowSpeedMax.getReportMonitorValue();
    if(!Double.isFinite(pmin)||!Double.isFinite(pmax)||!Double.isFinite(vmax)||vmax<0)throw new IllegalStateException("Non-finite flow field");
    sampleReports();
  }
  // Opt-in (run.properties mesh.remove.cutoff.cells=true, mesh-solve only). Runs after
  // meshed.sim is saved and before initialization, on the private copy only.
  private static final String CUTOFF_FILE="cutoff-cells.json";
  private static final long CUTOFF_PIECE_CELLS=1000,CUTOFF_TOTAL_CELLS=5000;
  private static final int CUTOFF_PIECES=20;
  private boolean removeCutoff;
  private long elementCount(java.util.function.Consumer<star.base.report.ElementCountReport> select,FvRepresentation mesh) {
    star.base.report.ElementCountReport r=sim.getReportManager().createReport(star.base.report.ElementCountReport.class);
    try {
      r.setRepresentation(mesh);select.accept(r);
      double value=r.getReportMonitorValue();
      if(!Double.isFinite(value)||value<0||value!=Math.rint(value))throw new IllegalStateException("Cut-off cell survey returned an invalid element count");
      return (long)value;
    } finally { sim.getReportManager().removeObjects(r); }
  }
  private double[] centroidRange(Region piece,FieldFunction component,FvRepresentation mesh) {
    star.base.report.MinReport lo=sim.getReportManager().createReport(star.base.report.MinReport.class);
    star.base.report.MaxReport hi=sim.getReportManager().createReport(star.base.report.MaxReport.class);
    try {
      lo.setRepresentation(mesh);lo.setFieldFunction(component);lo.getParts().setObjects(piece);
      hi.setRepresentation(mesh);hi.setFieldFunction(component);hi.getParts().setObjects(piece);
      double min=lo.getReportMonitorValue(),max=hi.getReportMonitorValue();
      if(!Double.isFinite(min)||!Double.isFinite(max)||max<min)throw new IllegalStateException("Cut-off cell survey returned a non-finite centroid range");
      return new double[]{min,max};
    } finally { sim.getReportManager().removeObjects(lo);sim.getReportManager().removeObjects(hi); }
  }
  private static String range(double[] r){return "["+r[0]+","+r[1]+"]";}
  private String cutoffJson(String state,String reason,List<String> fluids,long before,long after,int pieces,long cells,List<String> records) {
    return "{\"schema\":1,\"job_id\":"+quote(jobId==null?"":jobId)+",\"state\":"+quote(state)+(reason==null?"":",\"reason\":"+quote(reason))
      +",\"input_sha256\":"+quote(inputSha)+",\"limits\":{\"piece_cells_below\":"+CUTOFF_PIECE_CELLS+",\"max_pieces\":"+CUTOFF_PIECES+",\"max_total_cells\":"+CUTOFF_TOTAL_CELLS+"}"
      +",\"fluid_regions\":"+array(fluids)+",\"cells_before\":"+before+(after<0?"":",\"cells_after\":"+after)
      +",\"pieces\":"+pieces+",\"cells\":"+cells+",\"removed\":["+String.join(",",records)+"]}";
  }
  private void refuseCutoff(String reason,List<String> fluids,long before,int pieces,long cells,List<String> records) throws Exception {
    sim.println("FIR_CUTOFF_CELLS_REFUSED: pieces="+pieces+" cells="+cells+" reason="+reason);
    atomicText(output.resolve(CUTOFF_FILE),cutoffJson("refused",reason,fluids,before,-1,pieces,cells,records));
    throw new IllegalStateException("Cut-off cell removal refused, nothing deleted: "+reason);
  }
  // Interface getters are read by name so an interface type without one cannot break compilation;
  // a getter that exists but fails, or a side with no readable boundary, is recorded as a doubt.
  private static final String[][] INTERFACE_SIDES={{"getRegion0","getParentBoundary0","getBoundary0","getInterfaceBoundary0"},{"getRegion1","getParentBoundary1","getBoundary1","getInterfaceBoundary1"}};
  private static Object getter(Object target,String name,List<String> doubts,String label) {
    java.lang.reflect.Method method;
    try { method=target.getClass().getMethod(name); } catch(NoSuchMethodException e) { return null; }
    try { return method.invoke(target); } catch(ReflectiveOperationException|RuntimeException e) { doubts.add("interface "+label+" ("+name+" failed)");return null; }
  }
  // Every boundary taking part in any interface, parents included: STAR can leave interface faces on the
  // parent wall until the solution is initialized. Keyed region+name ("*" when the region is unreadable).
  private void interfaceBoundaries(Map<String,String> keys,Set<Boundary> objects,List<String> doubts) {
    for(Object face:new ArrayList<Object>(sim.getInterfaceManager().getObjects())){
      Object named=getter(face,"getPresentationName",doubts,"?");
      String label=named==null?face.getClass().getSimpleName():named.toString();
      for(String[] side:INTERFACE_SIDES){
        Object region=getter(face,side[0],doubts,label);
        String regionName=region instanceof Region?((Region)region).getPresentationName():"*";
        int found=0;
        for(int i=1;i<side.length;i++){
          Object boundary=getter(face,side[i],doubts,label);
          if(!(boundary instanceof Boundary))continue;
          found++;objects.add((Boundary)boundary);
          keys.put(regionName+"\u0000"+((Boundary)boundary).getPresentationName(),label);
        }
        if(found==0)doubts.add("interface "+label+" (no readable boundary on side "+side[0].substring(side[0].length()-1)+")");
      }
    }
  }
  // The interface a piece boundary belongs to, matching the object, or the name (or a numbered split copy of it)
  // on the original region, the piece itself or an unreadable region; null when it is not on an interface.
  private static String interfaceOf(Boundary b,String origin,String piece,Map<String,String> keys,Set<Boundary> objects) {
    if(objects.contains(b))return "(same boundary object)";
    String name=b.getPresentationName();
    for(String candidate:new String[]{name,name.replaceFirst("\\s*\\d+$","")})
      for(String region:new String[]{origin,piece,"*"}){String hit=keys.get(region+"\u0000"+candidate);if(hit!=null)return hit;}
    return null;
  }
  private void removeCutoffCells() throws Exception {
    FvRepresentation mesh=volume();
    long before=mesh.getCellCount();
    FieldFunction centroid=sim.getFieldFunctionManager().getFunction("Centroid");
    if(centroid==null)throw new IllegalStateException("Centroid field unavailable for cut-off cell survey");
    List<Region> fluids=new ArrayList<>();List<String> fluidNames=new ArrayList<>();
    for(Region r:new ArrayList<Region>(sim.getRegionManager().getRegions())){
      Object type=r.getRegionType();
      if(type!=null&&type.getClass().getSimpleName().equals("FluidRegion")){fluids.add(r);fluidNames.add(r.getPresentationName());}
    }
    if(fluids.isEmpty())throw new IllegalStateException("Cut-off cell removal found no fluid region");
    if(new HashSet<String>(fluidNames).size()!=fluidNames.size())throw new IllegalStateException("Cut-off cell removal requires unique fluid region names");
    // Interface boundaries are read before the split and again after it, and both sets count.
    Map<String,String> interfaceKeys=new HashMap<>();List<String> interfaceDoubts=new ArrayList<>();
    Set<Boundary> interfaceObjects=Collections.newSetFromMap(new IdentityHashMap<Boundary,Boolean>());
    interfaceBoundaries(interfaceKeys,interfaceObjects,interfaceDoubts);
    // Only the largest fluid region (the main flow region) is split. Other fluid regions can be several separate
    // bodies by design (a Fan region holding a left and a right fan), and a split cannot be undone.
    Region mainFluid=fluids.get(0);long mainCells=-1;
    for(Region r:fluids){long cells=elementCount(c->c.getParts().setObjects(r),mesh);if(cells>mainCells){mainFluid=r;mainCells=cells;}}
    fluids=new ArrayList<>(List.of(mainFluid));
    sim.println("FIR_CUTOFF_REGION: "+quote(mainFluid.getPresentationName())+" cells="+mainCells);
    Map<Region,String> keepers=new LinkedHashMap<>();
    List<Region> doomed=new ArrayList<>();Map<Region,String> origin=new HashMap<>();Map<Region,Long> counts=new HashMap<>();
    List<String> none=new ArrayList<>();
    int candidates=0;
    for(Region original:fluids){
      String name=original.getPresentationName();
      Set<Region> existing=Collections.newSetFromMap(new IdentityHashMap<Region,Boolean>());
      existing.addAll(sim.getRegionManager().getRegions());
      sim.getMeshManager().splitNonContiguousRegions(List.of(original));
      List<Region> group=new ArrayList<>();
      for(Region r:sim.getRegionManager().getRegions())if(r==original||!existing.contains(r))group.add(r);
      if(group.isEmpty())throw new IllegalStateException("Fluid region vanished during split: "+name);
      candidates+=group.size()-1;
      if(candidates>CUTOFF_PIECES)refuseCutoff("more than "+CUTOFF_PIECES+" separate pieces",fluidNames,before,candidates,0,none);
      Region largest=group.get(0);long largestCells=-1;
      for(Region piece:group){long cells=elementCount(r->r.getParts().setObjects(piece),mesh);counts.put(piece,cells);if(cells>largestCells){largest=piece;largestCells=cells;}}
      // Reports, derived parts and interfaces hold the original Region object: it must be the piece kept, under its own name.
      if(largest!=original||!name.equals(largest.getPresentationName()))
        refuseCutoff("region "+name+" would not be kept as the same region object under its original name (largest piece after the split: "+largest.getPresentationName()+")",fluidNames,before,candidates,0,none);
      keepers.put(largest,name);
      for(Region piece:group){
        if(piece==largest)continue;
        if(counts.get(piece)>=CUTOFF_PIECE_CELLS)refuseCutoff("region "+name+" splits into more than one piece of "+CUTOFF_PIECE_CELLS+" cells or more",fluidNames,before,candidates,0,none);
        doomed.add(piece);origin.put(piece,name);
      }
    }
    long total=0;for(Region piece:doomed)total+=counts.get(piece);
    if(total>CUTOFF_TOTAL_CELLS)refuseCutoff("more than "+CUTOFF_TOTAL_CELLS+" cells to delete",fluidNames,before,doomed.size(),total,none);
    // Each kept region name must belong to exactly one region that would remain, checked before deleting.
    Set<Region> doomedSet=Collections.newSetFromMap(new IdentityHashMap<Region,Boolean>());doomedSet.addAll(doomed);
    for(String name:keepers.values()){
      int same=0;for(Region r:sim.getRegionManager().getRegions())if(!doomedSet.contains(r)&&name.equals(r.getPresentationName()))same++;
      if(same!=1)refuseCutoff("region name "+name+" would not be unique after removal",fluidNames,before,doomed.size(),total,none);
    }
    if(!doomed.isEmpty())interfaceBoundaries(interfaceKeys,interfaceObjects,interfaceDoubts);
    // Record every piece before deleting anything; any non-wall face means it is not a sealed pocket,
    // and any face on a boundary that takes part in an interface means it may not be sealed either.
    FieldFunction[] axes={centroid.getComponentFunction(0),centroid.getComponentFunction(1),centroid.getComponentFunction(2)};
    List<String> records=new ArrayList<>(),lines=new ArrayList<>();String problem=null;
    for(Region piece:doomed){
      double[][] box={centroidRange(piece,axes[0],mesh),centroidRange(piece,axes[1],mesh),centroidRange(piece,axes[2],mesh)};
      List<String> boundaries=new ArrayList<>();long faces=0;
      for(Boundary b:piece.getBoundaryManager().getObjects()){
        long n=elementCount(r->r.getParts().setObjects(b),mesh);
        String type=b.getBoundaryType()==null?"unknown":b.getBoundaryType().getClass().getSimpleName();
        boundaries.add("{\"name\":"+quote(b.getPresentationName())+",\"type\":"+quote(type)+",\"faces\":"+n+"}");
        faces+=n;
        if(n>0&&!type.equals("WallBoundary")&&problem==null)problem="piece "+piece.getPresentationName()+" of region "+origin.get(piece)+" has non-wall boundary "+b.getPresentationName()+" ("+type+")";
        String shared=n>0&&problem==null?interfaceOf(b,origin.get(piece),piece.getPresentationName(),interfaceKeys,interfaceObjects):null;
        if(shared!=null)problem="piece "+piece.getPresentationName()+" of region "+origin.get(piece)+" has "+n+" faces on boundary "+b.getPresentationName()+", which takes part in interface "+shared;
      }
      if(faces<=0&&problem==null)problem="piece "+piece.getPresentationName()+" of region "+origin.get(piece)+" has no boundary faces";
      String bounds="["+String.join(",",boundaries)+"]";
      records.add("{\"region\":"+quote(origin.get(piece))+",\"piece\":"+quote(piece.getPresentationName())+",\"cells\":"+counts.get(piece)
        +",\"x\":"+range(box[0])+",\"y\":"+range(box[1])+",\"z\":"+range(box[2])+",\"boundaries\":"+bounds+"}");
      lines.add("FIR_CUTOFF_PIECE: region="+quote(origin.get(piece))+" piece="+quote(piece.getPresentationName())+" cells="+counts.get(piece)
        +" x="+range(box[0])+" y="+range(box[1])+" z="+range(box[2])+" boundaries="+bounds);
    }
    if(problem==null&&!doomed.isEmpty()&&!interfaceDoubts.isEmpty())problem="cannot tell which boundaries take part in "+interfaceDoubts.get(0);
    if(problem!=null)refuseCutoff(problem,fluidNames,before,doomed.size(),total,records);
    if(!doomed.isEmpty())sim.getRegionManager().removeRegions(doomed);
    // Consistency after deletion: the guard rejects a mismatch at completion, so fail now rather than solve first.
    List<Region> remaining=new ArrayList<Region>(sim.getRegionManager().getRegions());
    long after=volume().getCellCount();
    String mismatch=null;
    for(Region piece:doomed)for(Region r:remaining)if(r==piece)mismatch="cut-off piece "+piece.getPresentationName()+" was not removed";
    for(Map.Entry<Region,String> keep:keepers.entrySet()){
      boolean found=false;for(Region r:remaining)if(r==keep.getKey())found=true;
      if(!found||!keep.getValue().equals(keep.getKey().getPresentationName()))mismatch="fluid region "+keep.getValue()+" changed during cut-off removal";
    }
    if(mismatch==null&&after!=before-total)mismatch="cell count before="+before+" removed="+total+" after="+after;
    if(mismatch!=null){
      sim.println("FIR_CUTOFF_CELLS_FAILED: "+mismatch);
      atomicText(output.resolve(CUTOFF_FILE),cutoffJson("failed",mismatch,fluidNames,before,after,doomed.size(),total,records));
      throw new IllegalStateException("Cut-off cell removal failed after deletion: "+mismatch);
    }
    for(String line:lines)sim.println(line);
    sim.println("FIR_CUTOFF_CELLS_REMOVED: pieces="+doomed.size()+" cells="+total);
    atomicText(output.resolve(CUTOFF_FILE),cutoffJson("removed",null,fluidNames,before,after,doomed.size(),total,records));
  }
  private void executeChecked() throws Exception {
    unavailableReports.clear();
    unavailableRegions.clear();
    emittedRegionFailures=0;
    Properties properties=new Properties();
    try(java.io.Reader reader=Files.newBufferedReader(Paths.get(System.getenv("FIR_RUN_PROPERTIES")),StandardCharsets.UTF_8)){properties.load(reader);}
    nativePreflight="fir".equals(properties.getProperty("preflight.location"));
    mode=properties.getProperty("mode");planId=properties.getProperty("id");inputSha=properties.getProperty("source.sha256");jobId=System.getenv("SLURM_JOB_ID");
    target=nativePreflight?0:Integer.parseInt(properties.getProperty("target.iterations"));
    if(!Arrays.asList("mesh-only","mesh-solve","solve").contains(mode)||!planId.matches("[a-f0-9-]{36}")||!inputSha.matches("[a-f0-9]{64}"))throw new IllegalStateException("Invalid prepared plan");
    if(!nativePreflight && (mode.equals("mesh-only")?target!=0:target<1||target>10000000))throw new IllegalStateException("Invalid target iteration");
    // Opt-in per plan; the property is absent unless the operator set remove_cutoff_cells.
    String cutoff=properties.getProperty("mesh.remove.cutoff.cells");
    removeCutoff=cutoff!=null;
    if(removeCutoff&&(!cutoff.equals("true")||!mode.equals("mesh-solve")))throw new IllegalStateException("Cut-off cell removal applies only to mesh-solve plans");
    phase=System.getenv("FIR_PHASE");
    if(mode.equals("mesh-solve")?!"setup".equals(phase)&&!"solve".equals(phase):phase!=null&&!phase.isEmpty())
      throw new IllegalStateException("A mesh-solve plan runs a setup and a solve STAR session; other modes run in one");
    if(phase!=null&&!phase.isEmpty()) {
      // run_job.py's per-attempt nonce: the setup session records it, the solve session accepts only a record carrying it.
      attemptNonce=System.getenv("FIR_SESSION_NONCE");
      if(attemptNonce==null||!attemptNonce.matches("[0-9a-f]{32}"))throw new IllegalStateException("A mesh-solve session needs its runner attempt nonce");
    }
    if("solve".equals(phase)){executeSolvePhase(properties);return;}
    Path staged=Paths.get(System.getenv("FIR_STAGED_INPUT")).toRealPath(), original=Paths.get(System.getenv("FIR_PACKAGE_INPUT")).toRealPath();
    Path temporary=Paths.get(System.getenv("SLURM_TMPDIR")).toRealPath();output=Paths.get(System.getenv("FIR_RESULTS")).toRealPath();
    if(!Paths.get(sim.getSessionPath()).toRealPath().equals(staged)||!staged.startsWith(temporary)||staged.getParent().equals(temporary)||Files.isSameFile(staged,original)||output.startsWith(staged.getParent())||Files.size(staged)!=Long.parseLong(properties.getProperty("source.bytes")))throw new IllegalStateException("Isolated private input required");
    for(String name:new String[]{"meshed.sim","result.sim","checkpoint-0.sim","checkpoint-1.sim","complete.json","mesh-summary.json","preflight.json","preparation.json","variables.json"})if(Files.exists(output.resolve(name)))throw new IllegalStateException("Results are not fresh");
    if(removeCutoff&&Files.exists(output.resolve(CUTOFF_FILE)))throw new IllegalStateException("Results are not fresh");
    // Read and compare the same deterministic contract before clear/init/mesh/step.
    if(nativePreflight)stage("fir_preflight");
    SavedStateContract.State reviewed=SavedStateContract.capture(sim);
    if(!nativePreflight)SavedStateContract.requireReviewed(reviewed,properties);
    String helperSha=properties.getProperty("state.helper.sha256");
    if(nativePreflight && (!SavedStateContract.STAR_BUILD.equals(properties.getProperty("star.build"))
        || !sha256(original.getParent().resolve("SavedStateContract.java")).equals(helperSha)
        || !sha256(staged).equals(inputSha)))throw new IllegalStateException("Native source/helper/build contract mismatch");
    if(!mode.equals("mesh-only")&&!reviewed.physicsReady)throw new IllegalStateException("Solve requires assigned physics, models and solvers");
    solutionPolicy=properties.getProperty("solution.policy");
    int effectiveStart=nativePreflight?("resume".equals(solutionPolicy)?reviewed.iteration:0):Integer.parseInt(properties.getProperty("start.iteration"));
    int additional=nativePreflight?0:Integer.parseInt(properties.getProperty("additional.iterations"));
    String iterationKind=properties.getProperty("iteration.kind");
    int iterationValue=Integer.parseInt(properties.getProperty("iteration.value"));
    int every=Integer.parseInt(properties.getProperty("checkpoint.every"));
    if(every<1||every>1000||nativePreflight&&every!=100)throw new IllegalStateException("Invalid checkpoint interval");
    if(nativePreflight && !mode.equals("mesh-only")) {
      if(!Arrays.asList("absolute","additional").contains(iterationKind)||iterationValue<1||iterationValue>10000000)
        throw new IllegalStateException("Invalid native iteration request");
      long resolved=iterationKind.equals("absolute")?iterationValue:Math.addExact((long)effectiveStart,(long)iterationValue);
      long delta=Math.subtractExact(resolved,(long)effectiveStart);
      if(resolved<1||resolved>10000000||delta<1||delta>10000000)throw new IllegalStateException("Native iteration arithmetic out of bounds");
      target=Math.toIntExact(resolved);additional=Math.toIntExact(delta);
    }
    if(mode.equals("mesh-only")) {
      if(!"none".equals(solutionPolicy)||effectiveStart!=0||additional!=0||!"none".equals(iterationKind)||iterationValue!=0)throw new IllegalStateException("Invalid mesh-only run policy");
    } else {
      if(!Arrays.asList("fresh","resume").contains(solutionPolicy)||(!mode.equals("solve")&&!solutionPolicy.equals("fresh")))throw new IllegalStateException("Explicit solution policy required");
      int expectedStart=solutionPolicy.equals("resume")?reviewed.iteration:0;
      if(effectiveStart!=expectedStart||additional<1||(long)effectiveStart+additional!=target||iterationValue<1||iterationValue>10000000
          ||!(iterationKind.equals("absolute")&&iterationValue==target||iterationKind.equals("additional")&&iterationValue==additional))throw new IllegalStateException("Reviewed iteration arithmetic mismatch");
    }
    List<String> names=Files.readAllLines(Paths.get(System.getenv("FIR_MESH_PLAN")),StandardCharsets.UTF_8);
    if(nativePreflight) {
      if(!names.isEmpty())throw new IllegalStateException("Native plan mesh operations must remain unresolved");
      if(!mode.equals("solve"))names=nativeMeshNames();
    }
    for(String name:names)if(name.isBlank()||!name.equals(name.strip())||name.length()>128||name.chars().anyMatch(c->c<32||c==127))throw new IllegalStateException("Invalid operation name");
    StepStoppingCriterion maximumSteps=mode.equals("mesh-only")?null:maximumSteps();
    List<MeshOperation> operations=null;
    if(mode.equals("solve")) {
      if(!names.isEmpty()||volume()==null||volume().getCellCount()<=0||target<=effectiveStart)throw new IllegalStateException("Saved-mesh solve requires an existing mesh and a later absolute target iteration");
      if(solutionPolicy.equals("resume")) {
        if(reviewed.iteration==0&&!reviewed.initialized)throw new IllegalStateException("No confirmed saved solution to resume");
        // No clearing or explicit initialization in resume mode, including initialized=false positive-iteration sources.
      }
      if(nativePreflight)recordPreflight(reviewed,helperSha,effectiveStart,additional,iterationKind,iterationValue,names);
      captureVariables(properties,reviewed,effectiveStart);
      disableAutosave();
      if(solutionPolicy.equals("fresh")) {
        stage("resetting_private_solution");sim.getSolution().clearSolution();requireFreshSolution();
        if(volume()==null||volume().getCellCount()!=reviewed.cells)throw new IllegalStateException("Fresh reset changed the saved mesh");
        sim.getSolution().initializeSolution();
        if(!sim.getSolution().isInitialized()||sim.getSimulationIterator().getCurrentIteration()!=0)throw new IllegalStateException("Fresh saved-mesh initialization failed");
      }
    } else {
      if(names.isEmpty()||names.size()>20)throw new IllegalStateException("Inspected mesh-operation plan required");
      operations=preflight(names);
      if(nativePreflight)recordPreflight(reviewed,helperSha,effectiveStart,additional,iterationKind,iterationValue,names);
      captureVariables(properties,reviewed,effectiveStart);
      disableAutosave();
      // The selected remesh mode explicitly discards stale solution only in this
      // private copy. Never reset or open the source simulation.
      if(sim.getSolution().isInitialized()||sim.getSimulationIterator().getCurrentIteration()!=0)sim.getSolution().clearSolution();
      requireFreshSolution();
      long oldCells=volume()==null?0:volume().getCellCount();
      if(oldCells>0){stage("clearing_private_mesh");sim.get(MeshPipelineController.class).clearGeneratedMeshes();}
      if(volume()!=null&&volume().getCellCount()!=0)throw new IllegalStateException("Old private mesh was not cleared");
      Set<String> completed=new HashSet<>();
      for(MeshOperation op:operations){upstream(op,completed,new HashSet<String>());stage("meshing:"+op.getPresentationName());op.execute();if(op.isDirty())throw new IllegalStateException("Mesh operation remains stale");requireFreshSolution();completed.add(op.getPresentationName());}
      double minVolume=meshGate(volume());
      save("meshed.sim");requireFreshSolution();
      atomicText(output.resolve("mesh-summary.json"),"{\"job_id\":"+quote(jobId)+",\"state\":\"completed\",\"cells\":"+volume().getCellCount()+",\"iteration\":0,\"initialized\":false,\"minimum_cell_volume\":"+minVolume+",\"quality_accepted\":false,\"operations\":"+array(names)+",\"input_sha256\":"+quote(inputSha)+"}");
      MeshCells.publish(output,"mesh-cells.json",jobId,volume().getCellCount(),inputSha,sim::println);
      sim.println("MESH_SAVED_COMPLETE: meshed.sim; basic numeric checks only; engineering acceptance pending");
      if(mode.equals("mesh-solve")&&removeCutoff){removeCutoffCells();requireFreshSolution();}
      if(mode.equals("mesh-solve")){sim.getSolution().initializeSolution();if(!sim.getSolution().isInitialized()||sim.getSimulationIterator().getCurrentIteration()!=0)throw new IllegalStateException("Fresh new-mesh initialization failed");}
    }
    if(!mode.equals("mesh-only")) {
      FvRepresentation mesh=volume();
      prepareTelemetry();
      stage("solving");
      maximumSteps.setMaximumNumberSteps(target);
      if(maximumSteps.getMaximumNumberSteps()!=target)throw new IllegalStateException("Maximum Steps readback mismatch");
      save("checkpoint-0.sim");
      if("setup".equals(phase)){writeHandoff(reviewed,effectiveStart,additional,iterationKind,iterationValue,names);return;}
      iterate(mesh,every);
    }
    complete(effectiveStart,reviewed.iteration,reviewed.compatibility,additional,iterationKind,iterationValue,names);
  }
  private StepStoppingCriterion maximumSteps() {
    StepStoppingCriterion maximumSteps=null;
    for(SolverStoppingCriterion criterion:sim.getSolverStoppingCriterionManager().getObjects())if(criterion instanceof StepStoppingCriterion&&criterion.getPresentationName().equals("Maximum Steps")) {
      if(maximumSteps!=null)throw new IllegalStateException("Ambiguous maximum-step criterion");maximumSteps=(StepStoppingCriterion)criterion;
    }
    if(maximumSteps==null||!maximumSteps.getIsUsed())throw new IllegalStateException("An active Maximum Steps criterion is required");
    return maximumSteps;
  }
  private void iterate(FvRepresentation mesh,int every) throws Exception {
    int slot=0;
    while(sim.getSimulationIterator().getCurrentIteration()<target){
      int before=sim.getSimulationIterator().getCurrentIteration();long started=System.nanoTime();sim.getSimulationIterator().step(1);int after=sim.getSimulationIterator().getCurrentIteration();
      sim.println("FIR_SOLVE_CHUNK: from="+before+" to="+after+" seconds="+((System.nanoTime()-started)/1e9));
      if(after!=before+1)throw new IllegalStateException("Solver stopped before exact requested target; retained latest checkpoint");
      if(after%every==0||after==target){finiteFlow(mesh);slot=1-slot;save("checkpoint-"+slot+".sim");}
    }
    if(sim.getSimulationIterator().getCurrentIteration()!=target)throw new IllegalStateException("Final iteration differs from target");
    save("result.sim");sim.println("FIR_MACRO_COMPLETED: result.sim saved");
  }
  private void complete(int effectiveStart,int savedIteration,String compatibility,int additional,String iterationKind,int iterationValue,List<String> names) throws Exception {
    atomicText(output.resolve("complete.json"),"{\"job_id\":"+quote(jobId)+",\"state\":\"completed\",\"plan_id\":"+quote(planId)+",\"mode\":"+quote(mode)+",\"solution_policy\":"+quote(solutionPolicy)+",\"start_iteration\":"+effectiveStart+",\"saved_iteration\":"+savedIteration+",\"compatibility_sha256\":"+quote(compatibility)+",\"star_build\":"+quote(SavedStateContract.STAR_BUILD)+",\"iteration\":"+sim.getSimulationIterator().getCurrentIteration()+",\"cells\":"+volume().getCellCount()+",\"file\":"+quote(mode.equals("mesh-only")?"meshed.sim":"result.sim")+",\"input_sha256\":"+quote(inputSha)+",\"quality_accepted\":false"
      +(nativePreflight?",\"target_iterations\":"+target+",\"additional_iterations\":"+additional+",\"iteration_request\":"+requestJson(iterationKind,iterationValue)+",\"mesh_operations\":"+array(names):"")+"}");
    MeshCells.publish(output,"complete-cells.json",jobId,volume().getCellCount(),inputSha,sim::println);
    sim.println("FIR_JOB_MACRO_COMPLETE");
  }
  /** SHA-256 of a saved file's first and last 16 MiB (overlapping when shorter); run_job.py computes the same. */
  static String fingerprint(Path path) throws Exception {
    java.security.MessageDigest hash=java.security.MessageDigest.getInstance("SHA-256");
    try(java.nio.channels.FileChannel channel=java.nio.channels.FileChannel.open(path,StandardOpenOption.READ)) {
      long size=channel.size(),head=Math.min(size,FINGERPRINT_BYTES),tail=Math.max(0,size-FINGERPRINT_BYTES);
      for(long[] span:new long[][]{{0,head},{tail,size}}) {
        java.nio.ByteBuffer block=java.nio.ByteBuffer.allocate(1024*1024);
        for(long at=span[0];at<span[1];) {
          block.clear();block.limit((int)Math.min(block.capacity(),span[1]-at));
          int count=channel.read(block,at);if(count<1)throw new IllegalStateException("Saved setup state is shorter than its size");
          block.flip();hash.update(block);at+=count;
        }
      }
    }
    return HexFormat.of().formatHex(hash.digest());
  }
  private static Path handoffPath() throws Exception {
    return Paths.get(System.getenv("FIR_STAGED_INPUT")).toRealPath().getParent().resolve(HANDOFF_FILE);
  }
  private static String fileKey(Path path) throws Exception {
    return String.valueOf(Files.readAttributes(path,java.nio.file.attribute.BasicFileAttributes.class).fileKey());
  }
  /** Setup session: record checkpoint-0.sim's identity and the run values the solve session cannot re-derive from it
   *  (the source's saved-state contract, the resolved iteration request, telemetry already reported). Private work
   *  directory only; nothing is published. */
  private void writeHandoff(SavedStateContract.State reviewed,int effectiveStart,int additional,String iterationKind,int iterationValue,List<String> names) throws Exception {
    Path file=output.resolve(HANDOFF_STATE);
    Properties record=new Properties();
    record.setProperty("schema","1");record.setProperty("job.id",jobId);record.setProperty("plan.id",planId);record.setProperty("input.sha256",inputSha);
    record.setProperty("attempt.nonce",attemptNonce);
    record.setProperty("file",HANDOFF_STATE);record.setProperty("file.bytes",String.valueOf(Files.size(file)));
    record.setProperty("file.fingerprint",fingerprint(file));record.setProperty("file.key",fileKey(file));
    record.setProperty("file.modified.ms",String.valueOf(Files.getLastModifiedTime(file).toMillis()));
    record.setProperty("cells",String.valueOf(volume().getCellCount()));
    record.setProperty("start.iteration",String.valueOf(effectiveStart));record.setProperty("saved.iteration",String.valueOf(reviewed.iteration));
    record.setProperty("compatibility.sha256",reviewed.compatibility);record.setProperty("target.iterations",String.valueOf(target));
    record.setProperty("additional.iterations",String.valueOf(additional));record.setProperty("iteration.kind",iterationKind);
    record.setProperty("iteration.value",String.valueOf(iterationValue));
    record.setProperty("mesh.operations",String.valueOf(names.size()));
    for(int i=0;i<names.size();i++)record.setProperty("mesh.operation."+i,names.get(i));
    List<String> regions=new ArrayList<>(regionReports);
    record.setProperty("region.reports",String.valueOf(regions.size()));
    for(int i=0;i<regions.size();i++)record.setProperty("region.report."+i,regions.get(i));
    List<Map.Entry<String,String>> unavailable=new ArrayList<>(unavailableRegions.entrySet());
    record.setProperty("region.unavailable",String.valueOf(unavailable.size()));
    for(int i=0;i<unavailable.size();i++){record.setProperty("region.unavailable."+i+".name",unavailable.get(i).getKey());record.setProperty("region.unavailable."+i+".reason",unavailable.get(i).getValue());}
    record.setProperty("cla.report",claReport==null?"":claReport.getPresentationName());
    java.io.StringWriter text=new java.io.StringWriter();record.store(text,null);
    atomicText(handoffPath(),text.toString());
    sim.println("FIR_SOLVE_HANDOFF: file="+HANDOFF_STATE+" bytes="+record.getProperty("file.bytes")+" cells="+record.getProperty("cells"));
  }
  private static int handoffInt(Properties record,String key) {
    String value=record.getProperty(key);
    if(value==null||!value.matches("0|[1-9][0-9]{0,9}"))throw new IllegalStateException("Solve handoff record is invalid: "+key);
    return Integer.parseInt(value);
  }
  /** Solve session: STAR has loaded checkpoint-0.sim. Check it is the file the setup session saved and is still at
   *  iteration zero with the saved mesh, restore what the setup session recorded, then iterate and complete exactly as
   *  a single session would. No mesh, region or solution changes before the first step. */
  private void executeSolvePhase(Properties properties) throws Exception {
    preflightPassed=true;
    sim.println("FIR_SOLVE_SESSION_STARTED");
    output=Paths.get(System.getenv("FIR_RESULTS")).toRealPath();
    Path recordPath=handoffPath();
    if(Files.isSymbolicLink(recordPath)||!Files.isRegularFile(recordPath)||Files.size(recordPath)>1024*1024)throw new IllegalStateException("Solve handoff record is missing");
    Properties record=new Properties();
    try(java.io.Reader reader=Files.newBufferedReader(recordPath,StandardCharsets.UTF_8)){record.load(reader);}
    if(!"1".equals(record.getProperty("schema"))||jobId==null||!jobId.equals(record.getProperty("job.id"))||!planId.equals(record.getProperty("plan.id"))
        ||!inputSha.equals(record.getProperty("input.sha256"))||!HANDOFF_STATE.equals(record.getProperty("file")))
      throw new IllegalStateException("Solve handoff record belongs to another job or plan");
    if(!attemptNonce.equals(record.getProperty("attempt.nonce")))throw new IllegalStateException("Solve handoff record is not from this setup session");
    Path file=output.resolve(HANDOFF_STATE);
    if(Files.isSymbolicLink(file)||!Paths.get(sim.getSessionPath()).toRealPath().equals(file.toRealPath()))
      throw new IllegalStateException("Solve session did not load the saved setup state");
    if(!String.valueOf(Files.size(file)).equals(record.getProperty("file.bytes"))||!fileKey(file).equals(record.getProperty("file.key"))
        ||!String.valueOf(Files.getLastModifiedTime(file).toMillis()).equals(record.getProperty("file.modified.ms"))
        ||!fingerprint(file).equals(record.getProperty("file.fingerprint")))
      throw new IllegalStateException("Saved setup state changed after the setup session");
    for(String name:new String[]{"result.sim","checkpoint-1.sim","complete.json"})if(Files.exists(output.resolve(name)))throw new IllegalStateException("Results are not fresh");
    solutionPolicy=properties.getProperty("solution.policy");
    if(!"fresh".equals(solutionPolicy))throw new IllegalStateException("Explicit solution policy required");
    int every=Integer.parseInt(properties.getProperty("checkpoint.every"));
    if(every<1||every>1000||nativePreflight&&every!=100)throw new IllegalStateException("Invalid checkpoint interval");
    int effectiveStart=handoffInt(record,"start.iteration"),savedIteration=handoffInt(record,"saved.iteration"),additional=handoffInt(record,"additional.iterations");
    int iterationValue=handoffInt(record,"iteration.value");long cells=Long.parseLong(record.getProperty("cells","-1"));
    String iterationKind=record.getProperty("iteration.kind"),compatibility=record.getProperty("compatibility.sha256","");
    int recorded=handoffInt(record,"target.iterations");
    if(!nativePreflight&&recorded!=target)throw new IllegalStateException("Solve handoff target differs from the reviewed plan");
    target=recorded;
    if(effectiveStart!=0||additional<1||target!=additional||!compatibility.matches("[a-f0-9]{64}")
        ||!(iterationKind.equals("absolute")&&iterationValue==target||iterationKind.equals("additional")&&iterationValue==additional))
      throw new IllegalStateException("Solve handoff iteration arithmetic mismatch");
    List<String> names=new ArrayList<>();
    for(int i=0,n=handoffInt(record,"mesh.operations");i<n;i++)names.add(Objects.requireNonNull(record.getProperty("mesh.operation."+i)));
    if(names.isEmpty())throw new IllegalStateException("Solve handoff mesh operations are missing");
    // The loaded state: iteration zero and the mesh the setup session saved. Like resume mode, no clearing and no
    // explicit initialization here: the file holds the setup session's freshly initialized solution.
    FvRepresentation mesh=volume();
    if(sim.getSimulationIterator().getCurrentIteration()!=0||mesh==null||mesh.getCellCount()!=cells)
      throw new IllegalStateException("Loaded setup state differs from the saved mesh at iteration zero");
    StepStoppingCriterion maximumSteps=maximumSteps();
    // Telemetry the setup session created, resolved by its exact saved names; its reports were printed there once.
    regionReports.clear();
    for(int i=0,n=handoffInt(record,"region.reports");i<n;i++)regionReports.add(Objects.requireNonNull(record.getProperty("region.report."+i)));
    for(int i=0,n=handoffInt(record,"region.unavailable");i<n;i++)
      unavailableRegions.put(Objects.requireNonNull(record.getProperty("region.unavailable."+i+".name")),Objects.requireNonNull(record.getProperty("region.unavailable."+i+".reason")));
    emittedRegionFailures=unavailableRegions.size();
    String claName=record.getProperty("cla.report","");
    if(!claName.isEmpty()) {
      star.base.report.Report saved=null;
      try{saved=sim.getReportManager().getReport(claName);}catch(Exception unavailable){saved=null;}
      if(saved!=null&&claName.equals(saved.getPresentationName()))claReport=saved;
      else if(claFailures.add("evaluation-failed"))sim.println("FIR_CLA_REPORT_UNAVAILABLE: evaluation-failed");
    }
    disableAutosave();
    maximumSteps.setMaximumNumberSteps(target);
    if(maximumSteps.getMaximumNumberSteps()!=target)throw new IllegalStateException("Maximum Steps readback mismatch");
    sim.println("FIR_SOLVE_SESSION_LOADED: file="+HANDOFF_STATE+" iteration=0 cells="+cells+" initialized="+sim.getSolution().isInitialized());
    iterate(mesh,every);
    complete(effectiveStart,savedIteration,compatibility,additional,iterationKind,iterationValue,names);
  }
}

// Cell-only projections: operation names in the private records can contain paths.
final class MeshCells {
  static void publish(java.nio.file.Path output,String name,String job,long cells,String sha,
      java.util.function.Consumer<String> warning) {
    java.nio.file.Path temporary=output.resolve("monitoring/"+name+".tmp");
    boolean created=false;
    try {
      if(!job.matches("[1-9][0-9]{0,17}")||!sha.matches("[a-f0-9]{64}")||cells<=0||cells>1000000000000000L)
        throw new IllegalArgumentException("Invalid cell evidence");
      byte[] bytes=("{\"job_id\":\""+job+"\",\"cells\":"+cells+",\"input_sha256\":\""+sha+"\",\"state\":\"completed\"}\n")
        .getBytes(java.nio.charset.StandardCharsets.UTF_8);
      // CREATE_NEW in monitoring inherits its default ACL, even under umask 077.
      try(java.io.OutputStream stream=java.nio.file.Files.newOutputStream(temporary,
          java.nio.file.StandardOpenOption.CREATE_NEW,java.nio.file.StandardOpenOption.WRITE)) {
        created=true;stream.write(bytes);
      }
      java.nio.file.Files.move(temporary,output.resolve("monitoring/"+name),
        java.nio.file.StandardCopyOption.ATOMIC_MOVE,java.nio.file.StandardCopyOption.REPLACE_EXISTING);
    } catch(java.io.IOException|SecurityException|IllegalArgumentException unavailable) {
      if(created)try{java.nio.file.Files.deleteIfExists(temporary);}catch(java.io.IOException|SecurityException ignored){}
      warning.accept("FIR_MESH_CELLS_UNAVAILABLE: monitoring-copy-failed");
    }
  }
}
