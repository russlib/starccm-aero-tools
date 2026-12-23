import star.common.*;
import star.base.neo.*;
import star.vis.*;
import java.util.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/** Visualization only, in a verified disposable private copy. Never advance or save. */
public class ExportMeshGallerySweep extends StarMacro {
  private static final String SOURCE_SHA="@@SOURCE_SHA256@@";
  private static final String SOURCE="@@SOURCE_PATH@@";
  private static final String TARGET="@@TARGET@@";
  private static final long CELLS=@@SOURCE_CELLS@@L, BYTES=@@SOURCE_BYTES@@L;
  private static final int FRAMES=450, WIDTH=3840, HEIGHT=2160;
  private static final String[][] COMPONENTS={{"front-wing","Front Wing"},{"rear-wing","Rear Wing"},{"undertray","Undertray"},{"bodywork","Bodywork"},{"suspension","UC26 Suspention"},{"chassis-tubes","Chassis"},{"driver","Percy"}};
  // Car parts. CAR is the 13 boundary names of the classic UC27 car. CAR_ALIASES maps a later STAR name to the classic part
  // slot it fills (newer name -> classic name): "Wing Mounting" replaced "Rear Wing Mounting" and covers the front and rear
  // wing mountings. Either name fills the slot (the classic name wins when both exist); outputs use the actual STAR name and
  // record the replacement. CORE is the parts with their own component view, so a missing one fails before any output; any
  // other part may be missing and is recorded. Keep these in step with ExportResultSweep4K.java and validate_output.py.
  private static final Set<String> CAR=new TreeSet<>(Arrays.asList("Bodywork","Chassis","Flow Conditioning","Front Tires","Front Wing","Nose Cone","Percy","Rear Tires","Rear Wing","Rear Wing Mounting","Undertray","UC22 Powertrain","UC26 Suspention"));
  private static final Map<String,String> CAR_ALIASES=Map.of("Wing Mounting","Rear Wing Mounting");
  private static final Set<String> CORE=new TreeSet<>(Arrays.asList("Bodywork","Chassis","Front Wing","Percy","Rear Wing","Undertray","UC26 Suspention"));
  // Car-region boundary classes, independent of the isolated component views. Every other wall of the car region that is
  // not a region interface is an extra car surface (Sidepods, shrouds, ...): drawn and framed with the car and recorded.
  // A boundary that is none of these and not a wall is recorded and not drawn.
  private static final Set<String> CONTEXT=new TreeSet<>(Arrays.asList("Ground","Sym Plane"));
  private static final Set<String> EXCLUDED=new TreeSet<>(Arrays.asList("Inlet","Outlet","Far Wall","Sky","Ceiling","Tunnel","Former Sym Plane"));
  private Map<String,Boundary> contextBoundaries(CarParts parts){
    if(parts.fullDomain)throw new IllegalStateException("full-car-context validation: full-domain source; the full-car context view is drawn only for a half car on the y=0 Sym Plane");
    Map<String,Boundary> selected=new TreeMap<>(parts.car);
    for(Boundary b:parts.region.getBoundaryManager().getObjects()){
      String name=b.getPresentationName();
      if(CONTEXT.contains(name)&&selected.put(name,b)!=null)throw new IllegalStateException("full-car-context validation: duplicate boundary "+name);
    }
    Set<String> required=new TreeSet<>(CONTEXT);required.removeAll(selected.keySet());
    if(!required.isEmpty())throw new IllegalStateException("full-car-context validation: missing required boundary classes "+required);
    if(!selected.get("Sym Plane").getBoundaryType().getClass().getName().equals("star.common.SymmetryBoundary"))throw new IllegalStateException("full-car-context validation: Sym Plane must be a symmetry boundary");
    for(Map.Entry<String,Boundary> e:parts.extras.entrySet())if(selected.put(e.getKey(),e.getValue())!=null)throw new IllegalStateException("full-car-context validation: duplicate boundary "+e.getKey());
    return selected;
  }
  private static boolean classChain(Object value,String simpleName){for(Class<?> c=value==null?null:value.getClass();c!=null;c=c.getSuperclass())if(c.getSimpleName().equals(simpleName))return true;return false;}
  // Interfaces to other regions (e.g. porous radiator/fan regions) are neither car nor context; they are recorded, not drawn.
  // STAR models a region interface as a Boundary subclass (star.common.InterfaceBoundary and its subtypes), not as a BoundaryType.
  private static boolean regionInterface(Boundary b){return classChain(b,"InterfaceBoundary");}
  private static boolean wallBoundary(Boundary b){return classChain(b.getBoundaryType(),"WallBoundary");}
  static final class CarParts {
    Region region;
    final Map<String,Boundary> car=new TreeMap<>(),extras=new TreeMap<>(); // car: keyed by actual STAR name
    final Map<String,String> renamed=new TreeMap<>(); // classic name -> STAR name that fills its slot
    final List<String> missing=new ArrayList<>(),unclassified=new ArrayList<>(),excluded=new ArrayList<>(),interfaces=new ArrayList<>();
    // Set from simulatedDomain before any view is planned; mirrors HALF_DOMAIN/FULL_DOMAIN (tests pin the wording).
    boolean fullDomain;
    String dataDomain(){return fullDomain?"actual simulated full domain":"actual simulated half-domain";}
    List<NamedObject> surfaces(){List<NamedObject> s=new ArrayList<>(car.values());s.addAll(extras.values());return s;}
    // Recorded only when the car differs from the classic 13 names, so a classic render-config.json is byte-for-byte unchanged.
    void record(Map<String,Object> view){
      if(!extras.isEmpty())view.put("extra_car_boundary_names",new ArrayList<>(extras.keySet()));
      if(!renamed.isEmpty())view.put("renamed_car_boundaries",renamed);
      if(!missing.isEmpty())view.put("missing_car_boundary_names",missing);
      if(!unclassified.isEmpty())view.put("unclassified_boundary_names",unclassified);
    }
  }
  // Multi-region sims (main fluid plus porous radiator/fan regions, any names): the car region is the one region owning
  // the canonical car boundaries, gathered across every region (interfaces skipped); each canonical name must occur
  // exactly once. A classic single-region sim resolves to its only region and the same 13 boundaries, as before.
  private static CarParts carParts(Collection<Region> regions){
    CarParts parts=new CarParts();Set<Region> owners=new LinkedHashSet<>();
    for(Region r:regions)for(Boundary b:r.getBoundaryManager().getObjects()){
      String name=b.getPresentationName();if(!CAR.contains(name)||regionInterface(b))continue;
      if(parts.car.put(name,b)!=null)throw new IllegalStateException("Duplicate car boundary "+name);
      owners.add(r);
    }
    Set<String> exact=new TreeSet<>(parts.car.keySet()),slots=new TreeSet<>(exact);
    for(Region r:regions)for(Boundary b:r.getBoundaryManager().getObjects()){
      String name=b.getPresentationName(),classic=CAR_ALIASES.get(name);
      if(classic==null||exact.contains(classic)||regionInterface(b))continue;
      if(!slots.add(classic)||parts.car.put(name,b)!=null)throw new IllegalStateException("Duplicate car boundary "+name+" (fills "+classic+")");
      parts.renamed.put(classic,name);owners.add(r);
    }
    Set<String> missing=new TreeSet<>(CAR);missing.removeAll(slots);
    Set<String> missingCore=new TreeSet<>(CORE);missingCore.retainAll(missing);
    if(!missingCore.isEmpty())throw new IllegalStateException("Expected car boundaries missing "+missingCore+"; each component view needs one of "+CORE+" (renames "+CAR_ALIASES+"; all missing "+missing+")");
    if(owners.size()!=1)throw new IllegalStateException("Car boundaries span "+owners.size()+" regions; expected one car region");
    parts.region=owners.iterator().next();parts.missing.addAll(missing);
    Set<Boundary> matched=Collections.newSetFromMap(new IdentityHashMap<>());matched.addAll(parts.car.values());
    for(Boundary b:parts.region.getBoundaryManager().getObjects()){
      String n=b.getPresentationName();
      if(matched.contains(b)||CONTEXT.contains(n))continue;
      if(EXCLUDED.contains(n))parts.excluded.add(n);
      else if(regionInterface(b))parts.interfaces.add(n);
      else if(wallBoundary(b))parts.extras.put(n,b);
      else parts.unclassified.add(n);
    }
    Collections.sort(parts.excluded);Collections.sort(parts.interfaces);Collections.sort(parts.unclassified);
    return parts;
  }
  private void symmetryBounds(Bounds3D b){
    if(!b.verifyInitialized()||!Double.isFinite(b.getLower(1))||!Double.isFinite(b.getUpper(1))||Math.abs(b.getLower(1))>1e-5||Math.abs(b.getUpper(1))>1e-5)throw new IllegalStateException("full-car-context validation: Sym Plane bounds must lie at Laboratory y=0 (tolerance 1e-5 m)");
  }
  private Object contextFailure(RuntimeException e){sim.println("AERO_GALLERY_FAILED=full-car-context: "+e+"; the seven component views will be published without the full-car view");return map("id","full-car-context","status","failed","validation_error",e.toString(),"selected_boundary_names",Collections.emptyList());}
  private void closeContext(Scene s){if(s!=null)try{s.closeScene();}catch(RuntimeException e){sim.println("AERO_CONTEXT_CLOSE_FAILED="+e);}}
  private Simulation sim;
  private FvRepresentation volume;
  private Path out;
  private ConstrainedPlaneSection plane;
  private double ymin,ymax,zmin,zmax;
  private static String env(String key){String v=System.getenv(key);if(v==null||v.isBlank())throw new IllegalStateException("Missing "+key);return v;}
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
  private static String sha(byte[] data)throws Exception{StringBuilder s=new StringBuilder();for(byte b:MessageDigest.getInstance("SHA-256").digest(data))s.append(String.format("%02x",b&255));return s.toString();}
  private void write(String name,Object data)throws Exception{Files.writeString(out.resolve(name),json(data)+"\n",StandardCharsets.UTF_8,StandardOpenOption.CREATE_NEW);}
  private void unchanged(){if(sim.getSimulationIterator().getCurrentIteration()!=0||sim.getSolution().isInitialized()||volume.getCellCount()!=CELLS)throw new IllegalStateException("Mesh/solution state changed");}
  private void privateSession()throws Exception{
    if(!SOURCE_SHA.equals(env("AERO_SOURCE_SHA256")))throw new IllegalStateException("Source identity");
    Path staged=Paths.get(env("AERO_STAGED_INPUT")).toRealPath(),original=Paths.get(SOURCE).toRealPath();
    Path root=Paths.get(env("SLURM_TMPDIR")).toRealPath(),privateDir=Paths.get(env("AERO_PRIVATE_SESSION")).toRealPath();
    if(!Paths.get(sim.getSessionPath()).toRealPath().equals(staged)||!privateDir.startsWith(root)||privateDir.equals(root)||
       !privateDir.getFileName().toString().equals("mesh-session-"+env("SLURM_JOB_ID"))||!staged.getParent().equals(privateDir)||
       !staged.getFileName().toString().equals("input.sim")||Files.isSameFile(staged,original)||
       Files.isSymbolicLink(Paths.get(env("AERO_STAGED_INPUT")))||Files.size(staged)!=BYTES)throw new IllegalStateException("Not the pinned distinct private input copy");
    volume=(FvRepresentation)sim.getRepresentationManager().getObject("Volume Mesh");unchanged();
    AutoSave a=sim.getSimulationIterator().getAutoSave();
    a.setAutoSaveBatch(false);a.setAutoSaveMesh(false);a.setCheckpoint(false);a.setEnabled(false);a.getStarUpdate().setEnabled(false);
    for(AutoSaveFileSet s:a.getAutoSaveFileSetManager().getObjects()){s.setEnabled(false);s.getStarUpdate().setEnabled(false);if(s.getEnabled()||s.getStarUpdate().getEnabled())throw new IllegalStateException("Autosave file set enabled");}
    if(a.getAutoSaveBatch()||a.getAutoSaveMesh()||a.getCheckpoint()||a.getEnabled()||a.getStarUpdate().getEnabled())throw new IllegalStateException("Autosave enabled");
  }
  private Object named(NamedObject n){return map("name",n.getPresentationName(),"class",n.getClass().getName());}
  private List<Object> namedParts(Collection<NamedObject> parts){List<Object> list=new ArrayList<>();List<NamedObject> sorted=new ArrayList<>(parts);sorted.sort(Comparator.comparing(NamedObject::getPresentationName));for(NamedObject n:sorted)list.add(named(n));return list;}
  private Object coordinate(Coordinate c){return map("definition",c.getDefinition(),"value",c.getValue().toDoubleArray(),"si_value",c.getSIValue().toDoubleArray(),"coordinate_system",named(c.getCoordinateSystem()),"units",Arrays.asList(c.getUnits0().getPresentationName(),c.getUnits1().getPresentationName(),c.getUnits2().getPresentationName()));}
  private Object planeValues(ImplicitPart p){
    int mode=p.getValueMode();
    if(mode==ImplicitPart.SINGLE){SingleValue v=p.getSingleValue();return map("kind","single","value",v.getValue(),"units",v.getUnits().getPresentationName());}
    if(mode==ImplicitPart.MULTI_RANGE){RangeMultiValue v=p.getRangeMultiValue();return map("kind","range","count",v.getNValues(),"start",v.getStartValue(),"start_units",v.getStartUnits().getPresentationName(),"end",v.getEndValue(),"end_units",v.getEndUnits().getPresentationName());}
    if(mode==ImplicitPart.MULTI_DELTA){DeltaMultiValue v=p.getDeltaMultiValue();return map("kind","delta","count",v.getNValues(),"start",v.getStartValue(),"start_units",v.getStartUnits().getPresentationName(),"delta",v.getDelta(),"delta_units",v.getDeltaUnits().getPresentationName());}
    if(mode==ImplicitPart.MULTI_ARBITRARY){MultiValue v=p.getArbitraryMultiValue();return map("kind","arbitrary","values",v.getValues().toDoubleArray(),"units",v.getUnits().getPresentationName());}
    throw new IllegalStateException("Unknown saved plane value mode");
  }
  // Installed SDK resolve() follows getRepresentation(); bound the same read-only
  // chain ourselves to retain failure evidence and refuse cycles/deep proxies.
  private Object representationProof(Representation saved){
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
  private byte[] captureSavedPlane()throws Exception{
    Scene saved=sim.getSceneManager().getScene("3D_Mesh_Scene");
    Displayer display=saved.getDisplayerManager().getDisplayer("X Normal Mesh PLane");
    if(!(display instanceof PartDisplayer))throw new IllegalStateException("Saved mesh plane is not PartDisplayer");
    PartDisplayer d=(PartDisplayer)display;Collection<NamedObject> inputs=d.getInputParts().getObjects();
    if(inputs.size()!=1)throw new IllegalStateException("Saved mesh plane input count");
    NamedObject input=inputs.iterator().next();Coordinate origin,normal;CoordinateSystem cs;ImplicitPart p;Object loop=null;
    if(input instanceof PlaneSection){PlaneSection s=(PlaneSection)input;p=s;origin=s.getOriginCoordinate();normal=s.getOrientationCoordinate();cs=s.getCoordinateSystem();}
    else if(input instanceof ConstrainedPlaneSection){ConstrainedPlaneSection s=(ConstrainedPlaneSection)input;p=s;origin=s.getOriginCoordinate();normal=s.getNormalCoordinate();cs=s.getCoordinateSystem();loop=s.getLoop().toDoubleArray();}
    else throw new IllegalStateException("Saved mesh input is not a supported plane section");
    Collection<NamedObject> planeInputs=p.getInputParts().getObjects();
    // Region volumes only, one or more (a multi-region sim may cut the porous regions too); no region name is assumed.
    Set<String> planeRegionNames=new HashSet<>();boolean regionVolumeInput=!planeInputs.isEmpty();
    for(NamedObject n:planeInputs)regionVolumeInput&=n instanceof Region&&planeRegionNames.add(n.getPresentationName());
    Map<?,?> representation=(Map<?,?>)representationProof(d.getRepresentation());
    DisplayerAnimationManager animation=d.getAnimationManager();
    Object record=map("scene",named(saved),"displayer",named(d),"representation",named(d.getRepresentation()),"representation_resolution",representation,"mesh",d.getMesh(),"surface",d.getSurface(),"outline",d.getOutline(),"idealizations",d.getUseIdealizations(),"transform",d.getVisTransform()==null?null:named(d.getVisTransform()),"inputs",namedParts(inputs),"plane",map("identity",named(p),"input_parts",namedParts(planeInputs),"region_volume_input_verified",regionVolumeInput,"coordinate_system",named(cs),"origin",coordinate(origin),"normal_or_orientation",coordinate(normal),"normal_getter",input instanceof PlaneSection?"getOrientationCoordinate":"getNormalCoordinate","loop",loop,"value_mode",p.getValueModeEnum().toString(),"value_index",p.getValueIndex(),"active_values",planeValues(p),"flip_orientation",p.getFlipOrientation(),"extract_faces",p.getExtractFaces()),"animation",map("mode",animation.getDisplayerAnimationModeEnum().toString(),"has_animation_enabled",animation.hasAnimationEnabled(),"complete_timing_law_captured",false),"source_sha256",SOURCE_SHA);
    byte[] bytes=(json(record)+"\n").getBytes(StandardCharsets.UTF_8);Files.write(out.resolve("saved-plane-metadata.json"),bytes,StandardOpenOption.CREATE_NEW);
    if(!regionVolumeInput)throw new IllegalStateException("Saved mesh plane must select region volumes only; metadata retained for review");
    double[] n=normal.getSIValue().toDoubleArray();
    if(!cs.equals(sim.getCoordinateSystemManager().getLabCoordinateSystem())||!normal.getCoordinateSystem().equals(cs)||n.length!=3||Math.abs(n[0])<.999||Math.abs(n[1])>1e-8||Math.abs(n[2])>1e-8||!Boolean.TRUE.equals(representation.get("resolved_to_volume_mesh")))throw new IllegalStateException("Saved plane is not verified Laboratory X / Volume Mesh; metadata retained for review");
    return bytes;
  }
  private Scene scene(String name){Scene s=sim.getSceneManager().createScene(name);s.applyRepresentation(volume);s.setBackgroundColorMode(BackgroundColorMode.SOLID);s.getSolidBackgroundColor().setColor(new DoubleVector(new double[]{1,1,1}));s.setAxesVisible(true);s.setAxesTextColor(new DoubleVector(new double[]{.12,.15,.18}));return s;}
  private PartDisplayer mesh(Scene scene,String name){PartDisplayer d=scene.getDisplayerManager().createPartDisplayer(name);d.setRepresentation(volume);d.setUseIdealizations(false);d.setSurface(true);d.setMesh(true);d.setOutline(false);d.setFeatures(false);d.setOpacity(1);d.setColorMode(PartColorMode.CONSTANT);d.setDisplayerColor(new DoubleVector(new double[]{.85,.88,.91}));d.setMeshColor(new DoubleVector(new double[]{.08,.10,.13}));d.setLineWidth(1);if(d.getVisTransform()!=null&&!(d.getVisTransform() instanceof IdentityTransform))throw new IllegalStateException("Transformed new displayer");return d;}
  private SimpleAnnotation label(Scene s){SimpleAnnotation a=sim.getAnnotationManager().createSimpleAnnotation();a.setDefaultPosition(new DoubleVector(new double[]{.02,.025,0}));a.setDefaultHeight(.042);a.setFont(new java.awt.Font("SansSerif",java.awt.Font.PLAIN,40));a.setColor(new DoubleVector(new double[]{.12,.15,.18}));a.setBackground(true);a.setBackgroundColor(new DoubleVector(new double[]{1,1,1}));AnnotationProp p=s.getAnnotationPropManager().createPropForAnnotation(a);p.setHeight(.042);p.setPosition(new DoubleVector(new double[]{.02,.025,0}));p.setVisible(true);return a;}
  // Shared predicate with validate_output.camera_close; cross-language boundary regression.
  private static boolean cameraClose(double actual,double expected){return Double.isFinite(actual)&&Math.abs(actual-expected)<=1e-8+1e-6*Math.abs(expected);}
  // Fit all 8 physical bounding-box corners in the parallel view, allowing label margins.
  private Map<String,Object> cameraConfig(Bounds3D b,double[] direction,int width,int height){
    double norm=Math.sqrt(direction[0]*direction[0]+direction[1]*direction[1]+direction[2]*direction[2]);double[] d={direction[0]/norm,direction[1]/norm,direction[2]/norm};
    double rn=Math.hypot(d[0],d[1]);if(rn<1e-6)throw new IllegalStateException("Camera parallel to Z up");
    double[] right={-d[1]/rn,d[0]/rn,0},up={-d[2]*d[0]/rn,-d[2]*d[1]/rn,rn};
    double[] center=b.computeCenter(),size=b.computeSize();double halfWidth=0,halfHeight=0;
    for(int i=0;i<3;i++){halfWidth+=Math.abs(right[i])*size[i]/2;halfHeight+=Math.abs(up[i])*size[i]/2;}
    double scale=Math.max(halfHeight/.76,halfWidth/(width/(double)height*.86));if(!(scale>0&&Double.isFinite(scale)))throw new IllegalStateException("Invalid camera extent");
    double[] focal=center.clone();for(int i=0;i<3;i++)focal[i]-=up[i]*scale*.10;
    double distance=4*Math.max(size[0],Math.max(size[1],size[2]));double[] pos=focal.clone();for(int i=0;i<3;i++)pos[i]+=d[i]*distance;
    return map("focal_m",focal,"position_m",pos,"view_up",new double[]{0,0,1},"parallel_scale_m",scale,"projection","parallel","physical_bounds_m",b.toArray());
  }
  private Object camera(Scene s,Bounds3D b,double[] direction,int width,int height){
    Map<String,Object> planned=cameraConfig(b,direction,width,height);
    double[] focal=(double[])planned.get("focal_m"),pos=(double[])planned.get("position_m");double scale=(double)planned.get("parallel_scale_m");
    CurrentView v=s.getCurrentView();v.setCoordinateSystem(sim.getCoordinateSystemManager().getLabCoordinateSystem());v.setInput(new DoubleVector(focal),new DoubleVector(pos),new DoubleVector(new double[]{0,0,1}),scale,1,30.0);v.setProjectionModeToParallel();
    if(!v.isParallelProjection())throw new IllegalStateException("Camera not parallel");
    double[] actualFocal=v.getFocalPoint().toDoubleArray(),actualPosition=v.getPosition().toDoubleArray(),actualUp=v.getViewUp().toDoubleArray();double actualScale=v.getParallelScale().getValue();
    // STAR may slide a parallel camera along its line of sight (job 5065028 read the position back 0.16 m further out). The
    // picture depends on the focal point, the direction, up and the scale, so the position only has to stay on the planned ray.
    double reach=0,along=0;for(int i=0;i<3;i++){reach+=(pos[i]-focal[i])*(pos[i]-focal[i]);along+=(actualPosition[i]-actualFocal[i])*(pos[i]-focal[i]);}
    reach=Math.sqrt(reach);along/=reach;boolean matches=along>0&&Double.isFinite(along);
    for(int i=0;i<3;i++)matches=matches&&cameraClose(actualFocal[i],focal[i])&&cameraClose(actualPosition[i]-actualFocal[i],(pos[i]-focal[i])/reach*along)&&cameraClose(actualUp[i],i==2?1:0);
    if(!matches)throw new IllegalStateException("Camera readback mismatch: focal "+Arrays.toString(actualFocal)+" expected "+Arrays.toString(focal)+"; position "+Arrays.toString(actualPosition)+" expected on the ray through "+Arrays.toString(pos)+"; up "+Arrays.toString(actualUp)+"; bounds "+Arrays.toString(b.toArray()));
    if(!cameraClose(actualScale,scale))throw new IllegalStateException("Camera scale readback mismatch");
    return map("focal_m",actualFocal,"position_m",actualPosition,"view_up",actualUp,"parallel_scale_m",actualScale,"projection","parallel","physical_bounds_m",b.toArray());
  }
  private Bounds3D bounds(Scene s,Collection<NamedObject> objects){Bounds3D b=s.computeBoundsForParts(objects);if(!b.verifyInitialized())throw new IllegalStateException("Missing physical bounds");for(double v:b.toArray())if(!Double.isFinite(v))throw new IllegalStateException("Nonfinite physical bounds");return b;}
  private void position(double x){plane.setOrigin(new DoubleVector(new double[]{x,0,0}));plane.setLoop(new DoubleVector(new double[]{x,ymin,zmin,x,ymax,zmin,x,ymax,zmax,x,ymin,zmax}));}
  // Simulated domain: the field pipeline's rule, copied byte for byte from ExportResultSweep4K.java (between the Begin and End
  // lines; field/test_full_domain.py and mesh/test_full_domain.py pin the copies, so the two pipelines never disagree). Full only when
  // no symmetry boundary of the fluid regions lies on y=0, the car reaches DOMAIN_FULL_CAR_SIDE_M to each side of y=0 and the
  // fluid extends beyond the car on both sides; anything else, including a failed read, is a half car. Former Sym Plane is a
  // slip wall in those files (EXCLUDED), not a symmetry boundary, so it never counts.
  // Begin shared domain rule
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
  static List<Region> fluidRegions(Collection<Region> regions){
    List<Region> fluid=new ArrayList<>();
    for(Region region:regions)if(!region.getRegionType().getClass().getSimpleName().contains("Solid"))fluid.add(region);
    if(fluid.isEmpty())throw new IllegalStateException("No fluid region to cut");
    return fluid;
  }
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
  // End shared domain rule
  // Full-domain mesh X framing (the team asked for a mesh X video of a full-domain sim, 2026-11-25). The field pipeline's full-domain
  // sweep layout is the reference: the same frame margin and axis-triad and watermark areas (tests pin them to the field's) and
  // the same two-line caption height. The mesh caption is shorter (MESH_CAPTION_CHARS characters of about .006 of the width from
  // x .02) and there is no legend, so the whole car width is centred across the frame. Every horizontal band bounded by the
  // reserved areas and the margin is tried; in each, the crop is fitted at its own aspect ratio, centred across the frame and clear
  // of every reserved area that band reaches, and the band giving the tallest section wins, the section centred in its height.
  // The 4K frame, mesh line width and colours are those of the half car; nothing is downsampled. Half-car sweeps keep their camera.
  static final double SWEEP_MARGIN=.02,MESH_CAPTION_CHARS=85;
  static final double[] SWEEP_TRIAD_BOX={0,.13,0,.24},MESH_CAPTION_BOX={0,.53,0,.08},SWEEP_WATERMARK_BOX={0,.245,.93,1};
  static double[][] sweepReserved(){return new double[][]{SWEEP_TRIAD_BOX,MESH_CAPTION_BOX,SWEEP_WATERMARK_BOX};}
  static boolean overlaps(double[] a,double[] b){return a[0]<b[1]&&b[0]<a[1]&&a[2]<b[3]&&b[2]<a[3];}
  static Map<String,Object> sweepFullLayout(double cropW,double cropH){
    if(!(Double.isFinite(cropW)&&Double.isFinite(cropH)&&cropW>0&&cropH>0))throw new IllegalStateException("Invalid crop for the full-domain mesh layout");
    double ratio=cropW/(cropH*(WIDTH/(double)HEIGHT));
    List<Double> bottoms=new ArrayList<>(List.of(SWEEP_MARGIN)),tops=new ArrayList<>(List.of(1-SWEEP_MARGIN));
    for(double[] box:sweepReserved()){bottoms.add(box[3]+SWEEP_MARGIN);tops.add(box[2]-SWEEP_MARGIN);}
    double[] band=null;double height=0;
    for(double y0:bottoms)for(double y1:tops){
      if(!(y0<y1))continue;
      double half=.5-SWEEP_MARGIN;
      for(double[] box:sweepReserved()){
        if(!(y0<box[3]+SWEEP_MARGIN&&box[2]-SWEEP_MARGIN<y1))continue;
        half=Math.min(half,box[1]+SWEEP_MARGIN<=.5?.5-box[1]-SWEEP_MARGIN:box[0]-SWEEP_MARGIN>=.5?box[0]-SWEEP_MARGIN-.5:-1);
      }
      double fit=Math.min(y1-y0,2*half/ratio);
      if(half>0&&fit>height+1e-12){height=fit;band=new double[]{y0,y1};}
    }
    if(band==null)throw new IllegalStateException("No room for the full-domain mesh section");
    double width=height*ratio,y0=band[0]+(band[1]-band[0]-height)/2;
    return map("band_y0_y1",band,"section_x0_x1_y0_y1",new double[]{.5-width/2,.5+width/2,y0,y0+height},"parallel_scale_m",cropH/(2*height));
  }
  // The crop rectangle on screen (right is +Y, up is +Z) for a camera focal point and parallel scale.
  static double[] sweepSceneFrame(double[] crop,double focalY,double focalZ,double scale){
    double width=2*scale*WIDTH/(double)HEIGHT,height=2*scale;
    return new double[]{.5+(crop[0]-focalY)/width,.5+(crop[1]-focalY)/width,.5+(crop[2]-focalZ)/height,.5+(crop[3]-focalZ)/height};
  }
  // The full-domain pre-render check: the section inside the margin, clear of every reserved area and centred across the frame.
  static String sweepFullLayoutProblem(double[] section){
    if(section[0]<SWEEP_MARGIN-1e-9||section[1]>1-SWEEP_MARGIN+1e-9||section[2]<SWEEP_MARGIN-1e-9||section[3]>1-SWEEP_MARGIN+1e-9)return "Mesh section leaves the frame margin: "+Arrays.toString(section);
    for(double[] box:sweepReserved())if(overlaps(section,box))return "Mesh section overlaps a reserved area "+Arrays.toString(box)+": "+Arrays.toString(section);
    if(Math.abs((section[0]+section[1])/2-.5)>1e-6)return "Mesh section is not centred across the frame: "+Arrays.toString(section);
    return null;
  }
  public void execute(){try{export();}catch(Exception e){throw new RuntimeException(e);}}
  private void export()throws Exception{
    sim=getActiveSimulation();if(!TARGET.equals(env("AERO_SWEEP_ID")))throw new IllegalStateException("Source-bound target mismatch");String mode=env("AERO_EXPORT_MODE");if(!mode.equals("preview")&&!mode.equals("render"))throw new IllegalArgumentException("Explicit preview or render mode");
    privateSession();out=Paths.get(env("AERO_RENDER_OUTPUT"));Files.createDirectories(out.resolve("gallery"));Files.createDirectories(out.resolve("frames"));
    write("private-session-policy.json",map("private_copy_only",true,"autosave_enabled",false,"checkpoint",false,"mesh_autosave",false,"batch_autosave",false,"original_passed_to_star",false));
    byte[] savedMetadata=captureSavedPlane();
    List<Region> regions=new ArrayList<>(sim.getRegionManager().getRegions());List<String> regionNames=new ArrayList<>();for(Region r:regions)regionNames.add(r.getPresentationName());
    CarParts parts=carParts(regions);Region region=parts.region;Map<String,Boundary> boundaries=parts.car;
    List<String> excluded=parts.excluded,interfaces=parts.interfaces;
    Scene gallery=scene("Private eight view mesh gallery");PartDisplayer component=mesh(gallery,"Selected component only");SimpleAnnotation galleryLabel=label(gallery);
    Bounds3D car=bounds(gallery,parts.surfaces());double[] size=car.computeSize();
    // Half car or full domain, from the sim by the field pipeline's rule (simulatedDomain). A full domain (whole car, the tunnel
    // rotated for yaw) gets the centred full-width sweep framing and full-domain wording, and its full-car context view is
    // recorded as not drawn; a half car keeps every historical value. A car spanning y=0 that is not a full domain is refused.
    Map<String,Object> domain=simulatedDomain(gallery,fluidRegions(regions),car);sim.println(domainLogLine(domain));
    parts.fullDomain=domain.get("kind").equals("full");
    if(!parts.fullDomain&&car.getLower(1)<-.005&&car.getUpper(1)>.005)throw new IllegalStateException("The car spans y=0 (y "+car.getLower(1)+" to "+car.getUpper(1)+" m) but the source is not a full domain ("+domain.get("reason")+"); the mesh X sweep supports a half car cut on the y=0 Sym Plane or a full domain, so nothing is rendered");
    if(parts.fullDomain){if(size[0]<1||size[0]>15||size[1]<.1||size[1]>5||size[2]<.1||size[2]>5)throw new IllegalStateException("Unexpected physical full-car bounds");}
    else if(size[0]<1||size[0]>15||size[1]<.1||size[1]>5||size[2]<.1||size[2]>5||car.getUpper(1)>1e-5||car.getLower(1)>=-.1)throw new IllegalStateException("Unexpected physical half-car bounds");
    List<Object> views=new ArrayList<>();List<Bounds3D> componentBounds=new ArrayList<>();
    for(String[] entry:COMPONENTS){Bounds3D b=bounds(gallery,Collections.singletonList(boundaries.get(entry[1])));componentBounds.add(b);Object cam=camera(gallery,b,new double[]{1,-1,entry[0].equals("undertray")?-.65:.65},1920,1080);views.add(map("id",entry[0],"boundary",entry[1],"region",region.getPresentationName(),"representation","Volume Mesh","width",1920,"height",1080,"camera",cam,"view_basis",entry[0].equals("undertray")?"isolated underside":"isolated exterior","idealizations",false,"mirrored",false));}
    Scene full=null;boolean contextReady=false;Map<String,Boundary> context=null;
    try{
      context=contextBoundaries(parts);
      Bounds3D symmetryBounds=bounds(gallery,Collections.singletonList(context.get("Sym Plane")));symmetryBounds(symmetryBounds);
      // Planned metadata is independent of runtime setup, initialization and camera readback.
      Object fullCamera=cameraConfig(car,new double[]{1,-1,.65},1920,1080);
      Map<String,Object> contextView=map("id","full-car-context","region",region.getPresentationName(),"representation","Volume Mesh","width",1920,"height",1080,"camera",fullCamera,"view_basis","fixed exterior negative-Y oblique half-car context; car bounds framing","selected_boundary_names",new ArrayList<>(context.keySet()),"excluded_boundary_names",excluded,"symmetry_y_bounds_m",new double[]{symmetryBounds.getLower(1),symmetryBounds.getUpper(1)},"data_domain","actual simulated half-domain","mesh_edges",true,"symmetry_surface",false,"idealizations",false,"mirrored",false);
      if(!interfaces.isEmpty())contextView.put("interface_boundary_names",interfaces);
      parts.record(contextView);
      views.add(contextView);
      contextReady=true;
    }catch(RuntimeException e){
      closeContext(full);full=null;
      views.add(contextFailure(e));
    }
    double x0=car.getUpper(0)+.50,x1=car.getLower(0)-.15;ymin=car.getLower(1)-.15;ymax=car.getUpper(1)+.15;zmin=car.getLower(2)-.10;zmax=car.getUpper(2)+.20;
    // The sweep plane cuts every region, so a section through the radiator shows the porous-region mesh too.
    Scene slice=scene("Private X mesh physical extent sweep");
    plane=sim.getPartManager().createConstrainedPlaneImplicitPart(new Vector<Region>(regions),new DoubleVector(new double[]{x0,ymin,zmin,x0,ymax,zmin,x0,ymax,zmax,x0,ymin,zmax}));plane.setPresentationName("Private unmapped X mesh slice");plane.setCoordinateSystem(sim.getCoordinateSystemManager().getLabCoordinateSystem());plane.setNormal(new DoubleVector(new double[]{1,0,0}));position(x0);
    PartDisplayer cut=mesh(slice,"Mesh plane only; no body");cut.getInputParts().setObjects(plane);SimpleAnnotation sliceLabel=label(slice);
    double cy=(ymin+ymax)/2,cz=(zmin+zmax)/2,cx=(x0+x1)/2,scale=.5*Math.max((zmax-zmin)/.78,(ymax-ymin)/(WIDTH/(double)HEIGHT*.86));
    double focalY=cy,focalZ=cz-scale*.10;double[] crop={ymin,ymax,zmin,zmax};Map<String,Object> fullLayout=null;
    // Full domain: the layout's scale, and the focal point that puts its section on screen (centred across the frame).
    if(parts.fullDomain){
      fullLayout=sweepFullLayout(ymax-ymin,zmax-zmin);double[] planned=(double[])fullLayout.get("section_x0_x1_y0_y1");scale=(Double)fullLayout.get("parallel_scale_m");
      focalY=cy-((planned[0]+planned[1])/2-.5)*2*scale*WIDTH/(double)HEIGHT;focalZ=cz-((planned[2]+planned[3])/2-.5)*2*scale;
    }
    CurrentView v=slice.getCurrentView();v.setCoordinateSystem(sim.getCoordinateSystemManager().getLabCoordinateSystem());v.setInput(new DoubleVector(new double[]{cx,focalY,focalZ}),new DoubleVector(new double[]{cx+size[0]*2,focalY,focalZ}),new DoubleVector(new double[]{0,0,1}),scale,1,30.0);v.setProjectionModeToParallel();
    // Full domain: the section drawn by the camera as read back must stay in the margin, clear of the caption, triad and
    // watermark, and centred, before render-config.json and any image.
    if(parts.fullDomain){
      double[] readFocal=v.getFocalPoint().toDoubleArray(),section=sweepSceneFrame(crop,readFocal[1],readFocal[2],scale);String problem=sweepFullLayoutProblem(section);
      if(problem!=null)throw new IllegalStateException(problem);
      fullLayout.put("section_x0_x1_y0_y1",section);fullLayout.put("frame_margin",SWEEP_MARGIN);
      fullLayout.put("reserved_x0_x1_y0_y1",map("axis_triad",SWEEP_TRIAD_BOX,"caption",MESH_CAPTION_BOX,"watermark",SWEEP_WATERMARK_BOX));
      fullLayout.put("rule","whole car width centred across the frame; the crop at its own aspect ratio in the horizontal band, bounded by the reserved areas and frame_margin, that gives the tallest section clear of them; centred in that band's height");
    }
    Map<String,Object> sweep=map("basis","new linear physical-extent convention; saved animation timing law not captured; not a replay","car_bounds_m",car.toArray(),"x_start_m",x0,"x_end_m",x1,"direction","upper-X to lower-X","crop_yz_m",new double[]{ymin,ymax,zmin,zmax},"frames",FRAMES,"fps",30,"width",WIDTH,"height",HEIGHT,"preview_indices",Arrays.asList(0,112,225,337,449),"camera_focal_m",v.getFocalPoint().toDoubleArray(),"camera_position_m",v.getPosition().toDoubleArray(),"parallel_scale_m",scale,"screen_right","+Y","screen_up","+Z","projection","parallel","body_visible",false,"idealizations",false,"mirrored",false,"data_domain",parts.dataDomain(),"plane_regions",regionNames);
    // A full domain adds its evidence and layout after the historical fields; a half car's config bytes are unchanged.
    if(parts.fullDomain){sweep.put("simulated_domain",domain);sweep.put("full_domain_layout",fullLayout);}
    Object config=map("schema",1,"source_job","@@SOURCE_JOB@@","source_path",SOURCE,"sweep_id",TARGET,"source_sha256",SOURCE_SHA,"source_bytes",BYTES,"runtime_package_sha256",env("AERO_RUNTIME_PACKAGE_SHA256"),"macro_sha256",env("AERO_MACRO_SHA256"),"iteration",0,"initialized",false,"cells",CELLS,"saved_plane_metadata_sha256",sha(savedMetadata),"gallery_contract",2,"gallery",views,"sweep",sweep,"quality_status","review-required; visualization is not mesh-quality acceptance");
    byte[] configBytes=(json(config)+"\n").getBytes(StandardCharsets.UTF_8);Files.write(out.resolve("render-config.json"),configBytes,StandardOpenOption.CREATE_NEW);String fingerprint=sha(configBytes);Files.writeString(out.resolve("render-config.sha256"),fingerprint+"\n",StandardOpenOption.CREATE_NEW);
    if(mode.equals("render")){byte[] approved=Files.readAllBytes(Paths.get(env("AERO_APPROVED_CONFIG")));if(!sha(approved).equals(env("AERO_APPROVED_CONFIG_SHA256"))||!Arrays.equals(approved,configBytes))throw new IllegalStateException("Exact approved preview configuration mismatch");}
    gallery.initializeAndWait();
    for(int i=0;i<COMPONENTS.length;i++){String[] entry=COMPONENTS[i];component.getInputParts().setObjects(boundaries.get(entry[1]));camera(gallery,componentBounds.get(i),new double[]{1,-1,entry[0].equals("undertray")?-.65:.65},1920,1080);galleryLabel.setText(entry[1]+" | Volume Mesh | job @@SOURCE_JOB@@\nIteration 0, uninitialized | "+parts.dataDomain()+" | review required");gallery.printAndWait(out.resolve("gallery/"+entry[0]+".png").toString(),1,1920,1080,true,false);unchanged();sim.println("AERO_GALLERY="+entry[0]);}
    gallery.closeScene();
    if(contextReady){
      try{
        full=scene("Private full-car mesh context");
        PartDisplayer fullCar=mesh(full,"Car and ground mesh");List<NamedObject> surfaces=new ArrayList<>(context.values());surfaces.remove(context.get("Sym Plane"));fullCar.getInputParts().setObjects(surfaces);
        PartDisplayer symmetry=mesh(full,"Symmetry mesh edges");symmetry.setSurface(false);symmetry.getInputParts().setObjects(context.get("Sym Plane"));
        // Exterior negative-Y side: opaque car in front, symmetry edges and ground behind; fit car bounds.
        SimpleAnnotation fullLabel=label(full);fullLabel.setText("Full car with ground and symmetry | Volume Mesh | job @@SOURCE_JOB@@\nIteration 0, uninitialized | actual simulated half-domain | review required");
        full.initializeAndWait();camera(full,car,new double[]{1,-1,.65},1920,1080);
        full.printAndWait(out.resolve("gallery/full-car-context.png").toString(),1,1920,1080,true,false);
      }
      catch(RuntimeException e){
        // Keep approved config bytes intact; bind runtime failure in validation.
        Files.deleteIfExists(out.resolve("gallery/full-car-context.png"));
        write("gallery-failures.json",Collections.singletonList(contextFailure(e)));contextReady=false;
      }finally{closeContext(full);}
      unchanged();if(contextReady)sim.println("AERO_GALLERY=full-car-context");
    }
    slice.initializeAndWait();
    int[] indices=mode.equals("preview")?new int[]{0,112,225,337,449}:java.util.stream.IntStream.range(0,FRAMES).toArray();StringBuilder csv=new StringBuilder("frame,x_m,job,iteration,initialized,representation,domain\n");
    for(int index:indices){double x=x0+(x1-x0)*index/(FRAMES-1);position(x);sliceLabel.setText(String.format(Locale.ROOT,"X = %.6f m | Volume Mesh | job @@SOURCE_JOB@@\nNew linear physical-extent sweep | iteration 0, uninitialized | %s",x,parts.fullDomain?"actual full domain":"actual half-domain"));slice.printAndWait(out.resolve(String.format(Locale.ROOT,"frames/frame-%04d.png",index)).toString(),1,WIDTH,HEIGHT,true,false);csv.append(String.format(Locale.ROOT,"%d,%.9f,@@SOURCE_JOB@@,0,false,Volume Mesh,%s\n",index,x,parts.dataDomain()));unchanged();sim.println("AERO_FRAME="+index);}
    Files.writeString(out.resolve("frame-metadata.csv"),csv.toString(),StandardOpenOption.CREATE_NEW);unchanged();Files.writeString(out.resolve(mode+"-complete"),(contextReady?8:7)+" gallery images; "+indices.length+" mesh frames; unchanged iteration/initialization/cells; config "+fingerprint+"\n",StandardOpenOption.CREATE_NEW);
  }
}
