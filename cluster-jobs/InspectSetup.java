import star.common.*;
import star.meshing.*;
import java.lang.reflect.*;
import java.util.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;

/** Read-only settings audit. No report evaluation, solution, mesh or save calls. */
public class InspectSetup extends StarMacro {
  private Simulation sim;
  private String section = "Saved state";
  private final List<String> lines = new ArrayList<>();
  private final Set<String> fields = new HashSet<>(Arrays.asList(
    "getObjects", "getMethod", "getQuantity", "getDefinition", "getSelected", "getSelectedElement",
    "getInternalName", "getCoordinateSystem", "getReferenceFrame", "getLocalCoordinateSystem",
    "getConditions", "getValues", "getMaterial", "getMaterialProperties", "getInitialConditions", "getReferenceValues",
    "getDirection", "getAxis", "getOrigin", "getCoordinate", "getComponents", "getVelocity", "getAngularVelocity",
    "getRotationAxis", "getRotationOrigin", "getRotationRate", "getTranslationVelocity", "getTranslation",
    "getRotation", "getMotion", "getMotionSpecification", "getWallMotion", "getRelativeVelocity",
    "getRotationSpecification", "getRotationSpecificationOption", "getAxisVector", "getAxisDirection", "getOriginVector", "getAxisOrigin",
    "getXProfile", "getYProfile", "getZProfile", "getXVector", "getXyPlane", "getReferenceSystem", "getBasis0", "getBasis1", "getBasis2",
    "getReferenceDensity", "getReferenceVelocity", "getReferenceArea", "getReferencePressure", "getForceOption",
    // Saved CenterOfLoadsReport settings, not evaluated loads or report results.
    "getLocationOption", "getReferencePlane", "getLoadsOutput",
    "getPressureOptionEnum", "getUseIdealization", "getUnits", "getRawValue", "getSIValue", "getRawVector", "getSIVector",
    "getMaxPhysicalTime", "getMaximumTime", "getMaximumNumberSteps", "getIsUsed", "getLogicalOption",
    "getCriterionOption", "getMonitor", "getReport", "getAsymptoticLimit", "getNumberSamples", "getRange",
    "getUnderRelaxationFactor", "getCfl", "getCFL", "getCourantNumber", "getFrozen", "getTimeStep", "getTimeDiscretization",
    "getAbsoluteTolerance", "getRelativeTolerance", "getConvergenceTolerance", "getPressureReferenceLocation",
    "getPressureReferenceLocationOption", "getPressureReferencePoint", "getReferencePressureOption",
    "getDiscretization", "getUpwindOption", "getReconstruction", "getGradientMethod", "getMaxIterations",
    "getTolerance", "getMinimum", "getMaximum", "getLength", "getScale", "getConstant", "getFieldFunction",
    "getScalar", "getVector", "getX", "getY", "getZ", "getMagnitude", "getStress", "getPorousInertialResistance",
    "getPorousViscousResistance", "getPorosity", "getTensor", "getDiagonalComponents", "getOffDiagonalComponents"));
  private String name(Object o) {
    if(o == null) return "null";
    for(String m : new String[]{"getQualifiedName", "getPresentationName"}) {
      try { return String.valueOf(o.getClass().getMethod(m).invoke(o)); } catch(Exception ignored) {}
    }
    return o.getClass().getSimpleName();
  }
  private void out(String p, Object v) {
    if(lines.size() >= 18000) throw new IllegalStateException("Boundary audit exceeded output safety limit");
    String s = "AERO_INSPECT\t" + section + "\t" + p.replace('\t',' ') + "\t" + String.valueOf(v).replace('\n',' ').replace('\r',' ').replace('\t',' ');
    lines.add(s); sim.println(s);
  }
  private String scalar(Object o) {
    if(o == null) return "null";
    if(o instanceof Number || o instanceof Boolean || o instanceof CharSequence || o instanceof Enum) return String.valueOf(o);
    if(o instanceof Units) return name(o)+" ("+((Units)o).getSuffix()+")";
    if(o.getClass().isArray()) { List<String> a=new ArrayList<>(); for(int i=0;i<Array.getLength(o);i++)a.add(String.valueOf(Array.get(o,i)));return a.toString(); }
    if(o.getClass().getName().equals("star.base.neo.DoubleVector")) return o.toString();
    return null;
  }
  private void walk(String path, Object o, int depth, Set<Object> seen) {
    String value = scalar(o); if(value != null) {out(path,value);return;}
    out(path,name(o)+" ["+o.getClass().getName()+"]");
    if(o instanceof ScalarPhysicalQuantity || o instanceof VectorPhysicalQuantity || o instanceof Coordinate) {
      for(String n:new String[]{"getDefinition","getRawValue","getSIValue","getRawVector","getSIVector","getUnits","getUnits0","getUnits1","getUnits2"}) {
        try {Object v=o.getClass().getMethod(n).invoke(o);out(path+"."+n,scalar(v)==null?name(v):scalar(v));}
        catch(NoSuchMethodException ignored){}catch(Exception e){out(path+"."+n,"UNRESOLVED "+e);}
      }
      return;
    }
    if(seen.contains(o)) {out(path+".coverage","already visited");return;}
    if(depth <= 0) {out(path+".coverage","UNRESOLVED_DEPTH_LIMIT");return;}
    Set<Object> branch=Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>());branch.addAll(seen);branch.add(o);
    if(o instanceof Iterable) {
      int i=0;for(Object x:(Iterable<?>)o) {if(i>=200){out(path+".coverage","UNRESOLVED_COLLECTION_LIMIT");break;}walk(path+"["+(i++)+"]",x,depth-1,branch);} return;
    }
    Method[] ms=o.getClass().getMethods();Arrays.sort(ms,Comparator.comparing(Method::getName));
    List<String> skipped=new ArrayList<>();
    for(Method m:ms) {
      String n=m.getName();if(m.getParameterCount()!=0 || !n.startsWith("get"))continue;
      // Only named metadata accessors are followed. Computed report values are never read.
      boolean referencePlaneMetadata=o.getClass().getName().equals("star.flow.ReferencePlaneDefinition") &&
        Arrays.asList("getNormal", "getNormalCoordinate", "getOriginCoordinate").contains(n);
      if(!fields.contains(n) && !referencePlaneMetadata) {
        String d=m.getDeclaringClass().getName();
        if((d.startsWith("star.flow.")||d.startsWith("star.turbulence.")||d.startsWith("star.kwturb.")||d.startsWith("star.material.")||d.startsWith("star.motion."))&&!n.endsWith("Input"))skipped.add(n);
        continue;
      }
      if((n.equals("getRawValue")||n.equals("getSIValue")||n.equals("getRawVector")||n.equals("getSIVector")) && !(o instanceof ScalarPhysicalQuantity || o instanceof VectorPhysicalQuantity))continue;
      if(n.equals("getReport")) {try {out(path+"."+n,name(m.invoke(o)));}catch(Exception e){out(path+"."+n,"UNRESOLVED "+e.getClass().getSimpleName());}continue;}
      try {walk(path+"."+n,m.invoke(o),depth-1,branch);} catch(Exception e) {out(path+"."+n,"UNRESOLVED "+e.getClass().getSimpleName());}
    }
    if(!skipped.isEmpty())out(path+".other_metadata_getters",skipped);
  }
  private void inspect(String p,Object o) {walk(p,o,12,Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>()));}
  // Global sweep choices come from this explicit inventory, never inferred from expression references.
  private static Object globalGetter(Object value,String getter) throws Exception {
    return value.getClass().getMethod(getter).invoke(value);
  }
  private static boolean globalType(Object value,String type) {
    for(Class<?> c=value.getClass();c!=null;c=c.getSuperclass())if(c.getName().equals("star.common."+type))return true;
    return false;
  }
  private static String globalText(String value,int limit) {
    // Match RunVariables privacy exclusions. Do not truncate names used as native object selectors.
    if(value==null||value.length()>limit||value.matches("(?is).*(?:[a-z]:[\\\\/]|\\\\\\\\|(?:^|[\\s\"'])/(?:home|users|tmp|scratch|project|mnt|etc|var)/|https?://|\\b(?:password|passwd|secret|api[_ -]?key|access[_ -]?token|bearer)\\b|\\.(?:sim|csv|stl|step|iges|dat|txt|key|pem)(?:$|[\\s\"'])).*"))return null;
    // These strings become exact native selectors and units; never rename them by sanitizing.
    return value.matches("(?s).*[\\x00-\\x1f\\x7f].*")?null:value;
  }
  private static String globalQuote(String value) {
    StringBuilder b=new StringBuilder("\"");
    for(int i=0;i<value.length();i++) {
      char c=value.charAt(i);
      if(c=='\\'||c=='"')b.append('\\').append(c);
      else if(c<32||Character.isSurrogate(c))b.append(String.format("\\u%04x",(int)c));
      else b.append(c);
    }
    return b.append('"').toString();
  }
  private static String globalNumber(Object value) {
    if(!(value instanceof Number)||!Double.isFinite(((Number)value).doubleValue()))throw new IllegalStateException("Non-finite global");
    return Double.toString(((Number)value).doubleValue());
  }
  private static String globalVector(Object value) throws Exception {
    if(value==null||!Integer.valueOf(3).equals(globalGetter(value,"size")))throw new IllegalStateException("Invalid global vector");
    Method get=value.getClass().getMethod("get",int.class);
    return "["+globalNumber(get.invoke(value,0))+","+globalNumber(get.invoke(value,1))+","+globalNumber(get.invoke(value,2))+"]";
  }
  private void globalParameters() {
    List<String> rows=new ArrayList<>();Set<String> names=new HashSet<>();
    try {
      Class<?> managerType=Class.forName("star.common.GlobalParameterManager");
      Object manager=sim.getClass().getMethod("get",Class.class).invoke(sim,managerType);
      Object objects=globalGetter(manager,"getObjects");
      if(!(objects instanceof Iterable))throw new IllegalStateException("Global inventory unavailable");
      int count=0;
      for(Object parameter:(Iterable<?>)objects) {
        if(++count>2000)throw new IllegalStateException("Global inventory exceeds limit");
        if(parameter==null)throw new IllegalStateException("Invalid global parameter");
        String kind=globalType(parameter,"ScalarGlobalParameter")?"scalar":globalType(parameter,"VectorGlobalParameter")?"vector":null;
        if(kind==null)continue; // Filepath globals are excluded before reading their names or values.
        String label=globalText((String)globalGetter(parameter,"getPresentationName"),160);
        if(label==null||label.strip().isEmpty())continue;
        if(!names.add(label))throw new IllegalStateException("Ambiguous global parameter names");
        String units="",raw="null",si="null",status="unresolved";
        try {
          Object q=globalGetter(parameter,"getQuantity");
          Object nativeUnits=globalGetter(q,"getUnits");
          String suffix=((String)globalGetter(nativeUnits,"getSuffix")).strip();
          if(suffix.startsWith("(")&&suffix.endsWith(")"))suffix=suffix.substring(1,suffix.length()-1).strip();
          units=globalText(suffix,40);if(units==null)continue;
          if(globalText((String)globalGetter(q,"getDefinition"),1024)!=null) {
            String candidateRaw=kind.equals("scalar")?globalNumber(globalGetter(q,"getRawValue")):globalVector(globalGetter(q,"getRawVector"));
            String candidateSi=kind.equals("scalar")?globalNumber(globalGetter(q,"getSIValue")):globalVector(globalGetter(q,"getSIVector"));
            raw=candidateRaw;si=candidateSi;status="resolved";
          }
        } catch(Exception unavailable) {raw="null";si="null";}
        rows.add("{\"name\":"+globalQuote(label)+",\"kind\":"+globalQuote(kind)+",\"units\":"+globalQuote(units)
          +",\"value\":"+raw+",\"si_value\":"+si+",\"status\":"+globalQuote(status)+"}");
      }
    } catch(Exception failure) {throw new IllegalStateException("Global parameter inventory failed",failure);}
    section="Global parameters";for(String row:rows)out("Parameter",row);
  }
  private void selected(String p,Object group) {
    try {
      Object objects=group.getClass().getMethod("getObjects").invoke(group);int i=0;
      for(Object o:(Iterable<?>)objects) {out(p+"["+(i++)+"]",name(o)+" ["+o.getClass().getName()+"]");
        if(o instanceof Boundary) {Boundary b=(Boundary)o;for(Object s:b.getPartSurfaceGroup().getObjects())out(p+".surface",name(s));}
      }
      out(p+".count",i);
      try {out(p+".query",group.getClass().getMethod("getQuery").invoke(group));}catch(NoSuchMethodException e){}
    }catch(Exception e){out(p,"UNRESOLVED "+e.toString());}
  }
  private void meshWalk(String p,Object o,int depth,Set<Object> seen) {
    String value=scalar(o);if(value!=null){out(p,value);return;}
    out(p,name(o));
    if(depth<1 || seen.contains(o)){out(p+".coverage","Not expanded");return;}
    Set<Object> branch=Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>());branch.addAll(seen);branch.add(o);
    if(o instanceof Iterable){int i=0;for(Object x:(Iterable<?>)o){if(i>=100){out(p+".coverage","Collection truncated");break;}meshWalk(p+"["+(i++)+"]",x,depth-1,branch);}return;}
    Set<String> skip=new HashSet<>(Arrays.asList("getSimulation","getManager","getParent","getParentOperation","getChildren","getClass","getBeanDescriptor","getClientServerObject","getServer","getRoot","getRegion","getContinuum","getParts","getPartSurfaces","getPartCurves","getInputGeometryObjects","getOutputParts","getDependentParts","getDependentOperations","getAutoMeshBase","getOperation","getMeshers","getMeshersCollection","getDefaultValuesManager","getDimensions","getChangedObservable","getObjectsOnWhichControlApplies","getElements","getMesherOrder","getChildrenComparator","getManagedType","getGeometryObjects"));
    Method[] methods=o.getClass().getMethods();Arrays.sort(methods,Comparator.comparing(Method::getName));
    for(Method m:methods){String n=m.getName();if(m.getParameterCount()!=0||skip.contains(n)||!n.startsWith("get")||n.endsWith("Input"))continue;
      String d=m.getDeclaringClass().getPackageName();
      boolean allowed=d.startsWith("star.meshing")||d.startsWith("star.trimmer")||d.startsWith("star.prismmesher")||d.startsWith("star.resurfacer")||d.startsWith("star.surfacewrapper")||d.startsWith("star.polyhedralmesher");
      if(!allowed&&!Arrays.asList("getObjects","getRawValue","getValue","getSIValue","getUnits","getDefinition","getSelected","getSelectedElement","getInternalName").contains(n))continue;
      try{meshWalk(p+"."+n,m.invoke(o),depth-1,branch);}catch(Exception e){out(p+"."+n,"Unavailable: "+e.getClass().getSimpleName());}
    }
  }
  // Half car or full domain by the engineering extraction's rule (pinned DomainKind), decided here on the desktop
  // before submission and carried to the job in plan.json, so the Fir solve path gains no geometry query. This
  // inspection runs STAR with -readonly (no licence, no save), where STAR refuses every server bounds query
  // (ComputeBoundsForParts, GetPartExtents, GetRegionExtents), so the evidence is read from saved definitions; see
  // DefinitionDomain. Anything it cannot establish is "undetermined" (never a guessed half), with the failing call,
  // exception class and message recorded as Detail.
  private void simulatedDomain() {
    Map<String,Object> domain;
    try{domain=DefinitionDomain.read(sim,new ArrayList<Object>(sim.get(MeshOperationManager.class).getOrderedOperations()));}
    catch(Exception|LinkageError error){domain=DefinitionDomain.failure("mesh operation list",error);}
    section="Simulated domain";out("Kind",domain.get("kind"));out("Reason",domain.get("reason"));
    out("Evidence",DomainKind.logLine(domain));out("Method",DefinitionDomain.METHOD);
    if(domain.get("car_y_inner_m") instanceof double[] inner)out("Car y inner bound",Arrays.toString(inner)+" from "+domain.get("wheel_axes")+" wheel axes");
    if(domain.get("fluid_parts")!=null)out("Fluid parts",domain.get("fluid_parts"));
    if(domain.get("detail")!=null)out("Detail",domain.get("detail"));
    // Only a completed read counts its symmetry boundaries; 0 is the "no symmetry plane" evidence for the ClA check.
    if(domain.get("symmetry_boundaries") instanceof List<?> symmetries)out("Symmetry boundaries",symmetries.size());
  }
  // The saved "Full Car CLA" force coefficient report: its exact name and reference area, read from saved definitions
  // (no evaluation). The launcher shows them before submit and the Fir monitor uses that report's value, as STAR
  // computes it, as the live whole-car ClA. See ClaReport.
  private void claReport() {
    Map<String,Object> cla=ClaReport.read(sim);
    section="Whole-car ClA";out("Status",cla.get("status"));
    if(cla.get("name")!=null)out("Report",cla.get("name"));
    if(cla.get("class")!=null)out("Report class",cla.get("class"));
    if(cla.get("direction")!=null)out("Report direction",cla.get("direction"));
    if(cla.get("reference_area_m2")!=null)out("Reference area m2",cla.get("reference_area_m2"));
    if(cla.get("definition")!=null)out("Reference area definition",cla.get("definition"));
    if(cla.get("parts")!=null)out("Report parts",cla.get("parts"));
    if(cla.get("detail")!=null)out("Detail",cla.get("detail"));
  }
  // Coupled or segregated flow solver, read from the model classes of the physics continua that the regions use (no
  // evaluation, no change), shown in the launcher review as information. Anything missing,
  // mixed or unreadable is "undetermined".
  private void flowSolver() {
    String solver="undetermined",reason;List<String> evidence=new ArrayList<>();
    try{
      List<PhysicsContinuum> used=new ArrayList<>();
      for(Region r:sim.getRegionManager().getRegions()){
        PhysicsContinuum continuum=r.getPhysicsContinuum();
        if(continuum!=null&&used.stream().noneMatch(seenContinuum->seenContinuum==continuum))used.add(continuum);
      }
      int coupledCount=0,segregatedCount=0;
      for(PhysicsContinuum continuum:used){
        boolean coupled=false,segregated=false;
        for(Object model:continuum.getModelManager().getObjects()){
          String type=flowModelType(model);
          if(type.equals("CoupledFlowModel"))coupled=true;else if(type.equals("SegregatedFlowModel"))segregated=true;
        }
        if(coupled)coupledCount++;
        if(segregated)segregatedCount++;
        if(coupled||segregated)evidence.add(name(continuum)+": "+(coupled&&segregated?"CoupledFlowModel+SegregatedFlowModel":coupled?"CoupledFlowModel":"SegregatedFlowModel"));
      }
      if(coupledCount>0&&segregatedCount>0)reason="both coupled and segregated flow models";
      else if(coupledCount>0){solver="coupled";reason="coupled flow model in "+coupledCount+" region continuum(s)";}
      else if(segregatedCount>0){solver="segregated";reason="segregated flow model in "+segregatedCount+" region continuum(s)";}
      else reason="no flow model in the regions' physics";
    }catch(Exception|LinkageError error){solver="undetermined";reason="flow solver detection failed ("+error.getClass().getSimpleName()+")";evidence.clear();}
    String shown=evidence.isEmpty()?"none":String.join("; ",evidence);
    section="Flow solver";out("Solver",solver);out("Reason",reason);
    out("Evidence",shown.length()>1000?shown.substring(0,1000)+"...":shown);
  }
  // The flow model's class or a superclass: star.coupledflow.CoupledFlowModel or star.segregatedflow.SegregatedFlowModel,
  // matched by name so this macro needs neither package at compile time.
  private static String flowModelType(Object model){
    for(Class<?> type=model==null?null:model.getClass();type!=null;type=type.getSuperclass()){
      String simple=type.getSimpleName();
      if(simple.equals("CoupledFlowModel")||simple.equals("SegregatedFlowModel"))return simple;
    }
    return "";
  }
  public void execute() {
    sim=getActiveSimulation();sim.println("AERO_INSPECT_BEGIN");
    SavedStateContract.State saved;
    try { saved=SavedStateContract.capture(sim); } catch(Exception error) { throw new IllegalStateException("Saved-state compatibility capture failed",error); }
    section="Saved contract";out("Contract",saved.json());
    section="Saved compatibility";for(String row:saved.rows)out("Entry",row);
    int iteration=saved.iteration;boolean initialized=saved.initialized;
    section="Saved state";out("Iteration",iteration);out("Initialized",initialized);
    out("Cells",saved.cells);out("Volume representation",saved.representationName.isEmpty()?"No saved volume mesh":saved.representationName);
    globalParameters();
    section="Physics";
    for(Continuum c:sim.getContinuumManager().getObjects()){
      out("Continuum",name(c));for(Object m:c.getModelManager().getObjects()){out("Model",name(m));inspect("Model / "+name(m),m);}
      if(c instanceof PhysicsContinuum){PhysicsContinuum p=(PhysicsContinuum)c;out(name(c)+".active",p.getIsActive());inspect("Initial conditions",p.getInitialConditions());inspect("Reference values",p.getReferenceValues());}
    }
    section="Boundaries";
    for(Region r:sim.getRegionManager().getRegions()){
      String p=name(r);out(p+".type",r.getRegionType());out(p+".continuum",name(r.getPhysicsContinuum()));
      inspect(p+".conditions",r.getConditions());inspect(p+".values",r.getValues());
      for(Boundary b:r.getBoundaryManager().getBoundaries()){String q=p+" / "+name(b);out(q+".type",b.getBoundaryType().getClass().getSimpleName());selected(q+".surfaces",b.getPartSurfaceGroup());inspect(q+".conditions",b.getConditions());inspect(q+".values",b.getValues());}
    }
    section="Stopping criteria";for(Object s:sim.getSolverStoppingCriterionManager().getObjects())inspect(name(s),s);
    section="Reports";for(Object r:sim.getReportManager().getObjects()){
      out("Report",name(r));walk(name(r),r,8,Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>()));
      try{selected(name(r)+".integration parts",r.getClass().getMethod("getParts").invoke(r));}catch(NoSuchMethodException ignored){}catch(Exception e){out(name(r)+".integration parts","Unavailable");}
    }
    section="Scenes";for(Object s:sim.getSceneManager().getObjects())out("Scene",name(s));
    section="Mesh";
    for(MeshOperation op:sim.get(MeshOperationManager.class).getOrderedOperations()){
      String p=name(op);out("Operation",p);out(p+".class",op.getClass().getName());out(p+".dirty",op.isDirty());out(p+".empty input",op.hasEmptyInput());
      boolean volumeMesher=false;
      if(op instanceof AutoMeshOperation)for(Object m:((AutoMeshOperation)op).getMeshers().getObjects()){
        String type=m.getClass().getSimpleName();
        if(type.equals("TrimmerAutoMesher")||type.equals("DualAutoMesher")||type.equals("TetAutoMesher"))volumeMesher=true;
      }
      out(p+".volume mesher",volumeMesher);
      if(op instanceof AutoMeshOperation){AutoMeshOperation a=(AutoMeshOperation)op;
        out(p+".parallel mode",a.getMesherParallelModeOption().getSelectedElement());
        for(Object m:a.getMeshers().getObjects())out(p+".mesher",name(m));
        meshWalk(p+".defaults",a.getDefaultValues(),8,Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>()));
        for(CustomMeshControl c:a.getCustomMeshControls().getObjects()){
          String q=p+" / "+name(c);out(q+".enabled",c.getEnableControl());out(q+".empty",c.isEmpty());out(q+".geometry count",c.getGeometryObjects().getObjects().size());
          meshWalk(q+".conditions",c.getCustomConditions(),8,Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>()));
          meshWalk(q+".values",c.getCustomValues(),8,Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>()));
        }
      }
    }
    simulatedDomain();
    claReport();
    flowSolver();
    section="Inspection";out("State unchanged",iteration==sim.getSimulationIterator().getCurrentIteration()&&initialized==sim.getSolution().isInitialized());
    out("Coverage","Getter-only inventory; unavailable and depth-limited values are not validated. No mesh, solution, report evaluation or simulation save performed.");
    out("Engineering review","Report reference areas, coordinate directions, symmetry and moving-ground/wheel settings require team review. File inspection is not engineering acceptance.");
    sim.println("AERO_INSPECT_END");
  }
}

// Read-only evidence for DomainKind from saved definitions (STAR -readonly refuses bounds queries):
// - fluid y bounds: the fluid regions' SimpleBlockPart (found through their parts' mesh-operation inputs), corners in
//   the laboratory frame. A block moved by a TransformPartsOperation is accepted only for rotations about an axis
//   parallel to z through a point inside the block; the angle is not readable read-only, so the bounds are the band
//   the block covers at any angle (its inscribed radius about that point), which the true bounds contain.
// - symmetry boundaries: each surface's patches (owner part getPartSurfacePatches) must be faces of the one block the
//   owner part descends from (mesh-operation lineage), and that block must be unmoved (no transform of it or of any
//   part derived from it); a Y face lies at that corner's y, an X or Z face spans the block's y range. Anything else
//   is a symmetry boundary of unknown extent.
// - a half car needs all the evidence to agree: a symmetry boundary on y=0, none of unknown extent, no transform of
//   the fluid geometry tree, and a closed world: every part of every fluid region (porous included) is accounted for,
//   with exactly one outer fluid part made only by subtractions from one simple block (the block used in no other
//   role), every other fluid part either a cutter of those subtractions (inside the block by construction) or a simple
//   block; that block is the only one reaching y=0, all blocks lie on one side of it, every y=0 symmetry patch is its
//   y=0 face, and every wheel-axis origin is on the fluid side. Any contradiction is undetermined ("domain detection
//   failed (DomainEvidenceConflict)", the contradiction kept as Detail).
// - car y bounds: not readable read-only. STAR refuses every geometry extent query on the car (ComputeBoundsForParts,
//   GetPartExtents, GetRegionExtents, GetModelBounds) and GetGeometryPartCentroidAndMeasure ends the session
//   ("Parallel has been explicitly locked"). The laboratory-frame origins of the wheel axes on the saved Full_Car_Cl
//   boundaries are points on the car, so they bound its y extent from inside only. That is enough for the rule's
//   symmetry checks (a symmetry boundary on y=0 is a half car whatever the car's extent) and for a proven "fluid does
//   not extend beyond the car", but never for "car does not reach 0.1 m" or for a full domain (both need the car's
//   true extent): those outcomes are reported as "car or fluid y bounds unreadable", i.e. undetermined.
// By name through reflection so the stubs in tests need no STAR classes. Any failure: undetermined, with the step.
final class DefinitionDomain {
  static final String METHOD="read-only saved definitions: fluid block corners and face patches, symmetry boundary patches; car extent not readable (wheel-axis origins bound it from inside only)";
  static final String FAILED="domain detection failed (";
  static Object call(Object target,String name,Object... args) throws Exception {
    if(target==null)throw new IllegalStateException(name+" on a missing object");
    Exception wrong=null;
    for(java.lang.reflect.Method method:target.getClass().getMethods()) {
      if(!method.getName().equals(name)||method.getParameterCount()!=args.length)continue;
      try { return method.invoke(target,args); } catch(IllegalArgumentException overload) { wrong=overload; }
    }
    throw wrong!=null?wrong:new NoSuchMethodException(target.getClass().getSimpleName()+"."+name);
  }
  static boolean named(Object value,String simpleName) {
    for(Class<?> type=value==null?null:value.getClass();type!=null;type=type.getSuperclass())if(type.getSimpleName().equals(simpleName))return true;
    return false;
  }
  static List<Object> list(Object value,String what) {
    if(!(value instanceof Collection<?> items))throw new IllegalStateException(what+" is not a collection");
    return new ArrayList<Object>(items);
  }
  static double component(Object vector,int index) throws Exception {
    Object value=vector instanceof List<?> l?l.get(index):call(vector,"get",index);
    if(!(value instanceof Number n)||!Double.isFinite(n.doubleValue()))throw new IllegalStateException("non-finite coordinate");
    return n.doubleValue();
  }
  static String name(Object value){try{return String.valueOf(call(value,"getPresentationName"));}catch(Exception e){return value==null?"null":value.getClass().getSimpleName();}}
  static String text(Object value,int limit) {
    String s=String.valueOf(value).replaceAll("[\\x00-\\x1f\\x7f]"," ").trim();
    return s.length()>limit?s.substring(0,limit):s;
  }
  /** Undetermined, never a guessed half: the step, exception class and message are kept as the detail. */
  static Map<String,Object> failure(String step,Throwable error) {
    Throwable cause=error instanceof java.lang.reflect.InvocationTargetException&&error.getCause()!=null?error.getCause():error;
    String type=cause.getClass().getSimpleName().matches("[A-Za-z][A-Za-z0-9]{0,79}")?cause.getClass().getSimpleName():"RuntimeException";
    Map<String,Object> m=new LinkedHashMap<>();m.put("kind","undetermined");m.put("reason",FAILED+type+")");
    m.put("detail",text(step+": "+type+": "+cause.getMessage(),300));m.put("rule",DomainKind.RULE);return m;
  }
  /** full only for the rule's full reason, half only for a symmetry boundary on y=0, otherwise undetermined. */
  static Map<String,Object> classify(Map<String,Object> record) {
    String reason=String.valueOf(record.get("reason"));
    record.put("kind",reason.equals(DomainKind.FULL_REASON)?"full":reason.matches("[1-9][0-9]{0,5} symmetry boundary\\(ies\\) on y=0")?"half":"undetermined");
    return record;
  }
  /** Evidence that contradicts or cannot confirm a half car; recorded as "domain detection failed (DomainEvidenceConflict)". */
  static final class DomainEvidenceConflict extends IllegalStateException { DomainEvidenceConflict(String message){super(message);} }
  static final class Block {
    final Object part;final double xlo,xhi,ylo,yhi;final Map<Integer,String> faces=new HashMap<>();boolean transformed,moved;
    Block(Object part) throws Exception {
      this.part=part;
      Object c1=call(part,"getCorner1"),c2=call(part,"getCorner2");
      for(Object c:new Object[]{c1,c2})if(!named(call(c,"getCoordinateSystem"),"LabCoordinateSystem"))throw new IllegalStateException("block "+name(part)+" corner is not in the laboratory frame");
      Object v1=call(c1,"getSIValue"),v2=call(c2,"getSIValue");
      xlo=Math.min(component(v1,0),component(v2,0));xhi=Math.max(component(v1,0),component(v2,0));
      ylo=Math.min(component(v1,1),component(v2,1));yhi=Math.max(component(v1,1),component(v2,1));
      for(String face:new String[]{"MinX","MaxX","MinY","MaxY","MinZ","MaxZ"})faces.put(((Number)call(part,"get"+face+"Face")).intValue(),face);
    }
  }
  /** Geometry lineage: the SimpleBlockParts a part descends from through mesh-operation inputs, or null when it cannot
   *  be traced (a listing fails, a cycle, or more than 20000 parts). */
  static final class Lineage {
    final Map<Object,Set<Object>> memo=new IdentityHashMap<>();final Set<Object> active=Collections.newSetFromMap(new IdentityHashMap<>());int visited;
    Set<Object> blocks(Object part) {
      if(memo.containsKey(part))return memo.get(part);
      if(!active.add(part)||++visited>20000)return null;
      Set<Object> found=Collections.newSetFromMap(new IdentityHashMap<>());
      try {
        if(named(part,"SimpleBlockPart"))found.add(part);
        else if(named(part,"MeshOperationPart"))for(Object input:list(call(call(call(part,"getOperation"),"getInputGeometryObjects"),"getObjects"),"operation inputs")) {
          Set<Object> from=blocks(input);if(from==null){found=null;break;}found.addAll(from);
        }
      } catch(Exception error) { found=null; }
      active.remove(part);memo.put(part,found);return found;
    }
  }
  // A Formula SAE car's half track: one side's wheel-axis origins sit 0.2 to 1.2 m from the symmetry plane and within
  // 0.15 m of each other. A whole car (two groups a track apart) or a car away
  // from the plane (a full car beside a tunnel's symmetry wall) fails.
  static final double HALF_TRACK_MIN_M=.2,HALF_TRACK_MAX_M=1.2,HALF_TRACK_SPREAD_M=.15;
  static boolean same(Object a,Object b){return a==b||a!=null&&a.equals(b);}
  /** The simple block a fluid part is cut from when it is made only by subtractions (each step a SubtractPartsOperation
   *  output whose target is the next step), with the steps; null for anything else. */
  static Object subtractionBlock(Object part,List<Object> steps) throws Exception {
    Object current=part;
    while(named(current,"MeshOperationPart")) {
      Object operation=call(current,"getOperation");
      if(!named(operation,"SubtractPartsOperation")||steps.size()>=50)return null;
      steps.add(operation);current=call(operation,"getTargetPart");
    }
    return named(current,"SimpleBlockPart")&&!steps.isEmpty()?current:null;
  }
  static Map<String,Object> read(Object sim,List<Object> operations) {
    String step="fluid regions";String fluidParts=null;
    try {
      final double tol=DomainKind.Y0_TOLERANCE_M;
      List<Object> fluid=new ArrayList<>();
      for(Object region:list(call(call(sim,"getRegionManager"),"getRegions"),"regions"))if(!call(region,"getRegionType").getClass().getSimpleName().contains("Solid"))fluid.add(region);
      if(fluid.isEmpty())throw new IllegalStateException("no fluid region");
      step="fluid region geometry";
      Map<Object,Block> blocks=new LinkedHashMap<>();Set<Object> seen=Collections.newSetFromMap(new IdentityHashMap<>());
      Deque<Object> pending=new ArrayDeque<>();
      for(Object region:fluid)pending.addAll(list(call(call(region,"getPartGroup"),"getObjects"),"region parts"));
      while(!pending.isEmpty()) {
        Object part=pending.pop();
        if(!seen.add(part))continue;
        if(seen.size()>20000)throw new IllegalStateException("geometry tree exceeds 20000 parts");
        if(named(part,"SimpleBlockPart")){blocks.put(part,new Block(part));continue;}
        if(named(part,"MeshOperationPart"))pending.addAll(list(call(call(call(part,"getOperation"),"getInputGeometryObjects"),"getObjects"),"operation inputs"));
      }
      if(blocks.isEmpty())throw new IllegalStateException("no SimpleBlockPart in the fluid regions' geometry");
      step="block transforms";
      Lineage lineage=new Lineage();
      Map<Object,double[]> band=new HashMap<>();
      // Any transform of the fluid geometry tree (the block, anything derived from it, the car parts) or of a part whose
      // lineage cannot be traced rules out a half car: the saved coordinates no longer place the y=0 face.
      String moves=null;
      for(Object operation:operations) {
        if(!named(operation,"TransformPartsOperation"))continue;
        for(Object input:list(call(call(operation,"getInputGeometryObjects"),"getObjects"),"transform inputs")) {
          Set<Object> from=lineage.blocks(input);
          if(moves==null&&(seen.contains(input)||from==null||!from.isEmpty()))moves=name(operation)+" moves "+name(input);
          if(from!=null)for(Object source:from){Block derived=blocks.get(source);if(derived!=null&&derived.part!=input)derived.moved=true;}
          Block block=blocks.get(input);if(block==null)continue;
          block.transformed=true;
          for(Object control:list(call(call(operation,"getTransforms"),"getObjects"),"transform controls")) {
            if(!named(control,"RotationControl"))throw new IllegalStateException("block "+name(input)+" has a "+control.getClass().getSimpleName()+"; only rotations about z are supported");
            Object axis=call(control,"getAxisVector"),origin=call(control,"getOrigin");
            for(Object c:new Object[]{axis,origin})if(!named(call(c,"getCoordinateSystem"),"LabCoordinateSystem"))throw new IllegalStateException("block "+name(input)+" rotation is not in the laboratory frame");
            Object a=call(axis,"getSIValue"),o=call(origin,"getSIValue");
            if(Math.abs(component(a,0))>1e-9||Math.abs(component(a,1))>1e-9||Math.abs(component(a,2))<1e-9)throw new IllegalStateException("block "+name(input)+" rotation axis is not parallel to z");
            double ox=component(o,0),oy=component(o,1),r=Math.min(Math.min(ox-block.xlo,block.xhi-ox),Math.min(oy-block.ylo,block.yhi-oy));
            if(!(r>0))throw new IllegalStateException("block "+name(input)+" rotation origin is outside the block");
            double[] previous=band.get(input),next={oy-r,oy+r};
            band.put(input,previous==null?next:new double[]{Math.max(previous[0],next[0]),Math.min(previous[1],next[1])});
          }
        }
      }
      // A block moved through a derived part has no readable bounds.
      double fluidLow=Double.POSITIVE_INFINITY,fluidHigh=Double.NEGATIVE_INFINITY;
      for(Block block:blocks.values()){
        if(block.moved){fluidLow=fluidHigh=Double.NaN;break;}
        double[] y=band.getOrDefault(block.part,new double[]{block.ylo,block.yhi});fluidLow=Math.min(fluidLow,y[0]);fluidHigh=Math.max(fluidHigh,y[1]);
      }
      step="symmetry boundaries";
      // Each symmetry patch is matched only to the one block its owner part descends from, and only while that block
      // is unmoved; anything else is a symmetry boundary of unknown extent.
      List<Object> symmetries=new ArrayList<>();List<Object[]> y0Faces=new ArrayList<>();int onY0=0,unknown=0;
      for(Object region:fluid)for(Object boundary:list(call(call(region,"getBoundaryManager"),"getBoundaries"),"boundaries")) {
        if(!named(call(boundary,"getBoundaryType"),"SymmetryBoundary"))continue;
        double low=Double.POSITIVE_INFINITY,high=Double.NEGATIVE_INFINITY;boolean known=true;List<Object[]> faces=new ArrayList<>();
        List<Object> surfaces=list(call(call(boundary,"getPartSurfaceGroup"),"getObjects"),"symmetry surfaces");
        if(surfaces.isEmpty())known=false;
        for(Object surface:surfaces) {
          Object owner=call(surface,"getPart");
          Set<Object> from=lineage.blocks(owner);
          Block face=from!=null&&from.size()==1?blocks.get(from.iterator().next()):null;
          if(face==null||face.transformed||face.moved){known=false;continue;}
          List<Object> patches=list(call(owner,"getPartSurfacePatches",surface),"patches");
          if(patches.isEmpty())known=false;
          for(Object patch:patches) {
            String which=face.faces.get(((Number)patch).intValue());
            if(which==null){known=false;continue;}
            low=Math.min(low,which.equals("MaxY")?face.yhi:face.ylo);high=Math.max(high,which.equals("MinY")?face.ylo:face.yhi);
            faces.add(new Object[]{face,which});
          }
        }
        boolean y0=known&&DomainKind.symmetryOnY0(low,high);
        if(y0){onY0++;y0Faces.addAll(faces);}if(!known)unknown++;
        Map<String,Object> row=new LinkedHashMap<>();row.put("region",name(region));row.put("boundary",name(boundary));
        row.put("y_m",known?new double[]{low,high}:null);row.put("on_y0",y0);symmetries.add(row);
      }
      step="wheel axes of the Full_Car_Cl boundaries";
      Object cl=call(call(sim,"getReportManager"),"getReport","Full_Car_Cl");
      if(!named(cl,"ForceCoefficientReport"))throw new IllegalStateException("Full_Car_Cl force coefficient report not found");
      double carLow=Double.POSITIVE_INFINITY,carHigh=Double.NEGATIVE_INFINITY;int axes=0;
      for(Object boundary:list(call(call(cl,"getParts"),"getObjects"),"Full_Car_Cl parts")) {
        if(!named(boundary,"Boundary"))continue;
        for(Object value:list(call(call(boundary,"getValues"),"getObjects"),"boundary values")) {
          if(!named(value,"LocalAxis"))continue;
          Object origin=call(call(call(value,"getModelPartValue"),"getCoordinateSystem"),"getOrigin");
          if(!named(call(origin,"getCoordinateSystem"),"LabCoordinateSystem"))throw new IllegalStateException("wheel axis "+name(boundary)+" is not defined in the laboratory frame");
          double y=component(call(origin,"getSIValue"),1);carLow=Math.min(carLow,y);carHigh=Math.max(carHigh,y);axes++;
        }
      }
      if(axes==0)throw new IllegalStateException("no local rotation axis on the Full_Car_Cl boundaries");
      // How every fluid-region part is accounted for: outer (made only by subtractions from one simple block), cutter (a
      // cutter of those subtractions), simple-block, or unaccounted. Always reported; the half check below requires it.
      step="fluid part roles";
      Object outer=null,outerRegion=null;List<Object> chain=null,cutters=new ArrayList<>();List<Object[]> cutterParts=new ArrayList<>();
      String loopProblem=null,partProblem=null;Exception rolesError=null;List<String> roles=new ArrayList<>();
      try {
        List<Object[]> pendingParts=new ArrayList<>();
        for(Object region:fluid) {
          List<Object> parts=list(call(call(region,"getPartGroup"),"getObjects"),"region parts");
          if(parts.isEmpty()&&loopProblem==null)loopProblem="fluid region "+name(region)+" has no parts to account for";
          for(Object part:parts) {
            List<Object> steps=new ArrayList<>();Object target=subtractionBlock(part,steps);
            if(target==null){pendingParts.add(new Object[]{region,part});continue;}
            roles.add(name(region)+"/"+name(part)+": outer");
            if(outer!=null){if(loopProblem==null)loopProblem="more than one fluid part is a subtraction from a simple block";continue;}
            outer=target;outerRegion=region;chain=steps;
          }
        }
        if(chain!=null)for(Object operation:chain){Object target=call(operation,"getTargetPart");for(Object input:list(call(call(operation,"getInputGeometryObjects"),"getObjects"),"subtraction inputs"))if(!same(input,target))cutters.add(input);}
        for(Object[] pendingPart:pendingParts) {
          Object part=pendingPart[1];String role;
          if(cutters.stream().anyMatch(cutter->same(cutter,part))){role="cutter";cutterParts.add(pendingPart);}
          else if(named(part,"SimpleBlockPart")&&blocks.containsKey(part))role="simple-block";
          else {role="unaccounted";if(partProblem==null)partProblem="fluid part "+name(part)+" in region "+name(pendingPart[0])+" is neither a simple block nor a cutter of the fluid block";}
          roles.add(name(pendingPart[0])+"/"+name(part)+": "+role);
        }
        fluidParts=text(String.join("; ",roles)+"; unbounded_cutter_fluid_parts="+cutterParts.size(),300);
      } catch(Exception error) {
        rolesError=error;fluidParts="fluid part roles unreadable ("+error.getClass().getSimpleName()+")";
      }
      // A transform under a symmetry boundary is reported as the conflict it is, before the generic reasons below.
      if(onY0>0||moves!=null&&!symmetries.isEmpty()) {
        // A half car only when every piece of evidence agrees with the y=0 symmetry boundary.
        step="half-car evidence";
        if(moves!=null)throw new DomainEvidenceConflict(text(moves,120));
        if(unknown>0)throw new DomainEvidenceConflict(unknown+" symmetry boundary(ies) of unknown extent beside "+onY0+" on y=0");
        // Closed world: every part of every fluid region must be accounted for (roles read above).
        if(rolesError!=null){step="fluid part roles";throw rolesError;}
        if(loopProblem!=null)throw new DomainEvidenceConflict(loopProblem);
        if(outer==null)throw new DomainEvidenceConflict("no fluid part is a subtraction whose target is a simple block");
        for(Object operation:operations)for(Object input:list(call(call(operation,"getInputGeometryObjects"),"getObjects"),"operation inputs"))
          if(same(input,outer)&&!(chain.contains(operation)&&same(call(operation,"getTargetPart"),outer)))throw new DomainEvidenceConflict("fluid block "+name(outer)+" is also an input of "+name(operation));
        if(partProblem!=null)throw new DomainEvidenceConflict(text(partProblem,160));
        // A cutter reused as a fluid region cannot be bounded read-only. Accept it only as an enclosed volume: its region
        // has wall or interface boundaries alone (no symmetry boundary of its own) and an interface with the outer fluid
        // region. Beyond that it is assumed to lie inside the half block (counted as unbounded_cutter_fluid_parts).
        if(!cutterParts.isEmpty()) {
          List<Object> interfaces=list(call(call(sim,"getInterfaceManager"),"getObjects"),"interfaces");
          for(Object[] cutter:cutterParts) {
            Object region=cutter[0];
            if(same(region,outerRegion))throw new DomainEvidenceConflict("cutter "+name(cutter[1])+" is a part of the outer fluid region");
            for(Object boundary:list(call(call(region,"getBoundaryManager"),"getBoundaries"),"boundaries")) {
              Object type=call(boundary,"getBoundaryType");
              boolean enclosing=named(type,"WallBoundary")||type.getClass().getSimpleName().contains("Interface")||boundary.getClass().getSimpleName().contains("Interface");
              if(!enclosing)throw new DomainEvidenceConflict(text("boundary "+name(boundary)+" of cutter region "+name(region)+" is a "+type.getClass().getSimpleName(),160));
            }
            boolean linked=false;
            for(Object contact:interfaces){Object r0=call(contact,"getRegion0"),r1=call(contact,"getRegion1");if(same(r0,region)&&same(r1,outerRegion)||same(r1,region)&&same(r0,outerRegion))linked=true;}
            if(!linked)throw new DomainEvidenceConflict("cutter region "+name(region)+" has no interface with "+name(outerRegion));
          }
        }
        List<Block> atY0=new ArrayList<>();
        for(Block block:blocks.values())if(Math.abs(block.ylo)<=tol||Math.abs(block.yhi)<=tol)atY0.add(block);
        if(atY0.size()!=1)throw new DomainEvidenceConflict(atY0.size()+" fluid blocks reach y=0");
        Block half=atY0.get(0);
        if(!same(half.part,outer))throw new DomainEvidenceConflict("the fluid block reaching y=0 is not the subtraction target "+name(outer));
        boolean below=Math.abs(half.yhi)<=tol&&half.ylo<-tol,above=Math.abs(half.ylo)<=tol&&half.yhi>tol;
        if(!below&&!above)throw new DomainEvidenceConflict("fluid block "+name(half.part)+" does not lie on one side of y=0");
        for(Block block:blocks.values())if(below?block.yhi>tol:block.ylo<-tol)throw new DomainEvidenceConflict("fluid on both sides of y=0");
        for(Object[] face:y0Faces)if(face[0]!=half||!face[1].equals(below?"MaxY":"MinY"))throw new DomainEvidenceConflict("a y=0 symmetry patch is not the y=0 face of fluid block "+name(half.part));
        if(below?!(carHigh<=tol&&carLow<-tol):!(carLow>=-tol&&carHigh>tol))throw new DomainEvidenceConflict("wheel axes at y "+carLow+" to "+carHigh+" are not all on the fluid side of y=0");
        double near=below?-carHigh:carLow,far=below?-carLow:carHigh;
        if(near<HALF_TRACK_MIN_M||far>HALF_TRACK_MAX_M||far-near>HALF_TRACK_SPREAD_M)throw new DomainEvidenceConflict("wheel axes at y "+carLow+" to "+carHigh+" are not one side of a car against y=0");
      }
      Map<String,Object> record=DomainKind.record(onY0,unknown,carLow,carHigh,fluidLow,fluidHigh,symmetries);
      String reason=String.valueOf(record.get("reason"));
      if(reason.equals(DomainKind.FULL_REASON)||reason.startsWith("car does not reach")) {
        // The wheel axes bound the car from inside only; these two outcomes need its true extent.
        record=DomainKind.record(onY0,unknown,Double.NaN,Double.NaN,fluidLow,fluidHigh,symmetries);
      }
      record.put("car_y_inner_m",new double[]{carLow,carHigh});record.put("wheel_axes",axes);
      if(fluidParts!=null)record.put("fluid_parts",fluidParts);
      return classify(record);
    } catch(Exception|LinkageError error) {
      Map<String,Object> failed=failure(step,error);
      if(fluidParts!=null)failed.put("fluid_parts",fluidParts);
      return failed;
    }
  }
}

// The "Full Car CLA" report by presentation name: "Full Car CLA" in any letter case with spaces or underscores between
// the words ("Full_Car_ClA" in the team's saved files; "Full_Car_Cl" does not match). Exactly one match, a
// ForceCoefficientReport, with a finite positive SI reference area, is "found"; otherwise missing, ambiguous, wrong-type or
// unreadable, and the live ClA falls back to Full_Car_Cl x reference area x domain factor. Reads only names, the class
// and the saved reference-area quantity (getReferenceArea().getSIValue(), the getter the Reports inventory above already
// walks in -readonly); never getReportMonitorValue. By name through reflection so the test stubs need no STAR classes.
final class ClaReport {
  static final java.util.regex.Pattern NAME=java.util.regex.Pattern.compile("full[ _]{1,3}car[ _]{1,3}cla",java.util.regex.Pattern.CASE_INSENSITIVE);
  /** Laboratory -z: the unit direction within 1e-6 (same rule as FirRun.claDirection and the extraction macro). */
  static boolean downforce(boolean lab,double[] v){
    double norm=Math.sqrt(v[0]*v[0]+v[1]*v[1]+v[2]*v[2]);
    if(!Double.isFinite(norm))throw new IllegalStateException("direction is not finite");
    if(!lab||norm==0)return false;
    double dx=v[0]/norm,dy=v[1]/norm,dz=v[2]/norm+1;
    return Math.sqrt(dx*dx+dy*dy+dz*dz)<=1e-6;
  }
  /** Warning only: "same" or "differ" against Full_Car_Cl's part selection (class, region and name of each part, as the
   *  wheel-axis read above walks them in -readonly) when both are readable, else null: not checked. Same rule as
   *  FirRun.claParts and ExtractEngineeringResults.java. */
  static String parts(Object report,Object sim) {
    try {
      Object cl=DefinitionDomain.call(DefinitionDomain.call(sim,"getReportManager"),"getReport","Full_Car_Cl");
      if(!"Full_Car_Cl".equals(String.valueOf(DefinitionDomain.call(cl,"getPresentationName"))))return null;
      return partKeys(report).equals(partKeys(cl))?"same":"differ";
    } catch(Exception|LinkageError unreadable) { return null; }
  }
  static List<String> partKeys(Object report) throws Exception {
    List<String> keys=new ArrayList<>();
    for(Object part:DefinitionDomain.list(DefinitionDomain.call(DefinitionDomain.call(report,"getParts"),"getObjects"),"parts")) {
      if(part==null)throw new IllegalStateException("missing part");
      String region="";
      try{region=String.valueOf(DefinitionDomain.call(DefinitionDomain.call(part,"getRegion"),"getPresentationName"));}catch(NoSuchMethodException none){region="";}
      keys.add(part.getClass().getSimpleName()+"|"+region+"|"+DefinitionDomain.call(part,"getPresentationName"));
    }
    Collections.sort(keys);
    return keys;
  }
  static Map<String,Object> read(Object sim) {
    Map<String,Object> m=new LinkedHashMap<>();String step="report names";
    try {
      List<Object> matches=new ArrayList<>();List<String> names=new ArrayList<>();
      for(Object report:DefinitionDomain.list(DefinitionDomain.call(DefinitionDomain.call(sim,"getReportManager"),"getObjects"),"reports")) {
        String name=String.valueOf(DefinitionDomain.call(report,"getPresentationName"));
        if(NAME.matcher(name).matches()){matches.add(report);names.add(name);}
      }
      if(matches.isEmpty()){m.put("status","missing");return m;}
      if(matches.size()>1){m.put("status","ambiguous");m.put("detail",DefinitionDomain.text(matches.size()+" reports match Full Car CLA: "+String.join(", ",names),300));return m;}
      Object report=matches.get(0);m.put("name",names.get(0));
      String type=report.getClass().getSimpleName();
      m.put("class",type.matches("[A-Za-z][A-Za-z0-9]{0,79}")?type:"unknown");
      if(!DefinitionDomain.named(report,"ForceCoefficientReport")){m.put("status","wrong-type");return m;}
      // Only a downforce report is whole-car ClA: its saved force direction must be laboratory -z (a +x "Full_Car_ClA"
      // existed in the team's 2026-10-15 file). Otherwise, or if the direction cannot be read, the fallback is used.
      step="direction";
      try{
        Object frame=DefinitionDomain.call(report,"getCoordinateSystem");
        Object vector=DefinitionDomain.call(DefinitionDomain.call(DefinitionDomain.call(report,"getDirection"),"getSIVector"),"toDoubleArray");
        if(!(vector instanceof double[] xyz)||xyz.length!=3)throw new IllegalStateException("direction is not a 3-vector: "+vector);
        m.put("direction",DefinitionDomain.text(Arrays.toString(xyz)+" in "+DefinitionDomain.call(frame,"getPresentationName"),120));
        if(!downforce(DefinitionDomain.named(frame,"LabCoordinateSystem"),xyz)){m.put("status","wrong-direction");return m;}
      }catch(Exception|LinkageError error){
        Throwable cause=error instanceof java.lang.reflect.InvocationTargetException&&error.getCause()!=null?error.getCause():error;
        m.put("status","direction-unreadable");m.put("detail",DefinitionDomain.text("direction: "+cause.getClass().getSimpleName()+": "+cause.getMessage(),300));return m;
      }
      step="reference area";
      Object quantity=DefinitionDomain.call(report,"getReferenceArea");
      try{Object definition=DefinitionDomain.call(quantity,"getDefinition");if(definition!=null)m.put("definition",DefinitionDomain.text(definition,120));}catch(Exception ignored){}
      Object value=DefinitionDomain.call(quantity,"getSIValue");
      if(!(value instanceof Number n)||!Double.isFinite(n.doubleValue())||n.doubleValue()<=0)throw new IllegalStateException("reference area is not a finite positive number: "+value);
      m.put("status","found");m.put("reference_area_m2",n.doubleValue());
      String parts=parts(report,sim);if(parts!=null)m.put("parts",parts);
      return m;
    } catch(Exception|LinkageError error) {
      Throwable cause=error instanceof java.lang.reflect.InvocationTargetException&&error.getCause()!=null?error.getCause():error;
      m.put("status","unreadable");m.put("detail",DefinitionDomain.text(step+": "+cause.getClass().getSimpleName()+": "+cause.getMessage(),300));return m;
    }
  }
}

// Byte-for-byte copy of postprocess/engineering-results-any/ExtractEngineeringResults.java DomainKind (pinned by
// cluster-jobs/test/domain-factor.test.mjs). Change both together.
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
