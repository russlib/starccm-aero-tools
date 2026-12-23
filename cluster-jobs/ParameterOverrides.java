/** Reviewed numeric global overrides, applied only to the isolated in-memory case after preflight. */
final class ParameterOverrides {
  static final String EMPTY_SHA256="4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945";
  private static final String UUID="(?i)[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}";
  private static void require(boolean ok,String message){if(!ok)throw new IllegalStateException(message);}
  private static Object call(Object o,String method)throws Exception{return o.getClass().getMethod(method).invoke(o);}
  private static Object call(Object o,String method,Class<?> type,Object value)throws Exception{return o.getClass().getMethod(method,type).invoke(o,value);}
  private static String quote(String s){StringBuilder b=new StringBuilder("\"");for(char c:s.toCharArray()){if(c=='\\'||c=='"')b.append('\\').append(c);else if(c<32)b.append(String.format("\\u%04x",(int)c));else b.append(c);}return b.append('"').toString();}
  private static String required(java.util.Properties p,String key){String s=p.getProperty(key);require(s!=null,"Missing override contract: "+key);return s;}
  private static String env(String key){String s=System.getenv(key);require(s!=null&&!s.isBlank(),"Missing preparation context");return s;}
  private static String decoded(String s)throws Exception{require(s.length()<=65536,"Override text exceeds bound");return java.nio.charset.StandardCharsets.UTF_8.newDecoder().onMalformedInput(java.nio.charset.CodingErrorAction.REPORT).decode(java.nio.ByteBuffer.wrap(java.util.Base64.getDecoder().decode(s))).toString();}
  private static String units(Object q)throws Exception{String s=String.valueOf(call(call(q,"getUnits"),"getSuffix")).strip();if(s.startsWith("(")&&s.endsWith(")"))s=s.substring(1,s.length()-1).strip();return s;}
  private static double finite(double n){require(Double.isFinite(n),"Non-finite override quantity");return n;}
  private static void near(double a,double b){
    require(Double.isFinite(a)&&Double.isFinite(b),"Override numeric readback mismatch");
    if(a==b)return;
    // Permit 1e-12 relative error or four expected-value ULPs, with no fixed absolute floor.
    // Zero only matches zero; nonzero signs must match so a tiny override cannot read back as zero.
    require(a!=0&&b!=0&&(a>0)==(b>0)&&Math.abs(a-b)<=Math.max(1e-12*Math.abs(b),4*Math.ulp(b)),"Override numeric readback mismatch");
  }
  private static double[] values(Object q,boolean vector,boolean si)throws Exception{
    if(!vector)return new double[]{finite(((Number)call(q,si?"getSIValue":"getRawValue")).doubleValue())};
    Object v=call(q,si?"getSIVector":"getRawVector");require(((Number)call(v,"size")).intValue()==3,"Expected three-vector");double[] a=new double[3];for(int i=0;i<3;i++)a[i]=finite(((Number)call(v,"get",int.class,i)).doubleValue());return a;
  }
  private static String valueJson(double[] a,boolean vector){return vector?"["+a[0]+","+a[1]+","+a[2]+"]":Double.toString(a[0]);}
  private static String state(Object q,boolean vector)throws Exception{return "{\"definition\":"+quote(String.valueOf(call(q,"getDefinition")))+",\"units\":"+quote(units(q))+",\"value\":"+valueJson(values(q,vector,false),vector)+",\"si_value\":"+valueJson(values(q,vector,true),vector)+"}";}
  private static String digest(byte[] bytes)throws Exception{return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(bytes));}
  private static String digest(java.nio.file.Path file)throws Exception{java.security.MessageDigest h=java.security.MessageDigest.getInstance("SHA-256");try(java.io.InputStream in=java.nio.file.Files.newInputStream(file)){byte[] b=new byte[1024*1024];int n;while((n=in.read(b))!=-1)h.update(b,0,n);}return java.util.HexFormat.of().formatHex(h.digest());}
  private static String name(Object o)throws Exception{return String.valueOf(call(o,"getPresentationName"));}
  private static final class Change {
    String name,kind,unit,literal,before;boolean vector;double[] requested,expected;Object quantity,nativeUnits;
    void prepare(Object parameter)throws Exception{
      require(parameter!=null&&parameter.getClass().getSimpleName().equals(vector?"VectorGlobalParameter":"ScalarGlobalParameter"),"Override parameter missing or wrong kind: "+name);
      quantity=call(parameter,"getQuantity");nativeUnits=call(quantity,"getUnits");require(units(quantity).equals(unit),"Override must use exact existing units: "+name);
      before=state(quantity,vector);expected=new double[requested.length];for(int i=0;i<expected.length;i++)expected[i]=finite(((Number)call(nativeUnits,"convertInput",double.class,requested[i])).doubleValue());
    }
    void mutate()throws Exception{
      if(vector){Class<?> v=Class.forName("star.base.neo.DoubleVector");Object requestedVector=v.getConstructor(double[].class).newInstance((Object)requested);quantity.getClass().getMethod("setVectorAndUnits",v,Class.forName("star.common.Units")).invoke(quantity,requestedVector,nativeUnits);}
      else quantity.getClass().getMethod("setValueAndUnits",double.class,Class.forName("star.common.Units")).invoke(quantity,requested[0],nativeUnits);
    }
    String verify()throws Exception{
      call(quantity,"evaluate");require(units(quantity).equals(unit)&&call(quantity,"getUnits").equals(nativeUnits),"Override changed native units");double[] raw=values(quantity,vector,false),si=values(quantity,vector,true);for(int i=0;i<requested.length;i++){near(raw[i],requested[i]);near(si[i],expected[i]);}
      return "{\"setting\":"+quote("global/"+name)+",\"kind\":"+quote(kind)+",\"before\":"+before+",\"after\":"+state(quantity,vector)+"}";
    }
  }
  private static java.util.List<Change> parse(java.util.Properties p)throws Exception{
    int count=Integer.parseInt(p.getProperty("parameter.count","0"));require(count>=0&&count<=32,"Override count exceeds bound");java.util.List<Change> changes=new java.util.ArrayList<>();java.util.Set<String> names=new java.util.HashSet<>();java.util.List<String> canonical=new java.util.ArrayList<>();
    for(int i=0;i<count;i++){
      String prefix="parameter."+i+".";Change c=new Change();c.name=decoded(required(p,prefix+"name.base64"));c.kind=required(p,prefix+"kind");c.unit=decoded(required(p,prefix+"units.base64"));c.literal=required(p,prefix+"value");
      require(!c.name.isBlank()&&c.name.equals(c.name.strip())&&c.name.length()<=160&&c.unit.length()<=40&&!c.name.matches("(?s).*[\\x00-\\x1f\\x7f].*")&&!c.unit.matches("(?s).*[\\x00-\\x1f\\x7f].*")&&names.add(c.name),"Invalid or duplicate override name/units");
      require(c.kind.equals("scalar")||c.kind.equals("vector"),"Invalid override kind");c.vector=c.kind.equals("vector");String numeric=c.literal;
      if(c.vector){require(numeric.startsWith("[")&&numeric.endsWith("]"),"Expected vector value");numeric=numeric.substring(1,numeric.length()-1);}
      String[] parts=numeric.split(",",-1);require(parts.length==(c.vector?3:1),"Expected scalar or three-vector");c.requested=new double[parts.length];
      for(int j=0;j<parts.length;j++){require(parts[j].length()<=40&&parts[j].matches("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"),"Invalid numeric override literal");c.requested[j]=finite(Double.parseDouble(parts[j]));}
      canonical.add("{\"kind\":"+quote(c.kind)+",\"name\":"+quote(c.name)+",\"units\":"+quote(c.unit)+",\"value\":"+c.literal+"}");changes.add(c);
    }
    String assembled="["+String.join(",",canonical)+"]",canonicalText=p.containsKey("parameters.canonical.base64")?decoded(required(p,"parameters.canonical.base64")):"[]";
    require(assembled.equals(canonicalText)&&digest(canonicalText.getBytes(java.nio.charset.StandardCharsets.UTF_8)).equals(p.getProperty("parameters_sha256",EMPTY_SHA256)),"Override canonical hash mismatch");
    String study=p.getProperty("study_id","");require((count==0||!study.isEmpty())&&(study.isEmpty()||study.matches(UUID)),"Invalid override study identity");return changes;
  }
  private static String reportPreserved(Object report)throws Exception{
    java.util.List<String> parts=new java.util.ArrayList<>();for(Object part:(Iterable<?>)call(call(report,"getParts"),"getObjects"))parts.add(part.getClass().getName()+":"+name(part));java.util.Collections.sort(parts);
    return state(call(report,"getReferenceArea"),false)+state(call(report,"getReferenceDensity"),false)+state(call(report,"getDirection"),true)+name(call(report,"getCoordinateSystem"))+parts;
  }
  static void apply(star.common.Simulation sim,java.util.Properties p,java.nio.file.Path output)throws Exception{
    java.util.List<Change> changes=parse(p);String correction=p.getProperty("coefficient.reference.velocity.correct","false");require(correction.equals("true")||correction.equals("false"),"Invalid coefficient correction flag");boolean correct=correction.equals("true");if(changes.isEmpty()&&!correct)return;
    String job=env("SLURM_JOB_ID"),plan=required(p,"id"),sourceSha=required(p,"source.sha256");require(job.matches("[1-9][0-9]{0,15}")&&plan.matches(UUID)&&sourceSha.matches("[a-f0-9]{64}"),"Invalid preparation provenance");
    java.nio.file.Path stagedPath=java.nio.file.Paths.get(env("FIR_STAGED_INPUT")),originalPath=java.nio.file.Paths.get(env("FIR_PACKAGE_INPUT"));
    require(java.nio.file.Files.isRegularFile(stagedPath,java.nio.file.LinkOption.NOFOLLOW_LINKS)&&java.nio.file.Files.isRegularFile(originalPath,java.nio.file.LinkOption.NOFOLLOW_LINKS),"Regular preparation inputs required");
    java.nio.file.Path staged=stagedPath.toRealPath(),original=originalPath.toRealPath(),temporary=java.nio.file.Paths.get(env("SLURM_TMPDIR")).toRealPath();
    require(java.nio.file.Paths.get(sim.getSessionPath()).toRealPath().equals(staged)&&staged.startsWith(temporary)&&!staged.getParent().equals(temporary)&&!java.nio.file.Files.isSameFile(staged,original)&&!output.toRealPath().startsWith(staged.getParent())&&output.toRealPath().getFileName().toString().equals(job),"Preparation requires isolated node-local session and job-bound output");
    long sourceBytes=Long.parseLong(required(p,"source.bytes"));require(java.nio.file.Files.size(staged)==sourceBytes&&java.nio.file.Files.size(original)==sourceBytes&&digest(staged).equals(sourceSha)&&digest(original).equals(sourceSha),"Preparation source identity mismatch");
    require(!java.nio.file.Files.exists(output.resolve("preparation.json"))&&!java.nio.file.Files.exists(output.resolve("variables.json")),"Preparation evidence already exists");
    Object manager=sim.get(star.common.GlobalParameterManager.class);for(Change c:changes)c.prepare(call(manager,"getObject",String.class,c.name));
    java.util.Map<String,Object> reports=new java.util.LinkedHashMap<>(),referenceUnits=new java.util.LinkedHashMap<>();java.util.Map<String,String> reportBefore=new java.util.LinkedHashMap<>(),preserved=new java.util.LinkedHashMap<>();Object air=null;double expectedReference=0;
    if(correct){
      Object airParameter=call(manager,"getObject",String.class,"Air_Speed");require(airParameter!=null&&airParameter.getClass().getSimpleName().equals("VectorGlobalParameter"),"Coefficient correction requires Air_Speed vector");air=call(airParameter,"getQuantity");
      Object velocity=star.common.Dimensions.Builder().velocity(1).build();require(call(call(air,"getUnits"),"getDimensions").equals(velocity),"Air_Speed must have velocity dimensions");
      for(String n:new String[]{"Total_Sprung_Cl","Full_Car_Cl","Full_Car_Cd","Full_Car_ClA"}){Object r=call(sim.getReportManager(),"getReport",String.class,n);require(r!=null&&r.getClass().getSimpleName().equals("ForceCoefficientReport"),"Coefficient correction requires saved report: "+n);Object q=call(r,"getReferenceVelocity");require(call(call(q,"getUnits"),"getDimensions").equals(velocity),"Coefficient reference must have velocity dimensions");reports.put(n,r);referenceUnits.put(n,call(q,"getUnits"));reportBefore.put(n,"{\"definition\":"+quote(String.valueOf(call(q,"getDefinition")))+",\"units\":"+quote(units(q))+"}");preserved.put(n,reportPreserved(r));}
    }
    int iteration=sim.getSimulationIterator().getCurrentIteration();boolean initialized=sim.getSolution().isInitialized();java.util.List<String> changed=new java.util.ArrayList<>();
    for(Change c:changes)c.mutate();for(Change c:changes)changed.add(c.verify());
    if(correct){double[] a=values(air,true,true);expectedReference=Math.hypot(Math.hypot(a[0],a[1]),a[2]);require(expectedReference>0&&Double.isFinite(expectedReference),"Coefficient correction requires positive finite speed");
      for(java.util.Map.Entry<String,Object> e:reports.entrySet()){Object q=call(e.getValue(),"getReferenceVelocity");call(q,"setDefinition",String.class,"mag($${Air_Speed})");call(q,"evaluate");near(((Number)call(q,"getSIValue")).doubleValue(),expectedReference);near(((Number)call(referenceUnits.get(e.getKey()),"convertInput",double.class,values(q,false,false)[0])).doubleValue(),expectedReference);require(call(q,"getUnits").equals(referenceUnits.get(e.getKey()))&&String.valueOf(call(q,"getDefinition")).equals("mag($${Air_Speed})")&&preserved.get(e.getKey()).equals(reportPreserved(e.getValue())),"Coefficient correction altered preserved report settings");changed.add("{\"setting\":"+quote("report/"+e.getKey()+"/reference_velocity")+",\"before\":"+reportBefore.get(e.getKey())+",\"after\":"+state(q,false)+"}");}
    }
    require(sim.getSimulationIterator().getCurrentIteration()==iteration&&sim.getSolution().isInitialized()==initialized&&digest(staged).equals(sourceSha)&&digest(original).equals(sourceSha),"Preparation changed solution state or source files");
    String study=p.getProperty("study_id","");String receipt="{\"schema_version\":1,\"job_id\":"+quote(job)+",\"plan_id\":"+quote(plan)+",\"study_id\":"+(study.isEmpty()?"null":quote(study))+",\"parameters_sha256\":"+quote(p.getProperty("parameters_sha256",EMPTY_SHA256))+",\"source_sha256\":"+quote(sourceSha)+",\"stage\":\"prepared-before-variable-capture\",\"captured_at\":"+quote(java.time.Instant.now().toString())+",\"correct_coefficient_reference_velocity\":"+correct+",\"changed_settings\":["+String.join(",",changed)+"],\"source_files_unchanged\":true,\"engineering_accepted\":false}\n";
    byte[] bytes=receipt.getBytes(java.nio.charset.StandardCharsets.UTF_8);require(bytes.length<=128*1024,"Preparation evidence exceeds bound");java.nio.file.Files.write(output.resolve("preparation.json"),bytes,java.nio.file.StandardOpenOption.CREATE_NEW,java.nio.file.StandardOpenOption.WRITE);sim.println("FIR_PREPARATION_COMPLETE");
  }
}
