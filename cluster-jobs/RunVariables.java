/** Getter-only, bounded pre-execution inventory. No reports, evaluators, setters or object creation. */
final class RunVariables {
  static final int MAX_ROWS = 2000, MAX_BYTES = 512 * 1024;
  private static final java.util.Set<String> GETTERS = new java.util.HashSet<>(java.util.Arrays.asList(
    "getObjects", "getMethod", "getQuantity", "getDefinition", "getSelected", "getSelectedElement",
    "getConditions", "getValues", "getMaterial", "getMaterialProperties", "getInitialConditions", "getReferenceValues",
    "getDirection", "getAxis", "getOrigin", "getCoordinate", "getComponents", "getVelocity", "getAngularVelocity",
    "getRotationAxis", "getRotationOrigin", "getRotationRate", "getTranslationVelocity", "getWallMotion", "getRelativeVelocity",
    "getRotationSpecification", "getRotationSpecificationOption", "getAxisVector", "getAxisDirection", "getOriginVector",
    "getXProfile", "getYProfile", "getZProfile", "getReferenceDensity", "getReferenceVelocity", "getReferenceArea", "getReferencePressure",
    "getMaxPhysicalTime", "getMaximumTime", "getMaximumNumberSteps", "getIsUsed", "getLogicalOption", "getCriterionOption",
    "getAsymptoticLimit", "getNumberSamples", "getRange", "getMinimum", "getMaximum", "getLength", "getScale", "getConstant",
    "getScalar", "getVector", "getX", "getY", "getZ", "getMagnitude", "getSize", "getRelativeSize", "getAbsoluteSize",
    "getBaseSize", "getTargetSurfaceSize", "getMinimumSurfaceSize", "getSurfaceCurvature", "getSurfaceProximity",
    "getNumPrismLayers", "getPrismLayerStretching", "getPrismLayerThickness", "getPrismLayerMinimumThickness",
    "getPrismLayerReductionPercentage", "getPrismLayerGapFillPercentage", "getBoundaryMarchAngle", "getMaximumCellSize",
    "getVolumeGrowthRate", "getSurfaceGrowthRate", "getGrowthRate", "getMaximumTetSize", "getCustomSizeOption",
    "getEnableControl", "getUseRelativeSize", "getSizeType", "getSelectedOption", "getNumberOfLayers"));
  private final java.util.List<String> rows = new java.util.ArrayList<>();
  private final java.util.Set<String> keys = new java.util.HashSet<>();
  private int bytes = 4096, unresolved, visited, withheld;
  private boolean truncated;
  static String quote(String s) {
    StringBuilder b = new StringBuilder("\"");
    for (int i=0;i<s.length();i++) {
      char c=s.charAt(i);
      if(c=='\\'||c=='"')b.append('\\').append(c);
      else if(c<32||Character.isSurrogate(c))b.append(String.format("\\u%04x",(int)c));
      else b.append(c);
    }
    return b.append('"').toString();
  }
  // Suppress paths/filenames and credential-shaped metadata before it can enter public evidence.
  private static boolean privateText(String s) {
    return s.matches("(?is).*(?:[a-z]:[\\\\/]|\\\\\\\\|/(?:lustre|scratch/|project/|home/)|(?:^|[\\s\"'])/(?:home|users|tmp|scratch|project|mnt|etc|var)/|https?://|\\b(?:password|passwd|secret|api[_ -]?key|access[_ -]?token|bearer)\\b|\\.(?:sim|csv|stl|step|iges|dat|txt|key|pem)(?:$|[\\s\"'])).*");
  }
  private static String text(String s,int limit) {
    if(s==null||privateText(s))return null;
    if(s.length()>limit)s=s.substring(0,limit);
    return s.replaceAll("[\\x00-\\x1f\\x7f]"," ");
  }
  private static String boundedKey(String s) {
    if(s.length()<=300)return s;
    // The suffix retains identity when deep native names share a long prefix.
    try {
      byte[] hash=java.security.MessageDigest.getInstance("SHA-256").digest(s.getBytes(java.nio.charset.StandardCharsets.UTF_8));
      return s.substring(0,235)+"/"+java.util.HexFormat.of().formatHex(hash);
    } catch(Exception impossible) {throw new IllegalStateException(impossible);}
  }
  private static String units(star.common.Units units) {
    String suffix=units.getSuffix().strip();
    if(suffix.startsWith("(")&&suffix.endsWith(")"))suffix=suffix.substring(1,suffix.length()-1).strip();
    return suffix;
  }
  private void add(String key,String category,String name,String kind,String definition,String units,String value,String si,String status) {
    if(name!=null&&name.length()>160||definition!=null&&definition.length()>1024||units!=null&&units.length()>40)truncated=true;
    String safeKey=text(key,10000),safeName=text(name,160),safeDef=text(definition,1024),safeUnits=text(units,40);
    if(safeKey==null||safeName==null||safeDef==null||safeUnits==null){withheld();return;}
    key=boundedKey(safeKey);
    if(keys.contains(key)){withheld();return;}
    String row="{\"key\":"+quote(key)+",\"category\":"+quote(category)+",\"name\":"+quote(safeName)
      +",\"kind\":"+quote(kind)+",\"definition\":"+quote(safeDef)+",\"units\":"+quote(safeUnits)
      +",\"value\":"+value+",\"si_value\":"+si+",\"status\":"+quote(status)+"}";
    int size=row.getBytes(java.nio.charset.StandardCharsets.UTF_8).length+1;
    if(rows.size()>=MAX_ROWS||bytes+size>MAX_BYTES){truncated=true;return;}
    rows.add(row);keys.add(key);bytes+=size;if(status.equals("unresolved"))unresolved++;
  }
  private void unavailable(String key,String category,String name) {
    add(key,category,name,"text","","","null","null","unresolved");
  }
  private void withheld() {
    unavailable("coverage/withheld/"+(++withheld),"coverage","Private or ambiguous metadata withheld");
  }
  private static String name(Object o) {
    try {return String.valueOf(o.getClass().getMethod("getPresentationName").invoke(o));}
    catch(Exception ignored){return o.getClass().getSimpleName();}
  }
  private static String vector(star.base.neo.DoubleVector v) {
    if(v==null||v.size()!=3)throw new IllegalStateException("Not a finite three-vector");
    double[] a={v.get(0),v.get(1),v.get(2)};
    for(double x:a)if(!Double.isFinite(x))throw new IllegalStateException("Non-finite vector");
    return "["+a[0]+","+a[1]+","+a[2]+"]";
  }
  private void quantity(String key,String category,String label,Object quantity) {
    String kind=quantity instanceof star.common.VectorPhysicalQuantity?"vector":"scalar",definition="",units="";
    try {
      if(quantity instanceof star.common.ScalarPhysicalQuantity) {
        star.common.ScalarPhysicalQuantity q=(star.common.ScalarPhysicalQuantity)quantity;
        definition=q.getDefinition();units=units(q.getUnits());
        if(text(definition,1024)==null){unavailable(key,category,label);return;}
        double raw=q.getRawValue(),si=q.getSIValue();
        if(!Double.isFinite(raw)||!Double.isFinite(si))throw new IllegalStateException("Non-finite scalar");
        add(key,category,label,kind,definition,units,Double.toString(raw),Double.toString(si),"resolved");
      } else {
        star.common.VectorPhysicalQuantity q=(star.common.VectorPhysicalQuantity)quantity;
        definition=q.getDefinition();units=units(q.getUnits());
        if(text(definition,1024)==null){unavailable(key,category,label);return;}
        add(key,category,label,kind,definition,units,vector(q.getRawVector()),vector(q.getSIVector()),"resolved");
      }
    } catch(Exception unavailable) {add(key,category,label,kind,definition==null?"":definition,units==null?"":units,"null","null","unresolved");}
  }
  private void primitive(String key,String category,String label,Object value) {
    if(value instanceof Number) {
      double n=((Number)value).doubleValue();
      if(Double.isFinite(n))add(key,category,label,"scalar","","",Double.toString(n),"null","resolved");
      else unavailable(key,category,label);
    } else if(value instanceof Boolean) add(key,category,label,"boolean","","",value.toString(),"null","resolved");
    else {
      String s=text(String.valueOf(value),1024);
      if(s==null)unavailable(key,category,label);
      else add(key,category,label,"text",s,"","null","null","definition-only");
    }
  }
  private void walk(String path,String category,Object o,int depth,java.util.Set<Object> seen) {
    if(truncated)return;
    if(++visited>10000){truncated=true;return;}
    if(o==null){unavailable(path,category,"Unavailable saved setting");return;}
    if(o instanceof star.common.ScalarPhysicalQuantity||o instanceof star.common.VectorPhysicalQuantity){quantity(path,category,name(o),o);return;}
    if(o instanceof Number||o instanceof Boolean||o instanceof CharSequence||o instanceof Enum){primitive(path,category,path.substring(path.lastIndexOf('/')+1),o);return;}
    if(o.getClass().getSimpleName().matches("(?i).*?(?:File|Path|Credential|Password|Token).*")){withheld();return;}
    if(!seen.add(o))return;
    if(depth<=0){unavailable(path+"/coverage",category,"Depth limit");return;}
    if(o instanceof Iterable) {
      int i=0;for(Object child:(Iterable<?>)o){if(i>=200){truncated=true;break;}walk(path+"/"+(i++)+"/"+name(child),category,child,depth-1,seen);}return;
    }
    java.lang.reflect.Method[] methods=o.getClass().getMethods();
    java.util.Arrays.sort(methods,java.util.Comparator.comparing(java.lang.reflect.Method::getName));
    boolean followed=false;
    for(java.lang.reflect.Method m:methods) {
      if(m.getParameterCount()!=0||!GETTERS.contains(m.getName())||m.isBridge())continue;
      followed=true;
      try {walk(path+"/"+m.getName(),category,m.invoke(o),depth-1,seen);}
      catch(Exception failure){unavailable(path+"/"+m.getName(),category,m.getName());}
    }
    if(!followed)unavailable(path+"/coverage",category,"No allowlisted saved settings");
  }
  private void walk(String path,String category,Object o) {
    walk(path,category,o,12,java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<Object,Boolean>()));
  }
  private void capture(star.common.Simulation sim) {
    // Globals are read directly, independently of expression references in other objects.
    for(Object p:sim.get(star.common.GlobalParameterManager.class).getObjects()) {
      String n=name(p);
      if(p instanceof star.common.ScalarGlobalParameter)quantity("global/"+n,"global",n,((star.common.ScalarGlobalParameter)p).getQuantity());
      else if(p instanceof star.common.VectorGlobalParameter)quantity("global/"+n,"global",n,((star.common.VectorGlobalParameter)p).getQuantity());
      else withheld(); // Filepath globals intentionally excluded; never expose their names or values.
    }
    for(Object c:sim.getSolverStoppingCriterionManager().getObjects())walk("stopping/"+name(c),"stopping",c);
    for(star.common.Continuum c:sim.getContinuumManager().getObjects()) {
      if(c instanceof star.common.PhysicsContinuum) {
        star.common.PhysicsContinuum p=(star.common.PhysicsContinuum)c;
        walk("physics/"+name(c)+"/initial","physics",p.getInitialConditions());
        walk("physics/"+name(c)+"/reference","physics",p.getReferenceValues());
      }
      for(Object model:c.getModelManager().getObjects())walk("physics/"+name(c)+"/model/"+name(model),"physics",model);
    }
    for(star.common.Region r:sim.getRegionManager().getRegions()) {
      String path="boundary/"+name(r);
      walk(path+"/conditions","boundary",r.getConditions());walk(path+"/values","boundary",r.getValues());
      for(star.common.Boundary b:r.getBoundaryManager().getBoundaries()) {
        walk(path+"/"+name(b)+"/conditions","boundary",b.getConditions());walk(path+"/"+name(b)+"/values","boundary",b.getValues());
      }
    }
    for(star.meshing.MeshOperation op:sim.get(star.meshing.MeshOperationManager.class).getOrderedOperations())if(op instanceof star.meshing.AutoMeshOperation) {
      star.meshing.AutoMeshOperation a=(star.meshing.AutoMeshOperation)op;String path="mesh/"+name(op);
      walk(path+"/defaults","mesh",a.getDefaultValues());
      for(star.meshing.CustomMeshControl c:a.getCustomMeshControls().getObjects()) {
        walk(path+"/control/"+name(c)+"/enabled","mesh",c.getEnableControl());
        walk(path+"/control/"+name(c)+"/conditions","mesh",c.getCustomConditions());
        walk(path+"/control/"+name(c)+"/values","mesh",c.getCustomValues());
      }
    }
  }
  static void write(star.common.Simulation sim,java.nio.file.Path output,String jobId,String planId,String sourceSha,
      String starBuild,String mode,String policy,int start,Integer target,long cells) throws Exception {
    write(sim,output,jobId,planId,sourceSha,starBuild,mode,policy,start,target,cells,null,
      "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945");
  }
  static void write(star.common.Simulation sim,java.nio.file.Path output,String jobId,String planId,String sourceSha,
      String starBuild,String mode,String policy,int start,Integer target,long cells,String studyId,String parametersSha) throws Exception {
    if(studyId!=null&&studyId.isEmpty())studyId=null;
    if(studyId!=null&&!studyId.matches("(?i)[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
        ||parametersSha==null||!parametersSha.matches("[0-9a-f]{64}"))throw new IllegalArgumentException("Invalid variables parameter provenance");
    if(jobId==null||!jobId.matches("[1-9][0-9]{0,15}")||Long.parseLong(jobId)>9007199254740991L
        ||!planId.matches("(?i)[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
        ||!sourceSha.matches("[0-9a-f]{64}")||!java.util.Arrays.asList("solve","mesh-only","mesh-solve").contains(mode)
        ||!java.util.Arrays.asList("fresh","resume","none").contains(policy)||start<0||cells<0||target!=null&&target<0)
      throw new IllegalArgumentException("Invalid variables provenance");
    RunVariables inventory=new RunVariables();
    inventory.add("coverage/scope","coverage","Saved settings scope","text","Scalar/vector globals; allowlisted saved stopping, physics, boundary and mesh definitions. Reports, file parameters, external files and non-allowlisted getters excluded; unavailable values are unresolved.","","null","null","definition-only");
    inventory.capture(sim);
    String json="{\"schema_version\":1,\"job_id\":"+quote(jobId)+",\"plan_id\":"+quote(planId)+",\"source_sha256\":"+quote(sourceSha)
      +",\"study_id\":"+(studyId==null?"null":quote(studyId))+",\"parameters_sha256\":"+quote(parametersSha)
      +",\"star_build\":"+quote(starBuild)+",\"captured_at\":"+quote(java.time.Instant.now().toString())+",\"capture_stage\":\"pre-execution\""
      +",\"coverage\":{\"truncated\":"+inventory.truncated+",\"unresolved\":"+inventory.unresolved+"},\"run\":{\"mode\":"+quote(mode)
      +",\"solution_policy\":"+quote(policy)+",\"start_iteration\":"+start+",\"target_iterations\":"+target+",\"source_cells\":"+cells
      +"},\"variables\":["+String.join(",",inventory.rows)+"]}\n";
    byte[] bytes=json.getBytes(java.nio.charset.StandardCharsets.UTF_8);
    if(bytes.length>MAX_BYTES)throw new IllegalStateException("Variables evidence exceeds bound");
    java.nio.file.Files.write(output.resolve("variables.json"),bytes,java.nio.file.StandardOpenOption.CREATE_NEW,java.nio.file.StandardOpenOption.WRITE);
    // Create inside monitoring so the directory's default reader ACL is inherited.
    java.nio.file.Path temporary=output.resolve("monitoring/variables.json.tmp");
    boolean created=false;
    try {
      try(java.io.OutputStream stream=java.nio.file.Files.newOutputStream(temporary,java.nio.file.StandardOpenOption.CREATE_NEW,
          java.nio.file.StandardOpenOption.WRITE)) {
        created=true;
        stream.write(bytes);
      }
      java.nio.file.Files.move(temporary,output.resolve("monitoring/variables.json"),java.nio.file.StandardCopyOption.ATOMIC_MOVE,
        java.nio.file.StandardCopyOption.REPLACE_EXISTING);
    } catch(java.io.IOException|SecurityException unavailable) {
      if(created)try{java.nio.file.Files.deleteIfExists(temporary);}catch(java.io.IOException|SecurityException ignored){}
      sim.println("FIR_VARIABLES_UNAVAILABLE: monitoring-copy-failed");
    }
  }
}
