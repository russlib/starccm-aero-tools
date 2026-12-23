"""Qualify a completed source-bound extraction; never infer missing native geometry."""
import argparse,datetime,hashlib,json,math,re
from pathlib import Path
import target_config as target
if not __debug__:
    raise RuntimeError('Optimized Python is unsupported: qualification must remain enabled')
TOL=1e-6
# Same limit as ExtractEngineeringResults.java: the meshed ground may rise slightly
# (0.13 mm for job 2779216 near the undertray); its lower z is the CoP plane origin.
GROUND_FLATNESS_M=1e-3
# A re-meshed symmetry plane can sit microns off y=0 (1.4 um for job 3509343, whose
# second save changed parts touching the plane); 0.1 mm still rejects a misplaced plane.
SYMMETRY_PLANARITY_M=1e-4
# Half car or full domain: the macro's DomainKind (the slice videos' rule, PR #280). Re-derived here from the recorded
# evidence so the recorded kind cannot disagree with its own numbers. Snapshots from older macros record no domain and
# keep the half-car checks unchanged.
DOMAIN_Y0_TOLERANCE_M=.005
DOMAIN_FULL_CAR_SIDE_M=.1
DOMAIN_FULL_REASON='all full-domain conditions hold'
# Every reason the macro can record; the website validator accepts the same set.
DOMAIN_REASON=re.compile(r'all full-domain conditions hold|car or fluid y bounds unreadable|[1-9][0-9]{0,5} symmetry boundary\(ies\) (?:on y=0|of unknown extent)'
                         r'|car does not reach 0\.1 m to each side of y=0|fluid does not extend beyond the car on both sides in y|domain detection failed \([A-Za-z][A-Za-z0-9]{0,79}\)')
def domain_half_reason(y0,unknown,car_low,car_high,fluid_low,fluid_high):
    """Mirror of DomainKind.halfReason: why a source is not a full domain, or None when it is."""
    if not all(type(v) in (int,float) and math.isfinite(v) for v in (car_low,car_high,fluid_low,fluid_high)):return 'car or fluid y bounds unreadable'
    if y0>0:return f'{y0} symmetry boundary(ies) on y=0'
    if unknown>0:return f'{unknown} symmetry boundary(ies) of unknown extent'
    if not (car_low<=-DOMAIN_FULL_CAR_SIDE_M and car_high>=DOMAIN_FULL_CAR_SIDE_M):return f'car does not reach {DOMAIN_FULL_CAR_SIDE_M} m to each side of y=0'
    if not (fluid_low<car_low-DOMAIN_Y0_TOLERANCE_M and fluid_high>car_high+DOMAIN_Y0_TOLERANCE_M):return 'fluid does not extend beyond the car on both sides in y'
    return None
def simulated_domain(candidate,raw):
    """The recorded {kind, reason}, checked against its evidence; None for an older macro (a half car, as before)."""
    domain=raw.get('simulated_domain')
    if domain is None:
        assert candidate.get('domain') is None, 'Candidate domain without native domain evidence'
        return None
    kind,reason=domain.get('kind'),domain.get('reason')
    assert kind in ('half','full') and isinstance(reason,str) and DOMAIN_REASON.fullmatch(reason), 'Invalid simulated domain'
    assert candidate.get('domain')=={'kind':kind,'reason':reason}, 'Candidate domain differs from native evidence'
    if reason.startswith('domain detection failed'):
        assert kind=='half', 'A failed domain read must be a half car'
        return dict(kind=kind,reason=reason)
    y0,unknown=domain.get('y0_symmetry_boundaries'),domain.get('unknown_symmetry_boundaries')
    assert type(y0) is int and type(unknown) is int and y0>=0 and unknown>=0, 'Invalid symmetry boundary counts'
    def pair(value):
        if value is None:return (math.nan,math.nan)
        assert isinstance(value,list) and len(value)==2 and all(type(v) in (int,float) and math.isfinite(v) for v in value), 'Invalid domain y bounds'
        return tuple(value)
    car,fluid=pair(domain.get('car_y_m')),pair(domain.get('fluid_y_m'))
    expected=domain_half_reason(y0,unknown,*car,*fluid)
    assert (kind,reason)==(('full',DOMAIN_FULL_REASON) if expected is None else ('half',expected)), 'Recorded domain kind disagrees with its evidence'
    rows=domain.get('symmetry_boundaries')
    assert isinstance(rows,list) and sum(1 for r in rows if r.get('on_y0') is True)==y0 and sum(1 for r in rows if r.get('y_m') is None)==unknown, 'Symmetry boundary evidence differs from its counts'
    return dict(kind=kind,reason=reason,car_y_m=car)
def valid_hash(value):
    return isinstance(value,str) and len(value)==64 and all(c in '0123456789abcdef' for c in value)
def positive_integer(value):
    return type(value) is int and 0<value<=2**53-1
def finite_vector(v):return isinstance(v,list) and len(v)==3 and all(type(x) in (int,float) and math.isfinite(x) for x in v)
def bounds(row):
    assert row.get('initialized') is True
    lo,hi=row['lower_xyz_m'],row['upper_xyz_m'];assert finite_vector(lo) and finite_vector(hi) and all(a<=b for a,b in zip(lo,hi))
    return lo,hi
def qualify(candidate,evidence,complete):
    raw=json.loads(evidence)
    target.job_id(candidate['job_id'])
    source=candidate['source'];source_sha=source['sha256']
    assert valid_hash(source_sha) and positive_integer(source['bytes']), 'Invalid source identity'
    assert type(source['iteration']) is int and 0<=source['iteration']<=2**53-1 and positive_integer(source['cells']), 'Invalid native solution state'
    assert raw['source_sha256']==source_sha and raw['iteration']==source['iteration'] and raw['cells']==source['cells'], 'Native solution/source identity mismatch'
    assert candidate['definition_sha256']==hashlib.sha256(evidence).hexdigest()
    assert complete['source_sha256']==source_sha and complete['read_only_postprocessing'] is True
    for k in ('macro_sha256','package_sha256'):assert complete[k]==candidate['extraction'][k]
    assert candidate['extraction']['original_unchanged'] is True and candidate['extraction']['private_copy_unchanged'] is True
    # Require the native force cross-check and preserve exact same-state numbers.
    cl,cop=candidate['cl'],candidate['cop'];assert cl['selection_sha256']==cop['selection_sha256']
    assert cl['value']==raw['evaluated_cl'] and cl['area_m2']==raw['reference_area_m2'] and cop['force_n']==raw['force_n'] and cop['location_m']==raw['location_m'] and cop['residual_moment_nm']==raw['residual_moment_nm']
    assert cl['rho_kg_m3']==raw['reference_density_kg_m3'] and cl['velocity_m_s']==raw['reference_velocity_m_s']
    assert cop['independent_pitch_moment_nm']==raw['independent_origin_pitch_moment_nm']
    assert abs(raw['independent_origin_pitch_moment_nm']-raw['reconstructed_origin_pitch_moment_nm'])<=1e-6*max(1,abs(raw['independent_origin_pitch_moment_nm']),abs(raw['reconstructed_origin_pitch_moment_nm']))
    assert abs(raw['cl_force_crosscheck_n']+raw['force_n'][2])<=1e-7*max(1,abs(raw['cl_force_crosscheck_n']))
    saved=candidate.get('saved_report_cop')
    if raw.get('saved_cop_evaluation')=='unavailable':assert saved is None
    if saved is not None:
        definition=raw['saved_cop_definition'];units=definition['units'];frame=definition['getCoordinateSystem']
        assert units['conversion']==1 and units['offset']==0 and units['dimensions']=='Length'
        assert saved['name']=='Full_Car_CoP' and saved['location_m']==raw['saved_cop_location_m'] and saved['value_m']==raw['saved_cop_scalar']
        assert saved['location_option']==definition['getLocationOption'] and saved['selection_sha256']==cl['selection_sha256']
        assert definition['selection']==raw['cl_definition']['selection'] and definition['getUseIdealization'] is False
        assert definition['getDirection']['getSIVector']==[1,0,0] and frame['class']=='star.common.LabCoordinateSystem'
        assert frame['getOriginVector']==[0,0,0] and frame['getBasis0']==[1,0,0] and frame['getBasis1']==[0,1,0] and frame['getBasis2']==[0,0,1]
    # Optional saved cooling reports (radiator mass flow / pressure drop); older macros emit neither field.
    if 'cooling_reports' in candidate or 'cooling_reports' in raw:
        # The macro examines at most 64 reports and emits at most 8 successful rows; the rest are counted, never dropped silently.
        rows,unexamined=raw['cooling_reports'],raw['cooling_reports_unexamined']
        assert isinstance(rows,list) and len(rows)<=64 and type(unexamined) is int and unexamined>=0, 'Invalid cooling report evidence'
        assert all(r.get('status') in ('available','unavailable') for r in rows), 'Invalid cooling report status'
        available=[r['row'] for r in rows if r['status']=='available']
        assert candidate['cooling_reports']==available[:8], 'Cooling reports differ from native evidence'
        assert candidate['cooling_reports_omitted']==len(available)-len(available[:8])+unexamined, 'Cooling report omission count differs'
    # Optional saved Full Car CLA report (the whole-car ClA as saved); older macros emit neither field. The candidate carries
    # the evaluated report with the exact same name, value and reference area, or only the native status when there is none.
    if 'cla_report' in candidate or 'cla_report' in raw:
        evidence_cla,row=raw['cla_report'],candidate['cla_report']
        assert evidence_cla.get('status') in ('available','missing','ambiguous','wrong-type','wrong-direction','direction-unreadable','unavailable'), 'Invalid Full Car CLA evidence'
        if evidence_cla['status'] in ('available','wrong-direction'):
            # Only a downforce report (laboratory -z) is used; a refused one must show why in the native evidence.
            direction,frame=evidence_cla['direction_si'],evidence_cla['frame_class']
            downforce=False
            if isinstance(direction,list) and len(direction)==3 and all(type(c) in (int,float) and math.isfinite(c) for c in direction):
                norm=math.sqrt(sum(c*c for c in direction))
                downforce=frame=='star.common.LabCoordinateSystem' and norm>0 and math.dist([c/norm for c in direction],[0,0,-1])<=1e-6
            else:assert evidence_cla['status']!='available', 'Invalid Full Car CLA direction'
            assert downforce==(evidence_cla['status']=='available'), 'Full Car CLA direction differs from its status'
        if evidence_cla['status']=='available':
            name,value,area=row['name'],row['value'],row['reference_area_m2']
            assert set(row)-{'parts'}=={'name','value','reference_area_m2'} and isinstance(name,str) and re.fullmatch(r'full[ _]{1,3}car[ _]{1,3}cla',name,re.I), 'Invalid Full Car CLA report'
            # Optional, warning only: the part selection compared with Full_Car_Cl's, exactly as the native evidence has it.
            assert row.get('parts')==evidence_cla.get('parts') and row.get('parts') in (None,'same','differ'), 'Full Car CLA parts differ from native evidence'
            assert type(value) in (int,float) and math.isfinite(value) and type(area) in (int,float) and math.isfinite(area) and 0<area<=1e6, 'Invalid Full Car CLA values'
            assert (name,value,area)==(evidence_cla['name'],evidence_cla['value'],evidence_cla['reference_area_m2']), 'Full Car CLA report differs from native evidence'
        else:assert row=={'status':evidence_cla['status']}, 'Full Car CLA status differs from native evidence'
    domain=simulated_domain(candidate,raw)
    full=domain is not None and domain['kind']=='full'
    # A full domain has no symmetry role (its old y=0 plane is an ordinary wall); a half car keeps all four.
    roles=('ground','front','rear') if full else ('ground','symmetry','front','rear')
    discovery=raw.get('discovery',{})
    for role in ('cl','area','scene','region')+roles:
        assert isinstance(discovery.get(role),str) and discovery[role].strip(), 'Missing discovered name for role: '+role
    if full:assert discovery.get('symmetry') is None, 'A full domain has no symmetry role'
    assert len({discovery[r] for r in roles})==len(roles), 'Discovered boundary roles must be distinct'
    assert raw['cl_definition']['report']['name']==discovery['cl'], 'Discovered Cl report differs from evaluated report'
    assert raw['area_definition']['report']['name']==discovery['area'], 'Discovered area report differs from evaluated report'
    # Geometry evidence covers the one discovered main region, also in multi-region (porous radiator/fan) sims.
    g=raw['geometry_evidence'];carlo,carhi=bounds(g['report_selection_bounds']);assert len(g['regions'])==1
    assert g['scene']==discovery['scene'], 'Discovered scene differs from geometry scene'
    region=g['regions'][0];assert region['name']==discovery['region'], 'Discovered region differs from geometry region'
    vollo,volhi=bounds(region['bounds'])
    rows={b['name']:b for b in region['boundaries']}
    assert len(region['boundaries'])==len(roles) and set(rows)=={discovery[r] for r in roles}, 'Geometry must contain the %s discovered boundary roles'%('three' if full else 'four')
    glo,ghi=bounds(rows[discovery['ground']]['bounds'])
    if full:
        # The whole car in one fluid volume: the car reaches to both sides of y=0 and the main fluid region extends
        # beyond it on both sides, measured on the same selection the macro used to decide.
        assert abs(domain['car_y_m'][0]-carlo[1])<=TOL and abs(domain['car_y_m'][1]-carhi[1])<=TOL, 'Domain car bounds differ from the report selection bounds'
        assert carlo[1]<=-DOMAIN_FULL_CAR_SIDE_M and carhi[1]>=DOMAIN_FULL_CAR_SIDE_M, 'Full-domain car does not span y=0'
        assert vollo[1]<carlo[1]-DOMAIN_Y0_TOLERANCE_M and volhi[1]>carhi[1]+DOMAIN_Y0_TOLERANCE_M, 'Full-domain fluid does not extend beyond the car'
    else:
        slo,shi=bounds(rows[discovery['symmetry']]['bounds'])
        assert rows[discovery['symmetry']]['type']=='star.common.SymmetryBoundary', 'Symmetry boundary has the wrong type'
        assert abs(slo[1])<=SYMMETRY_PLANARITY_M and abs(shi[1])<=SYMMETRY_PLANARITY_M, 'Symmetry plane y deviation exceeds planarity limit'
    assert 0<=ghi[2]-glo[2]<=GROUND_FLATNESS_M, 'Ground z deviation exceeds flatness limit'
    assert abs(vollo[2]-glo[2])<=TOL and carlo[2]>=glo[2]-TOL
    if not full:assert carlo[1]<-TOL and abs(carhi[1])<=TOL and vollo[1]<-TOL and abs(volhi[1])<=TOL
    axes=g['normalized_candidate'];assert axes['status']=='saved_rotation_axis_origins_candidate' and axes['physical_axle_validation'] is False
    def rotating(row):
        matches=[c for c in row['conditions'] if c.get('identity','').endswith('[star.flow.WallSlidingOption]')]
        return len(matches)==1 and matches[0].get('getSelectedElement') in ('LOCAL_ROTATION_RATE','Local Rotation Rate')
    assert rotating(rows[discovery['front']]) and rotating(rows[discovery['rear']])
    front,rear=axes['front_origin_lab_m'],axes['rear_origin_lab_m'];vectors=axes['axes_lab_unit']
    assert finite_vector(front) and finite_vector(rear) and front[0]>rear[0]+TOL
    assert len(vectors)==2 and all(finite_vector(a) and abs(a[0])<=TOL and abs(a[2])<=TOL and abs(abs(a[1])-1)<=TOL for a in vectors)
    plane=raw['transient_cop_definition']['reference_plane'];assert plane['normal_si']==[0,0,1] and plane['origin_si']==[0,0,glo[2]] and cop['report_basis']=='derived-transient-report'
    proof=hashlib.sha256(json.dumps(g,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if full:
        # Full-car values as saved: no symmetry plane, nothing to mirror or scale.
        candidate['geometry']=dict(front_axle_m=front,rear_axle_m=rear,axle_axis_vectors=vectors,ground_z_m=glo[2],car_bounds_m=[carlo,carhi],volume_bounds_m=vollo+volhi,symmetry_y_m=None,source_sha256=source_sha,proof_sha256=proof,axle_basis='saved-wheel-rotation-axes',scope='full-domain')
    else:
        candidate['geometry']=dict(front_axle_m=front,rear_axle_m=rear,axle_axis_vectors=vectors,ground_z_m=glo[2],car_bounds_m=[carlo,carhi],volume_bounds_m=vollo+volhi,symmetry_y_m=0,symmetry_bounds_y_m=[slo[1],shi[1]],source_sha256=source_sha,proof_sha256=proof,axle_basis='saved-wheel-rotation-axes',scope='simulated-half')
    # The candidate's {kind, reason} (checked above) stays in the snapshot; an older macro's snapshot has none.
    if domain is None:candidate.pop('domain',None)
    # Java Instant records nanoseconds; the browser catalog intentionally uses
    # milliseconds. Preserve the full timestamp in the immutable native candidate.
    assert isinstance(candidate['created_at'],str) and candidate['created_at'].endswith('Z')
    candidate['created_at']=datetime.datetime.fromisoformat(candidate['created_at'].replace('Z','+00:00')).isoformat(timespec='milliseconds').replace('+00:00','Z')
    return candidate
def main():
    p=argparse.ArgumentParser();p.add_argument('directory',type=Path);p.add_argument('output',type=Path);p.add_argument('--package-inspection',required=True,type=Path);a=p.parse_args()
    config=target.validate(json.loads((a.directory/'target.json').read_text()),resolved=True)
    identities=[]
    for before,after in (('source.before.json','source.after.json'),('staged-copy.json','staged-copy.after.json')):
        first=(a.directory/before).read_bytes();assert first==(a.directory/after).read_bytes(),'Before/after identity mismatch'
        identity=json.loads(first)
        assert valid_hash(identity['source_sha256']) and identity['source_bytes']==config['expected_size'], 'Guard source size/identity mismatch'
        if config.get('expected_sha256') is not None:
            assert identity['source_sha256']==config['expected_sha256'], 'Pinned source hash mismatch'
        if 'source_path' in identity:
            assert identity['source_path']==config['result_path'], 'Guard source path mismatch'
        identities.append(identity)
    assert identities[0]['source_sha256']==identities[1]['source_sha256'], 'Source/copy identity mismatch'
    reviewed=json.loads(a.package_inspection.read_text());manifest=(a.directory/'package.sha256').read_bytes()
    entries=[{k:r[k] for k in ('name','bytes','sha256')} for r in reviewed['files']]
    assert len(entries)==len(target.NAMES) and {r['name'] for r in entries}==set(target.NAMES), 'Reviewed package file allowlist mismatch'
    assert reviewed['digest']==hashlib.sha256(json.dumps(entries,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    actual={row.split(maxsplit=1)[1].strip():row.split(maxsplit=1)[0] for row in manifest.decode().splitlines()}
    assert len(manifest.decode().splitlines())==len(entries) and actual=={r['name']:r['sha256'] for r in entries},'Executed package differs from reviewed sources'
    assert hashlib.sha256((a.directory/'target.json').read_bytes()).hexdigest()==actual['target.json'], 'Fetched target differs from reviewed target'
    assert next(r['bytes'] for r in entries if r['name']=='target.json')==(a.directory/'target.json').stat().st_size, 'Fetched target size differs from review'
    candidate=json.loads((a.directory/'engineering-guarded.json').read_text())
    assert candidate['job_id']==config['job_id'], 'Target/candidate job mismatch'
    assert candidate['source']['sha256']==identities[0]['source_sha256'] and candidate['source']['bytes']==identities[0]['source_bytes'], 'Candidate differs from runtime guards'
    for pin,key in (('expected_iteration','iteration'),('expected_cells','cells')):
        if config.get(pin) is not None:assert candidate['source'][key]==config[pin], 'Target solution-state pin mismatch: '+pin
    assert a.directory.name=='extraction-'+candidate['extraction']['job_id'],'Fetched directory/job mismatch'
    assert candidate['extraction']['package_sha256']==hashlib.sha256(manifest).hexdigest()
    assert candidate['extraction']['macro_sha256']==actual['ExtractEngineeringResults.java']
    qualified=qualify(candidate,(a.directory/'native-evidence.json').read_bytes(),json.loads((a.directory/'job-complete').read_text()))
    discovery=json.loads((a.directory/'native-evidence.json').read_bytes())['discovery']
    for role,name in config.get('names',{}).items():assert discovery.get(role)==name, 'Target discovery pin mismatch: '+role
    qualified['qualification']=dict(version=1,package_inspection_digest=reviewed['digest'],evidence_sha256=qualified['definition_sha256'])
    # Exclusive output; never overwrite a prior measurement/publication receipt.
    with a.output.open('x',encoding='utf-8') as f:json.dump(qualified,f,sort_keys=True,indent=2);f.write('\n')
if __name__=='__main__':main()
