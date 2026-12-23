import star.common.*;
import star.base.neo.*;
import star.vis.*;
import java.util.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.lang.reflect.Method;

/** Postprocessing in a verified, private copy only. Never solve, clear, mesh or save. */
public class ExportResultSweep4K extends StarMacro {
  private static final String SOURCE_SHA="@@SOURCE_SHA256@@";
  private static final int FRAMES=@@FRAME_COUNT@@, FPS=30, WIDTH=3840, HEIGHT=2160;
  private ConstrainedPlaneSection plane;
  private int axis;
  private double[] lower,upper;
  // Accepted saved-plane names per axis: exact, case-sensitive, and mirrored by saved_input_names in contracts/*.json.
  // Teammates renamed the X plane; only these known names pass, so a different plane is never picked up by accident.
  private static final List<String> X_INPUTS=List.of("X Normal Velocity Plane","X Normal Plane");
  private static final List<String> Y_INPUTS=List.of("Y Normal Plane"),Z_INPUTS=List.of("Z Normal Plane");
  private record Target(String id,int axis,String displayer,List<String> inputs,String quantity,String units,boolean vorticity) {
    boolean velocity(){return id.startsWith("velocity-");}
  }
  private static Target target(String id) {
    return switch(id) {
      case "pressure-x" -> new Target(id,0,"X Plane",X_INPUTS,"Total Pressure Coefficient","dimensionless",false);
      case "pressure-y" -> new Target(id,1,"Y Plane",Y_INPUTS,"Total Pressure Coefficient","dimensionless",false);
      case "pressure-z" -> new Target(id,2,"Z Plane",Z_INPUTS,"Total Pressure Coefficient","dimensionless",false);
      case "velocity-x" -> new Target(id,0,"X Plane",X_INPUTS,"Velocity magnitude","m/s",false);
      case "velocity-y" -> new Target(id,1,"Y Plane",Y_INPUTS,"Velocity magnitude","m/s",false);
      case "velocity-z" -> new Target(id,2,"Z Plane",Z_INPUTS,"Velocity magnitude","m/s",false);
      case "vorticity-x" -> new Target(id,0,"X Vorticity",X_INPUTS,"Vorticity[i]","s^-1",true);
      default -> throw new IllegalArgumentException("Unsupported sweep contract");
    };
  }
  private static String q(String s) {return "\""+s.replace("\\","\\\\").replace("\"","\\\"").replace("\n","\\n").replace("\r","\\r").replace("\t","\\t")+"\"";}
  // Saved sweep plane contract: exactly one plane section, an accepted name for the target's axis, the Laboratory
  // frame, and a finite normal along the target axis. Returns the failure, or null when the plane passes.
  static String savedPlaneProblem(Target target,int inputCount,boolean planeSection,String name,boolean laboratory,double[] normal) {
    if(inputCount!=1||!planeSection)return "Saved input must be one plane; inspect mapping evidence";
    if(name==null||!target.inputs().contains(name))return "Saved input name differs from target contract: "+(name==null?"null":q(name))+" not in "+target.inputs();
    if(!laboratory)return "Saved input frame differs from target contract: plane must use the Laboratory coordinate system";
    if(normal==null||normal.length!=3)return "Invalid coordinate";
    for(double value:normal)if(!Double.isFinite(value))return "Nonfinite coordinate";
    double norm=Math.sqrt(normal[0]*normal[0]+normal[1]*normal[1]+normal[2]*normal[2]);
    if(!Double.isFinite(norm)||norm==0||Math.abs(Math.abs(normal[target.axis()])/norm-1)>1e-8)return "Saved plane normal differs from declared axis";
    return null;
  }
  // End saved plane contract
  private static String sha(byte[] bytes) throws Exception {
    StringBuilder b=new StringBuilder();for(byte v:MessageDigest.getInstance("SHA-256").digest(bytes))b.append(String.format("%02x",v&255));return b.toString();
  }
  private static String env(String name) {String v=System.getenv(name);if(v==null||v.isBlank())throw new IllegalStateException("Missing "+name);return v;}
  private double[] corners(double coordinate) {
    int u=axis==0?1:0,v=axis==2?1:2;double[] loop=new double[12];
    for(int i=0;i<4;i++){double[] p=new double[3];p[axis]=coordinate;p[u]=(i==1||i==2)?upper[u]:lower[u];p[v]=i>=2?upper[v]:lower[v];System.arraycopy(p,0,loop,i*3,3);}
    return loop;
  }
  private void position(double coordinate) {double[] p=new double[3];p[axis]=coordinate;plane.setOrigin(new DoubleVector(p));plane.setLoop(new DoubleVector(corners(coordinate)));}
  private static double[] clippedInterval(double requestedLower,double requestedUpper,double volumeLower,double volumeUpper) {
    if(!Double.isFinite(requestedLower)||!Double.isFinite(requestedUpper)||!Double.isFinite(volumeLower)||!Double.isFinite(volumeUpper)||requestedLower>=requestedUpper||volumeLower>=volumeUpper)throw new IllegalStateException("Invalid pressure sweep interval");
    double end=requestedLower<=volumeLower?volumeLower+1e-4:requestedLower;
    double start=requestedUpper>=volumeUpper?volumeUpper-1e-4:requestedUpper;
    if(end>=start||end<=volumeLower||start>=volumeUpper)throw new IllegalStateException("Empty pressure sweep interval after fluid clipping");
    return new double[]{start,end};
  }
  private static void finite(double[] vector) {if(vector.length!=3)throw new IllegalStateException("Invalid coordinate");for(double value:vector)if(!Double.isFinite(value))throw new IllegalStateException("Nonfinite coordinate");}
  private static String frame(CoordinateSystem cs) {
    String value=cs.getPresentationName()+" ["+cs.getClass().getName()+"] origin="+cs.getOriginVector();
    if(cs instanceof LabCoordinateSystem lab)value+=" basis="+lab.getBasis0()+","+lab.getBasis1()+","+lab.getBasis2();
    return value;
  }
  private static Map<String,Object> map(Object... pairs){Map<String,Object> m=new LinkedHashMap<>();for(int i=0;i<pairs.length;i+=2)m.put((String)pairs[i],pairs[i+1]);return m;}
  private static String json(Object value){
    if(value==null)return "null";
    if(value instanceof Number){if(!Double.isFinite(((Number)value).doubleValue()))throw new IllegalStateException("Nonfinite metadata");return value.toString();}
    if(value instanceof Boolean)return value.toString();
    if(value instanceof Map){List<String> fields=new ArrayList<>();for(Object entry:((Map<?,?>)value).entrySet()){Map.Entry<?,?> e=(Map.Entry<?,?>)entry;fields.add(json(e.getKey().toString())+":"+json(e.getValue()));}return "{"+String.join(",",fields)+"}";}
    if(value instanceof Collection){List<String> a=new ArrayList<>();for(Object v:(Collection<?>)value)a.add(json(v));return "["+String.join(",",a)+"]";}
    if(value instanceof double[]){List<Double> a=new ArrayList<>();for(double v:(double[])value)a.add(v);return json(a);}
    String s=value.toString();StringBuilder b=new StringBuilder("\"");for(char c:s.toCharArray()){switch(c){case '\\':b.append("\\\\");break;case '"':b.append("\\\"");break;case '\n':b.append("\\n");break;case '\r':b.append("\\r");break;case '\t':b.append("\\t");break;default:if(c<32)b.append(String.format("\\u%04x",(int)c));else b.append(c);}}return b.append('"').toString();
  }
  private Object named(NamedObject n){return map("name",n.getPresentationName(),"class",n.getClass().getName());}
  // Installed SDK resolve() follows getRepresentation(); bound the same read-only
  // chain ourselves to retain failure evidence and refuse cycles/deep proxies.
  private Map<String,Object> representationProof(Representation saved,FvRepresentation volume){
    List<Object> chain=new ArrayList<>();Set<Representation> seen=new HashSet<>();Representation cursor=saved,resolved=null;String status="depth-limit";
    for(int depth=0;depth<8;depth++){
      if(cursor==null){status="null-target";break;}
      if(!seen.add(cursor)){status="cycle";break;}
      chain.add(named(cursor));
      if(cursor instanceof ProxyRepresentation)cursor=((ProxyRepresentation)cursor).getRepresentation();
      else {resolved=cursor;status="resolved";break;}
    }
    boolean known=saved!=null&&(saved.equals(volume)||(saved.getClass().getName().equals("star.meshing.LatestMeshProxyRepresentation")&&saved.getPresentationName().equals("Latest Surface/Volume")));
    return map("method","bounded ProxyRepresentation.getRepresentation chain; installed SDK resolve semantics","max_hops",8,"chain",chain,"status",status,"resolved",resolved==null?null:named(resolved),"resolved_to_volume_mesh",known&&volume.equals(resolved));
  }
  private String mappings(Scene saved,FvRepresentation volume) {
    StringBuilder out=new StringBuilder("schema=1; saved-scene="+saved.getPresentationName()+"\n");
    for(String name:new String[]{"X Plane","Y Plane","Z Plane","X Vorticity"}) {
      Displayer display=saved.getDisplayerManager().getDisplayer(name);
      if(!(display instanceof ScalarDisplayer))throw new IllegalStateException("Expected saved scalar displayer "+name);
      ScalarDisplayer scalar=(ScalarDisplayer)display;FieldFunction field=scalar.getScalarDisplayQuantity().getFieldFunction();
      out.append("displayer=").append(name).append("; field=").append(field.getPresentationName()).append("; function=").append(field.getFunctionName()).append("; class=").append(field.getClass().getName()).append("; dimensions=").append(field.getDimensions()).append("; units=").append(scalar.getScalarDisplayQuantity().getUnits().getSuffix()).append('\n');
      Representation representation=scalar.getRepresentation();
      out.append("saved.representation=").append(representation==null?"null":representation.getPresentationName()+" ["+representation.getClass().getName()+"]").append('\n');
      out.append("representation_resolution=").append(json(representationProof(representation,volume))).append('\n');
      out.append("saved.range=").append(scalar.getScalarDisplayQuantity().getRangeMin()).append(",").append(scalar.getScalarDisplayQuantity().getRangeMax()).append('\n');
      if(field instanceof VectorComponentFieldFunction component){
        FieldFunction root=component.getRootFunction();
        out.append("component.parent.presentation=").append(root.getPresentationName()).append("; component.parent.function=").append(root.getFunctionName()).append("; component.parent.class=").append(root.getClass().getName()).append("; component.journal=").append(component.asJournal()).append('\n');
      }
      for(NamedObject input:scalar.getInputParts().getObjects()) {
        out.append("input=").append(input.getPresentationName()).append(" [").append(input.getClass().getName()).append("]\n");
        if(input instanceof PlaneSection p) {
          out.append("plane.frame=").append(frame(p.getCoordinateSystem())).append("; origin=").append(p.getOrigin()).append("; orientation=").append(p.getOrientation()).append('\n');
          for(NamedObject region:p.getInputParts().getObjects())out.append("plane.input=").append(region.getPresentationName()).append(" [").append(region.getClass().getName()).append("]\n");
          try {out.append("origin.definition=").append(p.getOriginCoordinate().getDefinition()).append("; origin.SI=").append(p.getOriginCoordinate().getSIValue()).append("; origin.units=").append(p.getOriginCoordinate().getUnits0().getSuffix()).append(",").append(p.getOriginCoordinate().getUnits1().getSuffix()).append(",").append(p.getOriginCoordinate().getUnits2().getSuffix()).append("; normal.definition=").append(p.getOrientationCoordinate().getDefinition()).append("; normal.SI=").append(p.getOrientationCoordinate().getSIValue()).append('\n');}
          catch(Exception error){out.append("plane.coordinate_details=UNAVAILABLE\n");}
        }
      }
    }
    return out.toString();
  }
  // Read-only inspection of coefficient reference quantities exposed by this installed build.
  // Missing/inaccessible getters are explicit; no reference value is created or changed.
  private void references(Object obj,String prefix,int depth,StringBuilder out,Set<Object> seen) {
    if(obj==null||depth>3||seen.contains(obj))return; seen.add(obj);
    Method[] methods=obj.getClass().getMethods();Arrays.sort(methods,Comparator.comparing(Method::getName));
    for(Method m:methods) {
      String n=m.getName();
      if(m.getParameterCount()!=0||!n.startsWith("get")||
        !Arrays.asList("getDefinition","getDimensions","getSIValue","getRawValue","getUnits").contains(n))continue;
      try {
        Object v=m.invoke(obj);String label=prefix+"."+n;
        if(v==null||v instanceof Number||v instanceof String||v instanceof Boolean||v.getClass().isEnum())out.append(label).append("=").append(v).append('\n');
        else if(n.equals("getDimensions")||n.equals("getUnits"))out.append(label).append("=").append(v.toString()).append('\n');
        else {out.append(label).append(".class=").append(v.getClass().getName()).append('\n');references(v,label,depth+1,out,seen);}
      } catch(Exception e) {out.append(prefix).append('.').append(n).append("=UNAVAILABLE\n");}
    }
  }
  // STAR stores derived dimensions (Velocity, Pressure) in their own exponent slots,
  // so a base-unit Builder Dimensions never equals them. Compare the units' reduced
  // fundamental exponents, then require the field to carry the units' dimensions.
  private static void siUnits(String quantity,FieldFunction field,Units units,String name,Dimensions base) {
    int[] expected=base.getDimensions().toIntArray(),actual=units.getFundamental().toIntArray();
    if(!units.getPresentationName().equals(name))throw new IllegalStateException(quantity+" units must be "+name+"; found "+units.getPresentationName());
    if(!Arrays.equals(actual,expected))throw new IllegalStateException(quantity+" units fundamental exponents must be "+Arrays.toString(expected)+"; found "+Arrays.toString(actual));
    if(units.getConversion()!=1)throw new IllegalStateException(quantity+" units conversion must be 1; found "+units.getConversion());
    if(units.getOffset()!=0)throw new IllegalStateException(quantity+" units offset must be 0; found "+units.getOffset());
    if(!field.getDimensions().equals(units.getDimensions()))throw new IllegalStateException(quantity+" field dimensions "+field.getDimensions()+" differ from "+name+" dimensions "+units.getDimensions());
  }
  private static FieldFunction velocityMagnitude(Simulation sim,Units units) {
    FieldFunction root=sim.getFieldFunctionManager().getFunction("Velocity"),field=root.getMagnitudeFunction();
    if(!(root instanceof PrimitiveFieldFunction))throw new IllegalStateException("Velocity root must be a PrimitiveFieldFunction; found "+root.getClass().getName());
    if(!root.getFunctionName().equals("Velocity"))throw new IllegalStateException("Velocity root function must be Velocity; found "+root.getFunctionName());
    if(!(field instanceof VectorMagnitudeFieldFunction magnitude))throw new IllegalStateException("Velocity magnitude must be a VectorMagnitudeFieldFunction; found "+field.getClass().getName());
    if(!magnitude.getRootFunction().equals(root))throw new IllegalStateException("Velocity magnitude root must be Velocity; found "+magnitude.getRootFunction().getFunctionName());
    siUnits("Velocity magnitude",field,units,"m/s",Dimensions.Builder().length(1).time(-1).build());
    return field;
  }
  // The stills' freestream: the sim's own Air_Speed global, read in SI. Never guessed.
  private static double[] airSpeedSi(Simulation sim,Units speedUnits) {
    GlobalParameterManager globals=sim.get(GlobalParameterManager.class);
    if(!globals.has("Air_Speed"))throw new IllegalStateException("Global parameter Air_Speed is missing; the stills need the freestream speed");
    NamedObject air=globals.getObject("Air_Speed");
    if(!(air instanceof VectorGlobalParameter vector))throw new IllegalStateException("Air_Speed must be a VectorGlobalParameter; found "+air.getClass().getName());
    Dimensions dimensions=vector.getDimensions();
    if(!dimensions.equals(Dimensions.Builder().velocity(1).build())&&!dimensions.equals(speedUnits.getDimensions()))throw new IllegalStateException("Air_Speed must be a velocity; found dimensions "+dimensions);
    DoubleVector si=vector.getQuantity().getSIVector();
    if(si==null)throw new IllegalStateException("Air_Speed SI value is unavailable");
    return si.toDoubleArray();
  }
  // Same name and exactly our RGB stops and opacity: a leftover of an earlier run, safe to replace.
  private static boolean sameVelocityMap(LookupTable table,double[] colours,double[] alpha) {
    ColorMap map=table.getColorMap();
    return table instanceof UserLookupTable&&map!=null&&map.getColorSpace()==LookupTable.RGB&&near(map.getColorValues().toDoubleArray(),colours)&&near(map.getAlphaValues().toDoubleArray(),alpha);
  }
  // Places.getUserDirectory() is what BaseSettings saves under; when the client exposes it, it must be the proven directory.
  private static String placesUserDirectory(Path clientSettings) throws Exception {
    Class<?> places;
    try {places=Class.forName("org.openide.modules.Places",true,ExportResultSweep4K.class.getClassLoader());}
    catch(ClassNotFoundException|LinkageError error){return "unavailable to the macro class loader; netbeans.user verified";}
    Object directory=places.getMethod("getUserDirectory").invoke(null);
    if(directory==null)throw new IllegalStateException("Places.getUserDirectory() is null; STAR settings location unknown");
    Path real=((java.io.File)directory).toPath().toRealPath();
    if(!real.equals(clientSettings))throw new IllegalStateException("Places.getUserDirectory() "+real+" differs from netbeans.user "+clientSettings);
    return real.toString();
  }
  // Detach the velocity legend, then delete the custom table; true once no table of that name remains.
  private static boolean dropVelocityMap(LookupTableManager luts,String name,UserLookupTable table,Legend legend,LookupTable fallback) {
    if(table!=null&&legend!=null&&table.equals(legend.getLookupTable()))legend.setLookupTable(fallback);
    if(table!=null&&luts.getLookupTables().contains(table))luts.remove(table);
    return !luts.has(name)&&(table==null||!luts.getLookupTables().contains(table));
  }
  // Saved UC27 sims repeat one "Surface Pressure" displayer in several scenes.
  // Prefer the streamline scene; otherwise accept only equivalent candidates.
  private static final String STREAMLINE_PRESSURE_SCENE="Streamline_and_Surface_Pressure";
  private static String describe(ScalarDisplayer s) {
    ScalarDisplayQuantity q=s.getScalarDisplayQuantity();
    return s.getScene().getPresentationName()+"/"+s.getPresentationName()+" units="+q.getUnits().getPresentationName()+" range="+q.getRangeMin()+","+q.getRangeMax()+" colourmap="+s.getLegend().getLookupTable().getPresentationName()+" reverse="+s.getLegend().getLutReverse()+" fill="+s.getFillModeEnum();
  }
  private static boolean equivalent(ScalarDisplayer a,ScalarDisplayer b) {
    ScalarDisplayQuantity p=a.getScalarDisplayQuantity(),q=b.getScalarDisplayQuantity();
    return p.getFieldFunction().equals(q.getFieldFunction())&&new HashSet<>(a.getInputParts().getObjects()).equals(new HashSet<>(b.getInputParts().getObjects()))&&
      p.getUnits().equals(q.getUnits())&&p.getRangeMin()==q.getRangeMin()&&p.getRangeMax()==q.getRangeMax()&&
      a.getLegend().getLookupTable().equals(b.getLegend().getLookupTable())&&a.getLegend().getLutReverse()==b.getLegend().getLutReverse()&&a.getFillModeEnum()==b.getFillModeEnum();
  }
  private static ScalarDisplayer surfacePressure(List<ScalarDisplayer> candidates) {
    List<String> listed=new ArrayList<>();for(ScalarDisplayer c:candidates)listed.add(describe(c));
    if(candidates.isEmpty())throw new IllegalStateException("No saved Pressure scalar showing all the canonical car boundaries and only car surfaces; saved-scene-metadata.txt lists, per displayer, the car boundaries it lacks and its inputs outside the car");
    List<ScalarDisplayer> preferred=new ArrayList<>();
    for(ScalarDisplayer c:candidates)if(c.getScene().getPresentationName().equals(STREAMLINE_PRESSURE_SCENE))preferred.add(c);
    if(preferred.size()==1)return preferred.get(0);
    if(preferred.size()>1)throw new IllegalStateException("Several Pressure scalars in "+STREAMLINE_PRESSURE_SCENE+": "+listed);
    for(ScalarDisplayer c:candidates)if(!equivalent(candidates.get(0),c))throw new IllegalStateException("No "+STREAMLINE_PRESSURE_SCENE+" scene and saved Pressure scalars differ: "+listed);
    return candidates.get(0);
  }
  // Surface Pressure Coefficient (the team's post-processing setup, 2026-11-22). The preferred surface displayer is the one named
  // SURFACE_PRESSURE_DISPLAYER in STREAMLINE_PRESSURE_SCENE. When it shows the built-in Pressure the Pa rules above apply
  // unchanged. When it shows the built-in Pressure Coefficient (function PressureCoefficient, never the Total Pressure
  // Coefficient subclass or a user function), every car-surface pressure still colours the car by that coefficient over the
  // fixed SURFACE_CP_MIN..SURFACE_CP_MAX, whatever range or automatic range it was saved with, with a dimensionless legend.
  // A preferred displayer showing anything else fails: another scene's displayer is never used in its place.
  private static final String SURFACE_PRESSURE_DISPLAYER="Surface Pressure",CP_FUNCTION="PressureCoefficient";
  static final double SURFACE_CP_MIN=-2,SURFACE_CP_MAX=2;
  static final int SURFACE_CP_LABELS=5;
  static final String SURFACE_CP_FORMAT="%.0f";
  // STAR-free decision: "none" (no preferred displayer) and "pressure" keep the Pa rules, "coefficient" selects it, else fail.
  static String preferredSurface(int named,boolean scalar,boolean pressure,boolean coefficient,boolean carInputs,String described){
    if(named==0)return "none";
    if(named>1)throw new IllegalStateException(named+" displayers named "+SURFACE_PRESSURE_DISPLAYER+" in "+STREAMLINE_PRESSURE_SCENE+"; refusing to guess which colours the car");
    if(scalar&&pressure)return "pressure";
    if(scalar&&coefficient){
      if(!carInputs)throw new IllegalStateException("Saved "+described+" shows the built-in Pressure Coefficient but not exactly the car surfaces; refusing to fall back to another scene's displayer");
      return "coefficient";
    }
    throw new IllegalStateException("Saved "+described+" shows neither the built-in Pressure nor the built-in Pressure Coefficient; refusing to fall back to another scene's displayer");
  }
  // STAR titles a legend "<field> (<units>)"; dimensionless units have a blank name, so the title is the field alone.
  static String legendTitle(String field,String units){return units==null||units.isBlank()?field:field+" ("+units+")";}
  private static FieldFunction builtInCoefficient(Simulation sim){
    FieldFunction field;
    try {field=sim.getFieldFunctionManager().getFunction(CP_FUNCTION);} catch(RuntimeException missing){return null;}
    return field!=null&&field.getClass()==star.flow.PressureCoefficientFunction.class&&CP_FUNCTION.equals(field.getFunctionName())?field:null;
  }
  // The preferred saved surface displayer when it shows the built-in Pressure Coefficient; null keeps the Pa rules.
  private static ScalarDisplayer surfaceCoefficient(Simulation sim,Set<NamedObject> carSet,List<NamedObject> car){
    List<DisplayerBase> named=new ArrayList<>();
    for(Scene scene:sim.getSceneManager().getScenes())if(scene.getPresentationName().equals(STREAMLINE_PRESSURE_SCENE))
      for(DisplayerBase d:scene.getDisplayerManager().getObjects())if(d.getPresentationName().equals(SURFACE_PRESSURE_DISPLAYER))named.add(d);
    ScalarDisplayer scalar=named.size()==1&&named.get(0) instanceof ScalarDisplayer s?s:null;
    FieldFunction field=scalar==null?null:scalar.getScalarDisplayQuantity().getFieldFunction(),coefficient=builtInCoefficient(sim);
    Set<NamedObject> inputs=scalar==null?Set.of():new HashSet<>(scalar.getInputParts().getObjects());
    String described=STREAMLINE_PRESSURE_SCENE+"/"+SURFACE_PRESSURE_DISPLAYER+(named.size()!=1?"":" ["+named.get(0).getClass().getSimpleName()+"] field="+
      (field==null?"null":field.getPresentationName()+" (function "+field.getFunctionName()+", "+field.getClass().getName()+")")+" "+json(carInputDiagnostics(inputs,carSet,car)));
    String kind=preferredSurface(named.size(),scalar!=null,field!=null&&field.equals(sim.getFieldFunctionManager().getFunction("Pressure")),
      field!=null&&field.equals(coefficient),scalar!=null&&savedCarInputs(inputs,carSet,car),described);
    return kind.equals("coefficient")?scalar:null;
  }
  // The coefficient's field and units are dimensionless, with no unit scale or offset.
  private static void dimensionless(String quantity,FieldFunction field,Units units){
    if(units==null||!field.getDimensions().isDimensionless()||!units.getDimensions().isDimensionless()||units.getConversion()!=1||units.getOffset()!=0)
      throw new IllegalStateException(quantity+" must be dimensionless with unit conversion 1 and offset 0; found field "+field.getDimensions()+", units "+(units==null?"null":q(units.getPresentationName())+" "+units.getDimensions()+" conversion "+units.getConversion()+" offset "+units.getOffset()));
  }
  private static Map<String,Object> coefficientRecord(Displayer saved,DisplayQuantity quantity,String title){
    return map("surface_field","built-in Pressure Coefficient","saved_range",Arrays.asList(finiteOrText(savedMin(saved)),finiteOrText(savedMax(saved))),"saved_auto_range",String.valueOf(quantity.getAutoRangeEnum()),
      "range_rule","fixed "+SURFACE_CP_MIN+" to "+SURFACE_CP_MAX+" Pressure Coefficient whatever the saved range or automatic range","legend_labels",SURFACE_CP_LABELS,"legend_label_format",SURFACE_CP_FORMAT,"legend_title",title);
  }
  // End surface Pressure Coefficient helpers
  // Bottom stills (#216), wall shear stress: a saved displayer of the solver's built-in Wall Shear Stress vector (internal
  // function name WallShearStress): a scalar of its magnitude, or a vector displayer of it however coloured (the UC27
  // "Wall Shear Stress" scene is one). It gives the colour map and LIC settings only; the colours are always the Skin
  // Friction Coefficient (WSS_CF_*). Prefer the saved scene of that name; otherwise accept only equivalent candidates.
  // None is a clear failure after the scene inventory is written.
  private static final String BOTTOM_WALL_SHEAR_SCENE="Wall Shear Stress",WALL_SHEAR_FUNCTION="WallShearStress";
  private static FieldFunction vectorRoot(FieldFunction field){
    if(field instanceof VectorMagnitudeFieldFunction magnitude)return magnitude.getRootFunction();
    if(field instanceof VectorComponentFieldFunction component)return component.getRootFunction();
    return field;
  }
  // The built-in vector, looked up by its internal function name; never a user field function; null when absent. A field
  // matches only as that same STAR object (equals, as in the Velocity check), or as a magnitude whose root it is; never by
  // presentation name, so a user field that merely calls itself "Wall Shear Stress" (say, one derived from pressure, also
  // in Pa) is not a candidate.
  private static FieldFunction builtInWallShear(Simulation sim){
    FieldFunction root;
    try {root=sim.getFieldFunctionManager().getFunction(WALL_SHEAR_FUNCTION);} catch(RuntimeException missing){return null;}
    if(root==null||root instanceof UserFieldFunction||!WALL_SHEAR_FUNCTION.equals(root.getFunctionName()))return null;
    try {return root.getMagnitudeFunction() instanceof VectorMagnitudeFieldFunction magnitude&&root.equals(magnitude.getRootFunction())?root:null;}
    catch(RuntimeException notVector){return null;}
  }
  private static boolean wallShearMagnitude(FieldFunction field,FieldFunction builtIn){
    return builtIn!=null&&field instanceof VectorMagnitudeFieldFunction magnitude&&builtIn.equals(magnitude.getRootFunction());
  }
  // A saved scalar or vector displayer read as one surface colouring: its quantity, the field the still shows (a vector
  // source shows its vector's magnitude), the saved range (a vector source's magnitude range) and its legend.
  private static DisplayQuantity savedQuantity(Displayer d){
    if(d instanceof ScalarDisplayer scalar)return scalar.getScalarDisplayQuantity();
    if(d instanceof VectorDisplayer vector)return vector.getVectorDisplayQuantity();
    throw new IllegalStateException("Unsupported saved displayer "+d.getClass().getName());
  }
  private static FieldFunction surfaceField(Displayer d){FieldFunction field=savedQuantity(d).getFieldFunction();return d instanceof VectorDisplayer?field.getMagnitudeFunction():field;}
  // The saved colour-bar range in SI from the shared DisplayQuantity.getRange() (STAR 20.04 has it on scalar and vector
  // quantities alike; a vector's is its magnitude range). Unreadable reads as NaN, which the inventory keeps as text. It is
  // recorded only: no still colours by a saved range. Never read a vector's getMinMagnitude/getMaxMagnitude: in STAR
  // 20.04.007 the vector quantity's getMaxMagnitude() returns the minimum (it reads getMinimumValue()).
  private static double[] savedRange(Displayer d){
    double[] range;
    try {range=savedQuantity(d).getRange();} catch(RuntimeException unreadable){range=null;}
    return range!=null&&range.length==2?range.clone():new double[]{Double.NaN,Double.NaN};
  }
  private static double savedMin(Displayer d){return savedRange(d)[0];}
  private static double savedMax(Displayer d){return savedRange(d)[1];}
  private static Legend savedLegend(Displayer d){return d instanceof VectorDisplayer vector?vector.getLegend():((ScalarDisplayer)d).getLegend();}
  // A scalar counts only when it shows the built-in vector's magnitude; a vector displayer when it shows the built-in vector
  // itself, whatever it is coloured by (its own magnitude, or a scalar such as the Skin Friction Coefficient): the still
  // takes only its colour map and LIC settings and always colours by the Skin Friction Coefficient (see WSS_CF_*).
  private static boolean wallShearSource(Displayer d,FieldFunction builtIn){
    if(builtIn==null)return false;
    if(d instanceof ScalarDisplayer scalar)return wallShearMagnitude(scalar.getScalarDisplayQuantity().getFieldFunction(),builtIn);
    return d instanceof VectorDisplayer vector&&builtIn.equals(vector.getVectorDisplayQuantity().getFieldFunction());
  }
  private static String describeSurface(Displayer d){
    DisplayQuantity quantity=savedQuantity(d);Legend legend=savedLegend(d);
    return d.getScene().getPresentationName()+"/"+d.getPresentationName()+" ["+d.getClass().getSimpleName()+"] units="+(quantity.getUnits()==null?"null":quantity.getUnits().getPresentationName())+
      " range="+savedMin(d)+","+savedMax(d)+" auto="+quantity.getAutoRangeEnum()+" colourmap="+legend.getLookupTable().getPresentationName()+" reverse="+legend.getLutReverse()+describeLic(d);
  }
  // What the wall shear still copies from a saved vector displayer besides its colouring (#227): its display mode and,
  // when that is LIC, every LICSettings value STAR stores (javap, STAR 20.04.007: Intensity, NoiseFrequency, LineLength
  // and the deprecated AppendData; the other getters return constants).
  private static String describeLic(Displayer d){
    if(!(d instanceof VectorDisplayer vector))return "";
    if(vector.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)return " display="+vector.getDisplayModeEnum();
    LICSettings lic=vector.getLICSettings();
    return " display="+vector.getDisplayModeEnum()+" lic intensity="+lic.getIntensity()+" noise="+lic.getNoiseFrequency()+" length="+lic.getLineLength()+" append="+lic.getAppendData();
  }
  private static boolean equivalentLic(Displayer a,Displayer b){
    if(!(a instanceof VectorDisplayer x)||!(b instanceof VectorDisplayer y))return true;
    if(x.getDisplayModeEnum()!=y.getDisplayModeEnum())return false;
    if(x.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)return true;
    LICSettings p=x.getLICSettings(),q=y.getLICSettings();
    return Double.compare(p.getIntensity(),q.getIntensity())==0&&Double.compare(p.getNoiseFrequency(),q.getNoiseFrequency())==0&&
      Double.compare(p.getLineLength(),q.getLineLength())==0&&p.getAppendData()==q.getAppendData();
  }
  // What the wall shear still copies from its saved source: the colour map, its reversal and the LIC settings. Two candidates
  // that agree on these draw the same still, whatever else differs (field, range, units, colouring are never copied).
  private static boolean sameWallShearLook(Displayer a,Displayer b){
    return savedLegend(a).getLookupTable().equals(savedLegend(b).getLookupTable())&&savedLegend(a).getLutReverse()==savedLegend(b).getLutReverse()&&equivalentLic(a,b);
  }
  // The source the still selected before it was coloured by the Skin Friction Coefficient: a scalar of the magnitude, or a
  // vector displayer coloured by its own magnitude. It breaks ties, so a scene that keeps that displayer beside a Cf-coloured
  // copy still renders from the same source as before.
  private static boolean magnitudeColoured(Displayer d){
    return d instanceof ScalarDisplayer||d instanceof VectorDisplayer vector&&vector.getVectorColorModeEnum()==VectorColorMode.VECTOR;
  }
  private static Displayer savedWallShear(List<Displayer> candidates,FieldFunction builtIn) {
    List<String> listed=new ArrayList<>();for(Displayer c:candidates)listed.add(describeSurface(c));
    if(builtIn==null)throw new IllegalStateException("The sim has no built-in "+WALL_SHEAR_FUNCTION+" vector field function; a field only named Wall Shear Stress is not accepted. saved-scene-metadata.txt lists every saved scene and displayer");
    if(candidates.isEmpty())throw new IllegalStateException("No saved Wall Shear Stress displayer (a scalar, or a vector coloured by its magnitude) shows all the canonical car boundaries; saved-scene-metadata.txt lists every saved scene and displayer, with the car boundaries each lacks");
    List<Displayer> preferred=new ArrayList<>();
    for(Displayer c:candidates)if(c.getScene().getPresentationName().equals(BOTTOM_WALL_SHEAR_SCENE))preferred.add(c);
    List<Displayer> pool=preferred.isEmpty()?candidates:preferred,earlier=new ArrayList<>();
    for(Displayer c:pool)if(magnitudeColoured(c))earlier.add(c);
    List<Displayer> chosen=earlier.isEmpty()?pool:earlier;
    if(chosen.size()==1)return chosen.get(0);
    for(Displayer c:chosen)if(!sameWallShearLook(chosen.get(0),c))throw new IllegalStateException(preferred.isEmpty()?
      "No "+BOTTOM_WALL_SHEAR_SCENE+" scene and saved Wall Shear Stress displayers differ: "+listed:"Several Wall Shear Stress displayers in "+BOTTOM_WALL_SHEAR_SCENE+" differ: "+listed);
    return chosen.get(0);
  }
  // Wall shear LIC (#227): the bottom still draws the built-in vector as Line Integral Convolution streaks blended with
  // its Skin Friction Coefficient colouring. STAR 20.04.007 LICSettings (javap) stores three visual settings, each bounded [0, 1]
  // (StarBeanBounded): Intensity (UI "Color Transparency": 0 surface colour only, from .5 the colour starts to fade,
  // 1 grey LIC only), NoiseFrequency (UI "Line Thickness") and LineLength (UI "Line Length"). It also stores the
  // deprecated AppendData flag, which is recorded but never set. Enhanced, NumberOfSteps, StepSize and UseFloatTexture
  // are constant client stubs, so they are neither set nor recorded. A saved LIC displayer's three visual settings are
  // copied, except that a saved intensity above WSS_LIC_INTENSITY_MAX is capped there so the surface colour the legend
  // describes does not fade; render-config records the saved and the applied intensity. Otherwise LIC is set explicitly
  // with WSS_LIC_INTENSITY and STAR's own noise frequency and line length. Intensity must stay strictly between 0 (no
  // streaks) and 1 (no colour, so the legend would mean nothing); noise frequency and line length must lie in [0, 1].
  private static final double WSS_LIC_INTENSITY=.5,WSS_LIC_INTENSITY_MAX=.5;
  private static void checkLic(String which,double intensity,double noise,double length){
    if(!(intensity>0&&intensity<1))throw new IllegalStateException(which+" wall shear LIC intensity must be strictly between 0 (no streaks) and 1 (no magnitude colour); found "+intensity);
    if(!(noise>=0&&noise<=1)||!(length>=0&&length<=1))throw new IllegalStateException(which+" wall shear LIC noise frequency and line length must lie within STAR's [0, 1] bounds; found "+noise+","+length);
  }
  private static Map<String,Object> wallShearLic(Displayer original,LICSettings settings){
    String source;Object savedIntensity=null,savedAppend=null;boolean capped=false;
    if(original instanceof VectorDisplayer saved&&saved.getDisplayModeEnum()==VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC){
      LICSettings from=saved.getLICSettings();double stored=from.getIntensity(),noise=from.getNoiseFrequency(),length=from.getLineLength();
      checkLic("Saved",stored,noise,length);
      capped=stored>WSS_LIC_INTENSITY_MAX;double intensity=capped?WSS_LIC_INTENSITY_MAX:stored;
      settings.setIntensity(intensity);settings.setNoiseFrequency(noise);settings.setLineLength(length);
      if(Double.compare(settings.getIntensity(),intensity)!=0||Double.compare(settings.getNoiseFrequency(),noise)!=0||Double.compare(settings.getLineLength(),length)!=0)throw new IllegalStateException("Wall shear LIC settings did not copy from the saved displayer");
      source="saved";savedIntensity=stored;savedAppend=from.getAppendData();
    } else {
      settings.setIntensity(WSS_LIC_INTENSITY);
      if(settings.getIntensity()!=WSS_LIC_INTENSITY)throw new IllegalStateException("Wall shear LIC intensity did not take: "+settings.getIntensity());
      source="explicit";
    }
    double intensity=settings.getIntensity(),noise=settings.getNoiseFrequency(),length=settings.getLineLength();
    checkLic("Applied",intensity,noise,length);
    if(intensity>WSS_LIC_INTENSITY_MAX)throw new IllegalStateException("Applied wall shear LIC intensity "+intensity+" is above "+WSS_LIC_INTENSITY_MAX+", where the surface colour starts to fade");
    String rule=source.equals("explicit")?"LIC set explicitly; intensity "+WSS_LIC_INTENSITY+", STAR's own noise frequency and line length":
      capped?"copied from the saved LIC displayer, except its intensity "+savedIntensity+", capped to "+WSS_LIC_INTENSITY_MAX+" so the surface colour does not fade":"copied from the saved LIC displayer";
    return map("wss_display_mode",VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC.name(),"wss_display_mode_source",source,
      "wss_lic",map("intensity",intensity,"saved_intensity",savedIntensity,"intensity_capped",capped,"intensity_max",WSS_LIC_INTENSITY_MAX,
        "noise_frequency",noise,"line_length",length,"append_data",settings.getAppendData(),"saved_append_data",savedAppend,
        "set",source.equals("saved")?List.of("intensity","noise_frequency","line_length"):List.of("intensity"),"rule",rule));
  }
  // After the print (#227): STAR 20.04 has no effective vector display mode (VectorDisplayer has only its DisplayMode
  // property; no EffectiveDisplayMode tag, javap), so this re-read returns the property setDisplayMode wrote. It guards
  // against the server reverting that property while drawing; it does not prove streaks were drawn. Only the preview
  // image shows that. Anything but LIC fails.
  private static String licAfterPrint(VectorDisplayMode mode){
    if(mode!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw new IllegalStateException("Wall shear still display mode after the print is "+mode+", not Line Integral Convolution (#227)");
    return mode.name();
  }
  // End wall shear LIC helpers
  // Skin friction coefficient (the team, 2026-11-27): every wall shear still (full car and rear wing, one code path) draws the
  // built-in Wall Shear Stress vector as LIC streaks coloured by the built-in Skin Friction Coefficient, Cf = |tau_w| /
  // (0.5 rho U^2), over the fixed WSS_CF_MIN..WSS_CF_MAX whatever the saved scene shows, so stills at different speeds
  // compare. The references are set on the private copy (never saved): U = |Air_Speed| in SI, and rho = the density the
  // solver used on the car surfaces (one value for a constant-density material, else its area average), never the saved
  // Pressure Coefficient reference, which older sims leave at 1.0. A saved Pressure Coefficient reference density more
  // than WSS_CF_DENSITY_TOLERANCE away from rho is recorded with a warning. The vector's own range is not shown (the
  // colours are Cf); it is fixed at WSS_VECTOR_RANGE (the UC27 scenes' 0 to 2 Pa) so it never depends on the saved scene.
  static final double WSS_CF_MIN=0,WSS_CF_MAX=.015,WSS_CF_DENSITY_TOLERANCE=.005;
  static final int WSS_CF_LABELS=4;
  static final String WSS_CF_FORMAT="%-6.3g",WSS_CF_FUNCTION="SkinFrictionCoefficient",WSS_CF_TITLE="Skin Friction Coefficient";
  private static final double[] WSS_VECTOR_RANGE={0,2};
  // STAR-free: the reference speed, |Air_Speed| from its SI components; anything but a finite, positive speed fails.
  static double skinFrictionSpeed(double[] airSpeedSi){
    if(airSpeedSi==null||airSpeedSi.length!=3)throw new IllegalStateException("Skin friction coefficient needs Air_Speed as a 3-component vector; found "+Arrays.toString(airSpeedSi));
    for(double v:airSpeedSi)if(!Double.isFinite(v))throw new IllegalStateException("Skin friction coefficient needs a finite Air_Speed; found "+Arrays.toString(airSpeedSi)+" m/s");
    double speed=Math.sqrt(dot(airSpeedSi,airSpeedSi));
    if(!(speed>0)||!Double.isFinite(speed))throw new IllegalStateException("Skin friction coefficient needs a positive |Air_Speed|; found "+speed+" m/s");
    return speed;
  }
  // STAR-free: a report value in SI. STAR returns a report in the report's own units (a sim with imperial preferred units
  // reports Density in lb/ft^3), so every value is converted with those units before use.
  static double reportSi(String what,double value,Units units){
    if(units==null)throw new IllegalStateException(what+" report has no units");
    double si=units.convertInput(value);
    if(!Double.isFinite(si))throw new IllegalStateException(what+" report is not finite: "+value+" "+units.getPresentationName());
    return si;
  }
  // STAR-free: the reference density and its source. material is the constant-density material's own value (SI), or NaN
  // when the material is not constant-density; min, max and average are Density on the car surfaces in SI. A constant
  // material must agree with what the car surfaces report; otherwise the area average is used.
  static Object[] skinFrictionDensity(double material,double min,double max,double average){
    if(!(min>0)||!(max>=min)||!(average>0)||!Double.isFinite(max)||!Double.isFinite(average))throw new IllegalStateException("Density on the car surfaces must be finite and positive; found min "+min+", max "+max+", area average "+average+" kg/m^3");
    if(Double.isFinite(material)){
      if(!(material>0)||Math.abs(min-material)>1e-9*material||Math.abs(max-material)>1e-9*material)throw new IllegalStateException("Constant-density material "+material+" kg/m^3 disagrees with Density on the car surfaces ("+min+" to "+max+" kg/m^3)");
      return new Object[]{material,"constant-density material value (Density on the car surfaces agrees: "+min+" to "+max+" kg/m^3)"};
    }
    if(max-min<=1e-9*max)return new Object[]{min,"Density on the car surfaces is one value (material not read as constant-density)"};
    return new Object[]{average,"density not constant: area average of Density on the car surfaces ("+min+" to "+max+" kg/m^3)"};
  }
  // STAR-free: the warning for a saved Pressure Coefficient reference density off the fluid density by more than the tolerance.
  static String skinFrictionDensityWarning(double savedCp,double rho){
    if(Double.isFinite(savedCp)&&Math.abs(savedCp-rho)<=WSS_CF_DENSITY_TOLERANCE*rho)return null;
    return "saved Pressure Coefficient reference density "+savedCp+" kg/m^3 differs from the fluid density "+rho+" kg/m^3 by more than "+(WSS_CF_DENSITY_TOLERANCE*100)+"%; the skin friction coefficient uses the fluid density";
  }
  // End skin friction STAR-free helpers
  // A Density report over the car in SI: its units are set to kg/m^3 before it is evaluated, and the value is still converted
  // with the units it reports in.
  private static double carReport(Simulation sim,FvRepresentation volume,Class<? extends star.base.report.Report> type,FieldFunction field,List<NamedObject> car){
    star.base.report.Report report=sim.getReportManager().createReport(type);
    if(report instanceof star.base.report.MinReport r){r.setFieldFunction(field);r.getParts().setObjects(car);r.setRepresentation(volume);}
    else if(report instanceof star.base.report.MaxReport r){r.setFieldFunction(field);r.getParts().setObjects(car);r.setRepresentation(volume);}
    else if(report instanceof star.base.report.AreaAverageReport r){r.setFieldFunction(field);r.getParts().setObjects(car);r.setRepresentation(volume);}
    else throw new IllegalStateException("Unexpected report "+type);
    Units kgm3=(Units)sim.getUnitsManager().getObject("kg/m^3");
    report.setUnits(kgm3);
    if(!kgm3.equals(report.getUnits()))throw new IllegalStateException("Density report units did not take kg/m^3: "+report.getUnits());
    return reportSi("Density",report.getReportMonitorValue(),report.getUnits());
  }
  // The constant density of the car region's single-component gas, read from the material itself (SI); NaN when the
  // material is anything else (an ideal gas, a mixture) or cannot be read, so the Density reports decide.
  private static double materialDensity(Region carRegion){
    try{
      star.material.SingleComponentGasModel gas=carRegion.getPhysicsContinuum().getModelManager().hasModel(star.material.SingleComponentGasModel.class);
      if(gas==null)return Double.NaN;
      star.material.MaterialPropertyMethod method=gas.getMaterial().getMaterialProperties().getMaterialProperty(star.flow.ConstantDensityProperty.class).getMethod();
      return method instanceof star.material.ConstantMaterialPropertyMethod constant?constant.getQuantity().getSIValue():Double.NaN;
    }catch(RuntimeException unreadable){return Double.NaN;}
  }
  // Sets the built-in Skin Friction Coefficient's references on the private copy and returns what render-config records.
  private static Map<String,Object> skinFrictionReferences(Simulation sim,FvRepresentation volume,Region carRegion,List<NamedObject> car,star.flow.SkinFrictionCoefficientFunction cf){
    double[] air;
    try {air=airSpeedSi(sim,(Units)sim.getUnitsManager().getObject("m/s"));}
    catch(RuntimeException missing){throw new IllegalStateException("Skin friction coefficient needs the global parameter Air_Speed: "+missing.getMessage(),missing);}
    double speed=skinFrictionSpeed(air);
    FieldFunction density=sim.getFieldFunctionManager().getFunction("Density");
    double material=materialDensity(carRegion);
    Object[] fluid=skinFrictionDensity(material,carReport(sim,volume,star.base.report.MinReport.class,density,car),carReport(sim,volume,star.base.report.MaxReport.class,density,car),carReport(sim,volume,star.base.report.AreaAverageReport.class,density,car));
    double rho=(Double)fluid[0];
    String savedDensity=cf.getReferenceDensity().getDefinition(),savedVelocity=cf.getReferenceVelocity().getDefinition();
    cf.getReferenceDensity().setValueAndUnits(rho,(Units)sim.getUnitsManager().getObject("kg/m^3"));
    cf.getReferenceVelocity().setValueAndUnits(speed,(Units)sim.getUnitsManager().getObject("m/s"));
    double usedRho=cf.getReferenceDensity().getSIValue(),usedSpeed=cf.getReferenceVelocity().getSIValue();
    if(Math.abs(usedRho-rho)>1e-12*rho||Math.abs(usedSpeed-speed)>1e-12*speed)throw new IllegalStateException("Skin Friction Coefficient references did not take: density "+usedRho+", velocity "+usedSpeed);
    FieldFunction cp=builtInCoefficient(sim);
    double savedCp=cp==null?Double.NaN:((star.flow.PressureCoefficientFunction)cp).getReferenceDensity().getSIValue();
    String warning=cp==null?null:skinFrictionDensityWarning(savedCp,rho);
    return map("reference_velocity_m_s",usedSpeed,"reference_velocity_source","|Air_Speed| global parameter in SI, "+Arrays.toString(air)+" m/s",
      "reference_density_kg_m3",usedRho,"reference_density_source",fluid[1],"material_density_kg_m3",finiteOrText(material),"dynamic_pressure_pa",.5*usedRho*usedSpeed*usedSpeed,
      "saved_references",map("density",savedDensity,"velocity",savedVelocity),"saved_pressure_coefficient_reference_density_kg_m3",cp==null?null:finiteOrText(savedCp),
      "warnings",warning==null?List.of():List.of(warning));
  }
  // Read back after the print (wall shear): what the displayer actually coloured the image by, checked against the Cf
  // contract (field, dimensionless units, range, clip, legend labels, format and title) and the references set above. It goes
  // into the stills manifest beside the image's SHA-256, where the operator and the publisher check it against render-config.
  private Map<String,Object> drawnSkinFriction(VectorDisplayer lic,star.flow.SkinFrictionCoefficientFunction cf,Map<String,Object> friction){
    ColoringScalarDisplayQuantity colour=lic.getColoringScalar();Legend legend=lic.getLegend();FieldFunction field=colour.getFieldFunction();
    double[] range=colour.getRange();
    dimensionless("Drawn skin friction coefficient",field,colour.getUnits());
    Map<String,Object> drawn=map("quantity","skin friction coefficient","colour_mode",lic.getVectorColorModeEnum().name(),"field",named(field),"field_function",field.getFunctionName(),
      "units","dimensionless","range",range==null?null:Arrays.asList(range[0],range[1]),"auto_range",String.valueOf(colour.getAutoRangeEnum()),"clip",String.valueOf(colour.getClipEnum()),
      "legend",map("labels",legend.getNumberOfLabels(),"label_format",legend.getLabelFormat(),"title",field.getPresentationName()),
      "reference_density_kg_m3",cf.getReferenceDensity().getSIValue(),"reference_velocity_m_s",cf.getReferenceVelocity().getSIValue());
    if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR||!cf.equals(field)||range==null||range.length!=2||range[0]!=WSS_CF_MIN||range[1]!=WSS_CF_MAX||
       colour.getAutoRangeEnum()!=AutoRangeMode.NONE||colour.getClipEnum()!=ClipMode.NONE||legend.getNumberOfLabels()!=WSS_CF_LABELS||!WSS_CF_FORMAT.equals(legend.getLabelFormat())||
       !WSS_CF_TITLE.equals(field.getPresentationName())||cf.getReferenceDensity().getSIValue()!=(Double)friction.get("reference_density_kg_m3")||
       cf.getReferenceVelocity().getSIValue()!=(Double)friction.get("reference_velocity_m_s"))
      throw new IllegalStateException("The printed wall shear still is not the Skin Friction Coefficient the render config records: "+json(drawn));
    return drawn;
  }
  private static star.flow.SkinFrictionCoefficientFunction builtInSkinFriction(Simulation sim){
    FieldFunction field;
    try {field=sim.getFieldFunctionManager().getFunction(WSS_CF_FUNCTION);} catch(RuntimeException missing){field=null;}
    if(!(field instanceof star.flow.SkinFrictionCoefficientFunction cf)||field.getClass()!=star.flow.SkinFrictionCoefficientFunction.class||!WSS_CF_FUNCTION.equals(field.getFunctionName()))
      throw new IllegalStateException("The sim has no built-in "+WSS_CF_FUNCTION+" field function; the wall shear stills colour the car by it");
    return cf;
  }
  // Inventory values must never fail to serialise: non-finite saved numbers are kept as text.
  private static Object finiteOrText(double value){return Double.isFinite(value)?(Object)value:String.valueOf(value);}
  // Stills framing: fit the raw car bounds as projected onto each view's screen
  // axes (parallel scale = half the visible height) so the car fills the frame,
  // zooming out only if the padded box would leave the legend-clear frame; then
  // place the padded box so the free space lies downstream where the streamlines
  // trail. UC27 sims put the nose at +X and the wake trails toward -X (r3 minus-y
  // stills). The legend starts at x=.85. The stills box pads X symmetrically
  // (the sweep crop's +.50 ahead of the nose would leave whitespace there).
  private static final double[] STILLS_DOWNSTREAM={-1,0,0},STILLS_PAD_LOWER={.15,.15,.10},STILLS_PAD_UPPER={.15,.15,.20};
  private static final double STILLS_CAR_WIDTH_FILL=.58,STILLS_CAR_HEIGHT_FILL=.65,STILLS_LEFT=.04,STILLS_RIGHT=.82,STILLS_BOTTOM=.06,STILLS_TOP=.94;
  private static double dot(double[] a,double[] b){return a[0]*b[0]+a[1]*b[1]+a[2]*b[2];}
  private static double[] cross(double[] a,double[] b){return new double[]{a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]};}
  private static double[] unit(double[] a){double n=Math.sqrt(dot(a,a));if(!Double.isFinite(n)||n<1e-9)throw new IllegalStateException("Degenerate camera vector");return new double[]{a[0]/n,a[1]/n,a[2]/n};}
  private static Map<String,Object> stillsCamera(String view,double[] carLower,double[] carUpper,double[] lower,double[] upper,double[] direction,double[] up,double distance){
    double aspect=WIDTH/(double)HEIGHT;
    double[] toCamera=unit(direction),right=unit(cross(up,toCamera)),screenUp=cross(toCamera,right),center=new double[3],carCenter=new double[3];
    double carWidth=0,carHeight=0,boxWidth=0,boxHeight=0;
    for(int a=0;a<3;a++){
      center[a]=(lower[a]+upper[a])/2;boxWidth+=(upper[a]-lower[a])*Math.abs(right[a]);boxHeight+=(upper[a]-lower[a])*Math.abs(screenUp[a]);
      carCenter[a]=(carLower[a]+carUpper[a])/2;carWidth+=(carUpper[a]-carLower[a])*Math.abs(right[a]);carHeight+=(carUpper[a]-carLower[a])*Math.abs(screenUp[a]);
    }
    double downX=dot(STILLS_DOWNSTREAM,right),downY=dot(STILLS_DOWNSTREAM,screenUp);
    // Room for the padded box: the whole legend-clear span when it is pushed upstream, twice the nearer margin when centred.
    double roomX=Math.abs(downX)>1e-6?STILLS_RIGHT-STILLS_LEFT:2*Math.min(.5-STILLS_LEFT,STILLS_RIGHT-.5);
    double roomY=Math.abs(downY)>1e-6?STILLS_TOP-STILLS_BOTTOM:2*Math.min(.5-STILLS_BOTTOM,STILLS_TOP-.5);
    String[] fits={"car_width","car_height","box_width","box_height"};
    double[] scales={carWidth/(2*aspect*STILLS_CAR_WIDTH_FILL),carHeight/(2*STILLS_CAR_HEIGHT_FILL),boxWidth/(2*aspect*roomX),boxHeight/(2*roomY)};
    int binding=0;for(int k=1;k<scales.length;k++)if(scales[k]>scales[binding])binding=k;
    double scale=scales[binding];
    double widthFill=boxWidth/(2*aspect*scale),heightFill=boxHeight/(2*scale);
    // Box centre in frame fractions (0 = left/bottom); views along the flow axis stay centred.
    double cx=downX<-1e-6?STILLS_RIGHT-widthFill/2:downX>1e-6?STILLS_LEFT+widthFill/2:.5;
    double cy=downY<-1e-6?STILLS_TOP-heightFill/2:downY>1e-6?STILLS_BOTTOM+heightFill/2:.5;
    if(cx-widthFill/2<STILLS_LEFT-1e-9||cx+widthFill/2>STILLS_RIGHT+1e-9||cy-heightFill/2<STILLS_BOTTOM-1e-9||cy+heightFill/2>STILLS_TOP+1e-9)throw new IllegalStateException("Stills camera box leaves the legend-clear frame");
    double[] focal=new double[3],eye=new double[3],carOffset=new double[3];
    for(int a=0;a<3;a++){focal[a]=center[a]-(cx-.5)*2*scale*aspect*right[a]-(cy-.5)*2*scale*screenUp[a];eye[a]=focal[a]+toCamera[a]*distance;carOffset[a]=carCenter[a]-focal[a];}
    finite(focal);finite(eye);if(!Double.isFinite(scale)||scale<=0)throw new IllegalStateException("Invalid stills parallel scale");
    return map("view",view,"camera_focal",focal,"camera_eye",eye,"camera_up",up,"parallel_scale",scale,"fit_binding",fits[binding],"screen_right_xyz",right,"screen_up_xyz",screenUp,
      "downstream_screen",new double[]{downX,downY},"car_screen_m",new double[]{carWidth,carHeight},"car_fill",new double[]{carWidth/(2*aspect*scale),carHeight/(2*scale)},
      "car_center_frame",new double[]{.5+dot(carOffset,right)/(2*aspect*scale),.5+dot(carOffset,screenUp)/(2*scale)},
      "box_screen_m",new double[]{boxWidth,boxHeight},"box_fill",new double[]{widthFill,heightFill},"box_center_frame",new double[]{cx,cy});
  }
  // Stills legends: car-surface pressure above, streamline velocity below, both vertical
  // with the same bar/text sizes in one column right of the car frame. STAR 20.04 ignores
  // Legend.setDataName: the title is "<field> (<units>)" (e.g. "Velocity: Magnitude (m/s)"),
  // centred on the bar's right edge, ~.04 above the bar top. Labels sit right of the bar.
  // Measured on r3/r4 renders at title height .019: <=.0048 of the width per title character,
  // "< -300" label ending .029 right of the bar. Boxes are [x0,x1,y0,y1] frame fractions.
  // streamline-stills-velocity has a grey car and one legend: the velocity legend alone at STILLS_SINGLE_LEGEND_Y.
  private static final double STILLS_LEGEND_X=.87,STILLS_LEGEND_BAR_WIDTH=.025,STILLS_LEGEND_HEIGHT=.30,STILLS_LEGEND_LABEL_HEIGHT=.018,STILLS_LEGEND_TITLE_HEIGHT=.019,
    STILLS_PRESSURE_LEGEND_Y=.56,STILLS_VELOCITY_LEGEND_Y=.12,STILLS_SINGLE_LEGEND_Y=.35,STILLS_LEGEND_TITLE_CHAR_WIDTH=.0052,STILLS_LEGEND_LABEL_WIDTH=.04,STILLS_LEGEND_TITLE_ROOM=.045,STILLS_LEGEND_BELOW=.01;
  // STAR's default axis triad, lower left (r4 stills: x .047-.110, y .097-.211), padded.
  private static final double[] STILLS_TRIAD_BOX={0,.13,0,.24};
  private static double[] stillsLegendBox(double y,String title){
    double edge=STILLS_LEGEND_X+STILLS_LEGEND_BAR_WIDTH,half=title.length()*STILLS_LEGEND_TITLE_CHAR_WIDTH/2;
    return new double[]{Math.min(STILLS_LEGEND_X,edge-half),Math.max(edge+STILLS_LEGEND_LABEL_WIDTH,edge+half),y-STILLS_LEGEND_BELOW,y+STILLS_LEGEND_HEIGHT+STILLS_LEGEND_TITLE_ROOM};
  }
  // A null pressure title is the velocity-only variant: no pressure legend, the velocity legend alone.
  private static double stillsVelocityLegendY(String pressureTitle){return pressureTitle==null?STILLS_SINGLE_LEGEND_Y:STILLS_VELOCITY_LEGEND_Y;}
  // Left edge of the leftmost legend box; the blank-render gate stops sampling .02 left of it.
  private static double stillsLegendStart(String pressureTitle,String velocityTitle){
    double start=stillsLegendBox(stillsVelocityLegendY(pressureTitle),velocityTitle)[0];
    return pressureTitle==null?start:Math.min(start,stillsLegendBox(STILLS_PRESSURE_LEGEND_Y,pressureTitle)[0]);
  }
  private static boolean overlaps(double[] a,double[] b){return a[0]<b[1]&&b[0]<a[1]&&a[2]<b[3]&&b[2]<a[3];}
  private static Map<String,Object> stillsLegends(String pressureTitle,String velocityTitle){
    double velocityY=stillsVelocityLegendY(pressureTitle);
    double[] pressure=pressureTitle==null?null:stillsLegendBox(STILLS_PRESSURE_LEGEND_Y,pressureTitle),velocity=stillsLegendBox(velocityY,velocityTitle),frame={STILLS_LEFT,STILLS_RIGHT,STILLS_BOTTOM,STILLS_TOP};
    for(double[] box:pressure==null?new double[][]{velocity}:new double[][]{pressure,velocity}){
      if(box[0]<0||box[1]>1||box[2]<0||box[3]>1)throw new IllegalStateException("Stills legend leaves the image: "+Arrays.toString(box));
      if(overlaps(box,frame))throw new IllegalStateException("Stills legend overlaps the car frame: "+Arrays.toString(box));
      if(overlaps(box,STILLS_TRIAD_BOX))throw new IllegalStateException("Stills legend overlaps the axis triad: "+Arrays.toString(box));
    }
    if(pressure!=null&&overlaps(pressure,velocity))throw new IllegalStateException("Stills legends overlap: "+Arrays.toString(pressure)+" and "+Arrays.toString(velocity));
    Map<String,Object> layout=map("legend_count",pressure==null?1:2);
    if(pressure!=null)layout.put("pressure_position",new double[]{STILLS_LEGEND_X,STILLS_PRESSURE_LEGEND_Y});
    layout.putAll(map("velocity_position",new double[]{STILLS_LEGEND_X,velocityY},
      "bar_width",STILLS_LEGEND_BAR_WIDTH,"height",STILLS_LEGEND_HEIGHT,"label_height",STILLS_LEGEND_LABEL_HEIGHT,"title_height",STILLS_LEGEND_TITLE_HEIGHT));
    if(pressure!=null)layout.put("pressure_title",pressureTitle);
    layout.put("velocity_title",velocityTitle);
    if(pressure!=null)layout.put("pressure_box_x0_x1_y0_y1",pressure);
    layout.putAll(map("velocity_box_x0_x1_y0_y1",velocity,"car_frame_x0_x1_y0_y1",frame,"triad_box_x0_x1_y0_y1",STILLS_TRIAD_BOX));
    return layout;
  }
  // Two stills variants share one code path; only the car surface, the line colour map and the legends differ.
  //  streamline-stills: the car surface keeps the saved pressure colouring; lines use a plasma-like sequential map,
  //    dark blue -> purple -> violet -> pink -> coral -> orange (CIE L* 15 -> 59, monotonic), stopping before
  //    yellow; the lightest (orange) stop keeps 3.2:1 contrast against the white background.
  //  streamline-stills-velocity: the car surface is one constant light grey, no pressure legend; lines use a
  //    full-spectrum map blue -> cyan -> green -> yellow -> red, with a gold yellow that still reads on white.
  // Both colour Velocity magnitude (m/s) over a fixed range from the sim's Air_Speed: lower = 0.35 x |Air_Speed|,
  // upper = 1.45 x |Air_Speed|, each rounded to the nearest whole m/s (UC27 13.9 m/s: 5-20 m/s), so the flow near
  // freestream spreads across the map. ClipMode NONE: slower and faster flow take the end colours.
  // Each map is a new user lookup table built here (not a STAR preset), read back, used and deleted.
  private static final String STILLS_PRESSURE_VELOCITY="streamline-stills",STILLS_VELOCITY_ONLY="streamline-stills-velocity";
  private static final double STILLS_VELOCITY_LOWER_FACTOR=.35,STILLS_VELOCITY_UPPER_FACTOR=1.45;
  private static final int STILLS_LINE_WIDTH=4;
  private static final String STILLS_PLASMA_COLOURMAP="Aero stills velocity blue-purple-orange";
  private static final int[] STILLS_PLASMA_COLOURS={0x0d0887,0x5402a3,0x8b0aa5,0xb83289,0xd94f5c,0xe86a14};
  private static final String STILLS_SPECTRUM_COLOURMAP="Aero stills velocity blue-cyan-green-yellow-red";
  private static final int[] STILLS_SPECTRUM_COLOURS={0x2140c8,0x0aa0c8,0x2ca02c,0xd8b400,0xd62020};
  // Neutral light grey (RGB 0..1) for the velocity-only variant's car surface.
  private static final double[] STILLS_SURFACE_GREY={.78,.78,.78};
  private static boolean stillsVelocityOnly(String stillsId){
    if(STILLS_VELOCITY_ONLY.equals(stillsId))return true;
    if(STILLS_PRESSURE_VELOCITY.equals(stillsId))return false;
    throw new IllegalArgumentException("Unsupported stills variant "+stillsId);
  }
  private static String stillsColourmap(String stillsId){return stillsVelocityOnly(stillsId)?STILLS_SPECTRUM_COLOURMAP:STILLS_PLASMA_COLOURMAP;}
  private static int[] stillsColours(String stillsId){return (stillsVelocityOnly(stillsId)?STILLS_SPECTRUM_COLOURS:STILLS_PLASMA_COLOURS).clone();}
  private static List<String> stillsColoursHex(String stillsId){List<String> hex=new ArrayList<>();for(int rgb:stillsColours(stillsId))hex.add(String.format(Locale.ROOT,"#%06x",rgb));return hex;}
  // STAR ColorMap colour values: position, red, green, blue per stop, all 0..1.
  private static double[] stillsVelocityColorValues(String stillsId){
    int[] colours=stillsColours(stillsId);double[] values=new double[4*colours.length];
    for(int i=0;i<colours.length;i++){
      int rgb=colours[i];
      values[4*i]=i/(double)(colours.length-1);
      values[4*i+1]=((rgb>>16)&255)/255.0;values[4*i+2]=((rgb>>8)&255)/255.0;values[4*i+3]=(rgb&255)/255.0;
    }
    return values;
  }
  private static boolean near(double[] a,double[] b){
    if(a==null||b==null||a.length!=b.length)return false;
    for(int i=0;i<a.length;i++)if(!(Math.abs(a[i]-b[i])<=1e-6))return false;
    return true;
  }
  // STAR 20.04 saves user lookup tables into its client settings: UserLookupTable.setColorMap ->
  // StarSettings -> BaseSettings.saveSettings writes Places.getUserDirectory()/config. That is the
  // NetBeans user directory (netbeans.user), which the starccm+ launcher sets from -nbuserdir and
  // otherwise defaults to $HOME/.star-<release>. job.sh passes -nbuserdir $SLURM_TMPDIR/result-sweep-client,
  // so the table lands in this job's scheduler-wiped directory even if the job is killed. Prove it first.
  private static java.nio.file.Path privateClientSettings(String netbeansUser,java.nio.file.Path temporaryRoot) throws java.io.IOException {
    if(netbeansUser==null||netbeansUser.isBlank())throw new IllegalStateException("STAR client settings directory (netbeans.user) is unset; refusing to create a user colour map");
    java.nio.file.Path dir=java.nio.file.Paths.get(netbeansUser).toRealPath(),root=temporaryRoot.toRealPath();
    // Both sides are real paths, so a direct child of root is the only accepted place.
    if(!root.equals(dir.getParent())||!dir.getFileName().toString().equals("result-sweep-client"))
      throw new IllegalStateException("STAR client settings directory "+dir+" is not "+root.resolve("result-sweep-client")+"; refusing to create a user colour map STAR would save there");
    return dir;
  }
  // Nearest whole m/s, halves up (Math.round semantics without its long overflow).
  private static double nearestWhole(double value){return Math.floor(value+.5);}
  private static double[] stillsVelocityRange(double[] airSpeedSi){
    if(airSpeedSi==null||airSpeedSi.length!=3)throw new IllegalStateException("Air_Speed must be a 3-component vector; found "+Arrays.toString(airSpeedSi));
    for(double v:airSpeedSi)if(!Double.isFinite(v))throw new IllegalStateException("Air_Speed must be finite; found "+Arrays.toString(airSpeedSi)+" m/s");
    double speed=Math.sqrt(dot(airSpeedSi,airSpeedSi));
    double lower=nearestWhole(STILLS_VELOCITY_LOWER_FACTOR*speed),upper=nearestWhole(STILLS_VELOCITY_UPPER_FACTOR*speed);
    if(!Double.isFinite(speed)||!Double.isFinite(upper)||!(lower>=0)||!(upper>lower))throw new IllegalStateException("Air_Speed magnitude "+speed+" m/s gives no positive velocity range");
    return new double[]{speed,lower,upper};
  }
  // Evenly spaced whole-number labels where possible (5-20 m/s -> 5, 8, 11, 14, 17, 20).
  private static int stillsVelocityLabels(double lower,double upper){
    if(lower!=Math.rint(lower)||upper!=Math.rint(upper)||lower<0||upper<=lower||upper>1e15)throw new IllegalStateException("Velocity range bounds must be whole m/s with lower < upper; found "+lower+","+upper);
    long span=(long)(upper-lower);
    for(int n:new int[]{6,5,4,3})if(span%(n-1)==0)return n;
    return 2;
  }
  // Bottom stills (#216): one parallel view from directly below the car (camera on -Z looking up +Z, screen up -Y),
  // so +X (the nose) stays on the right as in the side and top streamline views. The raw car bounds (no padding)
  // fill BOTTOM_LEFT..BOTTOM_RIGHT or BOTTOM_BOTTOM..BOTTOM_TOP, whichever binds first, centred there: as close as
  // the frame allows with the whole car in view. One horizontal legend sits centred in the bottom band, below the
  // car frame, clear of the axis triad and below BOTTOM_GATE_BAND_TOP, the band the blank-render gate never samples.
  private static final String BOTTOM_PRESSURE="bottom-stills-pressure",BOTTOM_WALL_SHEAR="bottom-stills-wall-shear-stress",BOTTOM_VIEW="minus-z",BOTTOM_IMAGE="stills/bottom-minus-z.png";
  private static final double[] BOTTOM_DIRECTION={0,0,-1},BOTTOM_UP={0,-1,0},BOTTOM_TEXT={.12,.15,.18};
  private static final double BOTTOM_LEFT=.02,BOTTOM_RIGHT=.98,BOTTOM_BOTTOM=.25,BOTTOM_TOP=.98;
  private static final double BOTTOM_LEGEND_X=.30,BOTTOM_LEGEND_Y=.05,BOTTOM_LEGEND_LENGTH=.40,BOTTOM_LEGEND_THICKNESS=.025,BOTTOM_LEGEND_LABEL_HEIGHT=.018,BOTTOM_LEGEND_TITLE_HEIGHT=.019,
    BOTTOM_LEGEND_LABEL_ROOM=.03,BOTTOM_GATE_BAND_TOP=.14;
  // Pressure is fixed at -300..300 Pa (#216: as the saved UC27 surface pressure scenes), labelled every 100 Pa.
  private static final double BOTTOM_PRESSURE_MIN=-300,BOTTOM_PRESSURE_MAX=300;
  private static final int BOTTOM_PRESSURE_LABELS=7;
  private static final String BOTTOM_PRESSURE_FORMAT="%.0f";
  // The legend lies wholly below the gate band, which sceneSample already skips: no legend column is excluded.
  private static final double BOTTOM_GATE_LEGEND_X=2;
  // Rear wing stills (the team, 2026-11-26/27): the same two stills with every part hidden except the rear wing's elements and
  // endplates (the "Rear Wing" boundary; the wing mountings and swan necks are hidden with everything else), seen from below
  // (camera -Z, up -Y, as the full-car still) and from behind (camera -X looking forward along +X, level, up +Z, so the upper
  // flaps' separation shows). The saved displayer, colour range, colour map, legend and LIC settings are chosen exactly as for
  // the full-car still, so they compare directly and any later change to that wall shear path applies to all of them; only
  // the shown parts, the view, the framing and the lighting differ. The rear wing bounds (mirrored across y=0 when the car is)
  // fill REAR_WING_LEFT..REAR_WING_RIGHT or REAR_WING_BOTTOM..REAR_WING_TOP, whichever binds first, centred there. Specular
  // lighting is off (REAR_WING_SPECULAR) so no highlight washes out the colours; the full-car stills keep STAR's default.
  private static final String BOTTOM_REAR_WING_PRESSURE="bottom-stills-rear-wing-pressure",BOTTOM_REAR_WING_WALL_SHEAR="bottom-stills-rear-wing-wall-shear-stress";
  private static final String BEHIND_REAR_WING_PRESSURE="rear-stills-rear-wing-pressure",BEHIND_REAR_WING_WALL_SHEAR="rear-stills-rear-wing-wall-shear-stress";
  private static final String BEHIND_VIEW="minus-x",BEHIND_IMAGE="stills/rear-minus-x.png";
  private static final double[] BEHIND_DIRECTION={-1,0,0},BEHIND_UP={0,0,1};
  // Displayer lighting is [ambient, diffuse, specular, specular power] (STAR 20.04 help, Displayer "Lighting").
  static final int LIGHTING_SPECULAR=2;
  private static final double REAR_WING_SPECULAR=0;
  static final List<String> REAR_WING_BOUNDARIES=List.of("Rear Wing");
  private static final double REAR_WING_LEFT=.10,REAR_WING_RIGHT=.90,REAR_WING_BOTTOM=.25,REAR_WING_TOP=.95;
  private static final double[] BOTTOM_FRAME={BOTTOM_LEFT,BOTTOM_RIGHT,BOTTOM_BOTTOM,BOTTOM_TOP},REAR_WING_FRAME={REAR_WING_LEFT,REAR_WING_RIGHT,REAR_WING_BOTTOM,REAR_WING_TOP};
  // A plausible rear wing: every bounds extent at least REAR_WING_MIN_M, none above REAR_WING_MAX_M, inside the car bounds.
  private static final double REAR_WING_MIN_M=.02,REAR_WING_MAX_M=3;
  private static boolean bottomWallShear(String id){
    if(BOTTOM_WALL_SHEAR.equals(id)||BOTTOM_REAR_WING_WALL_SHEAR.equals(id)||BEHIND_REAR_WING_WALL_SHEAR.equals(id))return true;
    if(BOTTOM_PRESSURE.equals(id)||BOTTOM_REAR_WING_PRESSURE.equals(id)||BEHIND_REAR_WING_PRESSURE.equals(id))return false;
    throw new IllegalArgumentException("Unsupported bottom stills target "+id);
  }
  static boolean bottomBehind(String id){bottomWallShear(id);return BEHIND_REAR_WING_PRESSURE.equals(id)||BEHIND_REAR_WING_WALL_SHEAR.equals(id);}
  static boolean bottomRearWing(String id){return bottomBehind(id)||BOTTOM_REAR_WING_PRESSURE.equals(id)||BOTTOM_REAR_WING_WALL_SHEAR.equals(id);}
  // The still's view: {view id, image name}, and its camera direction and up vector.
  static String[] stillView(String id){return bottomBehind(id)?new String[]{BEHIND_VIEW,BEHIND_IMAGE}:new String[]{BOTTOM_VIEW,BOTTOM_IMAGE};}
  static double[] stillDirection(String id){return (bottomBehind(id)?BEHIND_DIRECTION:BOTTOM_DIRECTION).clone();}
  static double[] stillUp(String id){return (bottomBehind(id)?BEHIND_UP:BOTTOM_UP).clone();}
  // Specular off: the displayer's own lighting with only its specular term set to REAR_WING_SPECULAR; anything else fails.
  static double[] specularOff(double[] lighting){
    if(lighting==null||lighting.length!=4)throw new IllegalStateException("Displayer lighting must be [ambient, diffuse, specular, specular power]; found "+Arrays.toString(lighting));
    for(double value:lighting)if(!Double.isFinite(value))throw new IllegalStateException("Displayer lighting is not finite: "+Arrays.toString(lighting));
    double[] off=lighting.clone();off[LIGHTING_SPECULAR]=REAR_WING_SPECULAR;return off;
  }
  // No rear wing (a sim without, or with a renamed, Rear Wing boundary) is a skip, not a failure: the result says so, bound to the
  // source, and the collector reuses it for all four rear wing stills. REAR_WING_SKIP is the text the collector and site show.
  static final String REAR_WING_SKIP="no rear wing found";
  // The parts a rear wing still draws: exactly the boundaries named in REAR_WING_BOUNDARIES (case-sensitive, whole name), in order.
  static <T> List<T> rearWingOnly(List<T> parts,java.util.function.Function<T,String> name){
    List<T> wing=new ArrayList<>();
    for(T part:parts)if(REAR_WING_BOUNDARIES.contains(name.apply(part)))wing.add(part);
    return wing;
  }
  // Why there is no rear wing to draw, from the non-interface boundary names of every region; null when each of
  // REAR_WING_BOUNDARIES occurs exactly once. Checked before the strict car checks, which need the rear wing too.
  static String rearWingMissing(List<String> boundaryNames){
    for(String wanted:REAR_WING_BOUNDARIES){
      int found=Collections.frequency(boundaryNames,wanted);
      if(found==0)return "the sim has no boundary named \""+wanted+"\"";
      if(found>1)return found+" boundaries are named \""+wanted+"\"";
    }
    return null;
  }
  // The rear wing shown from below: its raw bounds, mirrored across y=0 exactly when the car is (bottomShownCar), so a
  // half-car model shows the whole wing. A missing or implausible rear wing fails with a reason before any image.
  static Map<String,Object> bottomShownRearWing(Map<String,Object> shownCar,double[] carLower,double[] carUpper,double[] wingLower,double[] wingUpper){
    finite(wingLower);finite(wingUpper);
    for(int a=0;a<3;a++){
      double extent=wingUpper[a]-wingLower[a];
      if(!(extent>=REAR_WING_MIN_M)||extent>REAR_WING_MAX_M)throw new IllegalStateException("No identifiable rear wing: "+REAR_WING_BOUNDARIES+" bounds "+Arrays.toString(wingLower)+" to "+Arrays.toString(wingUpper)+" m are not a plausible wing");
      if(wingLower[a]<carLower[a]-1e-6||wingUpper[a]>carUpper[a]+1e-6)throw new IllegalStateException("No identifiable rear wing: "+REAR_WING_BOUNDARIES+" bounds leave the car bounds");
    }
    boolean mirrored=Boolean.TRUE.equals(shownCar.get("mirrored"));
    double[] lower=wingLower.clone(),upper=wingUpper.clone();
    if(mirrored){double reach=Math.max(Math.abs(wingLower[1]),Math.abs(wingUpper[1]));lower[1]=-reach;upper[1]=reach;}
    return map("boundaries",REAR_WING_BOUNDARIES,"hidden","every other car part, the wing mountings and swan necks included","mirrored",mirrored,
      "raw_lower_xyz_m",wingLower,"raw_upper_xyz_m",wingUpper,"shown_lower_xyz_m",lower,"shown_upper_xyz_m",upper);
  }
  static Map<String,Object> bottomCamera(double[] carLower,double[] carUpper,double distance){return bottomCamera(carLower,carUpper,distance,BOTTOM_FRAME);}
  static Map<String,Object> bottomCamera(double[] carLower,double[] carUpper,double distance,double[] frame){return bottomCamera(carLower,carUpper,distance,frame,BOTTOM_VIEW,BOTTOM_DIRECTION,BOTTOM_UP);}
  static Map<String,Object> bottomCamera(double[] carLower,double[] carUpper,double distance,double[] frame,String view,double[] direction,double[] up){
    double left=frame[0],right=frame[1],bottom=frame[2],top=frame[3];
    double aspect=WIDTH/(double)HEIGHT;
    double[] toCamera=unit(direction),screenRight=unit(cross(up,toCamera)),screenUp=cross(toCamera,screenRight),center=new double[3];
    double carWidth=0,carHeight=0;
    for(int a=0;a<3;a++){
      if(!(carUpper[a]>carLower[a]))throw new IllegalStateException("Invalid car bounds for the bottom still");
      center[a]=(carLower[a]+carUpper[a])/2;carWidth+=(carUpper[a]-carLower[a])*Math.abs(screenRight[a]);carHeight+=(carUpper[a]-carLower[a])*Math.abs(screenUp[a]);
    }
    double widthScale=carWidth/(2*aspect*(right-left)),heightScale=carHeight/(2*(top-bottom)),scale=Math.max(widthScale,heightScale);
    if(!Double.isFinite(scale)||scale<=0||!Double.isFinite(distance)||distance<=0)throw new IllegalStateException("Invalid bottom still parallel scale");
    double cx=(left+right)/2,cy=(bottom+top)/2,fillX=carWidth/(2*aspect*scale),fillY=carHeight/(2*scale);
    double[] focal=new double[3],eye=new double[3];
    for(int a=0;a<3;a++){focal[a]=center[a]-(cx-.5)*2*scale*aspect*screenRight[a]-(cy-.5)*2*scale*screenUp[a];eye[a]=focal[a]+toCamera[a]*distance;}
    finite(focal);finite(eye);
    double[] carFrame={cx-fillX/2,cx+fillX/2,cy-fillY/2,cy+fillY/2};
    if(carFrame[0]<left-1e-9||carFrame[1]>right+1e-9||carFrame[2]<bottom-1e-9||carFrame[3]>top+1e-9)throw new IllegalStateException("Bottom still car leaves its frame");
    return map("view",view,"camera_focal",focal,"camera_eye",eye,"camera_up",up,"parallel_scale",scale,"fit_binding",widthScale>=heightScale?"car_width":"car_height",
      "screen_right_xyz",screenRight,"screen_up_xyz",screenUp,"car_screen_m",new double[]{carWidth,carHeight},"car_fill",new double[]{fillX,fillY},"car_frame_x0_x1_y0_y1",carFrame);
  }
  // Full car from below: the UC27 sims are half-car models cut on the y=0 symmetry plane, so the raw car bounds stop at
  // y=0. A car whose raw bounds touch y=0 from one side (within BOTTOM_MIRROR_TOLERANCE_M) is drawn with its mirror
  // image across y=0 and framed on the mirrored extent, y from -max|y| to +max|y|. A car spanning y=0 is already whole
  // and is neither mirrored nor reframed. A car clear of y=0 fails before any image.
  private static final double BOTTOM_MIRROR_TOLERANCE_M=.005;
  private static final double[] BOTTOM_MIRROR_PLANE={0,1,0,0};
  private static final String BOTTOM_DATA_DOMAIN="simulated half-domain shown as the full car, mirrored across the y=0 symmetry plane";
  static Map<String,Object> bottomShownCar(double[] carLower,double[] carUpper){
    finite(carLower);finite(carUpper);
    double low=carLower[1],high=carUpper[1];
    if(!(high>low))throw new IllegalStateException("Invalid car bounds for the bottom still");
    boolean spans=low<-BOTTOM_MIRROR_TOLERANCE_M&&high>BOTTOM_MIRROR_TOLERANCE_M;
    boolean half=!spans&&(Math.abs(low)<=BOTTOM_MIRROR_TOLERANCE_M||Math.abs(high)<=BOTTOM_MIRROR_TOLERANCE_M);
    if(!spans&&!half)throw new IllegalStateException("Bottom still car neither touches nor spans the y=0 symmetry plane: y from "+low+" to "+high+" m");
    double[] lower=carLower.clone(),upper=carUpper.clone();
    if(half){double reach=Math.max(Math.abs(low),Math.abs(high));lower[1]=-reach;upper[1]=reach;}
    return map("mirrored",half,"domain",half?"half car mirrored across y=0":"whole car simulated, not mirrored","simulated_y_m",new double[]{low,high},
      "tolerance_m",BOTTOM_MIRROR_TOLERANCE_M,"shown_lower_xyz_m",lower,"shown_upper_xyz_m",upper);
  }
  // Estimated legend box [x0,x1,y0,y1]: end labels overhang the bar by half a label, the title is centred above it.
  private static double[] bottomLegendBox(String title){
    double centre=BOTTOM_LEGEND_X+BOTTOM_LEGEND_LENGTH/2,half=Math.max(BOTTOM_LEGEND_LENGTH/2+STILLS_LEGEND_LABEL_WIDTH/2,title.length()*STILLS_LEGEND_TITLE_CHAR_WIDTH/2);
    return new double[]{centre-half,centre+half,BOTTOM_LEGEND_Y-BOTTOM_LEGEND_LABEL_ROOM,BOTTOM_LEGEND_Y+BOTTOM_LEGEND_THICKNESS+STILLS_LEGEND_TITLE_ROOM};
  }
  private static Map<String,Object> bottomLegend(String title,int labels,String format){return bottomLegend(title,labels,format,BOTTOM_FRAME);}
  private static Map<String,Object> bottomLegend(String title,int labels,String format,double[] carFrame){
    double[] box=bottomLegendBox(title),frame=carFrame.clone();
    if(box[0]<0||box[1]>1||box[2]<0||box[3]>1)throw new IllegalStateException("Bottom still legend leaves the image: "+Arrays.toString(box));
    if(overlaps(box,frame))throw new IllegalStateException("Bottom still legend overlaps the car frame: "+Arrays.toString(box));
    if(overlaps(box,STILLS_TRIAD_BOX))throw new IllegalStateException("Bottom still legend overlaps the axis triad: "+Arrays.toString(box));
    if(box[3]>BOTTOM_GATE_BAND_TOP)throw new IllegalStateException("Bottom still legend reaches the sampled scene above y "+BOTTOM_GATE_BAND_TOP+": "+Arrays.toString(box));
    return map("orientation","horizontal","position",new double[]{BOTTOM_LEGEND_X,BOTTOM_LEGEND_Y},"length",BOTTOM_LEGEND_LENGTH,"thickness",BOTTOM_LEGEND_THICKNESS,
      "label_height",BOTTOM_LEGEND_LABEL_HEIGHT,"title_height",BOTTOM_LEGEND_TITLE_HEIGHT,"labels",labels,"label_format",format,"title",title,"text_rgb",BOTTOM_TEXT,
      "box_x0_x1_y0_y1",box,"car_frame_x0_x1_y0_y1",frame,"triad_box_x0_x1_y0_y1",STILLS_TRIAD_BOX,"gate_band_top",BOTTOM_GATE_BAND_TOP);
  }
  // Simulated domain (pure; simulatedDomain reads the sim). The UC27 sims are half-car models cut on a y=0 symmetry plane. A
  // full-domain sim keeps the car fixed and rotates the whole tunnel to apply yaw, pitch or roll: no symmetry boundary lies on
  // y=0, the car reaches well to both sides of y=0 and the fluid extends beyond it on both sides. Anything else (a car a few
  // millimetres past y=0, a symmetry boundary with unknown extent, contradictory evidence, a failed read) keeps the historical
  // half-car rendering, and this check never fails a source. A symmetry boundary off y=0 (a slip side wall) does not count.
  // Mirrors builder.DOMAIN_RULE and FULL_DOMAIN_SWEEP/FULL_DOMAIN_STILLS and the contracts' full_domain; tests bind them.
  static final double DOMAIN_Y0_TOLERANCE_M=.005,DOMAIN_FULL_CAR_SIDE_M=.1;
  static final String HALF_DOMAIN="actual simulated half-domain",FULL_DOMAIN="actual simulated full domain";
  static final String DOMAIN_RULE="full only when every symmetry boundary of the fluid regions has known extents and none lies on y=0 (both y ends within tolerance_m), the car reaches at least car_side_m to each side of y=0 and the fluid extends beyond the car by more than tolerance_m on each side in y; anything else, including a failed read, keeps the historical half-domain rendering and never fails the render";
  static boolean symmetryOnY0(double lowY,double highY){return Math.abs(lowY)<=DOMAIN_Y0_TOLERANCE_M&&Math.abs(highY)<=DOMAIN_Y0_TOLERANCE_M;}
  // Why a source is not a full domain, or null when it is.
  static String domainHalfReason(int y0Symmetries,int unknownSymmetries,double carLowY,double carHighY,double fluidLowY,double fluidHighY){
    for(double value:new double[]{carLowY,carHighY,fluidLowY,fluidHighY})if(!Double.isFinite(value))return "car or fluid y bounds unreadable";
    if(y0Symmetries>0)return y0Symmetries+" symmetry boundary(ies) on y=0";
    if(unknownSymmetries>0)return unknownSymmetries+" symmetry boundary(ies) of unknown extent";
    if(!(carLowY<=-DOMAIN_FULL_CAR_SIDE_M&&carHighY>=DOMAIN_FULL_CAR_SIDE_M))return "car does not reach "+DOMAIN_FULL_CAR_SIDE_M+" m to each side of y=0";
    if(!(fluidLowY<carLowY-DOMAIN_Y0_TOLERANCE_M&&fluidHighY>carHighY+DOMAIN_Y0_TOLERANCE_M))return "fluid does not extend beyond the car on both sides in y";
    return null;
  }
  static String domainKind(int y0Symmetries,int unknownSymmetries,double carLowY,double carHighY,double fluidLowY,double fluidHighY){
    return domainHalfReason(y0Symmetries,unknownSymmetries,carLowY,carHighY,fluidLowY,fluidHighY)==null?"full":"half";
  }
  // One job-log line with the evidence and the decision, for half and full alike (render-config.json records only a full one).
  static String domainLogLine(Map<String,Object> domain){
    return "AERO_DOMAIN_KIND="+domain.get("kind")+" car_y="+yPair(domain.get("car_y_m"))+" fluid_y="+yPair(domain.get("fluid_y_m"))
      +" symmetry_on_y0="+domain.getOrDefault("y0_symmetry_boundaries","unknown")+" symmetry_unknown="+domain.getOrDefault("unknown_symmetry_boundaries","unknown")+" reason="+domain.get("reason");
  }
  static String yPair(Object value){return value instanceof double[] pair?Arrays.toString(pair):"unknown";}
  static String dataDomain(String kind){return (kind.equals("full")?FULL_DOMAIN:HALF_DOMAIN)+", no mirroring";}
  // Sweep layout estimate in frame fractions [x0,x1,y0,y1]. The legend bar runs from (x,.24) .62 high with labels to its right;
  // STAR centres the title on the bar's right edge above it (r3/r4 sizes as the stills). SWEEP_TITLE_CHARS covers the longest
  // title, "Total Pressure Coefficient". The two-line lower-third label stays below SWEEP_LABEL_TOP (the gate's annotation band).
  static final double SWEEP_LEGEND_Y=.24,SWEEP_LEGEND_HEIGHT=.62,SWEEP_LEGEND_BAR_WIDTH=.025,SWEEP_TITLE_CHARS=30,SWEEP_LABEL_TOP=.14;
  static double[][] sweepLegendBoxes(double x){return sweepLegendBoxes(x,STILLS_LEGEND_LABEL_WIDTH);}
  static double[][] sweepLegendBoxes(double x,double labelWidth){
    double edge=x+SWEEP_LEGEND_BAR_WIDTH,half=SWEEP_TITLE_CHARS*STILLS_LEGEND_TITLE_CHAR_WIDTH/2,top=SWEEP_LEGEND_Y+SWEEP_LEGEND_HEIGHT;
    return new double[][]{{x,edge+labelWidth,SWEEP_LEGEND_Y-STILLS_LEGEND_BELOW,top},{edge-half,edge+half,top,top+STILLS_LEGEND_TITLE_ROOM}};
  }
  // A label box as wide as its longest text plus STAR's "> " or "< " end marks, at the title's character width; never narrower
  // than the historical STILLS_LEGEND_LABEL_WIDTH.
  static double sweepLabelWidth(List<String> texts){
    int longest=0;for(String text:texts)longest=Math.max(longest,text.length());
    return Math.max(STILLS_LEGEND_LABEL_WIDTH,(longest+2)*STILLS_LEGEND_TITLE_CHAR_WIDTH);
  }
  // The crop rectangle (which bounds the drawn section) on screen: right is +u and up is +v for every sweep axis.
  static double[] sweepSceneFrame(int axis,double[] lower,double[] upper,double[] focal,double scale){
    int u=axis==0?1:0,v=axis==2?1:2;double width=2*scale*WIDTH/(double)HEIGHT,height=2*scale;
    return new double[]{.5+(lower[u]-focal[u])/width,.5+(upper[u]-focal[u])/width,.5+(lower[v]-focal[v])/height,.5+(upper[v]-focal[v])/height};
  }
  // Full-domain sweep layout (the team, after the first real full-domain render). The section (the crop box on screen) is made as
  // large as the frame allows without touching the reserved areas: the two-line lower-third caption (its second line with the
  // longest plausible attitude text, all five parameters, SWEEP_CAPTION_CHARS characters of about .006 of the width from x .02,
  // under y .08; a third line would reach the axis triad, so the line grows to the right, where nothing else is drawn), STAR's
  // axis triad (lower left) and its watermark (upper left), each kept SWEEP_MARGIN clear, with the legend (bar, labels and the
  // estimated title) SWEEP_LEGEND_GAP to its right and inside the frame. Every free window bounded by those areas is tried and
  // the crop is fitted at its own aspect ratio into the one that gives the largest section; the section and legend together are
  // then centred across the window's width and the section centred in its height. Half-car sweeps keep their historical camera.
  // Measured on the 8 degree yaw renders (1920 px): triad x .047-.112, y .097-.208; caption y .028-.065; the "Simcenter STAR-CCM+"
  // watermark x .015-.241, y .940-.977 (25-65 px from the top).
  static final double SWEEP_MARGIN=.02,SWEEP_LEGEND_GAP=.02,SWEEP_CAPTION_CHARS=150;
  static final double[] SWEEP_TRIAD_BOX={0,.13,0,.24},SWEEP_CAPTION_BOX={0,.92,0,.08},SWEEP_WATERMARK_BOX={0,.245,.93,1};
  static double[][] sweepReserved(){return new double[][]{SWEEP_TRIAD_BOX,SWEEP_CAPTION_BOX,SWEEP_WATERMARK_BOX};}
  // From the bar's left edge back to the title's left edge, and forward to the legend's right edge (title or labels).
  static double sweepLegendLead(){return Math.max(0,SWEEP_TITLE_CHARS*STILLS_LEGEND_TITLE_CHAR_WIDTH/2-SWEEP_LEGEND_BAR_WIDTH);}
  static double sweepLegendReach(){return SWEEP_LEGEND_BAR_WIDTH+Math.max(SWEEP_TITLE_CHARS*STILLS_LEGEND_TITLE_CHAR_WIDTH/2,STILLS_LEGEND_LABEL_WIDTH);}
  static Map<String,Object> sweepFullLayout(int axis,double[] lower,double[] upper){
    int u=axis==0?1:0,v=axis==2?1:2;double aspect=WIDTH/(double)HEIGHT,cropW=upper[u]-lower[u],cropH=upper[v]-lower[v];
    if(!(Double.isFinite(cropW)&&Double.isFinite(cropH)&&cropW>0&&cropH>0))throw new IllegalStateException("Invalid sweep crop for the full-domain layout");
    double ratio=cropW/(cropH*aspect),span=SWEEP_LEGEND_GAP+sweepLegendLead()+sweepLegendReach(),right=1-SWEEP_MARGIN-span;
    List<Double> lefts=new ArrayList<>(List.of(SWEEP_MARGIN)),bottoms=new ArrayList<>(List.of(SWEEP_MARGIN)),tops=new ArrayList<>(List.of(1-SWEEP_MARGIN));
    for(double[] box:sweepReserved()){lefts.add(box[1]+SWEEP_MARGIN);bottoms.add(box[3]+SWEEP_MARGIN);tops.add(box[2]-SWEEP_MARGIN);}
    double[] window=null;double height=0;
    for(double x0:lefts)for(double y0:bottoms)for(double y1:tops){
      double[] candidate={x0,right,y0,y1};
      if(!(x0<right&&y0<y1))continue;
      boolean clear=true;for(double[] box:sweepReserved())clear&=!overlaps(candidate,box);
      double fit=Math.min(y1-y0,(right-x0)/ratio);
      if(clear&&fit>height+1e-12){height=fit;window=candidate;}
    }
    if(window==null)throw new IllegalStateException("No room for the full-domain sweep section");
    double width=height*ratio,x0=window[0]+((1-SWEEP_MARGIN)-window[0]-(width+span))/2,y0=window[2]+(window[3]-window[2]-height)/2;
    double[] section={x0,x0+width,y0,y0+height},focal=new double[3];
    double scale=cropH/(2*height),cx=(section[0]+section[1])/2,cy=(section[2]+section[3])/2;
    for(int a=0;a<3;a++)focal[a]=(lower[a]+upper[a])/2;
    focal[u]-=(cx-.5)*2*scale*aspect;focal[v]-=(cy-.5)*2*scale;
    return map("window_x0_x1_y0_y1",window,"section_x0_x1_y0_y1",section,"parallel_scale",scale,"camera_focal",focal,"legend_x",section[1]+SWEEP_LEGEND_GAP+sweepLegendLead());
  }
  // The full-domain pre-render check: legend in the image, clear of the section and above the caption band; the section inside
  // the margins and clear of every reserved area.
  static String sweepFullLayoutProblem(double x,double[] section){return sweepFullLayoutProblem(x,section,STILLS_LEGEND_LABEL_WIDTH);}
  static String sweepFullLayoutProblem(double x,double[] section,double labelWidth){
    String legend=sweepLegendProblem(x,section,labelWidth);if(legend!=null)return legend;
    if(section[0]<SWEEP_MARGIN-1e-9||section[1]>1-SWEEP_MARGIN+1e-9||section[2]<SWEEP_MARGIN-1e-9||section[3]>1-SWEEP_MARGIN+1e-9)return "Sweep section leaves the frame margin: "+Arrays.toString(section);
    for(double[] box:sweepReserved()){
      if(overlaps(section,box))return "Sweep section overlaps a reserved area "+Arrays.toString(box)+": "+Arrays.toString(section);
      for(double[] part:sweepLegendBoxes(x,labelWidth))if(overlaps(part,box))return "Sweep legend overlaps a reserved area "+Arrays.toString(box)+": "+Arrays.toString(part);
    }
    return null;
  }
  static String sweepLegendProblem(double x,double[] scene){return sweepLegendProblem(x,scene,STILLS_LEGEND_LABEL_WIDTH);}
  static String sweepLegendProblem(double x,double[] scene,double labelWidth){
    for(double[] box:sweepLegendBoxes(x,labelWidth)){
      if(box[0]<0||box[1]>1||box[2]<0||box[3]>1)return "Sweep legend leaves the image: "+Arrays.toString(box);
      if(overlaps(box,scene))return "Sweep legend at x "+x+" overlaps the section: legend "+Arrays.toString(box)+", section "+Arrays.toString(scene);
      if(box[2]<SWEEP_LABEL_TOP)return "Sweep legend reaches the lower-third label band below y "+SWEEP_LABEL_TOP+": "+Arrays.toString(box);
    }
    return null;
  }
  // Fluid-volume attitude in a full-domain sweep's lower third, with the car setup (ride height, steer). The one place the
  // global parameter names live: rename here (label, name, units shown for a dimensionless parameter, most decimals). Each is read from the solved sim as a
  // scalar global parameter, evaluated, and shown in its own units with at most that many decimals (trailing zeros trimmed). A
  // dimensionless angle is in degrees by the team's convention; ride height is a length, so a dimensionless one is shown as the
  // bare number, and it keeps four decimals so a height in metres (0.035 m) is shown as entered. A parameter the sim lacks is
  // left out; one that is not an evaluable finite scalar is left out with a warning in render-config.json. Half-car sweeps never
  // read them. Steer is the front wheel angle (the team, 2026-11-25).
  static final String[][] ATTITUDE_PARAMETERS={{"Yaw","Yaw_Angle","deg","2"},{"Pitch","Pitch_Angle","deg","2"},{"Roll","Roll_Angle","deg","2"},
    {"Ride height","Ride_Height","","4"},{"Steer","Steer_Angle","deg","2"}};
  static String attitudeValue(double value){return attitudeValue(value,2);}
  static String attitudeValue(double value,int decimals){
    if(!Double.isFinite(value))return null;
    return new java.math.BigDecimal(value).setScale(decimals,java.math.RoundingMode.HALF_UP).stripTrailingZeros().toPlainString();
  }
  // The entry for one parameter, or null when its value is not finite. The four-argument form is an angle.
  static Map<String,Object> attitudeEntry(String label,String parameter,double value,String units){return attitudeEntry(label,parameter,value,units,"deg",2);}
  static Map<String,Object> attitudeEntry(String label,String parameter,double value,String units,String dimensionless,int decimals){
    String shown=attitudeValue(value,decimals);if(shown==null)return null;
    boolean blank=units==null||units.isBlank();
    return map("label",label,"parameter",parameter,"value",shown,"units",blank?dimensionless:units.trim(),"units_source",!blank?"parameter units":dimensionless.isEmpty()?"dimensionless parameter; shown without units":"dimensionless parameter; degrees by convention");
  }
  static String attitudeText(List<Map<String,Object>> entries){
    List<String> parts=new ArrayList<>();for(Map<String,Object> e:entries){String units=(String)e.get("units");parts.add(e.get("label")+" "+e.get("value")+(units.isEmpty()?"":" "+units));}
    return String.join(" | ",parts);
  }
  // Second line of the sweep's lower third; a half-car sim keeps the historical text.
  static String sweepLabelLine(String kind,String right,String up,String attitude){
    return (kind.equals("full")?"Raw full domain":"Raw half-domain")+" | spatial sweep | "+right+" right / "+up+" up"+(attitude.isEmpty()?"":" | "+attitude);
  }
  // End simulated domain and attitude helpers
  // Radiator face still (the team, 2026-12-02): the radiator's upstream face seen square-on from upstream (+Z up as far as the face
  // plane allows), coloured by the built-in Pressure Coefficient over the fixed RADIATOR_CP_MIN..RADIATOR_CP_MAX on every run,
  // with the saved surface pressure displayer's colour map, reversal and fill, a vertical legend on the right and specular
  // lighting off. The rest of the car is drawn plain grey, every wall cut RADIATOR_CONTEXT_FRONT_M behind the face plane so
  // nothing in or in front of that plane hides the face. No coordinates are hard-coded: the face is the parts of the saved report
  // RADIATOR_REPORT that have faces, else the boundaries named like RADIATOR_BOUNDARY_WORD of every region named like
  // RADIATOR_REGION_WORD. A candidate needs bounds of a plausible face, a non-constant Pressure Coefficient and a radiator
  // region it belongs to; its faces are one face, or a left and a right one across a clear band at y = 0 (radiatorApart),
  // each needing a plausible size, a plane and flow entering that region's core through it (radiatorFlow); of those that
  // pass, the most negative centroid y is drawn (only its faces), square-on from the side the flow comes from. Only a sim
  // with no radiator region, or no face candidate at all, ends with no image and a source-bound RADIATOR_SKIP result
  // (radiatorSkip); a failed read or no passing candidate fails the job. STAR-free helpers; exportRadiator draws.
  static final String RADIATOR_STILL="radiator-stills-upstream-pressure",RADIATOR_VIEW="upstream",RADIATOR_IMAGE="stills/radiator-upstream.png";
  static final String RADIATOR_SKIP="no radiator face found",RADIATOR_REPORT="Radiator Upstream Mass Flow",RADIATOR_REGION_WORD="radiator",RADIATOR_BOUNDARY_WORD="upstream";
  static final double RADIATOR_CP_MIN=-1,RADIATOR_CP_MAX=1;
  static final int RADIATOR_CP_LABELS=11;
  static final String RADIATOR_CP_FORMAT="%.1f";
  // The face fills frame x RADIATOR_LEFT..RADIATOR_RIGHT or y RADIATOR_BOTTOM..RADIATOR_TOP, whichever binds, centred there.
  static final double RADIATOR_LEFT=.06,RADIATOR_RIGHT=.80,RADIATOR_BOTTOM=.08,RADIATOR_TOP=.90;
  static final double RADIATOR_LEGEND_X=.85,RADIATOR_LEGEND_Y=.15,RADIATOR_LEGEND_HEIGHT=.66,RADIATOR_LEGEND_WIDTH=.022,RADIATOR_LEGEND_TEXT_HEIGHT=.022;
  // Estimated legend box: labels right of the bar, title centred above it (about RADIATOR_TITLE_CHAR_WIDTH per character).
  static final double RADIATOR_LEGEND_LABEL_WIDTH=.05,RADIATOR_LEGEND_TITLE_ROOM=.045,RADIATOR_LEGEND_BELOW=.015,RADIATOR_TITLE_CHAR_WIDTH=.006;
  static final double RADIATOR_CONTEXT_DEPTH_M=.50,RADIATOR_CONTEXT_FRONT_M=-.002;
  static final double[] RADIATOR_CONTEXT_GREY={.80,.80,.80},RADIATOR_TEXT={.12,.15,.18};
  // A plausible face: its largest bounds extent RADIATOR_FACE_MIN_SPAN_M..RADIATOR_FACE_MAX_SPAN_M, its second at least
  // RADIATOR_FACE_MIN_WIDTH_M; and at least RADIATOR_MIN_FACES faces in its table (each of its left and right faces when split).
  static final double RADIATOR_FACE_MIN_SPAN_M=.03,RADIATOR_FACE_MAX_SPAN_M=1.5,RADIATOR_FACE_MIN_WIDTH_M=.02;
  static final int RADIATOR_MIN_FACES=20;
  // The camera stands this far from the face along its normal (parallel projection: distance only orders the depth).
  static final double RADIATOR_EYE_DISTANCE_M=1.0;
  // Face table row layout (radiatorFaceRows): x, y, z, value, weight, face area vector x, y, z, velocity x, y, z.
  static final int RADIATOR_ROW=11;
  // A part splits into a left and a right face only when the gap between its sides is more than this share of its y extent.
  static final double RADIATOR_SPLIT_BAND=.1;
  // The drawn surface's area must be the chosen face's within this fraction.
  static final double RADIATOR_DRAWN_AREA_TOLERANCE=.01;
  // The upstream check: the radiator core centre must lie more than RADIATOR_CORE_SIDE_M off the face plane, and at least
  // RADIATOR_MIN_THROUGH_FLOW of the area-weighted speed at the face must cross it into the core.
  static final double RADIATOR_CORE_SIDE_M=.001,RADIATOR_MIN_THROUGH_FLOW=.1;
  static boolean radiatorNamed(String name){return name!=null&&name.toLowerCase(Locale.ROOT).contains(RADIATOR_REGION_WORD);}
  static boolean radiatorUpstreamBoundary(String name){return name!=null&&name.toLowerCase(Locale.ROOT).contains(RADIATOR_BOUNDARY_WORD);}
  // Every region named like RADIATOR_REGION_WORD, in order (a full-domain car has a left and a right one).
  static List<Integer> radiatorRegions(List<String> regionNames){List<Integer> found=new ArrayList<>();for(int i=0;i<regionNames.size();i++)if(radiatorNamed(regionNames.get(i)))found.add(i);return found;}
  // Why the sim has no radiator to show (no region named like RADIATOR_REGION_WORD), or null when it has one or more.
  static String radiatorMissing(List<String> regionNames){return radiatorRegions(regionNames).isEmpty()?"the sim has no region named like \""+RADIATOR_REGION_WORD+"\"":null;}
  // Why bounds are not those of a plausible face, or null. No bounds is STAR's answer that the part has no faces (a rejection);
  // non-finite bounds are a failed read and throw, so the job fails and may be retried instead of reading as "no face".
  static String radiatorSizeRejected(double[] lower,double[] upper){
    if(lower==null||upper==null)return "no faces on the volume mesh";
    if(lower.length!=3||upper.length!=3)throw new IllegalStateException("Radiator face bounds unreadable");
    double[] size=new double[3];
    for(int a=0;a<3;a++){
      if(!Double.isFinite(lower[a])||!Double.isFinite(upper[a])||upper[a]<lower[a])throw new IllegalStateException("Radiator face bounds unreadable: "+Arrays.toString(lower)+" to "+Arrays.toString(upper));
      size[a]=upper[a]-lower[a];
    }
    double[] sorted=size.clone();Arrays.sort(sorted);
    if(sorted[2]<RADIATOR_FACE_MIN_SPAN_M||sorted[2]>RADIATOR_FACE_MAX_SPAN_M||sorted[1]<RADIATOR_FACE_MIN_WIDTH_M)return "implausible face size "+Arrays.toString(size)+" m";
    return null;
  }
  // Why a face candidate part is not used, or null: plausible bounds and a Pressure Coefficient that varies over it (a region
  // interface or a zero-area wall reads as one constant). A non-finite minimum or maximum is a failed read and throws.
  static String radiatorFaceRejected(double[] lower,double[] upper,double fieldMin,double fieldMax){
    String size=radiatorSizeRejected(lower,upper);
    if(size!=null)return size;
    if(!Double.isFinite(fieldMin)||!Double.isFinite(fieldMax))throw new IllegalStateException("Pressure Coefficient unreadable on a radiator face candidate: min "+fieldMin+", max "+fieldMax);
    if(fieldMax-fieldMin<=1e-9*Math.max(1,Math.abs(fieldMax)))return "Pressure Coefficient constant on it (a region interface or a zero-area wall reads this way)";
    return null;
  }
  // Face table rows {x, y, z, value, weight, area x, y, z, velocity x, y, z} from STAR's CSV export, columns found by name:
  // X, Y, Z, the field, the three face area vector components and the three velocity components, all required; the weight is the
  // face area. Every row must be complete and every required value finite: a short row or a non-finite value (a face whose field,
  // area or velocity could not be read) fails the job, so no check passes on the rest of a face. Only blank lines are ignored.
  static List<String> radiatorCsvCells(String line){List<String> cells=new ArrayList<>();for(String cell:line.split(",",-1))cells.add(cell.trim().replace("\"",""));return cells;}
  static int radiatorColumn(List<String> header,String axis){for(int i=0;i<header.size();i++){String h=header.get(i);if(h.equals(axis)||h.startsWith(axis+" ("))return i;}return -1;}
  static int radiatorColumnContaining(List<String> header,String part){for(int i=0;i<header.size();i++)if(header.get(i).contains(part))return i;return -1;}
  static List<double[]> radiatorFaceRows(List<String> lines,String field,String[] area,String[] velocity){
    if(area==null||velocity==null)throw new IllegalStateException("Radiator face table needs the face area and velocity columns");
    if(lines.isEmpty())throw new IllegalStateException("Radiator face table has no rows for a part with faces");
    List<String> header=radiatorCsvCells(lines.get(0));
    int[] at={radiatorColumn(header,"X"),radiatorColumn(header,"Y"),radiatorColumn(header,"Z"),radiatorColumnContaining(header,field),-1,
      radiatorColumnContaining(header,area[0]),radiatorColumnContaining(header,area[1]),radiatorColumnContaining(header,area[2]),
      radiatorColumnContaining(header,velocity[0]),radiatorColumnContaining(header,velocity[1]),radiatorColumnContaining(header,velocity[2])};
    for(int k=0;k<at.length;k++)if(k!=4&&at[k]<0)throw new IllegalStateException("Radiator face table columns not found in "+header);
    List<double[]> rows=new ArrayList<>();
    for(int i=1;i<lines.size();i++){
      if(lines.get(i).trim().isEmpty())continue;
      List<String> c=radiatorCsvCells(lines.get(i));
      if(c.size()<header.size())throw new IllegalStateException("Radiator face table row "+i+" is short: "+c.size()+" of "+header.size()+" values");
      double[] row=new double[RADIATOR_ROW];
      for(int k=0;k<RADIATOR_ROW;k++){
        if(k==4)continue;
        try{row[k]=Double.parseDouble(c.get(at[k]));}catch(NumberFormatException unreadable){row[k]=Double.NaN;}
        if(!Double.isFinite(row[k]))throw new IllegalStateException("Radiator face table row "+i+" has a non-finite "+header.get(at[k])+": "+c.get(at[k]));
      }
      row[4]=Math.sqrt(row[5]*row[5]+row[6]*row[6]+row[7]*row[7]);
      rows.add(row);
    }
    if(rows.isEmpty())throw new IllegalStateException("Radiator face table has no rows for a part with faces");
    return rows;
  }
  // True when every row carries the finite vector at offset (5: face area vector, 8: velocity).
  static boolean radiatorHasVector(List<double[]> rows,int offset){
    if(rows.isEmpty())return false;
    for(double[] r:rows){if(r.length<offset+3)return false;for(int k=offset;k<offset+3;k++)if(!Double.isFinite(r[k]))return false;}
    return true;
  }
  // Face-area-weighted statistics of the face values and the area-weighted centroid of the face centres.
  static Map<String,Object> radiatorFaceStats(List<double[]> rows){
    List<double[]> s=new ArrayList<>(rows);s.sort(Comparator.comparingDouble(r->r[3]));
    double total=0,mean=0;double[] c=new double[3];
    for(double[] r:s){total+=r[4];mean+=r[3]*r[4];c[0]+=r[0]*r[4];c[1]+=r[1]*r[4];c[2]+=r[2]*r[4];}
    if(!(total>0))throw new IllegalStateException("Radiator face table has no weight");
    mean/=total;c[0]/=total;c[1]/=total;c[2]/=total;
    double[] ps={.01,.05,.25,.5,.75,.95,.99};String[] keys={"p01","p05","p25","p50","p75","p95","p99"};
    Map<String,Object> m=map("faces",rows.size(),"weighted_by","face area","total_area_m2",total,
      "min",s.get(0)[3],"max",s.get(s.size()-1)[3],"mean",mean,"centroid_m",c);
    for(int k=0;k<ps.length;k++){double acc=0,target=ps[k]*total,value=s.get(s.size()-1)[3];for(double[] r:s){acc+=r[4];if(acc>=target){value=r[3];break;}}m.put(keys[k],value);}
    return m;
  }
  // The face plane's unit normal (either sign; radiatorFlow orients it), with no starting vector to depend on: the smallest
  // principal axis of the area-weighted face centres, in closed form, whenever the centres span a plane. Only when they do not
  // (all on a line or at one point) the area-weighted mean of the face normals (the sum of STAR's face area vectors); when that
  // is zero or unreadable too, it throws (the job fails).
  static double[] radiatorPlaneNormal(List<double[]> rows,double[] centroid){
    double[] fitted=radiatorCovarianceNormal(rows,centroid);
    if(fitted!=null)return fitted;
    if(!radiatorHasVector(rows,5))throw new IllegalStateException("Radiator face centres have no plane and the face areas are unreadable");
    double[] sum=new double[3];for(double[] r:rows){sum[0]+=r[5];sum[1]+=r[6];sum[2]+=r[7];}
    if(!(dot(sum,sum)>0))throw new IllegalStateException("Radiator face centres have no plane and the face area vectors cancel");
    return unit(sum);
  }
  static String radiatorNormalMethod(List<double[]> rows){
    return radiatorCovarianceNormal(rows,(double[])radiatorFaceStats(rows).get("centroid_m"))!=null?"smallest principal axis of the face centres (closed-form eigenvector)"
      :"area-weighted mean of the face normals (the face centres have no plane)";
  }
  // The eigenvector of the weighted centre covariance A with the smallest eigenvalue: eigenvalues by the trigonometric closed form
  // for a symmetric 3x3, then the largest cross product of two rows of (A - smallest*I)/largest (rank 2, so that is its null
  // vector), normalised directly. Degeneracy is judged only from the eigenvalues relative to the largest, never from a length,
  // so the face size does not matter: centres on a line (the middle eigenvalue not above the smallest by 1e-6 of the largest)
  // or at one point have no plane: null.
  static double[] radiatorCovarianceNormal(List<double[]> rows,double[] centroid){
    double[][] a=new double[3][3];double weight=0;
    for(double[] r:rows){double[] d={r[0]-centroid[0],r[1]-centroid[1],r[2]-centroid[2]};weight+=r[4];for(int i=0;i<3;i++)for(int j=0;j<3;j++)a[i][j]+=r[4]*d[i]*d[j];}
    if(!(weight>0))throw new IllegalStateException("Radiator face table has no weight");
    for(int i=0;i<3;i++)for(int j=0;j<3;j++)a[i][j]/=weight;
    double q=(a[0][0]+a[1][1]+a[2][2])/3,off=a[0][1]*a[0][1]+a[0][2]*a[0][2]+a[1][2]*a[1][2];
    double p=Math.sqrt(((a[0][0]-q)*(a[0][0]-q)+(a[1][1]-q)*(a[1][1]-q)+(a[2][2]-q)*(a[2][2]-q)+2*off)/6);
    if(!(p>0))return null;
    double[][] b=new double[3][3];for(int i=0;i<3;i++)for(int j=0;j<3;j++)b[i][j]=(a[i][j]-(i==j?q:0))/p;
    double det=b[0][0]*(b[1][1]*b[2][2]-b[1][2]*b[2][1])-b[0][1]*(b[1][0]*b[2][2]-b[1][2]*b[2][0])+b[0][2]*(b[1][0]*b[2][1]-b[1][1]*b[2][0]);
    double phi=Math.acos(Math.max(-1,Math.min(1,det/2)))/3;
    double largest=q+2*p*Math.cos(phi),smallest=q+2*p*Math.cos(phi+2*Math.PI/3),middle=3*q-largest-smallest;
    if(!(middle-smallest>1e-6*largest))return null;
    double[][] m=new double[3][3];for(int i=0;i<3;i++)for(int j=0;j<3;j++)m[i][j]=(a[i][j]-(i==j?smallest:0))/largest;
    double[] best=null;double bestNorm=-1;
    for(int i=0;i<3;i++)for(int j=i+1;j<3;j++){double[] c=cross(m[i],m[j]);double n=dot(c,c);if(n>bestNorm){bestNorm=n;best=c;}}
    double n=Math.sqrt(bestNorm);
    if(!(n>0)||!Double.isFinite(n))return null;
    return new double[]{best[0]/n,best[1]/n,best[2]/n};
  }
  // The largest distance of a face centre from the fitted plane: a flat face reads about 0.
  static double radiatorPlaneSpread(List<double[]> rows,double[] centroid,double[] normal){
    double spread=0;for(double[] r:rows)spread=Math.max(spread,Math.abs((r[0]-centroid[0])*normal[0]+(r[1]-centroid[1])*normal[1]+(r[2]-centroid[2])*normal[2]));return spread;
  }
  // {lower, upper} corners of the face centres.
  static double[][] radiatorExtent(List<double[]> rows){
    double[] lo={Double.POSITIVE_INFINITY,Double.POSITIVE_INFINITY,Double.POSITIVE_INFINITY},hi={Double.NEGATIVE_INFINITY,Double.NEGATIVE_INFINITY,Double.NEGATIVE_INFINITY};
    for(double[] r:rows)for(int a=0;a<3;a++){lo[a]=Math.min(lo[a],r[a]);hi[a]=Math.max(hi[a],r[a]);}
    return new double[][]{lo,hi};
  }
  // A part's faces split into a left (centroid y < 0) and a right (centroid y > 0) face only when both hold: its face centroids
  // lie on both sides of y = 0 (radiatorBothSides), and b - a is more than RADIATOR_SPLIT_BAND times the part's y extent (its
  // bounds), where a is the largest y the left faces reach and b the smallest y the right faces reach, from STAR's bounds of
  // each side (the faces' own extents, never estimated from centroids or areas). Nothing else ever splits a part, so the answer
  // does not depend on the cells.
  static boolean radiatorBothSides(List<double[]> rows){boolean left=false,right=false;for(double[] r:rows){left|=r[1]<0;right|=r[1]>0;}return left&&right;}
  static boolean radiatorApart(double leftUpper,double rightLower,double partLower,double partUpper){
    if(!Double.isFinite(leftUpper)||!Double.isFinite(rightLower)||!Double.isFinite(partLower)||!Double.isFinite(partUpper)||!(partUpper>partLower))
      throw new IllegalStateException("Radiator face side bounds unreadable: left up to "+leftUpper+", right from "+rightLower+", part "+partLower+" to "+partUpper);
    return rightLower-leftUpper>RADIATOR_SPLIT_BAND*(partUpper-partLower);
  }
  static List<List<double[]>> radiatorSides(List<double[]> rows){List<double[]> l=new ArrayList<>(),r=new ArrayList<>();for(double[] row:rows)(row[1]<0?l:r).add(row);return List.of(l,r);}
  // The radiator region a face belongs to: its own region when that is a radiator region, else the one radiator region its
  // interfaces reach (interfaceRegions: both regions of every interface of the boundary). No radiator region, or more than one,
  // cannot be told and throws (the job fails): never guessed by distance.
  static Map<String,Object> radiatorOwner(String face,String region,List<String> interfaceRegions,List<String> radiators){
    if(radiators.contains(region))return map("radiator_region",region,"how","a boundary of the radiator region");
    Set<String> across=new LinkedHashSet<>();for(String other:interfaceRegions)if(radiators.contains(other))across.add(other);
    if(across.size()==1)return map("radiator_region",across.iterator().next(),"how","a boundary of region \""+region+"\" on an interface with the radiator region");
    throw new IllegalStateException("The radiator region face \""+face+"\" belongs to cannot be told: its region \""+region+"\" is not a radiator region and its interfaces reach "+(across.isEmpty()?"no radiator region":across.toString()));
  }
  // Of several usable upstream faces, the one whose centroid has the most negative y: the side a half-car run has.
  static int radiatorChoose(List<double[]> centroids){
    if(centroids.isEmpty())throw new IllegalStateException("No radiator face to choose");
    int best=0;for(int i=1;i<centroids.size();i++)if(centroids.get(i)[1]<centroids.get(best)[1])best=i;return best;
  }
  // The drawn surface must be the chosen face: its area (STAR's sum over what the still draws) within RADIATOR_DRAWN_AREA_TOLERANCE
  // of the chosen face's area from its face table; anything else fails the job.
  static Map<String,Object> radiatorDrawnArea(double drawn,double chosen){
    if(!Double.isFinite(drawn)||!Double.isFinite(chosen)||!(chosen>0)||Math.abs(drawn-chosen)>RADIATOR_DRAWN_AREA_TOLERANCE*chosen)
      throw new IllegalStateException("Radiator still draws "+drawn+" m^2 but the chosen face is "+chosen+" m^2 (tolerance "+RADIATOR_DRAWN_AREA_TOLERANCE+")");
    return map("drawn_area_m2",drawn,"chosen_area_m2",chosen,"relative_difference",(drawn-chosen)/chosen,"tolerance",RADIATOR_DRAWN_AREA_TOLERANCE);
  }
  // Is this face upstream, from the solution and not from its name? Flow must enter the radiator core through it. The plane normal
  // is pointed into the core (towards the side of the face plane the bounds centre of the radiator region the face belongs to lies
  // on; within RADIATOR_CORE_SIDE_M of
  // the plane that cannot be told), then the face-area-weighted normal velocity (the volumetric flow through the face, into the
  // core) is compared with the total area-weighted speed: at least RADIATOR_MIN_THROUGH_FLOW of it must cross into the core. A
  // downstream face has the flow leaving the core instead; a face the flow runs along has too little crossing it. The normal
  // component counts only flow through the face, so flow along it (or towards an off-axis core centre) cannot pass. The camera
  // then stands on the side the flow comes from: direction_to_camera, against the normal into the core. The check is weighted by
  // face area, so it needs the face area vectors and the velocity on every face; without them it throws (the job fails).
  static Map<String,Object> radiatorFlow(List<double[]> rows,double[] centroid,double[] normal,double[] core){
    finite(centroid);finite(normal);finite(core);
    if(!radiatorHasVector(rows,5))throw new IllegalStateException("Radiator face areas unreadable: the flow through the face cannot be checked");
    if(!radiatorHasVector(rows,8))throw new IllegalStateException("Radiator face velocity unreadable: the flow through the face cannot be checked");
    double[] n=unit(normal);
    double side=(core[0]-centroid[0])*n[0]+(core[1]-centroid[1])*n[1]+(core[2]-centroid[2])*n[2];
    Map<String,Object> m=map("radiator_core_centre_m",core,"core_distance_from_plane_m",Math.abs(side));
    if(Math.abs(side)<=RADIATOR_CORE_SIDE_M){m.put("rejected","radiator core centre within "+RADIATOR_CORE_SIDE_M+" m of the face plane: which side is upstream cannot be told");return m;}
    if(side<0)n=new double[]{-n[0],-n[1],-n[2]};
    double through=0,total=0;
    for(double[] r:rows){through+=r[4]*(r[8]*n[0]+r[9]*n[1]+r[10]*n[2]);total+=r[4]*Math.sqrt(r[8]*r[8]+r[9]*r[9]+r[10]*r[10]);}
    m.put("normal_into_core",n);m.put("flow_into_core",through);m.put("flow_units","m^3/s (face area x normal velocity)");
    if(!(total>0)){m.put("rejected","no flow at the face");return m;}
    double fraction=through/total;m.put("through_flow_fraction",fraction);
    if(fraction<=-RADIATOR_MIN_THROUGH_FLOW){m.put("rejected","the flow leaves the radiator core through it (a downstream face)");return m;}
    if(fraction<RADIATOR_MIN_THROUGH_FLOW){m.put("rejected","too little flow crosses it into the radiator core");return m;}
    m.put("upstream",true);m.put("direction_to_camera",new double[]{-n[0],-n[1],-n[2]});
    return m;
  }
  // Square-on parallel view of the face from towardCamera (the side the flow comes from, radiatorFlow). Up is +Z projected onto
  // the plane (+X when the face is near horizontal). The face's projected extent fills frame x RADIATOR_LEFT..RADIATOR_RIGHT or
  // y RADIATOR_BOTTOM..RADIATOR_TOP, whichever binds first, centred there.
  static Map<String,Object> radiatorCamera(List<double[]> rows,double[] centroid,double[] towardCamera){
    finite(centroid);finite(towardCamera);
    double[] normal=unit(towardCamera);
    double[] up=Math.abs(normal[2])>.95?new double[]{1,0,0}:unit(new double[]{-normal[2]*normal[0],-normal[2]*normal[1],1-normal[2]*normal[2]});
    double[] right=unit(cross(new double[]{-normal[0],-normal[1],-normal[2]},up));
    double umin=Double.POSITIVE_INFINITY,umax=Double.NEGATIVE_INFINITY,vmin=Double.POSITIVE_INFINITY,vmax=Double.NEGATIVE_INFINITY;
    for(double[] r:rows){double[] d={r[0]-centroid[0],r[1]-centroid[1],r[2]-centroid[2]};double u=dot(d,right),v=dot(d,up);umin=Math.min(umin,u);umax=Math.max(umax,u);vmin=Math.min(vmin,v);vmax=Math.max(vmax,v);}
    if(!(umax>umin)||!(vmax>vmin))throw new IllegalStateException("Radiator face has no extent on screen");
    double aspect=(double)WIDTH/HEIGHT;
    double widthScale=(umax-umin)/(2*aspect*(RADIATOR_RIGHT-RADIATOR_LEFT)),heightScale=(vmax-vmin)/(2*(RADIATOR_TOP-RADIATOR_BOTTOM)),scale=Math.max(widthScale,heightScale);
    double uc=(umin+umax)/2,vc=(vmin+vmax)/2,frameCx=(RADIATOR_LEFT+RADIATOR_RIGHT)/2,frameCy=(RADIATOR_BOTTOM+RADIATOR_TOP)/2;
    double[] focal=new double[3],eye=new double[3];
    for(int a=0;a<3;a++){focal[a]=centroid[a]+(uc-(frameCx-.5)*2*scale*aspect)*right[a]+(vc-(frameCy-.5)*2*scale)*up[a];eye[a]=focal[a]+normal[a]*RADIATOR_EYE_DISTANCE_M;}
    finite(focal);finite(eye);
    double fillX=(umax-umin)/(2*aspect*scale),fillY=(vmax-vmin)/(2*scale);
    double[] faceFrame={frameCx-fillX/2,frameCx+fillX/2,frameCy-fillY/2,frameCy+fillY/2};
    return map("view",RADIATOR_VIEW,"direction_to_camera",normal,"up",up,"right",right,"camera_focal",focal,"camera_eye",eye,"parallel_scale",scale,
      "fit_binding",widthScale>=heightScale?"face_width":"face_height","face_screen_extent_m",new double[]{umax-umin,vmax-vmin},
      "face_frame_x0_x1_y0_y1",faceFrame,"frame_x0_x1_y0_y1",new double[]{RADIATOR_LEFT,RADIATOR_RIGHT,RADIATOR_BOTTOM,RADIATOR_TOP},
      "side_rule","the side the flow comes from: against the face normal into the radiator core, where the flow is checked to enter");
  }
  // STAR's expression for the signed distance from the face plane, positive towards the camera.
  static String radiatorPlaneDistance(double[] normal,double[] centroid){
    return String.format(Locale.ROOT,"$$Position[0]*(%.12g)+$$Position[1]*(%.12g)+$$Position[2]*(%.12g)-(%.12g)",normal[0],normal[1],normal[2],dot(centroid,normal));
  }
  static double[] radiatorLegendBox(String title){
    double centre=RADIATOR_LEGEND_X+RADIATOR_LEGEND_WIDTH/2,half=title.length()*RADIATOR_TITLE_CHAR_WIDTH/2;
    return new double[]{Math.min(RADIATOR_LEGEND_X,centre-half),Math.max(RADIATOR_LEGEND_X+RADIATOR_LEGEND_WIDTH+RADIATOR_LEGEND_LABEL_WIDTH,centre+half),
      RADIATOR_LEGEND_Y-RADIATOR_LEGEND_BELOW,RADIATOR_LEGEND_Y+RADIATOR_LEGEND_HEIGHT+RADIATOR_LEGEND_TITLE_ROOM};
  }
  // The legend's estimated box must stay in the image, clear of the face as framed and of the axis triad.
  static Map<String,Object> radiatorLegend(String title,double[] faceFrame){
    double[] box=radiatorLegendBox(title);
    if(box[0]<0||box[1]>1||box[2]<0||box[3]>1)throw new IllegalStateException("Radiator still legend leaves the image: "+Arrays.toString(box));
    if(overlaps(box,faceFrame))throw new IllegalStateException("Radiator still legend overlaps the face: "+Arrays.toString(box));
    if(overlaps(box,STILLS_TRIAD_BOX))throw new IllegalStateException("Radiator still legend overlaps the axis triad: "+Arrays.toString(box));
    return map("orientation","vertical","x",RADIATOR_LEGEND_X,"y",RADIATOR_LEGEND_Y,"height",RADIATOR_LEGEND_HEIGHT,"width",RADIATOR_LEGEND_WIDTH,
      "label_height",RADIATOR_LEGEND_TEXT_HEIGHT,"title_height",RADIATOR_LEGEND_TEXT_HEIGHT,"labels",RADIATOR_CP_LABELS,"format",RADIATOR_CP_FORMAT,"title",title,
      "box_x0_x1_y0_y1",box,"face_frame_x0_x1_y0_y1",faceFrame,"triad_box_x0_x1_y0_y1",STILLS_TRIAD_BOX);
  }
  // End radiator face helpers
  public void execute() {try {export();}catch(Exception e){throw new RuntimeException(e);}}
  private static boolean autoAccept(){return "1".equals(System.getenv("AERO_AUTO_ACCEPT"));}
  // Scene-only sample in STAR frame fractions (x right, y up): skip the
  // bottom annotation band (y<.14), the lower-left axis triad (x<.13, y<.24,
  // as STILLS_TRIAD_BOX) and the legend column from legendX-.02 to legendX+.25
  // (bar, labels and title), so overlays alone can never pass.
  static boolean sceneSample(double x,double y,double legendX){return y>=.14&&y<=.98&&x>=.02&&x<=.98&&!(x<.13&&y<.24)&&(x<legendX-.02||x>legendX+.25);}
  private static void acceptImage(Path path,double legendX) throws Exception {
    java.awt.image.BufferedImage image=javax.imageio.ImageIO.read(path.toFile());
    if(image==null||image.getWidth()!=WIDTH||image.getHeight()!=HEIGHT)throw new IllegalStateException("Invalid automatic render dimensions");
    // Reject near-uniform scenes even if the legend/annotation rendered.
    double sum=0,squares=0;int samples=0;
    for(int y=0;y<HEIGHT;y+=16)for(int x=0;x<WIDTH;x+=16){
      if(!sceneSample((x+.5)/WIDTH,1-(y+.5)/HEIGHT,legendX))continue;
      int rgb=image.getRGB(x,y);double value=(((rgb>>16)&255)+((rgb>>8)&255)+(rgb&255))/3.0;
      sum+=value;squares+=value*value;samples++;
    }
    if(samples<1000||squares/samples-Math.pow(sum/samples,2)<4)throw new IllegalStateException("Automatic render is near uniform");
  }
  private static void acceptedConfig(Path out,String fingerprint) throws Exception {
    if(autoAccept()){
      if(!sha(Files.readAllBytes(out.resolve("render-config.json"))).equals(fingerprint))throw new IllegalStateException("Automatic config changed");
      Files.writeString(out.resolve("machine-accepted"),fingerprint+"\n");
    }
  }
  // End automatic acceptance helpers
  // Effective sweep contour style (#167). STAR 20.04 resolves the effective style only when
  // it draws; Scene.initializeAndWait() does nothing. On 65135225 (Fir job 2378972) a new
  // displayer set to Smooth Filled still reported Filled after initializeAndWait, camera
  // and label, and Smooth Filled only after the first print. So a pre-print value that is
  // not Smooth Filled (stale or UNKNOWN) defers the check to just after the first frame is
  // printed, which must then report Smooth Filled. Plain ints keep this STAR-free.
  static boolean smoothFilledConfirmed(int effective,String effectiveName,int smooth,boolean afterFirstFrame){
    if(effective==smooth)return true;
    if(!afterFirstFrame)return false;
    throw new IllegalStateException("Sweep effective contour style must be Smooth Filled; STAR reports "+effectiveName+" after the first frame");
  }
  // End effective contour style helper
  // Cp sweep helpers (STAR-free; tests bind them). The cp-sweep target (the team, 2026-11-26) exports the saved "Cp vs x" XY
  // plot at every Y station: the plot's own plane sections, all moved to each station together. Packing and CSV rules
  // mirror postprocess/shared/cp-sweep-model.mjs (packPoints, parsePlotCsv).
  static final String CP_SWEEP="cp-sweep",CP_STATIONS_FILE="cp-sweep-stations.json",CP_REFERENCE_FILE="cp-sweep-reference.csv",CP_MANIFEST="cp-sweep-manifest.json",CP_PARAMETER="Cp_Plot_Y";
  static final double CP_DY=.01,CP_EDGE_INSET=.0005,CP_QUANT_X=1e-4,CP_QUANT_VALUE=1e-3,CP_SIDE_TOLERANCE=.005;
  static final int CP_MAX_STATIONS=400,CP_MAX_POINTS=200000,CP_INT16=32767;
  // Station y values in micrometres: the dy grid strictly inside [lo + inset, hi - inset] (a plane on a part's edge, such
  // as a half car's symmetry plane, cuts a degenerate section), plus every finite extra (the saved plane y, Cp_Plot_Y).
  static long[] cpStations(double lo,double hi,double dy,double inset,double... extras){
    if(!(Double.isFinite(lo)&&Double.isFinite(hi)&&hi>lo))throw new IllegalStateException("Cp sweep needs a finite y extent with upper above lower, got "+lo+" to "+hi);
    if(!(dy>=5e-4&&dy<=1))throw new IllegalStateException("Cp sweep spacing out of bounds: "+dy);
    TreeSet<Long> um=new TreeSet<>();
    long k0=(long)Math.ceil((lo+inset)/dy-1e-9),k1=(long)Math.floor((hi-inset)/dy+1e-9);
    if(k1-k0+1>CP_MAX_STATIONS)throw new IllegalStateException("Cp sweep would need "+(k1-k0+1)+" stations, more than "+CP_MAX_STATIONS);
    for(long k=k0;k<=k1;k++)um.add(Math.round(k*dy*1e6));
    for(double extra:extras)if(Double.isFinite(extra))um.add(Math.round(extra*1e6));
    if(um.isEmpty()||um.size()>CP_MAX_STATIONS)throw new IllegalStateException("Cp sweep station count out of bounds: "+um.size());
    long[] out=new long[um.size()];int i=0;for(long v:um)out[i++]=v;return out;
  }
  // "half" when the parts touch y=0 from one side within tolerance (a half-car model), "full" when they reach both sides.
  static String cpDomain(double lo,double hi,double tolerance){
    if(lo<-tolerance&&hi>tolerance)return "full";
    if(Math.abs(hi)<=tolerance||Math.abs(lo)<=tolerance)return "half";
    return "one-side";
  }
  private static List<String> cpCells(String line){
    List<String> out=new ArrayList<>();StringBuilder cur=new StringBuilder();boolean quoted=false;
    for(char c:line.toCharArray()){if(c=='"')quoted=!quoted;else if(c==','&&!quoted){out.add(cur.toString());cur.setLength(0);}else cur.append(c);}
    out.add(cur.toString());return out;
  }
  // A STAR 20.04 XY plot CSV: quoted header, then (x, value) column pairs per data set. STAR pads a shorter set to the
  // longest by repeating its last point and writes null for an empty set; both are removed. Labels get each pair's data
  // set name (the header before ": "); padding gets the dropped repeats per set. A genuine run of identical final points looks
  // the same as padding; dropping exact copies of the last point loses no drawn dot, and the reference is parsed the same way.
  static List<double[]> cpParseCsv(String text,List<String> labels,List<Integer> padding){
    String[] rows=text.replace("\r","").split("\n");
    if(rows.length==0||rows[0].isEmpty())throw new IllegalStateException("Empty plot export");
    List<String> header=cpCells(rows[0]);
    if(header.size()%2!=0)throw new IllegalStateException("Plot export has an odd number of columns");
    List<List<Double>> sets=new ArrayList<>();
    for(int c=0;c<header.size();c+=2){int colon=header.get(c).lastIndexOf(": ");labels.add(colon>0?header.get(c).substring(0,colon):header.get(c));sets.add(new ArrayList<>());}
    for(int r=1;r<rows.length;r++){
      if(rows[r].isEmpty())continue;
      List<String> row=cpCells(rows[r]);
      for(int s=0;s<sets.size();s++){
        if(2*s+1>=row.size())continue;
        String x=row.get(2*s).strip(),v=row.get(2*s+1).strip();
        if(x.isEmpty()||v.isEmpty()||x.equals("null")||v.equals("null"))continue;
        double xn,vn;
        try{xn=Double.parseDouble(x);vn=Double.parseDouble(v);}catch(NumberFormatException e){throw new IllegalStateException("Non-numeric cell in plot export row "+(r+1));}
        if(!Double.isFinite(xn)||!Double.isFinite(vn))throw new IllegalStateException("Non-finite cell in plot export row "+(r+1));
        sets.get(s).add(xn);sets.get(s).add(vn);
      }
    }
    List<double[]> out=new ArrayList<>();
    for(List<Double> p:sets){
      int end=p.size();
      while(end>=4&&p.get(end-4).equals(p.get(p.size()-2))&&p.get(end-3).equals(p.get(p.size()-1)))end-=2;
      padding.add((p.size()-end)/2);
      double[] a=new double[end];for(int i=0;i<end;i++)a[i]=p.get(i);out.add(a);
    }
    return out;
  }
  // Interleaved (x, value) as base64 little-endian int16 of round(x / qx), round(value / qv).
  // Out-of-range x and non-finite points fail; out-of-range Cp values clip to +/-CP_INT16 and increment clipped[0] (#316).
  static String cpPack(double[] points,double qx,double qv){return cpPack(points,qx,qv,null);}
  static String cpPack(double[] points,double qx,double qv,int[] clipped){
    if(points.length%2!=0||points.length/2>CP_MAX_POINTS)throw new IllegalStateException("Cp sweep point count out of bounds");
    java.nio.ByteBuffer b=java.nio.ByteBuffer.allocate(points.length*2).order(java.nio.ByteOrder.LITTLE_ENDIAN);
    for(int i=0;i<points.length;i++){
      if(!Double.isFinite(points[i]))throw new IllegalStateException("Non-finite Cp sweep point");
      long q=Math.round(points[i]/(i%2==0?qx:qv));
      if(q>CP_INT16||q<-CP_INT16){
        if(i%2==0)throw new IllegalStateException("x "+points[i]+" does not fit the Cp sweep quantisation");
        q=q>CP_INT16?CP_INT16:-CP_INT16;
        if(clipped!=null&&clipped.length>0)clipped[0]++;
      }
      b.putShort((short)q);
    }
    return Base64.getEncoder().encodeToString(b.array());
  }
  // Choose one qualifying Cp plot: 0 -> -1 (affirmative absence, skip); 1 -> 0; >1 -> unique index titled/named Cp, else throw (#308).
  static int cpSelectPlot(List<String> names,List<String> titles){
    if(names.isEmpty())return -1;
    if(names.size()==1)return 0;
    int match=-1,matches=0;
    for(int i=0;i<names.size();i++){
      String t=String.valueOf(titles.get(i))+" "+names.get(i);
      if(t.toLowerCase(Locale.ROOT).contains("cp")){match=i;matches++;}
    }
    if(matches==1)return match;
    throw new IllegalStateException("Several saved Cp plots qualify and none is the only one titled Cp: "+names);
  }
  // The x axis of a qualifying Cp plot: STAR's DIRECTION mode along Laboratory +x, the streamwise position (review of PR #290:
  // a saved Cp vs z plot would otherwise be published as Cp vs x). null when it is; else why not.
  static String cpStreamwise(String mode,double[] direction){
    if(!"DIRECTION".equals(mode))return "x axis is "+mode+", not a position along a direction";
    if(direction==null||direction.length!=3)return "x axis has no direction";
    double len=Math.sqrt(direction[0]*direction[0]+direction[1]*direction[1]+direction[2]*direction[2]);
    if(!(len>0)||!Double.isFinite(len)||Math.abs(direction[0]/len-1)>1e-8)return "x axis is along "+Arrays.toString(direction)+", not the streamwise [1, 0, 0]";
    return null;
  }
  // Cp_Plot_Y counts only inside the usable station interval [lo + inset, hi - inset] (review of PR #290: a stale 0 on a half
  // car would start the page on the degenerate symmetry plane). y = 0 is usable for a full domain, which spans it.
  static boolean cpParameterUsable(double y,double lo,double hi,double inset){
    return Double.isFinite(y)&&y>=lo+inset-1e-9&&y<=hi-inset+1e-9;
  }
  static List<Object> cpObjects(Object selector){
    if(selector==null)throw new IllegalStateException("Null plot object selector");
    java.lang.reflect.Method m;
    try{m=selector.getClass().getMethod("getObjects");}catch(NoSuchMethodException e){throw new IllegalStateException("Selector has no getObjects method: "+selector.getClass().getName(),e);}
    Object v;
    try{v=m.invoke(selector);}catch(ReflectiveOperationException e){throw new IllegalStateException("Failed to read getObjects on "+selector.getClass().getName(),e);}
    if(!(v instanceof Collection))throw new IllegalStateException("Unexpected getObjects result on "+selector.getClass().getName()+": "+(v==null?"null":v.getClass().getName()));
    return new ArrayList<Object>((Collection<?>)v);
  }
  static List<Object> cpPartGroupObjects(Object ds){
    if(ds==null)throw new IllegalStateException("Null plot data set");
    java.lang.reflect.Method m;
    try{m=ds.getClass().getMethod("getPartGroup");}catch(NoSuchMethodException e){return new ArrayList<>();}
    Object group;
    try{group=m.invoke(ds);}catch(ReflectiveOperationException e){throw new IllegalStateException("Failed to read getPartGroup on "+ds.getClass().getName(),e);}
    if(group==null)throw new IllegalStateException("Unexpected null part group on "+ds.getClass().getName());
    return cpObjects(group);
  }
  // End Cp sweep helpers
  private static List<Object> cpDataSets(StarPlot plot){
    List<Object> list=new ArrayList<>();
    Method m;
    try{m=plot.getClass().getMethod("getDataSeriesOrder");}catch(NoSuchMethodException e){return list;}
    Object order;
    try{order=m.invoke(plot);}catch(ReflectiveOperationException e){throw new IllegalStateException("Failed to read data sets of plot "+plot.getPresentationName(),e);}
    if(!(order instanceof Collection))throw new IllegalStateException("Unexpected data sets result on plot "+plot.getPresentationName()+": "+(order==null?"null":order.getClass().getName()));
    list.addAll((Collection<?>)order);
    return list;
  }
  private static Object cpCall(Object o,String name){
    if(o==null)return null;
    Method m;
    try{m=o.getClass().getMethod(name);}catch(NoSuchMethodException e){return null;}
    try{return m.invoke(o);}catch(ReflectiveOperationException e){throw new IllegalStateException("Failed to read "+name+" on "+o.getClass().getName(),e);}
  }
  private static void cpExportPlot(StarPlot plot,Path file) throws Exception {
    Method two=null,one=null;
    for(Method m:plot.getClass().getMethods()){
      if(!m.getName().equals("export"))continue;
      Class<?>[] t=m.getParameterTypes();
      if(t.length==2&&t[0]==String.class&&t[1]==String.class)two=m;
      if(t.length==1&&t[0]==String.class)one=m;
    }
    if(two!=null)two.invoke(plot,file.toString(),",");else if(one!=null)one.invoke(plot,file.toString());
    else throw new IllegalStateException("Plot has no CSV export method: "+plot.getClass().getName());
    if(!Files.isRegularFile(file)||Files.size(file)==0)throw new IllegalStateException("Plot export wrote nothing");
  }
  // One saved data set: the plane section it shows, its y-axis field and its STAR symbol colour; null when not a Y-normal
  // Laboratory plane section series. why gets the reason.
  private static Map<String,Object> cpSeries(Object ds,List<PlaneSection> sections,List<String> why){
    List<Object> parts=cpPartGroupObjects(ds);
    String name=ds instanceof ClientServerObject?((ClientServerObject)ds).getPresentationName():String.valueOf(ds);
    if(parts.size()!=1||!(parts.get(0) instanceof PlaneSection)){why.add(name+": not one plane section");return null;}
    PlaneSection section=(PlaneSection)parts.get(0);
    if(!(section.getCoordinateSystem() instanceof LabCoordinateSystem)){why.add(name+": section not in Laboratory coordinates");return null;}
    double[] n=section.getOrientationCoordinate().getSIValue().toDoubleArray();double len=Math.sqrt(n[0]*n[0]+n[1]*n[1]+n[2]*n[2]);
    if(!(len>0)||Math.abs(Math.abs(n[1])/len-1)>1e-8){why.add(name+": section normal is not along y");return null;}
    Map<String,Object> s=map("data_set",name,"series_name",String.valueOf(cpCall(ds,"getSeriesName")),"section",section.getPresentationName());
    List<Object> inputs=new ArrayList<>();for(Object o:cpObjects(section.getInputParts()))inputs.add(o instanceof ClientServerObject?((ClientServerObject)o).getPresentationName():String.valueOf(o));
    s.put("input_parts",inputs);
    if(ds instanceof ClientServerObject)for(Object child:((ClientServerObject)ds).getChildren()){
      String kind=child.getClass().getSimpleName();
      if(kind.equals("PartAxisType")){
        String axisName=((ClientServerObject)child).getPresentationName();
        if(child instanceof ClientServerObject)for(Object g:((ClientServerObject)child).getChildren()){
          Object f=cpCall(g,"getFieldFunction");
          if(f instanceof FieldFunction&&axisName.startsWith("Left")){
            FieldFunction field=(FieldFunction)f;s.put("field_function",field.getPresentationName());s.put("function_name",field.getFunctionName());
            if(field instanceof UserFieldFunction)s.put("definition",((UserFieldFunction)field).getDefinition());
          }
          if(g instanceof VectorPhysicalQuantity&&axisName.startsWith("Bottom"))s.put("x_direction",((VectorPhysicalQuantity)g).getSIVector().toDoubleArray());
        }
        s.put(axisName.startsWith("Bottom")?"x_mode":"y_mode",String.valueOf(cpCall(child,"getMode")));
      } else if(kind.startsWith("SymbolStyle")){
        Object c=cpCall(child,"getColor");
        if(c instanceof java.awt.Color){java.awt.Color k=(java.awt.Color)c;s.put("symbol_color",String.format(Locale.ROOT,"#%02x%02x%02x",k.getRed(),k.getGreen(),k.getBlue()));}
      }
    }
    if(!s.containsKey("field_function")){why.add(name+": no y-axis field function");return null;}
    String streamwise=cpStreamwise((String)s.get("x_mode"),(double[])s.get("x_direction"));
    if(streamwise!=null){why.add(name+": "+streamwise);return null;}
    sections.add(section);
    return s;
  }
  // Writes the skip or the sweep. A sim without one qualifying saved plot completes with status "skipped" and its reason,
  // so the run's other media targets are never affected and nothing is retried.
  private void exportCpSweep(Simulation sim,FvRepresentation volume,Path out,String mode,String targetHash,int iteration,Path source,Path staged) throws Exception {
    Map<String,Object> config=map("schema",1,"sweep_id",CP_SWEEP,"source_sha256",SOURCE_SHA,"source_path",source.toString(),"source_job",source.getParent().getFileName().toString(),"source_bytes",Files.size(staged),"iteration",iteration,"cells",volume.getCellCount(),
      "target_contract_sha256",targetHash);
    // Candidates: every XY plot whose data sets are all Y-normal Laboratory plane sections, with a Pressure Coefficient series.
    List<Object> inspected=new ArrayList<>();List<StarPlot> candidates=new ArrayList<>();Map<StarPlot,List<Object>> seriesOf=new IdentityHashMap<>();Map<StarPlot,List<PlaneSection>> sectionsOf=new IdentityHashMap<>();
    for(StarPlot plot:sim.getPlotManager().getObjects()){
      List<Object> sets=cpDataSets(plot);List<String> why=new ArrayList<>();List<Object> series=new ArrayList<>();List<PlaneSection> sections=new ArrayList<>();
      for(Object ds:sets){Map<String,Object> s=cpSeries(ds,sections,why);if(s!=null)series.add(s);}
      boolean cp=series.stream().anyMatch(s->"PressureCoefficient".equals(((Map<?,?>)s).get("function_name")));
      Set<Long> ys=new TreeSet<>();for(PlaneSection p:sections)ys.add(Math.round(p.getOriginCoordinate().getSIValue().toDoubleArray()[1]*1e6));
      if(!sets.isEmpty()&&why.isEmpty()&&cp&&ys.size()==1){candidates.add(plot);seriesOf.put(plot,series);sectionsOf.put(plot,sections);}
      else if(!sets.isEmpty()&&why.isEmpty()&&cp)why.add("plane sections saved at different y: "+ys+" um");
      else if(!sets.isEmpty()&&why.isEmpty())why.add("no Pressure Coefficient series");
      inspected.add(map("plot",plot.getPresentationName(),"class",plot.getClass().getName(),"data_sets",sets.size(),"qualifies",why.isEmpty()&&sets.size()>0&&candidates.contains(plot),"why_not",why));
    }
    List<String> candidateNames=new ArrayList<>(),candidateTitles=new ArrayList<>();
    for(StarPlot p:candidates){candidateNames.add(p.getPresentationName());candidateTitles.add(String.valueOf(cpCall(p,"getTitle")));}
    int selectedIndex=cpSelectPlot(candidateNames,candidateTitles);
    StarPlot plot=selectedIndex>=0?candidates.get(selectedIndex):null;
    String skip=plot==null?"no saved XY plot of Pressure Coefficient on plane sections normal to y":null;
    config.put("plots_inspected",inspected);
    if(plot==null){
      config.putAll(map("status","skipped","reason",skip));
      cpFinish(out,mode,config,null,null,iteration,volume,sim);
      return;
    }
    List<PlaneSection> sections=sectionsOf.get(plot);
    Map<String,Object> sectionMeta=new LinkedHashMap<>();Map<PlaneSection,double[]> origins=new IdentityHashMap<>();
    Set<Object> inputParts=new LinkedHashSet<>();
    for(PlaneSection p:sections){
      double[] o=p.getOriginCoordinate().getSIValue().toDoubleArray();origins.put(p,o);
      sectionMeta.put(p.getPresentationName(),map("origin_m",o,"normal",p.getOrientationCoordinate().getSIValue().toDoubleArray()));
      inputParts.addAll(cpObjects(p.getInputParts()));
    }
    double savedY=origins.get(sections.get(0))[1];
    // Optional scalar parameter Cp_Plot_Y (Length): where the page starts.
    Double parameterY=null,parameterSaved=null;String parameterNote="absent";
    for(Object g:sim.get(GlobalParameterManager.class).getObjects()){
      if(!(g instanceof ScalarGlobalParameter)||!CP_PARAMETER.equals(((ScalarGlobalParameter)g).getPresentationName()))continue;
      double v=((ScalarGlobalParameter)g).getQuantity().getSIValue();
      parameterSaved=v;
      if(Double.isFinite(v)){parameterY=v;parameterNote="present";}else parameterNote="not finite";
    }
    // Y extent of the sections' input parts: both sides of the car for a full domain, the modelled side for a half car.
    PrimitiveFieldFunction position=(PrimitiveFieldFunction)sim.getFieldFunctionManager().getFunction("Position");
    FieldFunction py=position.getComponentFunction(1);
    List<NamedObject> namedParts=new ArrayList<>();for(Object o:inputParts)if(o instanceof NamedObject)namedParts.add((NamedObject)o);
    star.base.report.MinReport lowReport=sim.getReportManager().createReport(star.base.report.MinReport.class);
    star.base.report.MaxReport highReport=sim.getReportManager().createReport(star.base.report.MaxReport.class);
    lowReport.setFieldFunction(py);highReport.setFieldFunction(py);lowReport.getParts().setObjects(namedParts);highReport.getParts().setObjects(namedParts);
    double lowY=lowReport.getReportMonitorValue(),highY=highReport.getReportMonitorValue();
    sim.getReportManager().removeObjects(lowReport,highReport);
    if(parameterY!=null&&!cpParameterUsable(parameterY,lowY,highY,CP_EDGE_INSET)){parameterNote="outside the usable y interval; the saved plane y is used";parameterY=null;}
    long[] stations=cpStations(lowY,highY,CP_DY,CP_EDGE_INSET,savedY,parameterY==null?Double.NaN:parameterY);
    List<Object> stationList=new ArrayList<>();for(long um:stations)stationList.add(um*1e-6);
    config.putAll(map("status","available","plot",plot.getPresentationName(),"title",String.valueOf(cpCall(plot,"getTitle")),"series",seriesOf.get(plot),"sections",sectionMeta,
      "reference_y_m",savedY,"cp_plot_y_parameter",map("name",CP_PARAMETER,"state",parameterNote,"value_m",parameterY,"saved_value_m",parameterSaved),"initial_y_m",parameterY==null?savedY:parameterY,
      "y_extent_m",new double[]{lowY,highY},"domain",cpDomain(lowY,highY,CP_SIDE_TOLERANCE),"dy_m",CP_DY,"edge_inset_m",CP_EDGE_INSET,"stations_y_m",stationList,
      "quant",map("x_m",CP_QUANT_X,"value",CP_QUANT_VALUE),"dtype","int16le-interleaved","input_parts_y_extent","Min/Max reports of Laboratory Position[1] over the sections' input parts"));
    String fingerprint=cpConfig(out,mode,config);
    // STAR's own export of the plot exactly as saved: the reference the website build checks the sweep against.
    cpExportPlot(plot,out.resolve(CP_REFERENCE_FILE));
    // Preview: first, saved and last stations only; render: every station.
    List<Long> chosen=new ArrayList<>();
    for(int i=0;i<stations.length;i++)if(mode.equals("render")||i==0||i==stations.length-1||stations[i]==Math.round(savedY*1e6))chosen.add(stations[i]);
    Units metres=sim.getUnitsManager().getObject("m");
    Path scratch=Files.createTempDirectory(Paths.get(env("SLURM_TMPDIR")),"cp-sweep-");
    List<Object> rows=new ArrayList<>();List<Object> seriesRows=seriesOf.get(plot);
    int totalClipped=0;
    for(long um:chosen){
      double y=um*1e-6;
      for(PlaneSection p:sections){double[] o=origins.get(p);p.getOriginCoordinate().setCoordinate(metres,metres,metres,new DoubleVector(new double[]{o[0],y,o[2]}));}
      for(PlaneSection p:sections)if(Math.abs(p.getOriginCoordinate().getSIValue().toDoubleArray()[1]-y)>1e-9)throw new IllegalStateException("Plane section "+p.getPresentationName()+" did not move to y="+y);
      Path csv=scratch.resolve("station.csv");Files.deleteIfExists(csv);
      long started=System.currentTimeMillis();
      cpExportPlot(plot,csv);
      List<String> labels=new ArrayList<>();List<Integer> padding=new ArrayList<>();
      List<double[]> sets=cpParseCsv(Files.readString(csv),labels,padding);
      List<Object> counts=new ArrayList<>(),data=new ArrayList<>(),padded=new ArrayList<>(),clipped=new ArrayList<>();
      for(Object s:seriesRows){
        int at=labels.indexOf((String)((Map<?,?>)s).get("data_set"));
        if(at<0||labels.lastIndexOf((String)((Map<?,?>)s).get("data_set"))!=at)throw new IllegalStateException("Plot export has no single column pair for "+((Map<?,?>)s).get("data_set"));
        int[] c=new int[1];
        counts.add(sets.get(at).length/2);data.add(cpPack(sets.get(at),CP_QUANT_X,CP_QUANT_VALUE,c));padded.add(padding.get(at));clipped.add(c[0]);totalClipped+=c[0];
      }
      rows.add(map("y_m",y,"counts",counts,"data",data,"padding_removed",padded,"clipped_values",clipped,"export_ms",System.currentTimeMillis()-started));
      sim.println("AERO_CP_SWEEP_STATION y="+y);
    }
    for(PlaneSection p:sections)p.getOriginCoordinate().setCoordinate(metres,metres,metres,new DoubleVector(origins.get(p)));
    Files.writeString(out.resolve(CP_STATIONS_FILE),json(map("format","aero-cp-y-sweep-stations","schema",1,"config_sha256",fingerprint,"mode",mode,"clipped_values",totalClipped,"stations",rows))+"\n");
    cpFinish(out,mode,config,fingerprint,List.of(CP_STATIONS_FILE,CP_REFERENCE_FILE),iteration,volume,sim,totalClipped);
  }
  private String cpConfig(Path out,String mode,Map<String,Object> config) throws Exception {
    byte[] configBytes=json(config).getBytes(StandardCharsets.UTF_8);String fingerprint=sha(configBytes);
    Files.write(out.resolve("render-config.json"),configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
    if(mode.equals("render")&&!autoAccept()){
      byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));
      if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Computed Cp sweep configuration differs from approved preview");
    }
    return fingerprint;
  }
  private void cpFinish(Path out,String mode,Map<String,Object> config,String fingerprint,List<String> files,int iteration,FvRepresentation volume,Simulation sim) throws Exception {
    cpFinish(out,mode,config,fingerprint,files,iteration,volume,sim,0);
  }
  private void cpFinish(Path out,String mode,Map<String,Object> config,String fingerprint,List<String> files,int iteration,FvRepresentation volume,Simulation sim,int clippedValues) throws Exception {
    if(fingerprint==null)fingerprint=cpConfig(out,mode,config);
    if(sim.getSimulationIterator().getCurrentIteration()!=iteration||volume.getCellCount()!=((Number)config.get("cells")).longValue())throw new IllegalStateException("Solution changed");
    List<Object> rows=new ArrayList<>();
    if(files!=null)for(String name:files){byte[] bytes=Files.readAllBytes(out.resolve(name));rows.add(map("name",name,"bytes",bytes.length,"sha256",sha(bytes)));}
    acceptedConfig(out,fingerprint);
    Files.writeString(out.resolve(CP_MANIFEST),json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"status",config.get("status"),"reason",config.get("reason"),"clipped_values",clippedValues,"files",rows))+"\n");
    Files.writeString(out.resolve(mode+"-complete"),"Cp sweep "+config.get("status")+"; iteration and cell count unchanged; config "+fingerprint+"\n");
    sim.println("AERO_EXPORT_COMPLETE target="+CP_SWEEP+" mode="+mode+" status="+config.get("status")+" config="+fingerprint);
  }
  // Velocity sweep look: the swept plane takes the setup of the saved scene's velocity plane for that axis. UC27 sims name
  // them X Normal Plane, Y Normal Plane and Z Normal Velocity PLane; Front Wing Flow Conditioning 1 Plane must not match.
  // STAR-free so the choice can be tested without STAR.
  static final String VELOCITY_LOOK_SCENE="Velocity Planes and Surface Pressure",VELOCITY_LOOK_COLOURMAP="blue-yellow-red";
  static final double VELOCITY_RANGE_FALLBACK_FACTOR=2,VELOCITY_LIC_INTENSITY=.5;
  static final int VELOCITY_LEGEND_LABELS=6;
  static final int VELOCITY_BUDGET_EARLY_FRAMES=10,VELOCITY_BUDGET_FIRST_CHECK=45,VELOCITY_BUDGET_WINDOW=31,VELOCITY_BUDGET_SUSTAINED=45,VELOCITY_BUDGET_MARGIN_S=150;
  static final double VELOCITY_BUDGET_EARLY_SPEEDUP=6,VELOCITY_BUDGET_SPEEDUP=3;
  private static final List<String> LOOK_OTHER_PURPOSES=List.of("wing","conditioning","undertray","diffuser","inlet","bodywork","nose","tire","suspension","chassis");
  private static String lookKey(String name){return name.strip().replace('_',' ').toLowerCase(Locale.ROOT);}
  // The exact name, else the one scene differing only in case or underscores; -1 none, -2 several.
  static int lookSceneIndex(List<String> names){
    int found=-1;
    for(int i=0;i<names.size();i++)if(names.get(i).equals(VELOCITY_LOOK_SCENE))return i;
    for(int i=0;i<names.size();i++)if(lookKey(names.get(i)).equals(lookKey(VELOCITY_LOOK_SCENE))){if(found>=0)return -2;found=i;}
    return found;
  }
  static boolean lookAxisName(String displayer,int axis){String key=lookKey(displayer);return key.startsWith("xyz".charAt(axis)+" normal ")&&key.endsWith(" plane");}
  // Among the saved velocity displayers with a plane normal to the axis: the one named for the axis, else the only one,
  // unless its name says it shows part of the car rather than this sweep's plane; -1 none or ambiguous.
  static int lookDisplayerIndex(List<String> onAxis,int axis){
    int named=-1;
    for(int i=0;i<onAxis.size();i++)if(lookAxisName(onAxis.get(i),axis)){if(named>=0)return -1;named=i;}
    if(named>=0)return named;
    if(onAxis.size()!=1)return -1;
    String key=lookKey(onAxis.get(0));
    for(String other:LOOK_OTHER_PURPOSES)if(key.contains(other))return -1;
    return 0;
  }
  // A plane counts only in Laboratory coordinates, as the sweep's own saved plane does: the same numbers in a rotated frame are another direction.
  static boolean lookPlaneNormal(boolean laboratory,double[] normal,int axis){
    if(!laboratory||normal.length!=3)return false;
    double length=Math.sqrt(normal[0]*normal[0]+normal[1]*normal[1]+normal[2]*normal[2]);
    return length>0&&Math.abs(Math.abs(normal[axis])/length-1)<=1e-8;
  }
  // STAR's bounds: intensity strictly between 0 (no streaks) and 1 (grey LIC only, no colour); the others in [0, 1].
  static boolean lookLicUsable(double intensity,double noise,double length){return intensity>0&&intensity<1&&noise>=0&&noise<=1&&length>=0&&length<=1;}
  // Stops a render only when it clearly can't finish, since the same frames would die at the time limit and every further
  // minute is billed. Fed each frame's time from the end of the first frame, so sim load and the first draw don't count.
  // Early: even VELOCITY_BUDGET_EARLY_SPEEDUP times the fastest frame so far can't fit. Later: VELOCITY_BUDGET_SPEEDUP times
  // the median of the recent frames can't fit, for VELOCITY_BUDGET_SUSTAINED checks in a row. The median ignores a single
  // stall (its lost time still counts in the time left), and the window and the run of checks let a slow stretch pass.
  // A sweep that fits and whose frame times stay within a factor of three of each other can never be stopped.
  static final class FrameBudget {
    private final double[] recent=new double[VELOCITY_BUDGET_WINDOW];
    private int done,failing;
    private double fastest=Double.POSITIVE_INFINITY;
    String observe(double seconds,int framesLeft,double secondsLeft){
      recent[done++%recent.length]=seconds;fastest=Math.min(fastest,seconds);
      if(framesLeft<=0)return null;
      if(done>=VELOCITY_BUDGET_EARLY_FRAMES&&framesLeft*fastest/VELOCITY_BUDGET_EARLY_SPEEDUP>secondsLeft)
        return String.format(Locale.ROOT,"Line Integral Convolution sweep cannot finish in this allocation: %d frames left would need under %.1f s each and %.0f s remain, but the fastest of %d frames took %.1f s; stopping now instead of at the time limit",framesLeft,secondsLeft/framesLeft,secondsLeft,done,fastest);
      if(done<VELOCITY_BUDGET_FIRST_CHECK)return null;
      double[] sorted=recent.clone();Arrays.sort(sorted);double median=sorted[sorted.length/2];
      failing=framesLeft*median/VELOCITY_BUDGET_SPEEDUP>secondsLeft?failing+1:0;
      if(failing<VELOCITY_BUDGET_SUSTAINED)return null;
      return String.format(Locale.ROOT,"Line Integral Convolution sweep cannot finish in this allocation: %d frames left would need under %.1f s each and %.0f s remain, but the last %d frames have a median of %.1f s, for %d checks in a row; stopping now instead of at the time limit",framesLeft,secondsLeft/framesLeft,secondsLeft,recent.length,median,failing);
    }
  }
  // The velocity colour range, side by side from the saved range: a fixed side (auto NONE, or only the other side automatic)
  // keeps its saved SI value, an automatic side takes 0 (min) or fallbackMax (max). A fixed side that is negative, not finite
  // or unreadable (NaN), no saved range (savedAuto null) or one wholly automatic, or a result that is not increasing, takes the
  // whole fallback 0 to fallbackMax and says why. A saved fixed 0-25 stays 0-25 by the same rule. null when the fallback max is
  // needed and fallbackMax is not positive (Air_Speed unreadable). Mirrored by encode_video.py _velocity_range; tests bind them.
  record VelocityRange(double min,double max,String source,String reason,String savedAuto,double[] saved){}
  static VelocityRange velocitySweepRange(String savedAuto,double[] saved,double fallbackMax){
    boolean fixedMin="NONE".equals(savedAuto)||"MAX".equals(savedAuto),fixedMax="NONE".equals(savedAuto)||"MIN".equals(savedAuto);
    double low=saved!=null&&saved.length==2?saved[0]:Double.NaN,high=saved!=null&&saved.length==2?saved[1]:Double.NaN;
    String problem=savedAuto==null?"no saved velocity colour range":!fixedMin&&!fixedMax?"the saved range is automatic ("+savedAuto+")":
      fixedMin&&!(Double.isFinite(low)&&low>=0)?"the saved fixed min "+low+" m/s is negative, not finite or unreadable":
      fixedMax&&!(Double.isFinite(high)&&high>=0)?"the saved fixed max "+high+" m/s is negative, not finite or unreadable":null;
    double lower=fixedMin?low:0,upper=fixedMax?high:fallbackMax;String source=fixedMin&&fixedMax?"saved":fixedMin?"saved-min":"saved-max";
    String reason=fixedMin&&fixedMax?null:"the saved "+(fixedMin?"max":"min")+" is automatic ("+savedAuto+") and takes "+(fixedMin?"the fallback max "+fallbackMax+" m/s":"0");
    if(problem==null&&!fixedMax&&!(fallbackMax>0))return null;
    if(problem==null&&!(upper>lower))problem="the range "+lower+" to "+upper+" m/s is not increasing";
    if(problem!=null){
      if(!(fallbackMax>0))return null;
      lower=0;upper=fallbackMax;source="fallback";reason=problem+"; 0 to "+VELOCITY_RANGE_FALLBACK_FACTOR+" x |Air_Speed| is used";
    }
    return new VelocityRange(lower,upper,source,reason,savedAuto,saved==null?null:saved.clone());
  }
  static double velocityFallbackMax(double[] airSpeedSi){
    if(airSpeedSi==null||airSpeedSi.length!=3)throw new IllegalStateException("Air_Speed must be a 3-component vector; found "+Arrays.toString(airSpeedSi));
    double speed=Math.sqrt(airSpeedSi[0]*airSpeedSi[0]+airSpeedSi[1]*airSpeedSi[1]+airSpeedSi[2]*airSpeedSi[2]),upper=Math.floor(VELOCITY_RANGE_FALLBACK_FACTOR*speed+.5);
    if(!Double.isFinite(upper)||!(upper>0))throw new IllegalStateException("Air_Speed "+Arrays.toString(airSpeedSi)+" m/s gives no positive velocity range");
    return upper;
  }
  // Legend labels for the applied range. STAR spaces n labels evenly from min to max and formats each with %.<d>f. d is at most
  // the fewest decimals that keep VELOCITY_LEGEND_LABELS labels distinct; the first d (from 0) and n (6, 5, 4, 3) whose min and
  // step are whole at d decimals give round steps (0-25: 0, 5, ... 25; 0-28: 0, 7, ... 28; 0-1: 0.0, 0.2, ... 1.0; 0-3: 0, 1, 2, 3).
  // Otherwise six labels at the fewest decimals: 0-61.1 reads 0, 12, 24, 37, 49, 61, the true limits rounded.
  record VelocityLegend(int labels,String format,List<String> texts){}
  static List<String> velocityLabelTexts(double min,double max,int n,String format){
    List<String> texts=new ArrayList<>();for(int i=0;i<n;i++)texts.add(String.format(Locale.ROOT,format,min+(max-min)*i/(n-1)));return texts;
  }
  static boolean velocityWhole(double value){return Double.isFinite(value)&&Math.abs(value-Math.rint(value))<=1e-9*Math.max(1,Math.abs(value));}
  static VelocityLegend velocityLegendLabels(double min,double max){
    if(!(Double.isFinite(min)&&Double.isFinite(max)&&max>min))throw new IllegalStateException("Velocity legend range must be finite and increasing; found "+min+" to "+max);
    int fewest=-1;
    for(int d=0;d<=6&&fewest<0;d++)if(new HashSet<>(velocityLabelTexts(min,max,VELOCITY_LEGEND_LABELS,"%."+d+"f")).size()==VELOCITY_LEGEND_LABELS)fewest=d;
    if(fewest<0)throw new IllegalStateException("Velocity range "+min+" to "+max+" m/s is too narrow for distinct legend labels");
    for(int d=0;d<=fewest;d++){
      double unit=Math.pow(10,-d);
      for(int n:new int[]{VELOCITY_LEGEND_LABELS,5,4,3})if(velocityWhole(min/unit)&&velocityWhole((max-min)/(n-1)/unit))return new VelocityLegend(n,"%."+d+"f",velocityLabelTexts(min,max,n,"%."+d+"f"));
    }
    return new VelocityLegend(VELOCITY_LEGEND_LABELS,"%."+fewest+"f",velocityLabelTexts(min,max,VELOCITY_LEGEND_LABELS,"%."+fewest+"f"));
  }
  // End velocity look helpers
  // Saved velocity range: only the fixed endpoints are read, each in SI on its own (getRange() would evaluate an automatic
  // side, and a failed read of an unused side must not discard a fixed one). An automatic or unreadable side is NaN.
  static VelocityRange savedVelocityRange(DisplayQuantity quantity,double fallbackMax){
    String auto;try {auto=String.valueOf(quantity.getAutoRangeEnum());} catch(RuntimeException unreadable){auto="unreadable";}
    double[] saved={Double.NaN,Double.NaN};
    if(auto.equals("NONE")||auto.equals("MAX"))try {saved[0]=quantity.getMinimumValue().getSIValue();} catch(RuntimeException unreadable){saved[0]=Double.NaN;}
    if(auto.equals("NONE")||auto.equals("MIN"))try {saved[1]=quantity.getMaximumValue().getSIValue();} catch(RuntimeException unreadable){saved[1]=Double.NaN;}
    return velocitySweepRange(auto,saved,fallbackMax);
  }
  // Air_Speed as the range record keeps it: the SI vector only when it gives a fallback max; a missing or unusable one is
  // null, its reason in air_speed_problem, so a saved range that needs no fallback still renders. Only a range that needs the
  // fallback fails without it (velocityRangeFailure).
  record VelocityAir(double[] si,double fallbackMax,String problem){}
  static VelocityAir velocityAir(java.util.function.Supplier<double[]> read){
    try {double[] si=read.get();double fallbackMax=velocityFallbackMax(si);return new VelocityAir(si.clone(),fallbackMax,null);}
    catch(RuntimeException unusable){return new VelocityAir(null,Double.NaN,unusable.getMessage()==null?unusable.toString():unusable.getMessage());}
  }
  static String velocityRangeFailure(String rangeQuantity,VelocityAir air){
    return "No velocity range: the saved range ("+rangeQuantity+") needs the "+VELOCITY_RANGE_FALLBACK_FACTOR+" x |Air_Speed| fallback, which is unusable: "+air.problem();
  }
  static Map<String,Object> velocityRangeFields(VelocityRange chosen,String rangeQuantity,VelocityAir air){
    return map("range",new double[]{chosen.min(),chosen.max()},"range_source",chosen.source(),"range_quantity",rangeQuantity,
      "saved_range",chosen.saved()==null?null:Arrays.asList(finiteOrText(chosen.saved()[0]),finiteOrText(chosen.saved()[1])),"saved_range_auto",chosen.savedAuto(),
      "air_speed_si_m_s",air.si(),"air_speed_problem",air.problem(),"fallback_max_m_s",finiteOrText(air.fallbackMax()));
  }
  // End saved velocity range
  private record VelocityLook(Map<String,Object> record,LookupTable table,Legend levels){}
  // Failing before any frame leaves the reason in render-config.json; a failed job's config is never encoded.
  private static IllegalStateException lookFailure(Path out,Target target,Map<String,Object> look,String message) throws Exception {
    look.put("path","failed");look.put("failure",message);
    Files.writeString(out.resolve("render-config.json"),json(map("schema",1,"sweep_id",target.id(),"velocity_look",look))+"\n");
    return new IllegalStateException(message);
  }
  // Pressure sweep LIC look (the team's post-processing setup, 2026-11-22). The saved Total Pressure Coefficient scene may hold, per
  // axis, a vector displayer named PRESSURE_LIC_DISPLAYERS[axis]: built-in Velocity drawn as Line Integral Convolution streaks
  // and coloured (SCALAR) by the same Total Pressure Coefficient as the scalar plane. When it is there the sweep draws that look
  // on a new vector displayer on the swept plane, copying its colour range (fixed only), colour map, reverse, number of colours,
  // LIC settings, projection and vector range; anything not usable fails before any frame. Without it the scalar plane is drawn
  // exactly as before. Either way render-config.json pressure_look records which.
  static final String[] PRESSURE_LIC_DISPLAYERS={"X Plane WITH LIC","Y Plane WITH LIC","Z Slice WITH LIC"};
  private static List<DisplayerBase> displayersNamed(Scene scene,String name){
    List<DisplayerBase> found=new ArrayList<>();
    for(DisplayerBase d:scene.getDisplayerManager().getObjects())if(d.getPresentationName().equals(name))found.add(d);
    return found;
  }
  // STAR-free: which look a pressure sweep takes from the displayers saved under the axis's LIC name (their class simple names).
  static String pressureLookChoice(List<String> classes,String name){
    if(classes.isEmpty())return "scalar";
    if(classes.size()>1)throw new IllegalStateException(classes.size()+" saved displayers named "+name+"; refusing to guess the pressure sweep look");
    if(!classes.get(0).equals("VectorDisplayer"))throw new IllegalStateException("Saved "+name+" is a "+classes.get(0)+", not the vector displayer a pressure LIC look needs");
    return "lic";
  }
  // STAR-free: the saved colouring range a LIC pressure sweep copies must be fixed, agree with the saved minimum and maximum,
  // and be finite and increasing; null when it is, else the refusal.
  static String pressureLicRangeProblem(String name,String autoRange,double[] range,double savedMin,double savedMax){
    if(!"NONE".equals(autoRange))return "Saved "+name+" colours Total Pressure Coefficient with an automatic range ("+autoRange+"); the pressure sweep copies a fixed saved range only";
    if(range==null||range.length!=2||range[0]!=savedMin||range[1]!=savedMax)return "Saved "+name+" colour range "+Arrays.toString(range)+" differs from its saved minimum and maximum "+savedMin+","+savedMax;
    if(!Double.isFinite(range[0])||!Double.isFinite(range[1])||range[0]>=range[1])return "Saved "+name+" colour range must be finite and increasing; found "+Arrays.toString(range);
    return null;
  }
  // Failing before any frame leaves the reason in render-config.json, as the velocity look does.
  private static IllegalStateException pressureLookFailure(Path out,Target target,Map<String,Object> look,String message) throws Exception {
    look.put("path","failed");look.put("failure",message);
    Files.writeString(out.resolve("render-config.json"),json(map("schema",1,"sweep_id",target.id(),"pressure_look",look))+"\n");
    return new IllegalStateException(message);
  }
  private static boolean autoMin(AutoRangeMode mode){return mode==AutoRangeMode.MIN||mode==AutoRangeMode.BOTH;}
  private static boolean autoMax(AutoRangeMode mode){return mode==AutoRangeMode.MAX||mode==AutoRangeMode.BOTH;}
  // The saved LIC displayer is only read. coefficient is the scalar plane's verified Total Pressure Coefficient field.
  private static VelocityLook pressureLicLook(Simulation sim,Target target,VectorDisplayer source,VectorDisplayer lic,FieldFunction coefficient,Path out) throws Exception {
    String name=source.getPresentationName();
    Map<String,Object> look=map("look","lic","scene",source.getScene().getPresentationName(),"saved_displayer",name);
    VectorDisplayQuantity savedVector=source.getVectorDisplayQuantity();ColoringScalarDisplayQuantity savedColour=source.getColoringScalar();LICSettings savedLic=source.getLICSettings();
    FieldFunction velocity=sim.getFieldFunctionManager().getFunction("Velocity");
    if(source.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw pressureLookFailure(out,target,look,"Saved "+name+" is not drawn as Line Integral Convolution: display mode "+source.getDisplayModeEnum());
    if(source.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw pressureLookFailure(out,target,look,"Saved "+name+" is not coloured by a scalar: colour mode "+source.getVectorColorModeEnum());
    if(!(velocity instanceof PrimitiveFieldFunction)||!velocity.equals(savedVector.getFieldFunction()))throw pressureLookFailure(out,target,look,"Saved "+name+" draws "+savedVector.getFieldFunction().getFunctionName()+", not the built-in Velocity");
    if(!coefficient.equals(savedColour.getFieldFunction()))throw pressureLookFailure(out,target,look,"Saved "+name+" is coloured by "+savedColour.getFieldFunction().getPresentationName()+", not the scalar plane's Total Pressure Coefficient");
    Units colourUnits=savedColour.getUnits();
    if(colourUnits==null||!colourUnits.getDimensions().isDimensionless()||colourUnits.getConversion()!=1||colourUnits.getOffset()!=0)throw pressureLookFailure(out,target,look,"Saved "+name+" colour units must be dimensionless with conversion 1 and offset 0");
    double[] colourRange=savedColour.getRange();
    String rangeProblem=pressureLicRangeProblem(name,String.valueOf(savedColour.getAutoRangeEnum()),colourRange,savedColour.getMinimumValue().getSIValue(),savedColour.getMaximumValue().getSIValue());
    if(rangeProblem!=null)throw pressureLookFailure(out,target,look,rangeProblem);
    double[] settings={savedLic.getIntensity(),savedLic.getNoiseFrequency(),savedLic.getLineLength()};
    if(!lookLicUsable(settings[0],settings[1],settings[2]))throw pressureLookFailure(out,target,look,"Saved "+name+" LIC settings are not usable: intensity, noise frequency, line length "+Arrays.toString(settings));
    AutoRangeMode vectorAuto=savedVector.getAutoRangeEnum();double[] vectorRange=savedVector.getRange();
    if(vectorRange==null||vectorRange.length!=2||!Double.isFinite(vectorRange[0])||!Double.isFinite(vectorRange[1])||vectorRange[0]>=vectorRange[1])throw pressureLookFailure(out,target,look,"Saved "+name+" vector range must be finite and increasing; found "+Arrays.toString(vectorRange));
    Collection<NamedObject> inputs=source.getInputParts().getObjects();
    NamedObject input=inputs.size()==1?inputs.iterator().next():null;PlaneSection plane=input instanceof PlaneSection p?p:null;
    String planeProblem=savedPlaneProblem(target,inputs.size(),plane!=null,plane==null?null:plane.getPresentationName(),plane!=null&&plane.getCoordinateSystem() instanceof LabCoordinateSystem,plane==null?null:plane.getOrientation().toDoubleArray());
    if(planeProblem!=null)throw pressureLookFailure(out,target,look,"Saved "+name+": "+planeProblem);
    // Colouring first: the full Total Pressure Coefficient scalar whatever projection the streaks copy.
    lic.setColorMode(VectorColorMode.SCALAR);lic.setDisplayMode(VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC);
    if(lic.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC||lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw pressureLookFailure(out,target,look,"STAR batch did not accept the Line Integral Convolution pressure plane: mode "+lic.getDisplayModeEnum()+", colour mode "+lic.getVectorColorModeEnum());
    DisplayQuantity vector=lic.getVectorDisplayQuantity();
    // A limit set by hand turns that side's automatic range off, so the saved automatic mode goes on last.
    vector.setFieldFunction(velocity);vector.setUnits(savedVector.getUnits());vector.setClip(savedVector.getClipEnum());vector.setRange(vectorRange);vector.setAutoRange(vectorAuto);
    double[] usedVector=vector.getRange();
    if(!velocity.equals(vector.getFieldFunction())||!Objects.equals(savedVector.getUnits(),vector.getUnits())||vector.getAutoRangeEnum()!=vectorAuto||vector.getClipEnum()!=savedVector.getClipEnum()||usedVector==null||usedVector.length!=2||
       (!autoMin(vectorAuto)&&usedVector[0]!=vectorRange[0])||(!autoMax(vectorAuto)&&usedVector[1]!=vectorRange[1]))
      throw pressureLookFailure(out,target,look,"The pressure plane vector range did not take: auto "+vector.getAutoRangeEnum()+", clip "+vector.getClipEnum()+", range "+Arrays.toString(usedVector));
    ColoringScalarDisplayQuantity colour=lic.getColoringScalar();
    colour.setFieldFunction(coefficient);colour.setUnits(colourUnits);colour.setAutoRange(AutoRangeMode.NONE);colour.setClip(ClipMode.NONE);colour.setRange(colourRange);
    double[] usedColour=colour.getRange();
    if(!coefficient.equals(colour.getFieldFunction())||!colourUnits.equals(colour.getUnits())||colour.getAutoRangeEnum()!=AutoRangeMode.NONE||colour.getClipEnum()!=ClipMode.NONE||usedColour==null||usedColour.length!=2||usedColour[0]!=colourRange[0]||usedColour[1]!=colourRange[1])
      throw pressureLookFailure(out,target,look,"The pressure plane colouring did not take: auto "+colour.getAutoRangeEnum()+", clip "+colour.getClipEnum()+", range "+Arrays.toString(usedColour));
    LICSettings applied=lic.getLICSettings();
    applied.setIntensity(settings[0]);applied.setNoiseFrequency(settings[1]);applied.setLineLength(settings[2]);lic.setConstrain(source.getConstrainEnum());
    if(applied.getIntensity()!=settings[0]||applied.getNoiseFrequency()!=settings[1]||applied.getLineLength()!=settings[2]||lic.getConstrainEnum()!=source.getConstrainEnum())
      throw pressureLookFailure(out,target,look,"The pressure plane LIC settings did not take: intensity "+applied.getIntensity()+", noise frequency "+applied.getNoiseFrequency()+", line length "+applied.getLineLength()+", projection "+lic.getConstrainEnum());
    Legend savedLegend=source.getLegend();LookupTable table=savedLegend.getLookupTable();
    if(table==null)throw pressureLookFailure(out,target,look,"Saved "+name+" has no colour map");
    look.putAll(map("path","saved-scene","display_mode",String.valueOf(lic.getDisplayModeEnum()),"colour_mode",String.valueOf(lic.getVectorColorModeEnum()),"colour_field",coefficient.getFunctionName(),
      "range",Arrays.asList(colourRange[0],colourRange[1]),"range_source","saved fixed range","saved_colour_clip",String.valueOf(savedColour.getClipEnum()),"outside_range","clip NONE: values beyond the range take the end colours",
      "colourmap",table.getPresentationName(),"colourmap_reverse",savedLegend.getLutReverse(),"levels",savedLegend.getLevels(),
      "lic",map("intensity",settings[0],"noise_frequency",settings[1],"line_length",settings[2]),"projection",String.valueOf(lic.getConstrainEnum()),
      "vector_field",velocity.getFunctionName(),"vector_units",savedVector.getUnits()==null?null:savedVector.getUnits().getPresentationName(),"vector_auto_range",String.valueOf(vectorAuto),
      "vector_clip",String.valueOf(savedVector.getClipEnum()),"vector_range",Arrays.asList(vectorRange[0],vectorRange[1]),
      "saved_vector_minimum",savedVector.getMinimumValue().getDefinition(),"saved_vector_maximum",savedVector.getMaximumValue().getDefinition(),"saved_input",plane.getPresentationName()));
    return new VelocityLook(look,table,savedLegend);
  }
  // End pressure LIC look helpers
  private static boolean planeNormalToAxis(Displayer d,int axis){
    for(NamedObject input:d.getInputParts().getObjects())
      if(input instanceof PlaneSection section&&lookPlaneNormal(section.getCoordinateSystem() instanceof LabCoordinateSystem,section.getOrientation().toDoubleArray(),axis))return true;
    return false;
  }
  // The saved scene and its displayers are only read, never drawn or changed. Anything missing or not what is needed falls
  // back to the explicit values, so an older sim still renders the requested look; render-config.json records which path
  // each setting took. STAR refusing LIC, or no blue-yellow-red table (predefined in STAR 20.04), fails before any frame.
  private static VelocityLook velocityLook(Simulation sim,Target target,VectorDisplayer lic,FieldFunction velocityRoot,FieldFunction magnitude,Units units,Path out) throws Exception {
    int axis=target.axis();
    List<String> reasons=new ArrayList<>();
    Map<String,Object> look=map("requested_scene",VELOCITY_LOOK_SCENE,"reasons",reasons);
    List<Object> inventory=new ArrayList<>();
    VectorDisplayer source=null;String sceneName=null,sceneMatch=null,displayerMatch=null,savedColourMode=null;Boolean savedReverse=null;
    VectorDisplayMode savedMode=null;VectorProjectionMode savedProjection=null;LookupTable savedTable=null;Legend savedLevels=null;
    double[] savedSettings=null;DisplayQuantity savedColour=null;String savedRangeQuantity=null;
    try {
      List<Scene> scenes=new ArrayList<>(sim.getSceneManager().getScenes());scenes.sort(Comparator.comparing(Scene::getPresentationName));
      List<String> sceneNames=new ArrayList<>();for(Scene s:scenes)sceneNames.add(s.getPresentationName());
      int found=lookSceneIndex(sceneNames);
      if(found<0)reasons.add((found==-2?"several scenes differ only in case or underscores from ":"the sim has no scene named ")+VELOCITY_LOOK_SCENE);
      else {
        Scene savedScene=scenes.get(found);sceneName=savedScene.getPresentationName();sceneMatch=sceneName.equals(VELOCITY_LOOK_SCENE)?"exact":"case or underscores";
        List<VectorDisplayer> vectors=new ArrayList<>();
        for(Object d:savedScene.getDisplayerManager().getObjects())if(d instanceof VectorDisplayer vector)vectors.add(vector);
        vectors.sort(Comparator.comparing(VectorDisplayer::getPresentationName));
        List<VectorDisplayer> onAxis=new ArrayList<>();List<String> onAxisNames=new ArrayList<>();
        for(VectorDisplayer vector:vectors){
          boolean velocity=velocityRoot.equals(vector.getVectorDisplayQuantity().getFieldFunction()),normal=velocity&&planeNormalToAxis(vector,axis);
          inventory.add(map("displayer",vector.getPresentationName(),"velocity",velocity,"plane_normal_to_axis",normal,"display_mode",String.valueOf(vector.getDisplayModeEnum()),"colourmap",String.valueOf(vector.getLegend().getLookupTable().getPresentationName())));
          if(normal){onAxis.add(vector);onAxisNames.add(vector.getPresentationName());}
        }
        int chosen=lookDisplayerIndex(onAxisNames,axis);
        if(chosen<0)reasons.add((onAxis.isEmpty()?"no saved velocity displayer has a Laboratory plane normal to ":"no single saved velocity displayer is named for ")+"xyz".charAt(axis)+": "+onAxisNames);
        else {
          VectorDisplayer candidate=onAxis.get(chosen);displayerMatch=lookAxisName(candidate.getPresentationName(),axis)?"name and plane normal":"only plane normal to the axis";
          LICSettings settings=candidate.getLICSettings();
          savedSettings=new double[]{settings.getIntensity(),settings.getNoiseFrequency(),settings.getLineLength()};
          savedMode=candidate.getDisplayModeEnum();savedProjection=candidate.getConstrainEnum();savedColourMode=String.valueOf(candidate.getVectorColorModeEnum());
          savedTable=candidate.getLegend().getLookupTable();savedReverse=candidate.getLegend().getLutReverse();savedLevels=candidate.getLegend();
          // The quantity that colours the saved plane: its vector magnitude (VECTOR), or its colouring scalar when that is the
          // built-in Velocity magnitude (SCALAR). Any other colouring has no velocity range to copy.
          VectorColorMode savedColouring=candidate.getVectorColorModeEnum();
          if(savedColouring==VectorColorMode.VECTOR){savedColour=candidate.getVectorDisplayQuantity();savedRangeQuantity="vector magnitude";}
          else if(savedColouring==VectorColorMode.SCALAR&&magnitude.equals(candidate.getColoringScalar().getFieldFunction())){savedColour=candidate.getColoringScalar();savedRangeQuantity="colouring scalar Velocity magnitude";}
          else savedRangeQuantity="none: coloured "+savedColouring+(savedColouring==VectorColorMode.SCALAR?" by "+candidate.getColoringScalar().getFieldFunction().getPresentationName():"");
          source=candidate;
        }
      }
    } catch(RuntimeException unreadable){source=null;savedTable=null;savedReverse=null;savedColour=null;savedRangeQuantity=null;reasons.add("the saved scene could not be read: "+unreadable.getMessage());}
    look.putAll(map("scene",sceneName,"scene_match",sceneMatch,"displayer",source==null?null:source.getPresentationName(),"displayer_match",displayerMatch,"saved_vector_displayers",inventory));
    // VectorColorMode.VECTOR would follow the projected vector, so a tangential plane would plot in-plane speed under a
    // velocity magnitude legend. The magnitude scalar is the full magnitude whatever projection the streaks copy.
    // Air_Speed is always read and recorded so the encoder can recheck the range; only a range that needs the fallback fails without it.
    VelocityAir air=velocityAir(()->airSpeedSi(sim,units));
    VelocityRange chosen=savedColour==null?velocitySweepRange(null,null,air.fallbackMax()):savedVelocityRange(savedColour,air.fallbackMax());
    if(chosen==null)throw lookFailure(out,target,look,velocityRangeFailure(savedRangeQuantity,air));
    double[] range={chosen.min(),chosen.max()};
    VelocityLegend legendLabels;
    try {legendLabels=velocityLegendLabels(range[0],range[1]);} catch(IllegalStateException narrow){throw lookFailure(out,target,look,narrow.getMessage());}
    DisplayQuantity vector=lic.getVectorDisplayQuantity();vector.setRange(range);double[] vectorRange=vector.getRange();
    if(vector.getAutoRangeEnum()!=AutoRangeMode.NONE||vectorRange==null||vectorRange.length!=2||vectorRange[0]!=range[0]||vectorRange[1]!=range[1])
      throw lookFailure(out,target,look,"The velocity plane range did not take: auto="+vector.getAutoRangeEnum()+" range="+Arrays.toString(vectorRange));
    lic.setColorMode(VectorColorMode.SCALAR);lic.setDisplayMode(VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC);
    if(lic.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw lookFailure(out,target,look,"STAR batch did not accept Line Integral Convolution for the velocity plane: the new vector displayer's mode reads "+lic.getDisplayModeEnum());
    if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw lookFailure(out,target,look,"The velocity plane LIC must be coloured by the velocity magnitude scalar; found "+lic.getVectorColorModeEnum());
    ColoringScalarDisplayQuantity colour=lic.getColoringScalar();
    colour.setFieldFunction(magnitude);colour.setUnits(units);colour.setAutoRange(AutoRangeMode.NONE);colour.setClip(ClipMode.NONE);colour.setRange(range);
    double[] colourRange=colour.getRange();
    if(!magnitude.equals(colour.getFieldFunction())||!units.equals(colour.getUnits())||colour.getAutoRangeEnum()!=AutoRangeMode.NONE||colour.getClipEnum()!=ClipMode.NONE||colourRange==null||colourRange.length!=2||colourRange[0]!=range[0]||colourRange[1]!=range[1])
      throw lookFailure(out,target,look,"The velocity plane colouring did not take: auto="+colour.getAutoRangeEnum()+" clip="+colour.getClipEnum()+" range="+Arrays.toString(colourRange));
    LICSettings settings=lic.getLICSettings();
    boolean savedLic=source!=null&&savedMode==VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC&&lookLicUsable(savedSettings[0],savedSettings[1],savedSettings[2]);
    if(savedLic){
      settings.setIntensity(savedSettings[0]);settings.setNoiseFrequency(savedSettings[1]);settings.setLineLength(savedSettings[2]);
      lic.setConstrain(savedProjection);
    } else settings.setIntensity(VELOCITY_LIC_INTENSITY);
    double intensity=settings.getIntensity(),noise=settings.getNoiseFrequency(),length=settings.getLineLength();
    if(!lookLicUsable(intensity,noise,length)||intensity!=(savedLic?savedSettings[0]:VELOCITY_LIC_INTENSITY)||(savedLic&&(noise!=savedSettings[1]||length!=savedSettings[2]||lic.getConstrainEnum()!=savedProjection)))
      throw lookFailure(out,target,look,"The velocity plane LIC settings did not take: intensity "+intensity+", noise frequency "+noise+", line length "+length+", projection "+lic.getConstrainEnum());
    boolean savedMap=savedTable!=null&&VELOCITY_LOOK_COLOURMAP.equals(savedTable.getPresentationName());
    LookupTableManager luts=sim.get(LookupTableManager.class);
    if(!savedMap&&!luts.has(VELOCITY_LOOK_COLOURMAP))throw lookFailure(out,target,look,"The sim has no "+VELOCITY_LOOK_COLOURMAP+" colour map");
    LookupTable table=savedMap?savedTable:luts.getObject(VELOCITY_LOOK_COLOURMAP);
    if(source!=null&&!savedLic)reasons.add("the saved displayer "+source.getPresentationName()+" is not a usable LIC: mode "+savedMode+", settings "+Arrays.toString(savedSettings));
    if(source!=null&&!savedMap)reasons.add("the saved displayer "+source.getPresentationName()+" uses colour map "+savedTable.getPresentationName());
    if(Boolean.TRUE.equals(savedReverse))reasons.add("the saved colour map is reversed; it is shown unreversed");
    if(chosen.reason()!=null)reasons.add(chosen.reason());
    look.putAll(map("path",source==null?"explicit":savedLic&&savedMap?"saved-scene":"saved-scene-partial",
      "display_mode",String.valueOf(lic.getDisplayModeEnum()),"colour_mode",String.valueOf(lic.getVectorColorModeEnum()),"colour_field",magnitude.getFunctionName(),"saved_colour_mode",savedColourMode,
      "lic_source",savedLic?"saved":"explicit","lic",map("intensity",intensity,"noise_frequency",noise,"line_length",length),
      "saved_lic_settings_intensity_noise_length",savedSettings==null?null:Arrays.asList(finiteOrText(savedSettings[0]),finiteOrText(savedSettings[1]),finiteOrText(savedSettings[2])),
      "projection",String.valueOf(lic.getConstrainEnum()),"projection_source",savedLic?"saved":"new displayer default",
      "colourmap",table.getPresentationName(),"colourmap_source",savedMap?"saved":"explicit","saved_colourmap",savedTable==null?null:savedTable.getPresentationName(),"saved_colourmap_reverse",savedReverse,
      "legend_labels",legendLabels.labels(),"legend_label_format",legendLabels.format(),"legend_label_texts",legendLabels.texts(),
      "outside_range","clip NONE: values beyond the range take the end colours"));
    look.putAll(velocityRangeFields(chosen,savedRangeQuantity,air));
    return new VelocityLook(look,table,source==null?null:savedLevels);
  }
  private static String effectiveFillName(int value){
    if(value==ScalarDisplayer.EFFECTIVE_SCALAR_FILL_MODE_UNKNOWN)return "UNKNOWN";
    if(value==ScalarDisplayer.EFFECTIVE_SCALAR_FILL_MODE_MIXED)return "MIXED";
    for(ScalarFillMode m:ScalarFillMode.values())if(m.getValue()==value)return m.name();
    return "UNRECOGNIZED("+value+")";
  }
  // Car parts. CAR_NAMES are the 13 boundary names of the classic UC27 car. CAR_ALIASES maps a later STAR name to the classic
  // part slot it fills (newer name -> classic name): "Wing Mounting" replaced "Rear Wing Mounting" and covers the front and
  // rear wing mountings. Either name fills the slot (the classic name wins when both exist); render-config.json records the
  // actual STAR name. The renders need CORE_CAR_NAMES (the main bodies; also the mesh gallery's component views); any
  // other canonical part may be missing and is recorded. Every other wall boundary of the car region that is not ground,
  // symmetry or tunnel (NON_CAR_NAMES; full-domain sims turn the old y=0 "Former Sym Plane" into a slip tunnel wall) and not a
  // region interface is an extra car surface (Sidepods, shrouds, ...), drawn and
  // framed with the car. Keep these four in step with ExportMeshGallerySweep.java and the mesh validate_output.py.
  static final Set<String> CAR_NAMES=new TreeSet<>(Arrays.asList("Bodywork","Chassis","Flow Conditioning","Front Tires","Front Wing","Nose Cone","Percy","Rear Tires","Rear Wing","Rear Wing Mounting","Undertray","UC22 Powertrain","UC26 Suspention"));
  static final Map<String,String> CAR_ALIASES=Map.of("Wing Mounting","Rear Wing Mounting");
  static final Set<String> CORE_CAR_NAMES=new TreeSet<>(Arrays.asList("Bodywork","Chassis","Front Wing","Percy","Rear Wing","Undertray","UC26 Suspention"));
  static final Set<String> NON_CAR_NAMES=new TreeSet<>(Arrays.asList("Ground","Sym Plane","Inlet","Outlet","Far Wall","Sky","Ceiling","Tunnel","Former Sym Plane"));
  static boolean classChain(Object value,String simpleName){for(Class<?> c=value==null?null:value.getClass();c!=null;c=c.getSuperclass())if(c.getSimpleName().equals(simpleName))return true;return false;}
  // STAR models a region interface as a Boundary subclass (star.common.InterfaceBoundary and its subtypes), not a BoundaryType.
  static boolean regionInterface(Boundary boundary){return classChain(boundary,"InterfaceBoundary");}
  static boolean wallBoundary(Boundary boundary){return classChain(boundary.getBoundaryType(),"WallBoundary");}
  static final class CarParts {
    final Region region;
    final List<NamedObject> canonical=new ArrayList<>(),surfaces=new ArrayList<>();
    final Map<String,String> renamed=new TreeMap<>(); // classic name -> STAR name that fills its slot
    final List<String> extras=new ArrayList<>(),missing=new ArrayList<>(),unclassified=new ArrayList<>();
    CarParts(Region region){this.region=region;}
    // Empty for a classic car (exactly the 13 names), so its render-config.json is byte-for-byte as before.
    Map<String,Object> record(){
      Map<String,Object> m=new LinkedHashMap<>();
      if(!renamed.isEmpty())m.put("renamed_car_boundaries",renamed);
      if(!extras.isEmpty()){List<String> s=new ArrayList<>(extras);Collections.sort(s);m.put("extra_car_boundary_names",s);}
      if(!missing.isEmpty())m.put("missing_car_boundary_names",missing);
      if(!unclassified.isEmpty()){List<String> s=new ArrayList<>(unclassified);Collections.sort(s);m.put("unclassified_boundary_names",s);}
      return m.isEmpty()?m:map("car_parts",m);
    }
    // The same record as one more field of a hand-built JSON object: empty, or ,"car_parts":{...}.
    String jsonField(){Map<String,Object> r=record();return r.isEmpty()?"":",\"car_parts\":"+json(r.get("car_parts"));}
  }
  // Multi-region sims (main fluid plus porous radiator/fan regions, any names). The car region is the one region owning
  // the canonical car boundaries, gathered across every region (interfaces skipped); each canonical name must occur once.
  // A classic single-region sim resolves to its only region and the same manager-ordered 13 boundaries, as before.
  static CarParts carParts(Collection<Region> regions){
    Map<String,Boundary> found=new TreeMap<>();Map<String,String> actual=new TreeMap<>();Set<Region> owners=new LinkedHashSet<>();
    for(Region region:regions)for(Boundary boundary:region.getBoundaryManager().getObjects()){
      String name=boundary.getPresentationName();if(!CAR_NAMES.contains(name)||regionInterface(boundary))continue;
      if(found.put(name,boundary)!=null)throw new IllegalStateException("Car boundary "+name+" occurs more than once across regions");
      owners.add(region);
    }
    Set<String> exact=new TreeSet<>(found.keySet());
    for(Region region:regions)for(Boundary boundary:region.getBoundaryManager().getObjects()){
      String name=boundary.getPresentationName(),canonical=CAR_ALIASES.get(name);
      if(canonical==null||exact.contains(canonical)||regionInterface(boundary))continue;
      if(found.put(canonical,boundary)!=null)throw new IllegalStateException("Car boundary "+name+" occurs more than once across regions (fills "+canonical+")");
      actual.put(canonical,name);owners.add(region);
    }
    Set<String> missing=new TreeSet<>(CAR_NAMES);missing.removeAll(found.keySet());
    Set<String> missingCore=new TreeSet<>(CORE_CAR_NAMES);missingCore.retainAll(missing);
    if(!missingCore.isEmpty())throw new IllegalStateException("Expected car boundaries missing "+missingCore+"; the renders need "+CORE_CAR_NAMES+" (renames "+CAR_ALIASES+"; all missing "+missing+")");
    if(owners.size()!=1)throw new IllegalStateException("Car boundaries span "+owners.size()+" regions; expected one car region");
    CarParts parts=new CarParts(owners.iterator().next());parts.renamed.putAll(actual);parts.missing.addAll(missing);
    Set<Boundary> matched=Collections.newSetFromMap(new IdentityHashMap<>());matched.addAll(found.values());
    for(Boundary boundary:parts.region.getBoundaryManager().getObjects()){
      String name=boundary.getPresentationName();
      if(matched.contains(boundary)){parts.canonical.add(boundary);parts.surfaces.add(boundary);}
      else if(regionInterface(boundary)||NON_CAR_NAMES.contains(name))continue;
      else if(wallBoundary(boundary)){parts.extras.add(name);parts.surfaces.add(boundary);}
      else parts.unclassified.add(name);
    }
    return parts;
  }
  // A saved car-surface source shows every canonical part and nothing beyond the car's surfaces; for a classic car (no
  // extra walls) this is exactly the 13 boundaries, as before.
  static boolean savedCarInputs(Set<NamedObject> inputs,Set<NamedObject> canonical,Collection<NamedObject> surfaces){return inputs.containsAll(canonical)&&new HashSet<>(surfaces).containsAll(inputs);}
  // Why a saved displayer is not a car-surface source: the car part names (STAR names) it lacks and its input names outside
  // the car surfaces, each sorted and capped at CAR_DIAGNOSTIC_NAMES names plus a count of the rest; empty keys are left out.
  // Added to saved-scene-metadata.txt only when no saved source matches, so a successful run's metadata is unchanged.
  static final int CAR_DIAGNOSTIC_NAMES=40;
  static Map<String,Object> carInputDiagnostics(Collection<NamedObject> inputs,Collection<NamedObject> canonical,Collection<NamedObject> surfaces){
    Set<NamedObject> shown=new HashSet<>(inputs),onCar=new HashSet<>(surfaces);List<String> lacks=new ArrayList<>(),outside=new ArrayList<>();
    for(NamedObject part:canonical)if(!shown.contains(part))lacks.add(part.getPresentationName());
    for(NamedObject input:shown)if(!onCar.contains(input))outside.add(input.getPresentationName());
    Map<String,Object> m=new LinkedHashMap<>();
    if(!lacks.isEmpty())m.put("lacks_car_boundary_names",boundedNames(lacks));
    if(!outside.isEmpty())m.put("outside_car_boundary_names",boundedNames(outside));
    return m;
  }
  static List<String> boundedNames(List<String> names){
    List<String> sorted=new ArrayList<>(names);Collections.sort(sorted);if(sorted.size()<=CAR_DIAGNOSTIC_NAMES)return sorted;
    List<String> kept=new ArrayList<>(sorted.subList(0,CAR_DIAGNOSTIC_NAMES));kept.add("... "+(sorted.size()-CAR_DIAGNOSTIC_NAMES)+" more");return kept;
  }
  // Section planes and their displayers cover every fluid region (main and porous), so a cut through the radiator
  // shows it; a solid region carries no flow field and is left out. A single-region sim keeps its only region.
  static List<Region> fluidRegions(Collection<Region> regions){
    List<Region> fluid=new ArrayList<>();
    for(Region region:regions)if(!region.getRegionType().getClass().getSimpleName().contains("Solid"))fluid.add(region);
    if(fluid.isEmpty())throw new IllegalStateException("No fluid region to cut");
    return fluid;
  }
  static List<String> regionNames(Collection<? extends NamedObject> regions){List<String> names=new ArrayList<>();for(NamedObject region:regions)names.add(region.getPresentationName());return names;}
  // A tunnel wall whose name is not in NON_CAR_NAMES counts as an extra car surface and blows up the car bounds; say so.
  static String nonCarBounds(CarParts parts){return "Non-car bounds"+(parts.extras.isEmpty()?"":"; extra car surfaces "+parts.extras+" are framed with the car (a tunnel wall named outside "+NON_CAR_NAMES+" counts as one)");}
  // The mirror for a half-car bottom still. Prefer the solver's own SymmetricRepeat of the car region's symmetry boundary
  // that lies on y=0 (its bounds within BOTTOM_MIRROR_TOLERANCE_M of y=0); with none, make a new private
  // GraphicsSymmetricRepeat on the plane y=0 (plane a,b,c,d = 0,1,0,0) in REPEAT mode, which keeps the simulated half
  // and adds its mirror image. Several y=0 symmetry repeats fail. Every symmetric repeat seen is recorded in
  // render-config.json; saved transforms are never changed and the private copy is never saved.
  private static VisTransform bottomMirror(Simulation sim,Scene scene,Region region,Map<String,Object> record){
    List<Object> seen=new ArrayList<>();List<SymmetricRepeat> centre=new ArrayList<>();
    for(VisTransform transform:sim.getTransformManager().getTransforms()){
      if(!(transform instanceof SymmetricRepeat repeat))continue;
      Boundary boundary=repeat.getBoundary();
      boolean symmetry=boundary!=null&&region.equals(boundary.getRegion())&&boundary.getBoundaryType() instanceof SymmetryBoundary;
      Bounds3D extent=symmetry?scene.computeBoundsForParts(List.<NamedObject>of(boundary)):null;
      boolean initialized=extent!=null&&extent.verifyInitialized();
      boolean onPlane=initialized&&Math.abs(extent.getLower(1))<=BOTTOM_MIRROR_TOLERANCE_M&&Math.abs(extent.getUpper(1))<=BOTTOM_MIRROR_TOLERANCE_M;
      seen.add(map("transform",transform.getPresentationName(),"boundary",boundary==null?null:boundary.getPresentationName(),"symmetry_boundary",symmetry,
        "boundary_bounds",initialized?extent.toArray():null,"on_y0",onPlane));
      if(onPlane)centre.add(repeat);
    }
    record.put("symmetric_repeats",seen);
    if(centre.size()>1)throw new IllegalStateException("Several y=0 symmetry repeats for the bottom still: "+json(seen));
    if(centre.size()==1){
      record.putAll(map("mirror_source","solver symmetric repeat of the y=0 symmetry boundary","mirror_transform",centre.get(0).getPresentationName()));
      return centre.get(0);
    }
    GraphicsSymmetricRepeat made=sim.getTransformManager().createGraphicsSymmetricRepeat("Private bottom still mirror y=0");
    made.setPlane(new DoubleVector(BOTTOM_MIRROR_PLANE));made.setSymmetryMode(SymmetryMode.REPEAT);
    double[] plane=made.getPlane().toDoubleArray();
    boolean planeTook=plane.length==4;
    for(int i=0;planeTook&&i<4;i++)planeTook=Math.abs(plane[i]-BOTTOM_MIRROR_PLANE[i])<=1e-12;
    if(!planeTook||made.getSymmetryModeEnum()!=SymmetryMode.REPEAT)throw new IllegalStateException("Private bottom still mirror did not take: plane="+Arrays.toString(plane)+" mode="+made.getSymmetryModeEnum());
    record.putAll(map("mirror_source","new private graphics symmetric repeat (no y=0 symmetry repeat in the sim)","mirror_transform",made.getPresentationName(),
      "mirror_plane_abcd",plane,"mirror_mode",String.valueOf(made.getSymmetryModeEnum())));
    return made;
  }
  // Reads what domainKind needs from the solved sim (read only): the car's and the fluid regions' y bounds and every symmetry
  // boundary of the fluid regions with its y extent. Detected here, never from an operator flag. Any failure while reading
  // (bounds, boundary types, symmetry extents) leaves the source half-car with the reason, as before this check existed.
  private static Map<String,Object> simulatedDomain(Scene scene,List<Region> fluid,Bounds3D car){
    try{
      Bounds3D volume=scene.computeBoundsForParts(new ArrayList<NamedObject>(fluid));boolean known=volume.verifyInitialized();
      List<Object> symmetries=new ArrayList<>();int onY0=0,unknown=0;
      for(Region region:fluid)for(Boundary boundary:region.getBoundaryManager().getObjects()){
        if(!(boundary.getBoundaryType() instanceof SymmetryBoundary))continue;
        Bounds3D extent=scene.computeBoundsForParts(List.<NamedObject>of(boundary));boolean initialized=extent.verifyInitialized();
        boolean y0=initialized&&symmetryOnY0(extent.getLower(1),extent.getUpper(1));
        if(y0)onY0++;if(!initialized)unknown++;
        symmetries.add(map("region",region.getPresentationName(),"boundary",boundary.getPresentationName(),"y_m",initialized?new double[]{extent.getLower(1),extent.getUpper(1)}:null,"on_y0",y0));
      }
      double carLow=car.getLower(1),carHigh=car.getUpper(1),fluidLow=known?volume.getLower(1):Double.NaN,fluidHigh=known?volume.getUpper(1):Double.NaN;
      String reason=domainHalfReason(onY0,unknown,carLow,carHigh,fluidLow,fluidHigh);
      return map("kind",reason==null?"full":"half","reason",reason==null?"all full-domain conditions hold":reason,"rule",DOMAIN_RULE,"tolerance_m",DOMAIN_Y0_TOLERANCE_M,
        "car_side_m",DOMAIN_FULL_CAR_SIDE_M,"car_y_m",new double[]{carLow,carHigh},"fluid_y_m",new double[]{fluidLow,fluidHigh},
        "y0_symmetry_boundaries",onY0,"unknown_symmetry_boundaries",unknown,"symmetry_boundaries",symmetries);
    }catch(RuntimeException error){
      return map("kind","half","reason","domain detection failed ("+error.getClass().getSimpleName()+": "+error.getMessage()+")");
    }
  }
  // The fluid volume's attitude (ATTITUDE_PARAMETERS) from the solved sim's own global parameters, for full-domain sweeps only.
  // Returns "entries" for the label and "warnings" for parameters of those names that could not be shown; it never fails.
  private static Map<String,Object> fluidAttitude(Simulation sim){
    GlobalParameterManager globals=sim.get(GlobalParameterManager.class);List<Map<String,Object>> shown=new ArrayList<>();List<String> warnings=new ArrayList<>();
    for(String[] entry:ATTITUDE_PARAMETERS){
      try{
        if(!globals.has(entry[1]))continue;
        NamedObject parameter=globals.getObject(entry[1]);
        if(!(parameter instanceof ScalarGlobalParameter scalar)){warnings.add(entry[1]+" is "+(parameter==null?"null":parameter.getClass().getSimpleName())+", not a scalar parameter; left out of the label");continue;}
        ScalarPhysicalQuantity quantity=scalar.getQuantity();Units units=quantity.getUnits();double si=quantity.getSIValue();
        // STAR's own SI -> unit conversion (20.04 bytecode: si / conversion - offset), so the label shows the parameter's units.
        double value=units==null?si:units.convertOutput(si);
        Map<String,Object> row=attitudeEntry(entry[0],entry[1],value,units==null?null:units.getPresentationName(),entry[2],Integer.parseInt(entry[3]));
        if(row==null){warnings.add(entry[1]+" does not evaluate to a finite number; left out of the label");continue;}
        row.put("definition",String.valueOf(quantity.getDefinition()));row.put("value_si",si);shown.add(row);
      }catch(RuntimeException error){warnings.add(entry[1]+" could not be read ("+error.getClass().getSimpleName()+": "+error.getMessage()+"); left out of the label");}
    }
    return map("entries",shown,"warnings",warnings);
  }
  // Bottom stills (#216): saved scenes, displayers, parts and regions are read only; one new private scene shows exactly
  // the car surfaces (canonical parts plus extra car walls) coloured by the selected saved scalar's field, units, colour map and fill.
  private void exportBottom(Simulation sim,FvRepresentation volume,Path out,String mode,String targetHash,int iteration,Path source,Path staged,String id) throws Exception {
    boolean wallShear=bottomWallShear(id),rearWing=bottomRearWing(id),behind=bottomBehind(id);
    // The view: from below for the full-car and rear wing bottom stills, from behind for the rear wing rear stills.
    String viewId=stillView(id)[0],imageName=stillView(id)[1];double[] viewDirection=stillDirection(id),viewUp=stillUp(id);
    String quantityName=wallShear?"Wall shear stress":"Surface pressure";
    Collection<Region> regions=sim.getRegionManager().getObjects();
    if(rearWing){
      List<String> names=new ArrayList<>();
      for(Region region:regions)for(Boundary boundary:region.getBoundaryManager().getObjects())if(!regionInterface(boundary))names.add(boundary.getPresentationName());
      String missing=rearWingMissing(names);
      if(missing!=null){rearWingSkip(out,mode,targetHash,iteration,source,staged,volume,id,missing,names);return;}
    }
    CarParts parts=carParts(regions);Region carRegion=parts.region;
    // The car drawn and framed: canonical parts plus any extra car walls. A saved source must show the canonical parts.
    List<NamedObject> car=parts.surfaces;Set<NamedObject> carSet=new HashSet<>(parts.canonical);
    // Rear wing stills draw and frame only the rear wing boundaries; the saved source is still chosen on the whole car.
    List<NamedObject> wing=rearWingOnly(parts.canonical,NamedObject::getPresentationName);
    if(rearWing&&wing.size()!=REAR_WING_BOUNDARIES.size())throw new IllegalStateException("No identifiable rear wing: the car region has no boundary named "+REAR_WING_BOUNDARIES+"; the rear wing stills are skipped");
    FieldFunction builtInPressure=sim.getFieldFunctionManager().getFunction("Pressure"),builtInWallShear=wallShear?builtInWallShear(sim):null;
    // Inventory of every saved scene and every scalar and vector displayer, written before selection and kept when it fails.
    List<Displayer> candidates=new ArrayList<>();List<ScalarDisplayer> scalars=new ArrayList<>();List<Object> scenes=new ArrayList<>(),inspected=new ArrayList<>();
    Map<Map<String,Object>,Set<NamedObject>> rowInputs=new IdentityHashMap<>();
    for(Scene saved:sim.getSceneManager().getScenes()){
      List<Object> displayers=new ArrayList<>();
      for(DisplayerBase display:saved.getDisplayerManager().getObjects()){
        displayers.add(named(display));
        if(!(display instanceof ScalarDisplayer)&&!(display instanceof VectorDisplayer))continue;
        Displayer shown=(Displayer)display;
        DisplayQuantity quantity=savedQuantity(shown);FieldFunction field=quantity.getFieldFunction(),root=field==null?null:vectorRoot(field);
        Set<NamedObject> inputs=new HashSet<>(shown.getInputParts().getObjects());
        boolean match=field!=null&&(wallShear?wallShearSource(shown,builtInWallShear)&&inputs.containsAll(carSet):shown instanceof ScalarDisplayer&&field.equals(builtInPressure)&&savedCarInputs(inputs,carSet,car));
        Map<String,Object> row=map("scene",saved.getPresentationName(),"displayer",shown.getPresentationName(),"class",shown.getClass().getName(),"field",field==null?null:named(field),
          "function",field==null?null:field.getFunctionName(),"root",root==null?null:named(root),"root_function",root==null?null:root.getFunctionName(),
          "root_class",root==null?null:root.getClass().getName(),"units",quantity.getUnits()==null?null:quantity.getUnits().getPresentationName(),"range",Arrays.asList(finiteOrText(savedMin(shown)),finiteOrText(savedMax(shown))),
          "auto_range",String.valueOf(quantity.getAutoRangeEnum()),"input_count",inputs.size(),"shows_all_car_boundaries",inputs.containsAll(carSet),"candidate",match);
        if(shown instanceof VectorDisplayer vector)row.putAll(map("vector_display_mode",String.valueOf(vector.getDisplayModeEnum()),"vector_colour_mode",String.valueOf(vector.getVectorColorModeEnum())));
        inspected.add(row);rowInputs.put(row,inputs);
        if(match){candidates.add(shown);if(shown instanceof ScalarDisplayer scalar)scalars.add(scalar);}
      }
      scenes.add(map("scene",saved.getPresentationName(),"displayers",displayers));
    }
    if(candidates.isEmpty())for(Map.Entry<Map<String,Object>,Set<NamedObject>> e:rowInputs.entrySet())e.getKey().putAll(carInputDiagnostics(e.getValue(),carSet,car));
    Files.writeString(out.resolve("saved-scene-metadata.txt"),json(map("schema",1,"target",id,"built_in_wall_shear",builtInWallShear==null?null:map("function",builtInWallShear.getFunctionName(),"name",builtInWallShear.getPresentationName(),"class",builtInWallShear.getClass().getName()),"scenes",scenes,"displayers",inspected)));
    // As streamline-stills: a preferred surface displayer showing the built-in Pressure Coefficient is the only candidate.
    ScalarDisplayer coefficient=wallShear?null:surfaceCoefficient(sim,carSet,car);
    if(coefficient!=null){candidates.clear();candidates.add(coefficient);scalars.clear();scalars.add(coefficient);}
    Displayer original=wallShear?savedWallShear(candidates,builtInWallShear):surfacePressure(scalars);
    List<Object> candidateScenes=new ArrayList<>();for(Displayer c:candidates)candidateScenes.add(c.getScene().getPresentationName()+"/"+c.getPresentationName());
    DisplayQuantity savedQuantity=savedQuantity(original);
    FieldFunction field=surfaceField(original);Units units=savedQuantity.getUnits();
    double savedMin=savedMin(original),savedMax=savedMax(original);
    Legend savedLegend=savedLegend(original);
    Map<String,Object> proof=representationProof(original.getRepresentation(),volume);
    if(!Boolean.TRUE.equals(proof.get("resolved_to_volume_mesh")))throw new IllegalStateException("Saved "+quantityName.toLowerCase(Locale.ROOT)+" representation must resolve to Volume Mesh; found "+json(proof));
    if(coefficient!=null)dimensionless("Surface pressure coefficient",field,units);
    else siUnits(quantityName,field,units,"Pa",Dimensions.Builder().mass(1).length(-1).time(-2).build());
    double min,max;int labels;String format;
    // Wall shear: the car is coloured by the built-in Skin Friction Coefficient with references set here (WSS_CF_*).
    star.flow.SkinFrictionCoefficientFunction cf=wallShear?builtInSkinFriction(sim):null;
    Map<String,Object> friction=wallShear?skinFrictionReferences(sim,volume,carRegion,car,cf):null;
    if(wallShear){
      if(!cf.getPresentationName().equals(WSS_CF_TITLE)){friction.put("presentation_name_renamed_from",cf.getPresentationName());cf.setPresentationName(WSS_CF_TITLE);}
      min=WSS_CF_MIN;max=WSS_CF_MAX;labels=WSS_CF_LABELS;format=WSS_CF_FORMAT;
    } else if(coefficient!=null){min=SURFACE_CP_MIN;max=SURFACE_CP_MAX;labels=SURFACE_CP_LABELS;format=SURFACE_CP_FORMAT;
    } else {min=BOTTOM_PRESSURE_MIN;max=BOTTOM_PRESSURE_MAX;labels=BOTTOM_PRESSURE_LABELS;format=BOTTOM_PRESSURE_FORMAT;}
    if(labels<2||labels>21||format==null||format.isBlank()||format.length()>40)throw new IllegalStateException(quantityName+" legend labels unusable: "+labels+" "+format);
    try {String.format(Locale.ROOT,format,min);} catch(IllegalFormatException error){throw new IllegalStateException(quantityName+" legend label format unusable: "+format);}
    // STAR 20.04 ignores Legend.setDataName; the title is "<field presentation name> (<units>)" of the field that colours
    // the new displayer. Wall shear is coloured by the dimensionless Skin Friction Coefficient, titled by its name alone
    // (WSS_CF_TITLE, Fir preview 2026-11-27); the preview must confirm the title in the image.
    String title=field.getPresentationName()+" ("+units.getPresentationName()+")",magnitudeTitle=title;
    if(coefficient!=null)title=magnitudeTitle=legendTitle(field.getPresentationName(),units.getPresentationName());
    if(wallShear)title=magnitudeTitle=WSS_CF_TITLE;
    String boxTitle=magnitudeTitle.length()>title.length()?magnitudeTitle:title;
    Map<String,Object> legendLayout=rearWing?bottomLegend(boxTitle,labels,format,REAR_WING_FRAME):bottomLegend(boxTitle,labels,format);
    if(wallShear)legendLayout.putAll(map("title",title,"title_source","presentation name of the colouring field, the built-in Skin Friction Coefficient (dimensionless, so no units); STAR derives it",
      "box_title",boxTitle,"title_check","unverified until a preview: the image must show title"));
    // Only the new scene and displayer are changed. Saved scenes, displayers and parts are read-only.
    Scene scene=sim.getSceneManager().createScene("Private bottom still "+id);scene.applyRepresentation(volume);
    // Pressure: a new scalar displayer of the saved field. Wall shear (#227): a new vector displayer of the built-in
    // WallShearStress vector itself, drawn as Line Integral Convolution streaks and coloured by the Skin Friction Coefficient.
    ScalarDisplayer pressureSurface=wallShear?null:scene.getDisplayerManager().createScalarDisplayer("Car surface "+quantityName.toLowerCase(Locale.ROOT));
    VectorDisplayer lic=wallShear?scene.getDisplayerManager().createVectorDisplayer("Car surface "+quantityName.toLowerCase(Locale.ROOT)):null;
    Displayer surface=wallShear?lic:pressureSurface;FieldFunction shownField=wallShear?builtInWallShear:field;
    surface.setRepresentation(volume);surface.setUseIdealizations(false);surface.getInputParts().setObjects(rearWing?wing:car);
    DisplayQuantity quantity=wallShear?lic.getVectorDisplayQuantity():pressureSurface.getScalarDisplayQuantity();quantity.setFieldFunction(shownField);quantity.setUnits(units);
    double[] shownRange=wallShear?WSS_VECTOR_RANGE.clone():new double[]{min,max};
    quantity.setAutoRange(AutoRangeMode.NONE);quantity.setClip(ClipMode.NONE);quantity.setRange(shownRange);
    double[] usedRange=quantity.getRange();
    if(!shownField.equals(quantity.getFieldFunction())||!units.equals(quantity.getUnits())||quantity.getAutoRangeEnum()!=AutoRangeMode.NONE||quantity.getClipEnum()!=ClipMode.NONE||usedRange==null||usedRange.length!=2||usedRange[0]!=shownRange[0]||usedRange[1]!=shownRange[1])
      throw new IllegalStateException("Bottom still colouring did not take: auto="+quantity.getAutoRangeEnum()+" clip="+quantity.getClipEnum()+" range="+Arrays.toString(usedRange));
    // A scalar pressure source keeps its fill. The wall shear vector displayer has no fill.
    if(original instanceof ScalarDisplayer scalar&&pressureSurface!=null)pressureSurface.setFillMode(scalar.getFillModeEnum());
    Map<String,Object> licConfig=null;
    if(wallShear){
      lic.setColorMode(VectorColorMode.SCALAR);lic.setDisplayMode(VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC);
      if(lic.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw new IllegalStateException("STAR batch did not accept Line Integral Convolution for the wall shear still: the new vector displayer's mode reads "+lic.getDisplayModeEnum()+" (#227)");
      if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw new IllegalStateException("Wall shear LIC must be coloured by the Skin Friction Coefficient (VectorColorMode.SCALAR); found "+lic.getVectorColorModeEnum());
      ColoringScalarDisplayQuantity colour=lic.getColoringScalar();
      colour.setFieldFunction(cf);colour.setAutoRange(AutoRangeMode.NONE);colour.setClip(ClipMode.NONE);colour.setRange(new double[]{min,max});
      dimensionless("Skin friction coefficient",cf,colour.getUnits());
      double[] colourRange=colour.getRange();
      if(!cf.equals(colour.getFieldFunction())||colour.getAutoRangeEnum()!=AutoRangeMode.NONE||colour.getClipEnum()!=ClipMode.NONE||colourRange==null||colourRange.length!=2||colourRange[0]!=min||colourRange[1]!=max)
        throw new IllegalStateException("Wall shear Skin Friction Coefficient colouring did not take: auto="+colour.getAutoRangeEnum()+" clip="+colour.getClipEnum()+" range="+Arrays.toString(colourRange));
      licConfig=wallShearLic(original,lic.getLICSettings());
      // The projection mode is the new displayer's default, read back and recorded; it is never set or copied.
      licConfig.putAll(map("wss_projection",String.valueOf(lic.getConstrainEnum()),"wss_projection_rule","new vector displayer default, not set"));
    }
    // Rear wing stills only: specular lighting off on the new displayer (its other lighting terms unchanged), read back.
    Map<String,Object> lighting=null;
    if(rearWing){
      double[] before=surface.getLighting().toDoubleArray(),applied=specularOff(before);
      surface.setLighting(new DoubleVector(applied));
      double[] after=surface.getLighting().toDoubleArray();
      if(!Arrays.equals(after,applied))throw new IllegalStateException("Rear wing still specular-off lighting did not take: set "+Arrays.toString(applied)+", read "+Arrays.toString(after));
      lighting=map("lighting_default",before,"lighting",after,"lighting_order","ambient, diffuse, specular, specular power",
        "lighting_rule","specular off: only the new displayer's specular term set to "+REAR_WING_SPECULAR+"; the full-car stills keep STAR's default");
    }
    Legend legend=wallShear?lic.getLegend():pressureSurface.getLegend();LookupTable savedMap=savedLegend.getLookupTable();
    legend.setLookupTable(savedMap);legend.setLutReverse(savedLegend.getLutReverse());legend.setScaleMode(LutScale.LINEAR);legend.setVisible(true);
    legend.setOrientation(LegendOrientation.LEGEND_ORIENTATION_HORIZONTAL);legend.setPositionCoordinate(new DoubleVector(new double[]{BOTTOM_LEGEND_X,BOTTOM_LEGEND_Y}));
    legend.setWidth(BOTTOM_LEGEND_LENGTH);legend.setHeight(BOTTOM_LEGEND_THICKNESS);legend.setLabelHeight(BOTTOM_LEGEND_LABEL_HEIGHT);legend.setTitleHeight(BOTTOM_LEGEND_TITLE_HEIGHT);
    legend.setNumberOfLabels(labels);legend.setLabelFormat(format);legend.setTextColor(new DoubleVector(BOTTOM_TEXT));
    if(!savedMap.equals(legend.getLookupTable())||legend.getLutReverse()!=savedLegend.getLutReverse())throw new IllegalStateException("Bottom still legend did not take the saved colour map");
    scene.setBackgroundColorMode(BackgroundColorMode.SOLID);scene.getSolidBackgroundColor().setColor(new DoubleVector(new double[]{1,1,1}));
    scene.setAxesVisible(true);scene.setAxesTextColor(new DoubleVector(BOTTOM_TEXT));
    Bounds3D bounds=scene.computeBoundsForParts(car);if(!bounds.verifyInitialized())throw new IllegalStateException("Car bounds unavailable");
    double[] size=bounds.computeSize();finite(size);
    if(size[0]<1||size[0]>15||size[1]<.1||size[1]>5||size[2]<.1||size[2]>5)throw new IllegalStateException(nonCarBounds(parts));
    double[] carLower={bounds.getLower(0),bounds.getLower(1),bounds.getLower(2)},carUpper={bounds.getUpper(0),bounds.getUpper(1),bounds.getUpper(2)};
    // Both halves (half-car model): the one displayer shows the simulated half and its mirror image across y=0, and the
    // camera fits the mirrored extent. The scalar range, colour map and legend are unchanged.
    Map<String,Object> shownCar=bottomShownCar(carLower,carUpper);
    if(Boolean.TRUE.equals(shownCar.get("mirrored"))){
      VisTransform mirror=bottomMirror(sim,scene,carRegion,shownCar);
      surface.setVisTransform(mirror);
      if(!mirror.equals(surface.getVisTransform()))throw new IllegalStateException("Bottom still mirror did not take: "+surface.getVisTransform());
    } else if(surface.getVisTransform()!=null&&!(surface.getVisTransform() instanceof IdentityTransform))throw new IllegalStateException("New bottom still displayer transformed");
    double[] shownLower=(double[])shownCar.get("shown_lower_xyz_m"),shownUpper=(double[])shownCar.get("shown_upper_xyz_m"),shownSize=new double[3];
    for(int a=0;a<3;a++)shownSize[a]=shownUpper[a]-shownLower[a];
    // Rear wing stills frame the rear wing alone (mirrored as the car is); the camera stays as far below as the car's.
    Map<String,Object> shownWing=null;
    if(rearWing){
      Bounds3D wingBounds=scene.computeBoundsForParts(wing);
      if(!wingBounds.verifyInitialized())throw new IllegalStateException(REAR_WING_BOUNDARIES+" bounds unavailable");
      shownWing=bottomShownRearWing(shownCar,carLower,carUpper,new double[]{wingBounds.getLower(0),wingBounds.getLower(1),wingBounds.getLower(2)},new double[]{wingBounds.getUpper(0),wingBounds.getUpper(1),wingBounds.getUpper(2)});
    }
    Map<String,Object> camera=rearWing?bottomCamera((double[])shownWing.get("shown_lower_xyz_m"),(double[])shownWing.get("shown_upper_xyz_m"),2*Math.sqrt(dot(shownSize,shownSize)),REAR_WING_FRAME,viewId,viewDirection,viewUp):
      bottomCamera(shownLower,shownUpper,2*Math.sqrt(dot(shownSize,shownSize)));
    Map<String,Object> config=map("schema",1,"sweep_id",id,"source_sha256",SOURCE_SHA,"source_path",source.toString(),"source_job",source.getParent().getFileName().toString(),"source_bytes",Files.size(staged),"iteration",iteration,"cells",volume.getCellCount(),
      "target_contract_sha256",targetHash,"runtime_package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"macro_sha256",env("AERO_MACRO_SHA256"),
      "surface",wallShear?"wall shear stress":"pressure","saved_scene",original.getScene().getPresentationName(),"saved_displayer",original.getPresentationName(),"candidate_scenes",candidateScenes,
      "saved_displayer_class",original.getClass().getName(),"saved_field",named(savedQuantity.getFieldFunction()),
      "saved_vector_display",original instanceof VectorDisplayer vector?map("display_mode",String.valueOf(vector.getDisplayModeEnum()),"colour_mode",String.valueOf(vector.getVectorColorModeEnum())):null,
      "field",named(wallShear?cf:field),"field_function",(wallShear?cf:field).getFunctionName(),"field_root",named(vectorRoot(wallShear?cf:field)),"units",coefficient!=null||wallShear?"dimensionless":units.getPresentationName(),
      "saved_range",Arrays.asList(finiteOrText(savedMin),finiteOrText(savedMax)),"saved_auto_range",String.valueOf(savedQuantity.getAutoRangeEnum()),"range",Arrays.asList(min,max),
      "range_rule",wallShear?"fixed "+WSS_CF_MIN+" to "+WSS_CF_MAX+" Skin Friction Coefficient whatever the saved range or colouring":"fixed "+BOTTOM_PRESSURE_MIN+" to "+BOTTOM_PRESSURE_MAX+" Pa (#216)","outside_range","clip NONE: values beyond the range take the end colours",
      "representation_resolution",proof,"colourmap",savedMap.getPresentationName(),"colourmap_reverse",savedLegend.getLutReverse(),
      "fill",!wallShear&&original instanceof ScalarDisplayer scalar?scalar.getFillModeEnum().toString():"none (LIC vector displayer)",
      "legend",legendLayout,"body_visible",true,"view",viewId,"view_direction",viewDirection,"view_up",viewUp,"projection","parallel","car_bounds",bounds.toArray(),"shown_car",shownCar,"camera",camera,
      "camera_policy","parallel view from directly below (camera -Z, up -Y, +X right); shown car bounds (raw, mirrored across y=0 for a half-car model) fill frame x "+BOTTOM_LEFT+".."+BOTTOM_RIGHT+" or y "+BOTTOM_BOTTOM+".."+BOTTOM_TOP+", whichever binds first, centred there",
      "image",imageName,"width",WIDTH,"height",HEIGHT,"data_domain",Boolean.TRUE.equals(shownCar.get("mirrored"))?BOTTOM_DATA_DOMAIN:"whole car simulated, no mirroring");
    // Replaces the Pa range_rule in place; saved_range and saved_auto_range are the same values.
    if(coefficient!=null)config.putAll(coefficientRecord(coefficient,savedQuantity,title));
    if(rearWing)config.putAll(map("shown_parts","rear wing only",
      "camera_policy","parallel view "+(behind?"from directly behind, level (camera -X looking along +X, up +Z, -Y right)":"from directly below (camera -Z, up -Y, +X right)")+"; shown rear wing bounds (raw, mirrored across y=0 when the car is) fill frame x "+REAR_WING_LEFT+".."+REAR_WING_RIGHT+" or y "+REAR_WING_BOTTOM+".."+REAR_WING_TOP+", whichever binds first, centred there; colours, range, legend and LIC as the full-car still",
      "rear_wing",shownWing));
    if(lighting!=null)config.putAll(lighting);
    if(licConfig!=null){config.put("shown_as","the built-in Wall Shear Stress vector drawn as Line Integral Convolution streaks, coloured by the built-in Skin Friction Coefficient");config.putAll(licConfig);}
    if(friction!=null)config.putAll(map("quantity","skin friction coefficient","shown_vector_range_pa",Arrays.asList(shownRange[0],shownRange[1]),"skin_friction",friction,"warnings",friction.get("warnings")));
    config.putAll(parts.record());
    byte[] configBytes=json(config).getBytes(StandardCharsets.UTF_8);String fingerprint=sha(configBytes);
    Files.write(out.resolve("render-config.json"),configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
    if(mode.equals("render")&&!autoAccept()){
      byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));
      if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Computed bottom still configuration differs from approved preview");
    }
    Files.createDirectory(out.resolve("stills"));
    scene.initializeAndWait();
    // Diagnostic only: before the first print STAR may still report a stale display property (Fir job 2378972).
    String modeBeforePrint=wallShear?String.valueOf(lic.getDisplayModeEnum()):null;Map<String,Object> drawnColour=null;
    double[] focal=(double[])camera.get("camera_focal"),eye=(double[])camera.get("camera_eye");double scale=(Double)camera.get("parallel_scale");
    scene.getCurrentView().setInput(new DoubleVector(focal),new DoubleVector(eye),new DoubleVector(viewUp),scale,1,30.0);scene.getCurrentView().setProjectionModeToParallel();
    Path image=out.resolve(imageName);
    // STAR documents LIC hardcopies failing when graphics memory runs out; say so instead of a bare render error.
    try {scene.printAndWait(image.toString(),1,WIDTH,HEIGHT,true,false);}
    catch(RuntimeException error){if(wallShear)throw new IllegalStateException("STAR batch could not print the Line Integral Convolution wall shear still at "+WIDTH+"x"+HEIGHT+": "+error.getMessage(),error);throw error;}
    if(wallShear){
      // render-config.json is already written (and must match the preview byte for byte), so the display mode re-read
      // after the print goes to display-mode-after-print.json. It is the DisplayMode property setDisplayMode wrote (no
      // effective mode exists), a guard against the server reverting it; only the preview image proves streaks were drawn.
      String modeAfterPrint=licAfterPrint(lic.getDisplayModeEnum());LICSettings drawn=lic.getLICSettings();
      drawnColour=drawnSkinFriction(lic,cf,friction);
      Files.writeString(out.resolve("display-mode-after-print.json"),json(map("display_mode_after_print",modeAfterPrint,"display_mode_before_print",modeBeforePrint,
        "read","VectorDisplayer.getDisplayModeEnum() re-read after printAndWait: the DisplayMode property setDisplayMode wrote (STAR 20.04 has no effective display mode); "+
          "a guard against the server reverting it, not proof that streaks were drawn, which only the image shows",
        "lic_after_print",map("intensity",drawn.getIntensity(),"noise_frequency",drawn.getNoiseFrequency(),"line_length",drawn.getLineLength(),"append_data",drawn.getAppendData()),
        "render_config_sha256",fingerprint))+"\n");
      sim.println("AERO_DISPLAY_MODE_AFTER_PRINT="+modeAfterPrint);
    }
    if(autoAccept()){acceptImage(image,BOTTOM_GATE_LEGEND_X);Files.writeString(out.resolve("first-frame-accepted"),fingerprint+"\n");}
    if(sim.getSimulationIterator().getCurrentIteration()!=iteration||volume.getCellCount()!=((Number)config.get("cells")).longValue())throw new IllegalStateException("Solution changed");
    List<Object> images=List.of(map("name",imageName,"view",viewId,"field",named(wallShear?cf:field),"units",wallShear?"dimensionless":units.getPresentationName(),"range",Arrays.asList(min,max),
      "camera_focal",focal,"camera_eye",eye,"camera_up",viewUp,"parallel_scale",scale,"bytes",Files.size(image),"sha256",sha(Files.readAllBytes(image)),"colour",drawnColour));
    acceptedConfig(out,fingerprint);
    Files.writeString(out.resolve("stills-manifest.json"),json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"images",images)));
    Files.writeString(out.resolve(mode+"-complete"),images.size()+" bottom still; iteration and cell count unchanged; config "+fingerprint+"\n");
  }
  // A rear wing still with no rear wing to draw: a successful job with no image, its result bound to the source like any render
  // config (render-config.json, its SHA, the stills manifest with no images and skip REAR_WING_SKIP, machine acceptance and
  // <mode>-complete). The operator accepts it only for a rear wing target, and the collector marks all four rear wing stills.
  private void rearWingSkip(Path out,String mode,String targetHash,int iteration,Path source,Path staged,FvRepresentation volume,String id,String reason,List<String> names) throws Exception {
    Map<String,Object> config=map("schema",1,"sweep_id",id,"source_sha256",SOURCE_SHA,"source_path",source.toString(),"source_job",source.getParent().getFileName().toString(),"source_bytes",Files.size(staged),"iteration",iteration,"cells",volume.getCellCount(),
      "target_contract_sha256",targetHash,"runtime_package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"macro_sha256",env("AERO_MACRO_SHA256"),
      "result",REAR_WING_SKIP,"rear_wing",map("found",false,"boundaries",REAR_WING_BOUNDARIES,"reason",reason,"boundary_names",boundedNames(names)));
    byte[] configBytes=json(config).getBytes(StandardCharsets.UTF_8);String fingerprint=sha(configBytes);
    Files.write(out.resolve("render-config.json"),configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
    if(mode.equals("render")&&!autoAccept()){
      byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));
      if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Computed rear wing skip differs from approved preview");
    }
    acceptedConfig(out,fingerprint);
    Files.writeString(out.resolve("stills-manifest.json"),json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"images",List.of(),"skip",REAR_WING_SKIP)));
    Files.writeString(out.resolve(mode+"-complete"),"0 bottom stills; "+REAR_WING_SKIP+": "+reason+"; config "+fingerprint+"\n");
  }
  private void exportStills(Simulation sim,FvRepresentation volume,Path out,String mode,String targetHash,int iteration,Path source,Path staged,String stillsId) throws Exception {
    boolean velocityOnly=stillsVelocityOnly(stillsId);
    String colourmapName=stillsColourmap(stillsId);
    List<StreamPart> streams=new ArrayList<>();
    for(star.common.Part part:sim.getPartManager().getObjects())if(part instanceof StreamPart stream)streams.add(stream);
    streams.sort(Comparator.comparing(StreamPart::getPresentationName));
    List<Object> inventory=new ArrayList<>();Set<String> names=new HashSet<>();
    for(int i=0;i<streams.size();i++){
      StreamPart stream=streams.get(i);List<Object> inputs=new ArrayList<>();
      for(NamedObject input:stream.getInputParts().getObjects())inputs.add(named(input));
      inventory.add(map("index",i,"part",named(stream),"inputs",inputs,"field",named(stream.getFieldFunction()),"seed_mode",stream.getModeEnum().toString()));
    }
    Files.writeString(out.resolve("streamline-inventory.json"),json(map("schema",1,"count",streams.size(),"parts",inventory,
      "status",streams.isEmpty()?"No saved streamline derived parts; no images rendered":"saved parts only; seeds and integration unchanged")));
    // Inventory is retained even when the source cannot satisfy this contract.
    if(streams.isEmpty())throw new IllegalStateException("No saved StreamPart derived parts; inventory retained; no render");
    if(streams.size()>100)throw new IllegalStateException("More than 100 saved streamline parts; split only after inspection; no render");
    for(StreamPart stream:streams)if(!names.add(stream.getPresentationName()))throw new IllegalStateException("Duplicate streamline names; stable inventory requires inspection");
    Collection<Region> regions=sim.getRegionManager().getObjects();
    CarParts parts=carParts(regions);List<NamedObject> car=parts.surfaces;Set<NamedObject> carSet=new HashSet<>(parts.canonical);
    List<ScalarDisplayer> candidates=new ArrayList<>();List<Object> inspected=new ArrayList<>();Map<Map<String,Object>,Set<NamedObject>> rowInputs=new IdentityHashMap<>();
    for(Scene saved:sim.getSceneManager().getScenes())for(DisplayerBase display:saved.getDisplayerManager().getObjects())if(display instanceof ScalarDisplayer scalar){
      FieldFunction field=scalar.getScalarDisplayQuantity().getFieldFunction();
      Set<NamedObject> inputs=new HashSet<>(scalar.getInputParts().getObjects());
      Map<String,Object> row=map("scene",saved.getPresentationName(),"displayer",scalar.getPresentationName(),"field",named(field),"function",field.getFunctionName(),"input_count",inputs.size());
      inspected.add(row);rowInputs.put(row,inputs);
      if(field.equals(sim.getFieldFunctionManager().getFunction("Pressure"))&&savedCarInputs(inputs,carSet,car))candidates.add(scalar);
    }
    if(candidates.isEmpty()&&!velocityOnly)for(Map.Entry<Map<String,Object>,Set<NamedObject>> e:rowInputs.entrySet())e.getKey().putAll(carInputDiagnostics(e.getValue(),carSet,car));
    Files.writeString(out.resolve("saved-scene-metadata.txt"),json(inspected));
    // A preferred surface displayer showing the built-in Pressure Coefficient is the only candidate; its range becomes the fixed Cp range.
    ScalarDisplayer coefficient=velocityOnly?null:surfaceCoefficient(sim,carSet,car);
    if(coefficient!=null){candidates.clear();candidates.add(coefficient);}
    // Car surface: the saved pressure colouring (streamline-stills) or one constant grey (streamline-stills-velocity, no saved scalar needed).
    ScalarDisplayer original=null;FieldFunction pressure=null;Units units=null;double min=0,max=0;Map<String,Object> proof=null;List<Object> candidateScenes=new ArrayList<>();
    if(!velocityOnly){
      original=surfacePressure(candidates);pressure=original.getScalarDisplayQuantity().getFieldFunction();
      for(ScalarDisplayer c:candidates)candidateScenes.add(c.getScene().getPresentationName());
      units=original.getScalarDisplayQuantity().getUnits();
      min=original.getScalarDisplayQuantity().getRangeMin();max=original.getScalarDisplayQuantity().getRangeMax();
      proof=representationProof(original.getRepresentation(),volume);
      if(!Boolean.TRUE.equals(proof.get("resolved_to_volume_mesh")))throw new IllegalStateException("Saved pressure representation must resolve to Volume Mesh; found "+json(proof));
      if(coefficient!=null){dimensionless("Surface pressure coefficient",pressure,units);min=SURFACE_CP_MIN;max=SURFACE_CP_MAX;}
      else siUnits("Surface pressure",pressure,units,"Pa",Dimensions.Builder().mass(1).length(-1).time(-2).build());
      if(!Double.isFinite(min)||!Double.isFinite(max)||min>=max)throw new IllegalStateException("Saved pressure range must be finite and increasing; found "+min+","+max);
    }
    // Streamline colour: magnitude of each saved part's own Velocity field, m/s, fixed range from Air_Speed.
    Units speedUnits=(Units)sim.getUnitsManager().getObject("m/s");FieldFunction speed=velocityMagnitude(sim,speedUnits);
    FieldFunction velocityRoot=((VectorMagnitudeFieldFunction)speed).getRootFunction();
    for(StreamPart stream:streams)if(!velocityRoot.equals(stream.getFieldFunction()))throw new IllegalStateException("Streamline part "+stream.getPresentationName()+" integrates "+stream.getFieldFunction().getFunctionName()+", not Velocity; refusing to colour it by Velocity magnitude");
    double[] airSi=airSpeedSi(sim,speedUnits),velocity=stillsVelocityRange(airSi);int velocityLabels=stillsVelocityLabels(velocity[1],velocity[2]);
    LookupTableManager luts=sim.get(LookupTableManager.class);
    double[] colourValues=stillsVelocityColorValues(stillsId),alphaValues={0,1,1,1};
    // A same-named table identical to ours is a leftover of an earlier run and is replaced; any other is refused.
    LookupTable stale=luts.has(colourmapName)?luts.getObject(colourmapName):null;
    if(stale!=null&&!sameVelocityMap(stale,colourValues,alphaValues))throw new IllegalStateException("Colour map "+colourmapName+" already exists with different content; refusing to reuse or overwrite it");
    // STAR 20.04 ignores Legend.setDataName; legend titles are "<field presentation name> (<units>)".
    String pressureTitle=velocityOnly?null:pressure.getPresentationName()+" ("+units.getPresentationName()+")",velocityTitle=speed.getPresentationName()+" ("+speedUnits.getPresentationName()+")";
    if(coefficient!=null)pressureTitle=legendTitle(pressure.getPresentationName(),units.getPresentationName());
    Map<String,Object> legends=stillsLegends(pressureTitle,velocityTitle);
    double velocityLegendY=stillsVelocityLegendY(pressureTitle);
    // STAR saves user tables into its client settings; prove those are this job's private directory first.
    Path clientSettings=privateClientSettings(System.getProperty("netbeans.user"),Paths.get(env("SLURM_TMPDIR")));
    String places=placesUserDirectory(clientSettings);
    boolean replacedStale=stale!=null;
    if(replacedStale){luts.remove(stale);if(luts.has(colourmapName))throw new IllegalStateException("Stale colour map "+colourmapName+" could not be deleted");}
    UserLookupTable velocityMap=null;StreamDisplayer line=null;LookupTable lineDefault=null;Throwable failure=null;boolean deleted=false;
    try {
      // New user lookup table in the private copy; it must read back exactly before use.
      velocityMap=luts.createLookupTable();velocityMap.setPresentationName(colourmapName);
      velocityMap.setColorMap(new ColorMap(new DoubleVector(colourValues),new DoubleVector(alphaValues),LookupTable.RGB));
      ColorMap readBack=velocityMap.getColorMap();
      if(!colourmapName.equals(velocityMap.getPresentationName())||!luts.has(colourmapName)||!velocityMap.equals(luts.getObject(colourmapName))||readBack==null||
         readBack.getColorSpace()!=LookupTable.RGB||!near(readBack.getColorValues().toDoubleArray(),colourValues)||!near(readBack.getAlphaValues().toDoubleArray(),alphaValues))
        throw new IllegalStateException("Custom velocity colour map did not read back: name="+velocityMap.getPresentationName()+" map="+(readBack==null?"null":readBack.getColorSpace()+" "+readBack.getColorValues()+" alpha "+readBack.getAlphaValues()));
      // Only new displayers are changed. Saved scenes and StreamPart settings are read-only.
      Scene scene=sim.getSceneManager().createScene("Private streamline stills");scene.applyRepresentation(volume);
      if(velocityOnly){
        PartDisplayer surface=scene.getDisplayerManager().createPartDisplayer("Car surface grey");
        surface.setRepresentation(volume);surface.setUseIdealizations(false);surface.getInputParts().setObjects(car);
        surface.setSurface(true);surface.setOutline(false);surface.setMesh(false);
        surface.setColorMode(PartColorMode.CONSTANT);surface.setDisplayerColor(new DoubleVector(STILLS_SURFACE_GREY));
        if(surface.getColorModeEnum()!=PartColorMode.CONSTANT||!near(surface.getDisplayerColor().toDoubleArray(),STILLS_SURFACE_GREY)||!surface.getSurface())
          throw new IllegalStateException("Grey car surface did not take: mode="+surface.getColorModeEnum()+" colour="+surface.getDisplayerColor());
      } else {
        ScalarDisplayer surface=scene.getDisplayerManager().createScalarDisplayer("Car surface pressure");
        surface.setRepresentation(volume);surface.setUseIdealizations(false);surface.getInputParts().setObjects(car);
        surface.getScalarDisplayQuantity().setFieldFunction(pressure);surface.getScalarDisplayQuantity().setUnits(units);
        surface.getScalarDisplayQuantity().setAutoRange(false);surface.getScalarDisplayQuantity().setClip(false);
        surface.getScalarDisplayQuantity().setRangeMin(min);surface.getScalarDisplayQuantity().setRangeMax(max);surface.setFillMode(original.getFillModeEnum());
        Legend legend=surface.getLegend();legend.setLookupTable(original.getLegend().getLookupTable());legend.setLutReverse(original.getLegend().getLutReverse());
        legend.setScaleMode(LutScale.LINEAR);legend.setVisible(true);
        legend.setOrientation(LegendOrientation.LEGEND_ORIENTATION_VERTICAL);legend.setPositionCoordinate(new DoubleVector(new double[]{STILLS_LEGEND_X,STILLS_PRESSURE_LEGEND_Y}));
        legend.setHeight(STILLS_LEGEND_HEIGHT);legend.setWidth(STILLS_LEGEND_BAR_WIDTH);legend.setLabelHeight(STILLS_LEGEND_LABEL_HEIGHT);legend.setTitleHeight(STILLS_LEGEND_TITLE_HEIGHT);
        if(coefficient!=null){legend.setNumberOfLabels(SURFACE_CP_LABELS);legend.setLabelFormat(SURFACE_CP_FORMAT);}
      }
      line=scene.getDisplayerManager().createStreamDisplayer("One saved streamline part");line.setRepresentation(volume);line.setUseIdealizations(false);
      // The new displayer's own default table: the velocity legend returns to it before our table is deleted.
      lineDefault=line.getLegend().getLookupTable();
      if(lineDefault==null||velocityMap.equals(lineDefault))throw new IllegalStateException("Streamline legend has no default colour map to return to");
      line.setMode(StreamDisplayerMode.LINES);line.setColorMode(StreamColorMode.SCALAR);line.setLineWidth(STILLS_LINE_WIDTH);
      ScalarDisplayQuantity lineSpeed=line.getScalarDisplayQuantity();lineSpeed.setFieldFunction(speed);lineSpeed.setUnits(speedUnits);
      // No clipping: speeds outside the range take the end colours instead of vanishing.
      lineSpeed.setAutoRange(false);lineSpeed.setClip(ClipMode.NONE);lineSpeed.setRangeMax(velocity[2]);lineSpeed.setRangeMin(velocity[1]);
      if(line.getStreamColorModeEnum()!=StreamColorMode.SCALAR||!speed.equals(lineSpeed.getFieldFunction())||!speedUnits.equals(lineSpeed.getUnits())||lineSpeed.getClipEnum()!=ClipMode.NONE||lineSpeed.getRangeMin()!=velocity[1]||lineSpeed.getRangeMax()!=velocity[2])
        throw new IllegalStateException("Streamline colouring did not take: mode="+line.getStreamColorModeEnum()+" clip="+lineSpeed.getClipEnum()+" range="+lineSpeed.getRangeMin()+","+lineSpeed.getRangeMax());
      Legend speedLegend=line.getLegend();speedLegend.setLookupTable(velocityMap);speedLegend.setLutReverse(false);
      if(!velocityMap.equals(speedLegend.getLookupTable())||speedLegend.getLutReverse())throw new IllegalStateException("Velocity legend did not take the custom colour map");
      speedLegend.setScaleMode(LutScale.LINEAR);speedLegend.setVisible(true);
      speedLegend.setOrientation(LegendOrientation.LEGEND_ORIENTATION_VERTICAL);speedLegend.setPositionCoordinate(new DoubleVector(new double[]{STILLS_LEGEND_X,velocityLegendY}));
      speedLegend.setHeight(STILLS_LEGEND_HEIGHT);speedLegend.setWidth(STILLS_LEGEND_BAR_WIDTH);speedLegend.setLabelHeight(STILLS_LEGEND_LABEL_HEIGHT);speedLegend.setTitleHeight(STILLS_LEGEND_TITLE_HEIGHT);
      speedLegend.setNumberOfLabels(velocityLabels);speedLegend.setLabelFormat("%.0f");
      scene.setBackgroundColorMode(BackgroundColorMode.SOLID);scene.getSolidBackgroundColor().setColor(new DoubleVector(new double[]{1,1,1}));scene.setAxesVisible(true);
      Bounds3D bounds=scene.computeBoundsForParts(car);if(!bounds.verifyInitialized())throw new IllegalStateException("Car bounds unavailable");
      double[] size=bounds.computeSize(),center=bounds.computeCenter();finite(size);finite(center);
      if(size[0]<1||size[0]>15||size[1]<.1||size[1]>5||size[2]<.1||size[2]>5)throw new IllegalStateException(nonCarBounds(parts));
      // Half-car or full domain, from the solved sim: only the recorded wording differs (the framing fits the raw car either way).
      Map<String,Object> domain=simulatedDomain(scene,fluidRegions(regions),bounds);sim.println(domainLogLine(domain));
      double[] cropLower=new double[3],cropUpper=new double[3];
      for(int a=0;a<3;a++){cropLower[a]=bounds.getLower(a)-STILLS_PAD_LOWER[a];cropUpper[a]=bounds.getUpper(a)+STILLS_PAD_UPPER[a];size[a]=cropUpper[a]-cropLower[a];}
      double radius=Math.sqrt(size[0]*size[0]+size[1]*size[1]+size[2]*size[2])/2;
      if(!Double.isFinite(radius)||radius<=0)throw new IllegalStateException("Invalid padded car bounds");
      String[] views={"plus-x","minus-y","plus-z","isometric"};
      double[][] directions={{1,0,0},{0,-1,0},{0,0,1},{1,-1,1}},ups={{0,0,1},{0,0,1},{0,1,0},{0,0,1}};
      List<Map<String,Object>> cameras=new ArrayList<>();
      double[] carLower={bounds.getLower(0),bounds.getLower(1),bounds.getLower(2)},carUpper={bounds.getUpper(0),bounds.getUpper(1),bounds.getUpper(2)};
      for(int v=0;v<views.length;v++)cameras.add(stillsCamera(views[v],carLower,carUpper,cropLower,cropUpper,directions[v],ups[v],radius*4));
      Map<String,Object> config=map("schema",1,"sweep_id",stillsId,"source_sha256",SOURCE_SHA,"source_path",source.toString(),"source_job",source.getParent().getFileName().toString(),"source_bytes",Files.size(staged),"iteration",iteration,"cells",volume.getCellCount(),
        "target_contract_sha256",targetHash,"runtime_package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"macro_sha256",env("AERO_MACRO_SHA256"),"inventory",inventory);
      if(velocityOnly)config.putAll(map("surface_colouring","constant","surface_colour_rgb",STILLS_SURFACE_GREY,"pressure_legend",false));
      else config.putAll(map("surface_colouring","pressure","saved_scene",original.getScene().getPresentationName(),"saved_displayer",original.getPresentationName(),"pressure_candidate_scenes",candidateScenes,"pressure_field",named(pressure),
        "pressure_units",coefficient!=null?"dimensionless":"Pa","range",Arrays.asList(min,max),"representation_resolution",proof,"colourmap",original.getLegend().getLookupTable().getPresentationName(),
        "colourmap_reverse",original.getLegend().getLutReverse(),"fill",original.getFillModeEnum().toString()));
      if(coefficient!=null)config.putAll(coefficientRecord(coefficient,coefficient.getScalarDisplayQuantity(),pressureTitle));
      config.putAll(map("body_visible",true,"views",Arrays.asList(views),"view_directions",Arrays.asList(directions),"view_up",Arrays.asList(ups),"car_bounds",bounds.toArray(),"crop_lower_xyz_m",cropLower,"crop_upper_xyz_m",cropUpper,"camera_policy","per-view fit of the raw car bounds projected on screen axes: car width fill "+STILLS_CAR_WIDTH_FILL+" or height fill "+STILLS_CAR_HEIGHT_FILL+", whichever binds, zoomed out only if the padded box would leave the frame; box padded "+Arrays.toString(STILLS_PAD_LOWER)+" below and "+Arrays.toString(STILLS_PAD_UPPER)+" above the car (m, symmetric in X); padded box placed against the upstream side within frame x "+STILLS_LEFT+".."+STILLS_RIGHT+" ("+(velocityOnly?"velocity legend":"pressure and velocity legends stacked")+" from x "+STILLS_LEGEND_X+"), y "+STILLS_BOTTOM+".."+STILLS_TOP+"; centred along the flow axis; streamlines may leave frame",
        "downstream_xyz",STILLS_DOWNSTREAM,"stills_pad_lower_m",STILLS_PAD_LOWER,"stills_pad_upper_m",STILLS_PAD_UPPER,"view_cameras",cameras,
        "streamline_colour_mode",line.getStreamColorModeEnum().toString(),"streamline_field",named(speed),"streamline_field_root",named(velocityRoot),"streamline_units",speedUnits.getPresentationName(),
        "air_speed_si_m_s",airSi,"freestream_m_s",velocity[0],"velocity_range_rule","fixed "+STILLS_VELOCITY_LOWER_FACTOR+" x |Air_Speed| to "+STILLS_VELOCITY_UPPER_FACTOR+" x |Air_Speed|, each rounded to the nearest whole m/s","velocity_range",Arrays.asList(velocity[1],velocity[2]),
        "velocity_colourmap",velocityMap.getPresentationName(),"velocity_colourmap_class",velocityMap.getClass().getName(),"velocity_colourmap_reverse",false,
        "velocity_colour_space","RGB","velocity_colour_stops_hex",stillsColoursHex(stillsId),"velocity_colour_values_position_rgb",readBack.getColorValues().toDoubleArray(),
        "velocity_outside_range","clip NONE: slower flow takes the lowest colour, faster flow the top colour",
        "velocity_legend_labels",velocityLabels,"velocity_legend_title",velocityTitle,"legend_title_rule","STAR 20.04 ignores Legend.setDataName; titles are <field presentation name> (<units>)",
        "line_width_px",STILLS_LINE_WIDTH,"legends",legends,"replaced_stale_table",replacedStale,
        "velocity_colourmap_lifetime","created in STAR's client settings, which job.sh points at $SLURM_TMPDIR/result-sweep-client (-nbuserdir) and the macro verifies; deleted after the last image, and in a finally on failure",
        "width",WIDTH,"height",HEIGHT,"data_domain",dataDomain((String)domain.get("kind")),"preview_parts",Math.min(2,streams.size()),"full_parts",streams.size()));
      config.putAll(parts.record());
      if(domain.get("kind").equals("full"))config.put("simulated_domain",domain);
      byte[] configBytes=json(config).getBytes(StandardCharsets.UTF_8);String fingerprint=sha(configBytes);
      Files.write(out.resolve("render-config.json"),configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
      if(mode.equals("render")&&!autoAccept()){
        byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));
        if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Computed stills configuration differs from approved preview");
      }
      Files.createDirectory(out.resolve("stills"));List<Object> images=new ArrayList<>();
      double stillsLegendStart=stillsLegendStart(pressureTitle,velocityTitle);
      int count=mode.equals("preview")?Math.min(2,streams.size()):streams.size();
      for(int i=0;i<count;i++){
        StreamPart stream=streams.get(i);line.getInputParts().setObjects(stream);
        if(line.getInputParts().getObjects().size()!=1||!line.getInputParts().getObjects().contains(stream))throw new IllegalStateException("Exactly one streamline part required");
        scene.initializeAndWait();
        for(int v=0;v<views.length;v++){
          Map<String,Object> camera=cameras.get(v);double[] focal=(double[])camera.get("camera_focal"),eye=(double[])camera.get("camera_eye");double scale=(Double)camera.get("parallel_scale");
          scene.getCurrentView().setInput(new DoubleVector(focal),new DoubleVector(eye),new DoubleVector(ups[v]),scale,1,30.0);scene.getCurrentView().setProjectionModeToParallel();
          String filename=String.format(Locale.ROOT,"stills/stream-%04d-%s.png",i,views[v]);Path image=out.resolve(filename);
          scene.printAndWait(image.toString(),1,WIDTH,HEIGHT,true,false);
          if(autoAccept()){acceptImage(image,stillsLegendStart);if(i==0&&v==0)Files.writeString(out.resolve("first-frame-accepted"),fingerprint+"\n");}
          images.add(map("name",filename,"part_index",i,"part_name",stream.getPresentationName(),"view",views[v],"crop_lower_xyz_m",cropLower,"crop_upper_xyz_m",cropUpper,"camera_focal",focal,"camera_eye",eye,"camera_up",ups[v],"parallel_scale",scale,"bytes",Files.size(image),"sha256",sha(Files.readAllBytes(image))));
          if(sim.getSimulationIterator().getCurrentIteration()!=iteration||volume.getCellCount()!=((Number)config.get("cells")).longValue())throw new IllegalStateException("Solution changed");
        }
      }
      // Remove the custom table as soon as the last image exists, before declaring completion.
      deleted=dropVelocityMap(luts,colourmapName,velocityMap,line.getLegend(),lineDefault);
      if(!deleted)throw new IllegalStateException("Custom velocity colour map "+colourmapName+" remains after rendering");
      acceptedConfig(out,fingerprint);
      Files.writeString(out.resolve("stills-manifest.json"),json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"images",images,
        "client_settings_directory",clientSettings.toString(),"places_user_directory",places,"replaced_stale_table",replacedStale,"velocity_colourmap_deleted",deleted)));
      Files.writeString(out.resolve(mode+"-complete"),images.size()+" stills; iteration and cell count unchanged; config "+fingerprint+"\n");
    } catch(Throwable error) {failure=error;throw error;}
    finally {
      // Failure path: never leave the table behind (the per-job settings directory is the backstop for a kill).
      if(!deleted)try{dropVelocityMap(luts,colourmapName,velocityMap,line==null?null:line.getLegend(),lineDefault);}
      catch(RuntimeException error){if(failure!=null)failure.addSuppressed(error);else throw error;}
    }
  }
  private void export() throws Exception {
    Simulation sim=getActiveSimulation();
    String mode=env("AERO_EXPORT_MODE");if(!mode.equals("preview")&&!mode.equals("render"))throw new IllegalArgumentException("Explicit preview or render required");
    if(!SOURCE_SHA.equals(env("AERO_SOURCE_SHA256")))throw new IllegalStateException("Source identity");
    Path session=Paths.get(sim.getSessionPath()).toRealPath(), staged=Paths.get(env("AERO_STAGED_INPUT")).toRealPath();
    if(!session.equals(staged))throw new IllegalStateException("Only the verified private temporary copy may be opened");
    Path temporaryRoot=Paths.get(env("SLURM_TMPDIR")).toRealPath();
    Path privateSession=Paths.get(env("AERO_PRIVATE_SESSION")).toRealPath();
    Path originalSource=Paths.get("@@SOURCE_PATH@@").toRealPath();
    if(!privateSession.startsWith(temporaryRoot)||privateSession.equals(temporaryRoot)||
       !privateSession.getFileName().toString().equals("result-sweep-session-"+env("SLURM_JOB_ID"))||
       !staged.getParent().equals(privateSession)||!staged.getFileName().toString().equals("input.sim")||
       Files.isSameFile(staged,originalSource)||Files.isSymbolicLink(Paths.get(env("AERO_STAGED_INPUT"))))
      throw new IllegalStateException("Simulation must be the distinct private SLURM_TMPDIR input copy");
    if(Files.size(staged)!=@@SOURCE_BYTES@@L)throw new IllegalStateException("Copy size");
    int iteration=sim.getSimulationIterator().getCurrentIteration();
    if(iteration!=@@SOURCE_ITERATION@@)throw new IllegalStateException("Expected finished iteration @@SOURCE_ITERATION@@");
    FvRepresentation volume=(FvRepresentation)sim.getRepresentationManager().getObject("Volume Mesh");
    if(volume.getCellCount()!=@@SOURCE_CELLS@@L)throw new IllegalStateException("Unexpected mesh identity");
    // Visualization needs a mutable private session. Disable automatic SIM writes
    // before creating/changing any scenes; no solve or explicit save is performed.
    AutoSave autosave=sim.getSimulationIterator().getAutoSave();
    autosave.setAutoSaveBatch(false);autosave.setAutoSaveMesh(false);autosave.setCheckpoint(false);
    autosave.setEnabled(false);autosave.getStarUpdate().setEnabled(false);
    for(AutoSaveFileSet set:autosave.getAutoSaveFileSetManager().getObjects()){
      set.setEnabled(false);set.getStarUpdate().setEnabled(false);
      if(set.getEnabled()||set.getStarUpdate().getEnabled())throw new IllegalStateException("Private autosave file set remains enabled");
    }
    if(autosave.getAutoSaveBatch()||autosave.getAutoSaveMesh()||autosave.getCheckpoint()||autosave.getEnabled()||autosave.getStarUpdate().getEnabled())throw new IllegalStateException("Private autosave remains enabled");
    Path out=Paths.get(env("AERO_RENDER_OUTPUT")).toRealPath();
    Path expectedOutput=Paths.get(env("SLURM_SUBMIT_DIR")).toRealPath().resolve(mode+"-"+env("SLURM_JOB_ID"));
    if(!out.equals(expectedOutput)||Files.isSymbolicLink(Paths.get(env("AERO_RENDER_OUTPUT"))))throw new IllegalStateException("Output must be the new job results directory");
    Files.writeString(out.resolve("private-session-policy.json"),"{\"private_copy_only\":true,\"batch_autosave\":false,\"mesh_autosave\":false,\"checkpoint\":false,\"autosave_enabled\":false,\"original_passed_to_star\":false}");
    if(!env("AERO_SWEEP_ID").equals("@@TARGET@@"))throw new IllegalStateException("Package target mismatch");
    Path targetPath=Paths.get(env("AERO_TARGET_CONTRACT"));
    String targetHash=sha(Files.readAllBytes(targetPath));
    if(!targetHash.equals(env("AERO_TARGET_CONTRACT_SHA256")))throw new IllegalStateException("Target contract changed");
    if(env("AERO_SWEEP_ID").equals(STILLS_PRESSURE_VELOCITY)||env("AERO_SWEEP_ID").equals(STILLS_VELOCITY_ONLY)){exportStills(sim,volume,out,mode,targetHash,iteration,originalSource,staged,env("AERO_SWEEP_ID"));return;}
    if(env("AERO_SWEEP_ID").equals(CP_SWEEP)){exportCpSweep(sim,volume,out,mode,targetHash,iteration,originalSource,staged);return;}
    if(env("AERO_SWEEP_ID").equals(RADIATOR_STILL)){exportRadiator(sim,volume,out,mode,targetHash,iteration,originalSource,staged);return;}
    if(env("AERO_SWEEP_ID").equals(BOTTOM_PRESSURE)||env("AERO_SWEEP_ID").equals(BOTTOM_WALL_SHEAR)||env("AERO_SWEEP_ID").equals(BOTTOM_REAR_WING_PRESSURE)||env("AERO_SWEEP_ID").equals(BOTTOM_REAR_WING_WALL_SHEAR)||env("AERO_SWEEP_ID").equals(BEHIND_REAR_WING_PRESSURE)||env("AERO_SWEEP_ID").equals(BEHIND_REAR_WING_WALL_SHEAR)){exportBottom(sim,volume,out,mode,targetHash,iteration,originalSource,staged,env("AERO_SWEEP_ID"));return;}
    Files.createDirectory(out.resolve("frames"));
    Target target=target(env("AERO_SWEEP_ID"));axis=target.axis();
    // Preserve approved pressure-X r3 layout on a half car; Y/Z keep their wider legend margin. A full domain places the
    // legend beside its enlarged section once the crop is known (sweepFullLayout, below).
    double legendX=axis==0?.64:.85;
    Scene saved=sim.getSceneManager().getScene("Total Pressure Coefficient");
    String sceneMetadata=mappings(saved,volume);
    // Pressure sweeps: the saved LIC look for this axis, if any (see pressureLicLook); listed in the scene metadata only when saved.
    String licName=target.velocity()||target.vorticity()?null:PRESSURE_LIC_DISPLAYERS[target.axis()];
    List<DisplayerBase> licSaved=licName==null?List.of():displayersNamed(saved,licName);List<String> licClasses=new ArrayList<>();
    for(DisplayerBase d:licSaved){licClasses.add(d.getClass().getSimpleName());sceneMetadata+="pressure_lic_displayer="+licName+"; class="+d.getClass().getName()+"\n";}
    Files.writeString(out.resolve("saved-scene-metadata.txt"),sceneMetadata);
    VectorDisplayer pressureLic=licName!=null&&pressureLookChoice(licClasses,licName).equals("lic")?(VectorDisplayer)licSaved.get(0):null;
    ScalarDisplayer original=(ScalarDisplayer)saved.getDisplayerManager().getDisplayer(target.displayer());
    Representation savedRepresentation=original.getRepresentation();
    Map<String,Object> resolution=representationProof(savedRepresentation,volume);
    if(!Boolean.TRUE.equals(resolution.get("resolved_to_volume_mesh")))throw new IllegalStateException("Saved scalar representation must resolve to pinned Volume Mesh; inspect retained metadata");
    Collection<Region> regions=sim.getRegionManager().getObjects();
    // The main fluid region owns the car boundaries; the new section plane cuts every fluid region (porous ones too).
    CarParts parts=carParts(regions);List<NamedObject> car=parts.surfaces;Region fluid=parts.region;
    List<Region> sectionRegions=fluidRegions(regions);
    if(!sectionRegions.contains(fluid))throw new IllegalStateException("Car region "+fluid.getPresentationName()+" is not a fluid region");
    FieldFunction field=original.getScalarDisplayQuantity().getFieldFunction();
    Collection<NamedObject> savedInputs=original.getInputParts().getObjects();
    NamedObject savedInput=savedInputs.size()==1?savedInputs.iterator().next():null;
    PlaneSection savedPlane=savedInput instanceof PlaneSection?(PlaneSection)savedInput:null;
    double[] savedNormal=savedPlane==null?null:savedPlane.getOrientation().toDoubleArray();
    String planeProblem=savedPlaneProblem(target,savedInputs.size(),savedPlane!=null,savedPlane==null?null:savedPlane.getPresentationName(),
        savedPlane!=null&&savedPlane.getCoordinateSystem() instanceof LabCoordinateSystem,savedNormal);
    if(planeProblem!=null)throw new IllegalStateException(planeProblem);
    Collection<NamedObject> planeRegions=savedPlane.getInputParts().getObjects();
    // The saved plane is read for its name, frame and normal only; it must cut region volumes including the car region.
    boolean planeOnRegions=planeRegions.contains(fluid);for(NamedObject input:planeRegions)planeOnRegions&=input instanceof Region;
    if(!planeOnRegions)throw new IllegalStateException("Saved plane input must be region volumes including the car region "+fluid.getPresentationName());
    finite(savedPlane.getOriginCoordinate().getSIValue().toDoubleArray());
    Units units=original.getScalarDisplayQuantity().getUnits();
    StringBuilder refs=new StringBuilder("Saved field class="+field.getClass().getName()+"\nSaved function="+field.getFunctionName()+"\nSaved dimensions="+field.getDimensions()+"\nSaved units="+units.getSuffix()+"\n");
    String componentFrame="not applicable",rootName="",rootPresentation="",rootClass="",journal="";int componentIndex=-1;boolean componentObjectMatches=false;
    double rangeMin=-1,rangeMax=1;
    if(target.vorticity()) {
      if(!(field instanceof VectorComponentFieldFunction)||!field.getPresentationName().equals("Vorticity[i]"))throw new IllegalStateException("Saved vorticity scalar must be exact Vorticity[i]");
      VectorComponentFieldFunction component=(VectorComponentFieldFunction)field;FieldFunction root=component.getRootFunction();
      rootName=root.getFunctionName();rootPresentation=root.getPresentationName();rootClass=root.getClass().getName();journal=component.asJournal();
      refs.append("parent.presentation=").append(rootPresentation).append("\nparent.function=").append(rootName).append("\nparent.class=").append(root.getClass().getName()).append("\ncomponent.journal=").append(journal).append('\n');
      Files.writeString(out.resolve("quantity-metadata.txt"),refs.toString());
      if(!rootPresentation.equals("Vorticity")||!rootName.equals("VorticityVector")||root.getClass()!=star.flow.VorticityVectorFunction.class||!root.equals(sim.getFieldFunctionManager().getFunction("VorticityVector")))throw new IllegalStateException("Unverified exact built-in vorticity parent; metadata retained");
      // On the autosave-disabled disposable copy, retrieve the Laboratory default
      // component and require it is the already saved scalar object. The generic
      // getter may create a private child if absent; that case fails equality.
      componentIndex=0;componentObjectMatches=field.equals(root.getComponentFunction(componentIndex));
      refs.append("component.lookup_index=0\ncomponent.lookup_matches_saved=").append(componentObjectMatches).append('\n');
      Files.writeString(out.resolve("quantity-metadata.txt"),refs.toString());
      if(!componentObjectMatches)throw new IllegalStateException("Saved scalar is not the built-in Laboratory vorticity component0 object");
      Dimensions inverseTime=Dimensions.Builder().time(-1).build();
      if(!field.getDimensions().equals(inverseTime)||!units.getDimensions().equals(inverseTime)||units.getConversion()!=1||units.getOffset()!=0)throw new IllegalStateException("Vorticity units must be SI inverse time");
      componentFrame="Laboratory; exact built-in VorticityVectorFunction, root component0 object identity, installed SDK default-component contract";
      refs.append("component.index=0\ncomponent.frame=").append(componentFrame).append('\n');
      rangeMin=original.getScalarDisplayQuantity().getRangeMin();rangeMax=original.getScalarDisplayQuantity().getRangeMax();
      if(!Double.isFinite(rangeMin)||!Double.isFinite(rangeMax)||rangeMin>=rangeMax)throw new IllegalStateException("Saved vorticity fixed range unavailable");
    } else if(target.velocity()) {
      units=(Units)sim.getUnitsManager().getObject("m/s");field=velocityMagnitude(sim,units);
      refs.append("export.field=").append(field.getFunctionName()).append("\nexport.class=").append(field.getClass().getName()).append("\nexport.units=m/s\nroot=Velocity\nmagnitude.object_matches=true\n");
      rangeMin=0;rangeMax=1; // provisional: velocityLook sets the saved or fallback range on the plane and in rangeMin/rangeMax
    } else {
      if(!field.getPresentationName().equals("Total Pressure Coefficient")||!field.getClass().getSimpleName().equals("TotalPressureCoefficientFunction")||!field.getDimensions().isDimensionless()||!units.getDimensions().isDimensionless()||units.getConversion()!=1||units.getOffset()!=0)throw new IllegalStateException("Saved pressure coefficient identity/units mismatch");
      star.flow.PressureCoefficientFunction coefficient=(star.flow.PressureCoefficientFunction)field;
      Set<Object> inspected=Collections.newSetFromMap(new IdentityHashMap<Object,Boolean>());
      references(coefficient.getReferencePressure(),"field.referencePressure",0,refs,inspected);
      references(coefficient.getReferenceDensity(),"field.referenceDensity",0,refs,inspected);
      references(coefficient.getReferenceVelocity(),"field.referenceVelocity",0,refs,inspected);
    }
    Files.writeString(out.resolve("quantity-metadata.txt"),refs.toString());
    String savedTransform=original.getVisTransform()==null?"none":original.getVisTransform().getClass().getName();
    Scene scene=sim.getSceneManager().createScene("Private result sweep "+target.id());scene.applyRepresentation(volume);
    Bounds3D bounds=scene.computeBoundsForParts(car);if(!bounds.verifyInitialized())throw new IllegalStateException("Car bounds unavailable");
    double[] size=bounds.computeSize();if(size[0]<1||size[0]>15||size[1]<.1||size[1]>5||size[2]<.1||size[2]>5)throw new IllegalStateException(nonCarBounds(parts));
    // Half-car or full domain, from the solved sim. A full domain moves the X legend clear of the section (both sides of the car)
    // and says so in the label and metadata; a half-car sim renders as before. A full domain also shows the fluid attitude.
    Map<String,Object> domain=simulatedDomain(scene,sectionRegions,bounds);String simulated=(String)domain.get("kind");boolean fullDomain=simulated.equals("full");
    sim.println(domainLogLine(domain));
    Map<String,Object> fullLayout=null;
    // Attitude only for a full domain: a half-car sweep never reads the parameters and keeps its label byte for byte.
    Map<String,Object> attitude=fullDomain?fluidAttitude(sim):map("entries",List.of(),"warnings",List.of());
    @SuppressWarnings("unchecked") List<Map<String,Object>> attitudeEntries=(List<Map<String,Object>>)attitude.get("entries");
    List<?> attitudeWarnings=(List<?>)attitude.get("warnings");String attitudeLabel=attitudeText(attitudeEntries);
    for(Object warning:attitudeWarnings)sim.println("AERO_ATTITUDE_WARNING="+warning);
    lower=new double[]{bounds.getLower(0)-.15,bounds.getLower(1)-.15,bounds.getLower(2)-.10};
    upper=new double[]{bounds.getUpper(0)+.50,bounds.getUpper(1)+.15,bounds.getUpper(2)+.20};
    if(fullDomain){fullLayout=sweepFullLayout(axis,lower,upper);legendX=(Double)fullLayout.get("legend_x");}
    double start=upper[axis],end=lower[axis];String pressureConfig=target.velocity()?",\"velocity_root\":\"Velocity\",\"velocity_magnitude_object_matches\":true":"";
    if(!target.vorticity()) {
      Bounds3D fluidBounds=scene.computeBoundsForParts(new ArrayList<NamedObject>(sectionRegions));
      double[] fluidLower=new double[]{fluidBounds.getLower(0),fluidBounds.getLower(1),fluidBounds.getLower(2)};
      double[] fluidUpper=new double[]{fluidBounds.getUpper(0),fluidBounds.getUpper(1),fluidBounds.getUpper(2)};
      String boundsEvidence="Fluid region volume bounds "+regionNames(sectionRegions)+" initialized="+fluidBounds.verifyInitialized()+"\nrequested start="+start+"; end="+end+"\nvolume lower="+Arrays.toString(fluidLower)+"; upper="+Arrays.toString(fluidUpper)+"\n";
      Files.writeString(out.resolve("pressure-axis-bounds.txt"),boundsEvidence);
      if(!fluidBounds.verifyInitialized())throw new IllegalStateException("Fluid bounds unavailable; pressure bounds evidence retained");
      finite(fluidLower);finite(fluidUpper);for(int i=0;i<3;i++)if(fluidLower[i]>=fluidUpper[i])throw new IllegalStateException("Invalid fluid volume bounds");
      double[] interval=clippedInterval(end,start,fluidLower[axis],fluidUpper[axis]);
      Map<String,Object> clipping=map("policy","intersect padded car axis with the fluid section regions' volume; inset clamped boundaries","inset_m",1e-4,"requested_start_m",start,"requested_end_m",end,"volume_lower_xyz_m",fluidLower,"volume_upper_xyz_m",fluidUpper,"lower_clamped",end<=fluidLower[axis],"upper_clamped",start>=fluidUpper[axis],"export_start_m",interval[0],"export_end_m",interval[1],"legend_position",Arrays.asList(legendX,.24),"bounds_metadata_sha256",sha(boundsEvidence.getBytes(StandardCharsets.UTF_8)));
      start=interval[0];end=interval[1];pressureConfig+=",\"pressure_axis_clip\":"+json(clipping);
    }
    plane=sim.getPartManager().createConstrainedPlaneImplicitPart(new Vector<Region>(sectionRegions),new DoubleVector(corners(start)));
    double[] normal=new double[3];normal[axis]=1;
    plane.setPresentationName((fullDomain?"Private raw full domain ":"Private raw half-domain ")+target.id());plane.setCoordinateSystem(sim.getCoordinateSystemManager().getLabCoordinateSystem());plane.setNormal(new DoubleVector(normal));position(start);
    // Velocity: a new vector displayer of the built-in Velocity, coloured by its own magnitude and drawn as Line Integral
    // Convolution streaks, looks as the saved scene's plane for this axis. Pressure and vorticity keep their scalar plane.
    ScalarDisplayer scalar=null;VectorDisplayer lic=null;VelocityLook look=null;int velocityLabels=0;String velocityFormat=null;double labelWidth=STILLS_LEGEND_LABEL_WIDTH;
    if(target.velocity()) {
      lic=scene.getDisplayerManager().createVectorDisplayer(target.quantity());
      lic.setRepresentation(volume);lic.getInputParts().setObjects(plane);lic.setUseIdealizations(false);
      if(lic.getVisTransform()!=null&&!(lic.getVisTransform() instanceof IdentityTransform))throw new IllegalStateException("New displayer transformed");
      FieldFunction velocityRoot=((VectorMagnitudeFieldFunction)field).getRootFunction();
      DisplayQuantity quantity=lic.getVectorDisplayQuantity();double[] fixed={rangeMin,rangeMax};
      quantity.setFieldFunction(velocityRoot);quantity.setUnits(units);quantity.setAutoRange(AutoRangeMode.NONE);quantity.setClip(ClipMode.NONE);quantity.setRange(fixed);
      double[] usedRange=quantity.getRange();
      if(!velocityRoot.equals(quantity.getFieldFunction())||!units.equals(quantity.getUnits())||quantity.getAutoRangeEnum()!=AutoRangeMode.NONE||quantity.getClipEnum()!=ClipMode.NONE||usedRange==null||usedRange.length!=2||usedRange[0]!=rangeMin||usedRange[1]!=rangeMax)
        throw new IllegalStateException("Velocity plane colouring did not take: auto="+quantity.getAutoRangeEnum()+" clip="+quantity.getClipEnum()+" range="+Arrays.toString(usedRange));
      look=velocityLook(sim,target,lic,velocityRoot,field,units,out);
      double[] velocityRange=(double[])look.record().get("range");rangeMin=velocityRange[0];rangeMax=velocityRange[1];
      velocityLabels=(Integer)look.record().get("legend_labels");velocityFormat=(String)look.record().get("legend_label_format");
      @SuppressWarnings("unchecked") List<String> texts=(List<String>)look.record().get("legend_label_texts");labelWidth=sweepLabelWidth(texts);
      pressureConfig+=",\"velocity_look\":"+json(look.record());
    } else if(pressureLic!=null) {
      // Pressure with the saved LIC look: velocity streaks coloured by the same Total Pressure Coefficient over the saved fixed range.
      lic=scene.getDisplayerManager().createVectorDisplayer(target.quantity());
      lic.setRepresentation(volume);lic.getInputParts().setObjects(plane);lic.setUseIdealizations(false);
      if(lic.getVisTransform()!=null&&!(lic.getVisTransform() instanceof IdentityTransform))throw new IllegalStateException("New displayer transformed");
      look=pressureLicLook(sim,target,pressureLic,lic,field,out);
      List<?> cpRange=(List<?>)look.record().get("range");rangeMin=(Double)cpRange.get(0);rangeMax=(Double)cpRange.get(1);
      pressureConfig+=",\"pressure_look\":"+json(look.record());
    } else {
    scalar=scene.getDisplayerManager().createScalarDisplayer(target.quantity());
    scalar.setRepresentation(volume);scalar.getInputParts().setObjects(plane);scalar.setUseIdealizations(false);
    if(scalar.getVisTransform()!=null&&!(scalar.getVisTransform() instanceof IdentityTransform))throw new IllegalStateException("New displayer transformed");
    scalar.getScalarDisplayQuantity().setFieldFunction(field);scalar.getScalarDisplayQuantity().setUnits(units);scalar.getScalarDisplayQuantity().setAutoRange(false);scalar.getScalarDisplayQuantity().setClip(false);
    scalar.getScalarDisplayQuantity().setRangeMin(rangeMin);scalar.getScalarDisplayQuantity().setRangeMax(rangeMax);
    // Saved Automatic resolved to cell Filled on the pressure X Plane displayer of
    // 65135225 (Fir job 2365720), drawing every cell edge as a stepped colour
    // boundary (#167). Vorticity uses its own saved displayer; its
    // per-target preview covers it (follow-up #226). Smooth Filled keeps the bands.
    scalar.setFillMode(ScalarFillMode.NODE_FILLED);
    if(scalar.getFillModeEnum()!=ScalarFillMode.NODE_FILLED)throw new IllegalStateException("Sweep contour style must be Smooth Filled");
    }
    String shownFill=scalar==null?"none (LIC vector displayer)":scalar.getFillModeEnum().toString();
    // Without a saved LIC look the pressure sweep keeps its scalar plane, recorded as such.
    if(licName!=null&&pressureLic==null)pressureConfig+=",\"pressure_look\":"+json(map("look","scalar","path","scalar-plane","saved_displayer",target.displayer(),"lic_displayer",licName,"lic_displayer_saved",false));
    // Velocity takes the blue-yellow-red table the look chose, unreversed, and the number of colours of the saved plane when there is one.
    // A pressure LIC look takes its saved displayer's table, reverse and number of colours.
    Legend from=look!=null&&look.levels()!=null?look.levels():original.getLegend(), legend=lic!=null?lic.getLegend():scalar.getLegend();
    LookupTable shownMap=look!=null?look.table():from.getLookupTable();boolean shownReverse=!target.velocity()&&from.getLutReverse();
    legend.setLookupTable(shownMap);legend.setLutReverse(shownReverse);legend.setLevels(from.getLevels());
    if(lic!=null&&(!shownMap.equals(legend.getLookupTable())||legend.getLutReverse()!=shownReverse))throw new IllegalStateException((target.velocity()?"Velocity":"Pressure LIC")+" plane legend did not take the "+shownMap.getPresentationName()+" colour map");
    // Negative endpoints cannot use logarithmic mapping. Record this deliberate
    // linear choice along with the saved scale in the exact preview config.
    legend.setScaleMode(LutScale.LINEAR);
    legend.setVisible(true);legend.setOrientation(LegendOrientation.LEGEND_ORIENTATION_VERTICAL);legend.setPositionCoordinate(new DoubleVector(new double[]{legendX,.24}));
    legend.setHeight(.62);legend.setWidth(.025);legend.setLabelHeight(.018);legend.setTitleHeight(.019);legend.setNumberOfLabels(target.velocity()?velocityLabels:5);legend.setLabelFormat(target.velocity()?velocityFormat:"%.2f");
    legend.setDataName(target.quantity()+" ["+target.units()+"]");legend.setTextColor(new DoubleVector(new double[]{.12,.15,.18}));
    scene.setBackgroundColorMode(BackgroundColorMode.SOLID);scene.getSolidBackgroundColor().setColor(new DoubleVector(new double[]{1,1,1}));scene.setAxesVisible(true);scene.setAxesTextColor(new DoubleVector(new double[]{.12,.15,.18}));
    SimpleAnnotation label=sim.getAnnotationManager().createSimpleAnnotation();label.setDefaultPosition(new DoubleVector(new double[]{.02,.025,0}));label.setDefaultHeight(.042);
    label.setFont(new java.awt.Font("SansSerif",java.awt.Font.PLAIN,40));
    label.setColor(new DoubleVector(new double[]{.12,.15,.18}));label.setBackground(true);label.setBackgroundColor(new DoubleVector(new double[]{1,1,1}));
    AnnotationProp labelProp=scene.getAnnotationPropManager().createPropForAnnotation(label);
    // The rendered prop owns its effective size. Two lines occupy ~91 pixels
    // at 4K, targeting roughly 40-pixel glyphs instead of the tiny r2 footer.
    labelProp.setHeight(.042);labelProp.setPosition(new DoubleVector(new double[]{.02,.025,0}));labelProp.setVisible(true);
    scene.initializeAndWait();
    // The requested style is not proof of what STAR draws, and before the first print the effective style is stale (Fir job 2378972),
    // so this read is diagnostic only; the check that counts is the re-read after the first frame.
    int effectiveFillAfterInit=scalar==null?0:scalar.getInt(ScalarDisplayer.EFFECTIVE_FILLMODE_TAG);
    int u=axis==0?1:0,v=axis==2?1:2;
    double scale=.5*Math.max((upper[v]-lower[v])/.74,(upper[u]-lower[u])/(WIDTH/(double)HEIGHT*.72));
    double[] focal=new double[]{(lower[0]+upper[0])/2,(lower[1]+upper[1])/2,(lower[2]+upper[2])/2};
    focal[u]+=scale*(WIDTH/(double)HEIGHT)*.12;focal[v]-=scale*.10;
    // Full domain: the enlarged section's own camera (sweepFullLayout); a half car keeps the camera above unchanged.
    if(fullLayout!=null){scale=(Double)fullLayout.get("parallel_scale");focal=((double[])fullLayout.get("camera_focal")).clone();}
    double[] eye=focal.clone(),up=new double[3];up[v]=1;eye[axis]+=(axis==1?-1:1)*Math.max(size[axis]*2,2);
    // Full domain: the section and legend (bar, labels and title) must stay in the frame, clear of each other and of the caption,
    // triad and watermark areas.
    double[] sectionFrame=sweepSceneFrame(axis,lower,upper,focal,scale);String legendProblem=fullDomain?sweepFullLayoutProblem(legendX,sectionFrame,labelWidth):null;
    if(legendProblem!=null)throw new IllegalStateException(legendProblem);
    String domainConfig=fullDomain?",\"simulated_domain\":"+json(domain)+",\"legend_layout\":"+json(map("legend_x",legendX,"boxes_x0_x1_y0_y1",Arrays.asList(sweepLegendBoxes(legendX,labelWidth)),"section_frame_x0_x1_y0_y1",sectionFrame,"label_band_top",SWEEP_LABEL_TOP,"window_x0_x1_y0_y1",fullLayout.get("window_x0_x1_y0_y1"))):"";
    if(!attitudeEntries.isEmpty())domainConfig+=",\"fluid_attitude\":"+json(attitudeEntries);
    if(!attitudeWarnings.isEmpty())domainConfig+=",\"fluid_attitude_warnings\":"+json(attitudeWarnings);
    CurrentView view=scene.getCurrentView();view.setInput(new DoubleVector(focal),new DoubleVector(eye),new DoubleVector(up),scale,1,30.0);view.setProjectionModeToParallel();
    String axisName=new String[]{"X","Y","Z"}[axis],right=new String[]{"+Y","+X","+X"}[axis],upName=axis==2?"+Y":"+Z";
    String config="{\"schema\":1,\"saved_region\":"+q(fluid.getPresentationName())+",\"plane_regions\":"+json(regionNames(sectionRegions))+",\"saved_representation\":"+q(savedRepresentation.getPresentationName())+",\"saved_representation_class\":"+q(savedRepresentation.getClass().getName())+",\"representation_resolution\":"+json(resolution)+",\"export_representation\":\"Volume Mesh\",\"car_boundary_count\":13"+parts.jsonField()+",\"source_job\":\"@@SOURCE_JOB@@\",\"source_path\":\"@@SOURCE_PATH@@\",\"source_bytes\":@@SOURCE_BYTES@@,\"source_sha256\":"+q(SOURCE_SHA)+",\"runtime_package_sha256\":"+q(env("AERO_RUNTIME_PACKAGE_SHA256"))+",\"macro_sha256\":"+q(env("AERO_MACRO_SHA256"))+",\"iteration\":@@SOURCE_ITERATION@@,\"cells\":@@SOURCE_CELLS@@,\"sweep_id\":"+q(target.id())+",\"target_contract_sha256\":"+q(targetHash)+",\"axis\":"+q(axisName)+",\"quantity\":"+q(target.quantity())+",\"field\":"+q(field.getFunctionName())+",\"field_class\":"+q(field.getClass().getName())+",\"dimensions\":"+q(field.getDimensions().toString())+",\"quantity_metadata_sha256\":"+q(sha(refs.toString().getBytes(StandardCharsets.UTF_8)))+",\"scene_metadata_sha256\":"+q(sha(sceneMetadata.getBytes(StandardCharsets.UTF_8)))+",\"saved_scene\":\"Total Pressure Coefficient\",\"saved_displayer\":"+q(target.displayer())+",\"saved_input\":"+q(savedPlane.getPresentationName())+",\"saved_plane_normal\":"+Arrays.toString(savedNormal)+",\"saved_plane_origin_si\":"+Arrays.toString(savedPlane.getOriginCoordinate().getSIValue().toDoubleArray())+",\"saved_plane_frame\":"+q(frame(savedPlane.getCoordinateSystem()))+",\"component_frame\":"+q(componentFrame)+",\"component_root\":"+q(rootName)+",\"component_root_presentation\":"+q(rootPresentation)+",\"component_root_class\":"+q(rootClass)+",\"component_journal\":"+q(journal)+",\"component_index\":"+componentIndex+",\"component_object_matches\":"+componentObjectMatches+",\"colourmap\":"+q(shownMap.getPresentationName())+",\"export_legend_scale\":\"LINEAR\",\"saved_legend_scale\":"+q(from.getScaleModeEnum().name())+",\"colourmap_reverse\":"+shownReverse+",\"fill\":"+q(shownFill)+",\"saved_fill\":"+q(original.getFillModeEnum().toString())+",\"saved_idealization\":"+original.getUseIdealizations()+",\"saved_transform\":"+q(savedTransform)+",\"range\":["+rangeMin+","+rangeMax+"],\"data_domain\":"+q(dataDomain(simulated))+domainConfig+",\"units\":"+q(target.units())+",\"saved_units_suffix\":"+q(units.getSuffix())+",\"width\":3840,\"height\":2160,\"frames\":"+FRAMES+",\"fps\":30,\"coordinate_start_m\":"+start+",\"coordinate_end_m\":"+end+pressureConfig+",\"sweep_law\":\"new linear upper-to-lower physical extent; not saved animation replay\",\"car_bounds\":"+Arrays.toString(bounds.toArray())+",\"crop_lower_xyz_m\":"+Arrays.toString(lower)+",\"crop_upper_xyz_m\":"+Arrays.toString(upper)+",\"camera_focal\":"+Arrays.toString(focal)+",\"camera_eye\":"+Arrays.toString(eye)+",\"camera_up\":"+Arrays.toString(up)+",\"parallel_scale\":"+scale+",\"screen_right\":"+q(right)+",\"screen_up\":"+q(upName)+",\"body_visible\":false,\"spatial_sweep\":true}";
    byte[] configBytes=config.getBytes(StandardCharsets.UTF_8);Files.write(out.resolve("render-config.json"),configBytes);String fingerprint=sha(configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
    if(mode.equals("render")&&!autoAccept()) {
      Path approved=Paths.get(env("AERO_APPROVED_CONFIG"));byte[] expected=Files.readAllBytes(approved);
      if(!sha(expected).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(expected,configBytes))throw new IllegalStateException("Computed configuration differs from approved preview");
    }
    int[] indices=mode.equals("preview")?new int[]{0,FRAMES/4,FRAMES/2,3*FRAMES/4,FRAMES-1}:java.util.stream.IntStream.range(0,FRAMES).toArray();
    StringBuilder frameMetadata=new StringBuilder("frame,coordinate_m,axis,job,iteration,quantity,units,sweep_id,data_domain\n");
    boolean firstFrame=true;
    long lastFrameEnd=0;FrameBudget budget=new FrameBudget();String jobEnd=System.getenv("SLURM_JOB_END_TIME");
    for(int i:indices) {
      double coordinate=start+(end-start)*i/(FRAMES-1);position(coordinate);
      label.setText(String.format(Locale.ROOT,"%s = %.6f m | %s [%s] | job @@SOURCE_JOB@@ | iteration @@SOURCE_ITERATION@@\n%s",axisName,coordinate,target.quantity(),target.units(),sweepLabelLine(simulated,right,upName,attitudeLabel)));
      // STAR documents LIC hardcopies failing when graphics memory runs out; say so instead of a bare render error.
      try {scene.printAndWait(out.resolve(String.format(Locale.ROOT,"frames/frame-%04d.png",i)).toString(),1,WIDTH,HEIGHT,true,false);}
      catch(RuntimeException error){if(lic!=null)throw new IllegalStateException("STAR batch could not print the Line Integral Convolution velocity plane at "+WIDTH+"x"+HEIGHT+": "+error.getMessage(),error);throw error;}
      if(firstFrame) {
        if(lic!=null) {
          // A vector displayer has no fill. The DisplayMode property re-read after the print guards against the server
          // reverting it; it does not prove streaks were drawn, which only the image shows.
          if(lic.getDisplayModeEnum()!=VectorDisplayMode.VECTOR_DISPLAY_MODE_LIC)throw new IllegalStateException("Velocity plane display mode after the first frame is "+lic.getDisplayModeEnum()+", not Line Integral Convolution");
          if(lic.getVectorColorModeEnum()!=VectorColorMode.SCALAR)throw new IllegalStateException("Velocity plane colour mode after the first frame is "+lic.getVectorColorModeEnum()+", not the SCALAR colouring");
          LICSettings drawn=lic.getLICSettings();
          Files.writeString(out.resolve("display-mode-after-print.json"),json(map("display_mode_after_print",lic.getDisplayModeEnum().name(),"colour_mode_after_print",lic.getVectorColorModeEnum().name(),"checked","after_first_frame",
            "lic_after_print",map("intensity",drawn.getIntensity(),"noise_frequency",drawn.getNoiseFrequency(),"line_length",drawn.getLineLength()),"render_config_sha256",fingerprint))+"\n");
          sim.println("AERO_DISPLAY_MODE_AFTER_PRINT="+lic.getDisplayModeEnum().name());
          lastFrameEnd=System.nanoTime();
        } else {
        // render-config.json is already written (and must match the preview byte for byte), so the
        // confirmed effective style goes to effective-fill.json once the first print has resolved it.
        int effectiveFill=scalar.getInt(ScalarDisplayer.EFFECTIVE_FILLMODE_TAG);
        smoothFilledConfirmed(effectiveFill,effectiveFillName(effectiveFill),ScalarFillMode.NODE_FILLED.getValue(),true);
        String checked="after_first_frame";
        Files.writeString(out.resolve("effective-fill.json"),json(map("effective_fill",effectiveFillName(effectiveFill),"effective_fill_checked",checked,"effective_fill_after_init",effectiveFillName(effectiveFillAfterInit),"render_config_sha256",fingerprint))+"\n");
        sim.println("AERO_EFFECTIVE_FILL="+effectiveFillName(effectiveFill)+" checked="+checked);
        }
        firstFrame=false;
      } else if(lic!=null&&jobEnd!=null&&mode.equals("render")) {
        long frameEnd=System.nanoTime();
        double secondsLeft=Long.parseLong(jobEnd)-System.currentTimeMillis()/1000.0-VELOCITY_BUDGET_MARGIN_S;
        String stop=budget.observe((frameEnd-lastFrameEnd)/1e9,FRAMES-1-i,secondsLeft);
        lastFrameEnd=frameEnd;
        if(stop!=null){
          // A failed job has no other place for this: frame-budget-stop.json can be fetched from its output.
          Files.writeString(out.resolve("frame-budget-stop.json"),json(map("reason",stop,"frame",i,"frames",FRAMES,"seconds_left",secondsLeft,"render_config_sha256",fingerprint))+"\n");
          sim.println("AERO_FRAME_BUDGET_STOP "+stop);
          throw new IllegalStateException(stop);
        }
      }
      if(autoAccept()&&i==0){acceptImage(out.resolve("frames/frame-0000.png"),legendX);Files.writeString(out.resolve("first-frame-accepted"),fingerprint+"\n");}
      frameMetadata.append(String.format(Locale.ROOT,"%d,%.9f,%s,@@SOURCE_JOB@@,@@SOURCE_ITERATION@@,%s,%s,%s,%s\n",i,coordinate,axisName,target.quantity(),target.units(),target.id(),fullDomain?FULL_DOMAIN:HALF_DOMAIN));sim.println("AERO_FRAME="+i);
      if(sim.getSimulationIterator().getCurrentIteration()!=iteration||volume.getCellCount()!=@@SOURCE_CELLS@@L)throw new IllegalStateException("Solution changed");
    }
    acceptedConfig(out,fingerprint);
    Files.writeString(out.resolve("frame-metadata.csv"),frameMetadata.toString());
    Files.writeString(out.resolve(mode+"-complete"),indices.length+" frames; iteration and cell count unchanged; config "+fingerprint+"\n");
    sim.println("AERO_EXPORT_COMPLETE target="+target.id()+" mode="+mode+" config="+fingerprint);
  }
  // A radiator face still with no radiator face to draw: a successful job with no image, its result bound to the source like any
  // render config (render-config.json, its SHA, the stills manifest with no images and skip RADIATOR_SKIP, machine acceptance and
  // <mode>-complete). The operator accepts it only for the radiator target; the collector keeps it final for that source.
  private void radiatorSkip(Path out,String mode,String targetHash,int iteration,Path source,Path staged,FvRepresentation volume,String reason,Map<String,Object> detail) throws Exception {
    Map<String,Object> radiator=map("found",false,"reason",reason);radiator.putAll(detail);
    Map<String,Object> config=map("schema",1,"sweep_id",RADIATOR_STILL,"source_sha256",SOURCE_SHA,"source_path",source.toString(),"source_job",source.getParent().getFileName().toString(),"source_bytes",Files.size(staged),"iteration",iteration,"cells",volume.getCellCount(),
      "target_contract_sha256",targetHash,"runtime_package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"macro_sha256",env("AERO_MACRO_SHA256"),
      "result",RADIATOR_SKIP,"radiator",radiator);
    byte[] configBytes=json(config).getBytes(StandardCharsets.UTF_8);String fingerprint=sha(configBytes);
    Files.write(out.resolve("render-config.json"),configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
    if(mode.equals("render")&&!autoAccept()){
      byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));
      if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Computed radiator skip differs from approved preview");
    }
    acceptedConfig(out,fingerprint);
    Files.writeString(out.resolve("stills-manifest.json"),json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"images",List.of(),"skip",RADIATOR_SKIP)));
    Files.writeString(out.resolve(mode+"-complete"),"0 radiator stills; "+RADIATOR_SKIP+": "+reason+"; config "+fingerprint+"\n");
  }
  // The parts a saved report reads (a mass flow report selects part surfaces). A report type with no part list has none; any other
  // failure to read them is a failed read and throws (the job fails and may be retried), never an empty list.
  @SuppressWarnings("unchecked")
  private static List<NamedObject> reportParts(Object report){
    List<NamedObject> parts=new ArrayList<>();Method getter;
    try{getter=report.getClass().getMethod("getParts");}catch(NoSuchMethodException none){return parts;}
    try{Object group=getter.invoke(report);Method objects=group.getClass().getMethod("getObjects");
      for(Object part:(Collection<Object>)objects.invoke(group))if(part instanceof NamedObject named)parts.add(named);}
    catch(ReflectiveOperationException unreadable){throw new IllegalStateException("Saved report \""+RADIATOR_REPORT+"\" parts unreadable",unreadable);}
    return parts;
  }
  // Min and max of a field over some parts, from private reports removed again at once.
  private static double[] fieldRange(Simulation sim,FvRepresentation volume,FieldFunction field,List<NamedObject> parts){
    star.base.report.MinReport low=sim.getReportManager().createReport(star.base.report.MinReport.class);
    star.base.report.MaxReport high=sim.getReportManager().createReport(star.base.report.MaxReport.class);
    try{
      low.setFieldFunction(field);high.setFieldFunction(field);low.getParts().setObjects(parts);high.getParts().setObjects(parts);low.setRepresentation(volume);high.setRepresentation(volume);
      return new double[]{low.getReportMonitorValue(),high.getReportMonitorValue()};
    } finally {sim.getReportManager().removeObjects(low,high);}
  }
  // The three component functions of a vector field function, and their presentation names (the face table's column names).
  private static FieldFunction[] components(FieldFunction vector){return new FieldFunction[]{vector.getComponentFunction(0),vector.getComponentFunction(1),vector.getComponentFunction(2)};}
  private static String[] presentationNames(FieldFunction[] functions){String[] names=new String[functions.length];for(int i=0;i<functions.length;i++)names[i]=functions[i].getPresentationName();return names;}
  // The radiator region a face candidate belongs to (radiatorOwner). Its boundary is the candidate itself when it is a region
  // boundary, or the boundary STAR assigns it to when it is a part surface (a saved report may select part surfaces); then that
  // boundary's own region and both regions of each of its interfaces. Anything else, or a part surface assigned to no boundary,
  // cannot be told and throws.
  private static Map<String,Object> radiatorOwnerOf(NamedObject part,List<String> radiatorNames){
    Boundary boundary=part instanceof Boundary own?own:part instanceof PartSurface surface?surface.getBoundary():null;
    if(boundary==null)throw new IllegalStateException("Radiator face candidate \""+part.getPresentationName()+"\" ("+part.getClass().getSimpleName()+") is neither a region boundary nor a part surface assigned to one: the radiator region it belongs to cannot be told");
    List<String> across=new ArrayList<>();
    for(Interface link:boundary.getDependentInterfaces()){across.add(link.getRegion0().getPresentationName());across.add(link.getRegion1().getPresentationName());}
    Map<String,Object> owner=radiatorOwner(part.getPresentationName(),boundary.getRegion().getPresentationName(),across,radiatorNames);
    owner.put("boundary",boundary.getPresentationName());owner.put("candidate_kind",part instanceof Boundary?"region boundary":"part surface assigned to the boundary");
    return owner;
  }
  // One side of a part, for radiatorApart's bounds and for drawing a split part's chosen face: its faces whose Position[1] (y; on a
  // boundary, the face centroid) runs from below the part to 0 (left) or from 0 to above it (right).
  private static ThresholdPart radiatorSide(Simulation sim,NamedObject part,boolean left,double partLower,double partUpper){
    ThresholdPart side=sim.getPartManager().createThresholdPart();side.setPresentationName("Private radiator face "+(left?"left":"right"));side.getInputParts().setObjects(List.of(part));
    side.setFieldFunction(sim.getFieldFunctionManager().getFunction("Position").getComponentFunction(1));side.setMode(ThresholdMode.BETWEEN_TAG);
    double[] y=left?new double[]{partLower-1,0}:new double[]{0,partUpper+1};
    side.setRange(new DoubleVector(y));
    return side;
  }
  // Radiator face still (the RADIATOR_* helpers say what it shows). Saved scenes, displayers, reports, parts and regions are read
  // only; one new scene, two displayers, a plane-distance field function, one or two threshold parts and face tables exist only
  // in this private session, and the tables' CSVs go to the private session folder.
  //
  // The only skips (a source-bound RADIATOR_SKIP result, final for the source) are affirmative: no region named like
  // RADIATOR_REGION_WORD and no saved report part with faces, or no face candidate at all (no report part with faces and no
  // boundary named like RADIATOR_BOUNDARY_WORD in any radiator region). A report part with no faces on the volume mesh is no face
  // (recorded); any exception or failed read, or candidates of which none passes, fails the job (no skip; it may be retried).
  @SuppressWarnings("unchecked")
  private void exportRadiator(Simulation sim,FvRepresentation volume,Path out,String mode,String targetHash,int iteration,Path source,Path staged) throws Exception {
    List<Region> regions=new ArrayList<>(sim.getRegionManager().getObjects());List<String> regionNames=regionNames(regions);
    Scene scene=sim.getSceneManager().createScene("Private radiator face still");scene.applyRepresentation(volume);
    // The saved report is read first: its parts are the first candidates, whatever the regions are called. A part it selects with
    // no faces on the volume mesh (STAR has no bounds for it) is affirmatively no face: set aside and recorded, not a failed read.
    boolean reportFound=false;List<NamedObject> reportFaces=new ArrayList<>(),reportEmpty=new ArrayList<>();
    for(star.base.report.Report report:sim.getReportManager().getObjects())if(report.getPresentationName().equals(RADIATOR_REPORT)){
      reportFound=true;
      for(NamedObject part:reportParts(report))if(!reportFaces.contains(part)&&!reportEmpty.contains(part))(scene.computeBoundsForParts(List.of(part)).verifyInitialized()?reportFaces:reportEmpty).add(part);
    }
    List<Region> radiators=new ArrayList<>();for(int index:radiatorRegions(regionNames))radiators.add(regions.get(index));
    if(radiators.isEmpty()){
      if(!reportFaces.isEmpty())throw new IllegalStateException("Saved report \""+RADIATOR_REPORT+"\" selects "+boundedNames(regionNames(reportFaces))+" but no region is named like \""+RADIATOR_REGION_WORD+"\": the face cannot be checked against a radiator core");
      // No radiator region and nothing selecting a face: skipped on the names alone, before the strict car checks can refuse it.
      radiatorSkip(out,mode,targetHash,iteration,source,staged,volume,radiatorMissing(regionNames),map("regions",boundedNames(regionNames),"saved_report_found",reportFound,"report_parts_without_faces",boundedNames(regionNames(reportEmpty))));return;
    }
    // Fallback candidates: every boundary named like "upstream" of every radiator region (left and right on a full-domain car).
    List<NamedObject> namedFaces=new ArrayList<>();
    for(Region radiator:radiators)for(Boundary boundary:radiator.getBoundaryManager().getObjects())
      if(radiatorUpstreamBoundary(boundary.getPresentationName())&&!namedFaces.contains(boundary))namedFaces.add(boundary);
    List<String> radiatorNames=regionNames(radiators);
    if(reportFaces.isEmpty()&&namedFaces.isEmpty()){
      radiatorSkip(out,mode,targetHash,iteration,source,staged,volume,"no radiator upstream face candidates: no saved report \""+RADIATOR_REPORT+"\" part with faces and no boundary named like \""+RADIATOR_BOUNDARY_WORD+"\" in "+radiatorNames,
        map("radiator_regions",boundedNames(radiatorNames),"saved_report_found",reportFound,"report_parts_without_faces",boundedNames(regionNames(reportEmpty))));return;
    }
    // Colours as the full-car pressure stills: the saved Surface Pressure displayer of the built-in Pressure Coefficient gives the
    // field, colour map, reversal and fill; the range is this still's own fixed one.
    CarParts parts=carParts(regions);
    ScalarDisplayer saved=surfaceCoefficient(sim,new HashSet<>(parts.canonical),parts.surfaces);
    if(saved==null)throw new IllegalStateException("The radiator face still is coloured by the built-in Pressure Coefficient: it needs the saved "+STREAMLINE_PRESSURE_SCENE+"/"+SURFACE_PRESSURE_DISPLAYER+" scalar displayer of it on the car surfaces");
    ScalarDisplayQuantity savedQuantity=saved.getScalarDisplayQuantity();
    FieldFunction field=savedQuantity.getFieldFunction();Units units=savedQuantity.getUnits();
    dimensionless("Radiator face pressure coefficient",field,units);
    Map<String,Object> proof=representationProof(saved.getRepresentation(),volume);
    if(!Boolean.TRUE.equals(proof.get("resolved_to_volume_mesh")))throw new IllegalStateException("Saved surface pressure representation must resolve to Volume Mesh; found "+json(proof));
    Legend savedLegend=saved.getLegend();LookupTable savedMap=savedLegend.getLookupTable();
    String title=legendTitle(field.getPresentationName(),units.getPresentationName());
    // Each radiator region's core centre (its bounds centre), for the upstream check of the faces that belong to it.
    List<double[]> cores=new ArrayList<>();
    for(Region radiator:radiators){
      Bounds3D coreBounds=scene.computeBoundsForParts(List.<NamedObject>of(radiator));
      if(!coreBounds.verifyInitialized())throw new IllegalStateException("Radiator region bounds unavailable: "+radiator.getPresentationName());
      double[] core={(coreBounds.getLower(0)+coreBounds.getUpper(0))/2,(coreBounds.getLower(1)+coreBounds.getUpper(1))/2,(coreBounds.getLower(2)+coreBounds.getUpper(2))/2};
      finite(core);cores.add(core);
    }
    // Face tables read the field, the face area vector (the weights and the plane normal) and the velocity (the upstream check).
    FieldFunction velocityVector=sim.getFieldFunctionManager().getFunction("Velocity");
    if(velocityVector==null)throw new IllegalStateException("The radiator upstream check needs the Velocity field function");
    FieldFunction[] velocity=components(velocityVector);
    FieldFunction areaVector=sim.getFieldFunctionManager().getFunction("Area");
    if(areaVector==null)throw new IllegalStateException("The radiator face checks are weighted by face area: they need the Area field function");
    FieldFunction[] area=components(areaVector);
    List<FieldFunction> tableFields=new ArrayList<>(List.of(field));tableFields.addAll(List.of(area));tableFields.addAll(List.of(velocity));
    Path session=Paths.get(env("AERO_PRIVATE_SESSION")).toRealPath();
    // Candidates in order: the parts of the saved report that have faces; only when none of them passes, the upstream-named
    // boundaries. Each part needs plausible bounds, a varying field and a radiator region it belongs to (radiatorOwnerOf); its
    // faces are one face, or a left and a right one (radiatorApart), and each needs enough faces of a plausible size and must pass
    // the flow check (radiatorFlow) against the core of the radiator region the part belongs to. Of the faces that pass, the one
    // with the most negative centroid y is shown.
    List<Object> tried=new ArrayList<>();List<Map<String,Object>> passed=new ArrayList<>();List<Object[]> passedFaces=new ArrayList<>();
    String[] sources={"parts of saved report \""+RADIATOR_REPORT+"\"","boundaries named like \""+RADIATOR_BOUNDARY_WORD+"\" of "+radiatorNames};
    int tables=0;
    for(int s=0;s<sources.length&&passed.isEmpty();s++){
      for(NamedObject part:s==0?reportFaces:namedFaces){
        Map<String,Object> row=map("origin",sources[s],"part",part.getPresentationName());tried.add(row);
        if(s==1&&reportFaces.contains(part)){row.put("rejected","already tried from the saved report");continue;}
        Bounds3D bounds=scene.computeBoundsForParts(List.of(part));
        double[] lower=bounds.verifyInitialized()?new double[]{bounds.getLower(0),bounds.getLower(1),bounds.getLower(2)}:null;
        double[] upper=lower==null?null:new double[]{bounds.getUpper(0),bounds.getUpper(1),bounds.getUpper(2)};
        if(lower==null){row.put("rejected",radiatorSizeRejected(null,null));continue;}
        double[] range=fieldRange(sim,volume,field,List.of(part));
        String rejected=radiatorFaceRejected(lower,upper,range[0],range[1]);
        row.put("bounds_lower_m",lower);row.put("bounds_upper_m",upper);row.put("field_min",range[0]);row.put("field_max",range[1]);
        if(rejected!=null){row.put("rejected",rejected);continue;}
        Map<String,Object> owner=radiatorOwnerOf(part,radiatorNames);row.put("radiator_region",owner);
        double[] core=cores.get(radiatorNames.indexOf((String)owner.get("radiator_region")));
        Path tableCsv=session.resolve("radiator-face-table-"+(++tables)+".csv");
        faceTable(sim,volume,List.of(part),tableFields,tableCsv);
        List<double[]> rows=radiatorFaceRows(Files.readAllLines(tableCsv,StandardCharsets.UTF_8),field.getPresentationName(),presentationNames(area),presentationNames(velocity));
        List<List<double[]>> groups=List.of(rows);ThresholdPart[] sides=null;
        if(radiatorBothSides(rows)){
          // Face centroids on both sides of y = 0: STAR's bounds of each side say whether a clear band lies between them.
          sides=new ThresholdPart[]{radiatorSide(sim,part,true,lower[1],upper[1]),radiatorSide(sim,part,false,lower[1],upper[1])};
          Bounds3D leftBounds=scene.computeBoundsForParts(List.of(sides[0])),rightBounds=scene.computeBoundsForParts(List.of(sides[1]));
          if(!leftBounds.verifyInitialized()||!rightBounds.verifyInitialized())throw new IllegalStateException("Radiator face side bounds unavailable for "+part.getPresentationName());
          boolean apart=radiatorApart(leftBounds.getUpper(1),rightBounds.getLower(1),lower[1],upper[1]);
          row.put("split_check",map("left_reaches_y_m",leftBounds.getUpper(1),"right_reaches_y_m",rightBounds.getLower(1),"part_y_extent_m",upper[1]-lower[1],"split_band",RADIATOR_SPLIT_BAND,"split",apart));
          if(apart)groups=radiatorSides(rows);
        }
        List<Object> groupRecords=new ArrayList<>();row.put("table_faces",rows.size());row.put("groups",groupRecords);
        for(int k=0;k<groups.size();k++){
          List<double[]> faceRows=groups.get(k);double[][] extent=radiatorExtent(faceRows);
          Map<String,Object> record=map("group",groups.size()==1?"the whole part":k==0?"left (y < 0)":"right (y > 0)","faces",faceRows.size(),"extent_lower_m",extent[0],"extent_upper_m",extent[1]);groupRecords.add(record);
          if(faceRows.size()<RADIATOR_MIN_FACES){record.put("rejected","only "+faceRows.size()+" faces");continue;}
          String size=radiatorSizeRejected(extent[0],extent[1]);
          if(size!=null){record.put("rejected",size);continue;}
          Map<String,Object> stats=radiatorFaceStats(faceRows);
          double[] centroid=(double[])stats.get("centroid_m"),normal=radiatorPlaneNormal(faceRows,centroid);
          Map<String,Object> flow=radiatorFlow(faceRows,centroid,normal,core);
          record.put("centroid_m",centroid);record.put("normal",normal);record.put("normal_method",radiatorNormalMethod(faceRows));record.put("flow",flow);
          if(flow.containsKey("rejected")){record.put("rejected",flow.get("rejected"));continue;}
          passed.add(record);passedFaces.add(new Object[]{part,faceRows,stats,normal,flow,row,owner.get("radiator_region"),groups.size(),k,sides});
        }
      }
    }
    if(passed.isEmpty())throw new IllegalStateException("No radiator upstream face passed among "+tried.size()+" candidates (not a skip: the sim has candidates): "+json(tried));
    List<double[]> centroids=new ArrayList<>();for(Object[] f:passedFaces)centroids.add((double[])((Map<String,Object>)f[2]).get("centroid_m"));
    int pick=radiatorChoose(centroids);Object[] chosen=passedFaces.get(pick);passed.get(pick).put("chosen",true);
    NamedObject facePart=(NamedObject)chosen[0];int groupCount=(Integer)chosen[7],group=(Integer)chosen[8];
    @SuppressWarnings("unchecked") List<double[]> rows=(List<double[]>)chosen[1];
    @SuppressWarnings("unchecked") Map<String,Object> stats=(Map<String,Object>)chosen[2],flow=(Map<String,Object>)chosen[4],partRow=(Map<String,Object>)chosen[5];
    double[] centroid=(double[])stats.get("centroid_m"),fitted=(double[])chosen[3];double[][] faceExtent=radiatorExtent(rows);
    List<Object> others=new ArrayList<>();
    for(int i=0;i<passedFaces.size();i++)if(i!=pick)others.add(map("part",((NamedObject)passedFaces.get(i)[0]).getPresentationName(),"group",passed.get(i).get("group"),"centroid_m",centroids.get(i),"radiator_region",passedFaces.get(i)[6]));
    // What is drawn is the chosen face only: the whole part when it was not split; when it was, the threshold of its chosen side
    // the split was decided with (radiatorSide).
    List<NamedObject> face=List.of(facePart);Map<String,Object> drawn=map("part",facePart.getPresentationName(),"drawn","the whole part");
    if(groupCount>1){
      face=List.of(((ThresholdPart[])chosen[9])[group]);
      drawn=map("part",facePart.getPresentationName(),"drawn","its "+(group==0?"left":"right")+" side: faces with Position[1] (y) "+(group==0?"up to":"from")+" 0 m (threshold)");
    }
    // The drawn surface must be the chosen face: the area of STAR's face table of exactly what is drawn against the chosen face's.
    Path drawnCsv=session.resolve("radiator-drawn-face-table.csv");
    faceTable(sim,volume,face,tableFields,drawnCsv);
    double drawnArea=0;for(double[] r:radiatorFaceRows(Files.readAllLines(drawnCsv,StandardCharsets.UTF_8),field.getPresentationName(),presentationNames(area),presentationNames(velocity)))drawnArea+=r[4];
    Map<String,Object> drawnCheck=radiatorDrawnArea(drawnArea,(Double)stats.get("total_area_m2"));drawnCheck.putAll(drawn);
    Map<String,Object> camera=radiatorCamera(rows,centroid,(double[])flow.get("direction_to_camera"));
    double[] normal=(double[])camera.get("direction_to_camera"),up=(double[])camera.get("up"),focal=(double[])camera.get("camera_focal"),eye=(double[])camera.get("camera_eye");
    double scale=(Double)camera.get("parallel_scale");
    Map<String,Object> legendLayout=radiatorLegend(title,(double[])camera.get("face_frame_x0_x1_y0_y1"));
    // The face: a new scalar displayer of the saved field over the fixed range, the saved colour map, reversal and fill.
    ScalarDisplayer faceShown=scene.getDisplayerManager().createScalarDisplayer("Radiator upstream face");
    faceShown.setRepresentation(volume);faceShown.setUseIdealizations(false);faceShown.getInputParts().setObjects(face);
    ScalarDisplayQuantity quantity=faceShown.getScalarDisplayQuantity();quantity.setFieldFunction(field);quantity.setUnits(units);
    double[] shownRange={RADIATOR_CP_MIN,RADIATOR_CP_MAX};
    quantity.setAutoRange(AutoRangeMode.NONE);quantity.setClip(ClipMode.NONE);quantity.setRange(shownRange);
    double[] usedRange=quantity.getRange();
    if(!field.equals(quantity.getFieldFunction())||!units.equals(quantity.getUnits())||quantity.getAutoRangeEnum()!=AutoRangeMode.NONE||quantity.getClipEnum()!=ClipMode.NONE||usedRange==null||usedRange.length!=2||usedRange[0]!=shownRange[0]||usedRange[1]!=shownRange[1])
      throw new IllegalStateException("Radiator still colouring did not take: auto="+quantity.getAutoRangeEnum()+" clip="+quantity.getClipEnum()+" range="+Arrays.toString(usedRange));
    faceShown.setFillMode(saved.getFillModeEnum());
    double[] lightingBefore=faceShown.getLighting().toDoubleArray(),lightingApplied=specularOff(lightingBefore);
    faceShown.setLighting(new DoubleVector(lightingApplied));
    double[] lightingAfter=faceShown.getLighting().toDoubleArray();
    if(!Arrays.equals(lightingAfter,lightingApplied))throw new IllegalStateException("Radiator still specular-off lighting did not take: set "+Arrays.toString(lightingApplied)+", read "+Arrays.toString(lightingAfter));
    Legend legend=faceShown.getLegend();
    legend.setLookupTable(savedMap);legend.setLutReverse(savedLegend.getLutReverse());legend.setScaleMode(LutScale.LINEAR);legend.setVisible(true);
    legend.setOrientation(LegendOrientation.LEGEND_ORIENTATION_VERTICAL);legend.setPositionCoordinate(new DoubleVector(new double[]{RADIATOR_LEGEND_X,RADIATOR_LEGEND_Y}));
    legend.setWidth(RADIATOR_LEGEND_WIDTH);legend.setHeight(RADIATOR_LEGEND_HEIGHT);legend.setLabelHeight(RADIATOR_LEGEND_TEXT_HEIGHT);legend.setTitleHeight(RADIATOR_LEGEND_TEXT_HEIGHT);
    legend.setNumberOfLabels(RADIATOR_CP_LABELS);legend.setLabelFormat(RADIATOR_CP_FORMAT);legend.setTextColor(new DoubleVector(RADIATOR_TEXT));
    if(!savedMap.equals(legend.getLookupTable())||legend.getLutReverse()!=savedLegend.getLutReverse())throw new IllegalStateException("Radiator still legend did not take the saved colour map");
    // Context: every wall boundary of every region (not a region interface, not ground, symmetry or tunnel, not the face itself)
    // cut to the slab RADIATOR_CONTEXT_DEPTH_M deep that ends RADIATOR_CONTEXT_FRONT_M behind the face plane, in plain grey.
    List<NamedObject> walls=new ArrayList<>();Set<NamedObject> faceSet=Set.of(facePart);
    for(Region region:regions)for(Boundary boundary:region.getBoundaryManager().getObjects())
      if(wallBoundary(boundary)&&!regionInterface(boundary)&&!NON_CAR_NAMES.contains(boundary.getPresentationName())&&!faceSet.contains(boundary))walls.add(boundary);
    UserFieldFunction distance=sim.getFieldFunctionManager().createFieldFunction();
    distance.setPresentationName("Private radiator face plane distance");distance.setFunctionName("aeroRadiatorFacePlaneDistance");
    String distanceDefinition=radiatorPlaneDistance(normal,centroid);distance.setDefinition(distanceDefinition);
    ThresholdPart cut=sim.getPartManager().createThresholdPart();cut.setPresentationName("Private radiator context cut");
    cut.getInputParts().setObjects(walls);cut.setFieldFunction(distance);cut.setMode(ThresholdMode.BETWEEN_TAG);
    cut.setRange(new DoubleVector(new double[]{-RADIATOR_CONTEXT_DEPTH_M,RADIATOR_CONTEXT_FRONT_M}));
    PartDisplayer context=scene.getDisplayerManager().createPartDisplayer("Radiator context");
    context.setRepresentation(volume);context.setUseIdealizations(false);context.getInputParts().setObjects(cut);
    context.setSurface(true);context.setOutline(false);context.setMesh(false);context.setColorMode(PartColorMode.CONSTANT);context.setDisplayerColor(new DoubleVector(RADIATOR_CONTEXT_GREY));
    context.setVisibilityOverrideMode(DisplayerVisibilityOverride.SHOW_ALL_PARTS);
    scene.setBackgroundColorMode(BackgroundColorMode.SOLID);scene.getSolidBackgroundColor().setColor(new DoubleVector(new double[]{1,1,1}));
    scene.setAxesVisible(true);scene.setAxesTextColor(new DoubleVector(RADIATOR_TEXT));
    Map<String,Object> radiatorRecord=map("found",true,"radiator_regions",boundedNames(radiatorNames),"radiator_region",chosen[6],"face_origin",partRow.get("origin"),"face_parts",boundedNames(regionNames(face)),
      "radiator_region_rule",partRow.get("radiator_region"),"report_parts_without_faces",boundedNames(regionNames(reportEmpty)),
      "chosen_face",map("part",facePart.getPresentationName(),"group",passed.get(pick).get("group"),"centroid_m",centroid,"rule","of the usable upstream faces, the one whose centroid has the most negative y (the side a half-car run has)"),
      "another_upstream_face",!others.isEmpty(),"other_upstream_faces",others,"part_split",groupCount>1,"drawn",drawnCheck,
      "face_extent_lower_m",faceExtent[0],"face_extent_upper_m",faceExtent[1],"face_field_min",partRow.get("field_min"),"face_field_max",partRow.get("field_max"),"face_candidates",tried,
      "face_table",map("faces",rows.size(),"weighted_by","face area"),"face_stats",stats,"fitted_normal",fitted,"normal_method",radiatorNormalMethod(rows),"plane_spread_m",radiatorPlaneSpread(rows,centroid,fitted),
      "flow",flow,
      "context",map("walls",boundedNames(regionNames(walls)),"cut","plane distance from "+(-RADIATOR_CONTEXT_DEPTH_M)+" to "+RADIATOR_CONTEXT_FRONT_M+" m, positive towards the camera: nothing in or in front of the face plane is drawn","definition",distanceDefinition,"colour_rgb",RADIATOR_CONTEXT_GREY));
    Map<String,Object> config=map("schema",1,"sweep_id",RADIATOR_STILL,"source_sha256",SOURCE_SHA,"source_path",source.toString(),"source_job",source.getParent().getFileName().toString(),"source_bytes",Files.size(staged),"iteration",iteration,"cells",volume.getCellCount(),
      "target_contract_sha256",targetHash,"runtime_package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"macro_sha256",env("AERO_MACRO_SHA256"),
      "surface","pressure","surface_field","built-in Pressure Coefficient","saved_scene",saved.getScene().getPresentationName(),"saved_displayer",saved.getPresentationName(),
      "saved_field",named(field),"field",named(field),"field_function",field.getFunctionName(),"units","dimensionless",
      "saved_range",Arrays.asList(finiteOrText(savedMin(saved)),finiteOrText(savedMax(saved))),"saved_auto_range",String.valueOf(savedQuantity.getAutoRangeEnum()),
      "range",Arrays.asList(RADIATOR_CP_MIN,RADIATOR_CP_MAX),"range_rule","fixed "+RADIATOR_CP_MIN+" to "+RADIATOR_CP_MAX+" Pressure Coefficient on every run (the team, 2026-12-02)",
      "outside_range","clip NONE: values beyond the range take the end colours","representation_resolution",proof,
      "colourmap",savedMap.getPresentationName(),"colourmap_reverse",savedLegend.getLutReverse(),"fill",saved.getFillModeEnum().toString(),
      "lighting_default",lightingBefore,"lighting",lightingAfter,"lighting_order","ambient, diffuse, specular, specular power",
      "legend",legendLayout,"body_visible",true,"view",RADIATOR_VIEW,"projection","parallel","camera",camera,
      "camera_policy","parallel view square-on to the face plane from the side the flow comes from (checked to enter the radiator core through the face), up +Z projected onto the plane; the face fills frame x "+RADIATOR_LEFT+".."+RADIATOR_RIGHT+" or y "+RADIATOR_BOTTOM+".."+RADIATOR_TOP+", whichever binds first, centred there",
      "image",RADIATOR_IMAGE,"width",WIDTH,"height",HEIGHT,"data_domain","actual simulated domain, no mirroring","result","rendered","radiator",radiatorRecord);
    config.putAll(parts.record());
    byte[] configBytes=json(config).getBytes(StandardCharsets.UTF_8);String fingerprint=sha(configBytes);
    Files.write(out.resolve("render-config.json"),configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n");
    if(mode.equals("render")&&!autoAccept()){
      byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));
      if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Computed radiator still configuration differs from approved preview");
    }
    Files.createDirectory(out.resolve("stills"));
    scene.initializeAndWait();
    scene.getCurrentView().setInput(new DoubleVector(focal),new DoubleVector(eye),new DoubleVector(up),scale,1,30.0);scene.getCurrentView().setProjectionModeToParallel();
    Path image=out.resolve(RADIATOR_IMAGE);
    scene.printAndWait(image.toString(),1,WIDTH,HEIGHT,true,false);
    if(autoAccept()){acceptImage(image,RADIATOR_LEGEND_X);Files.writeString(out.resolve("first-frame-accepted"),fingerprint+"\n");}
    if(sim.getSimulationIterator().getCurrentIteration()!=iteration||volume.getCellCount()!=((Number)config.get("cells")).longValue())throw new IllegalStateException("Solution changed");
    List<Object> images=List.of(map("name",RADIATOR_IMAGE,"view",RADIATOR_VIEW,"field",named(field),"units","dimensionless","range",Arrays.asList(RADIATOR_CP_MIN,RADIATOR_CP_MAX),
      "camera_focal",focal,"camera_eye",eye,"camera_up",up,"parallel_scale",scale,"bytes",Files.size(image),"sha256",sha(Files.readAllBytes(image))));
    acceptedConfig(out,fingerprint);
    Files.writeString(out.resolve("stills-manifest.json"),json(map("schema",1,"config_sha256",fingerprint,"mode",mode,"images",images)));
    Files.writeString(out.resolve(mode+"-complete"),images.size()+" radiator still; iteration and cell count unchanged; config "+fingerprint+"\n");
  }
  private static void faceTable(Simulation sim,FvRepresentation volume,List<NamedObject> face,List<FieldFunction> fields,Path csv){
    XyzInternalTable table=sim.getTableManager().createTable(XyzInternalTable.class);table.setPresentationName("Private radiator face table "+fields.size());
    table.setFieldFunctions(new NeoObjectVector(fields.toArray()));table.getParts().setObjects(face);table.setRepresentation(volume);
    table.extract();table.export(csv.toString(),",");
  }
}
