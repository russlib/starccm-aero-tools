"""Explicitly synthetic qualification fixtures; these values are never measurements."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import subprocess
from unittest.mock import patch

import qualify_snapshot as qualifier

SOURCE='7'*64


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def synthetic_fixture():
    """Metadata-only fake inputs: no SIM, source access, or extraction execution."""
    def box(lower, upper):
        return dict(initialized=True, lower_xyz_m=lower, upper_xyz_m=upper)
    rotation = dict(identity='Synthetic rotation [star.flow.WallSlidingOption]',
                    getSelectedElement='LOCAL_ROTATION_RATE')
    rows = [
        dict(name='UC27 Floor', type='star.common.WallBoundary',
             bounds=box([-10, -5, 0], [5, 0, 0]), conditions=[]),
        dict(name='UC27 Mirror', type='star.common.SymmetryBoundary',
             bounds=box([-10, 0, 0], [5, 0, 5]), conditions=[]),
        dict(name='UC27 Front wheels', type='star.common.WallBoundary',
             bounds=box([-.2, -.7, 0], [.2, -.3, .4]), conditions=[copy.deepcopy(rotation)]),
        dict(name='UC27 Rear wheels', type='star.common.WallBoundary',
             bounds=box([-1.7, -.7, 0], [-1.3, -.3, .4]), conditions=[copy.deepcopy(rotation)]),
    ]
    selection = ['Explicitly synthetic selected wall']
    frame = dict(class_='star.common.LabCoordinateSystem', getOriginVector=[0, 0, 0],
                 getBasis0=[1, 0, 0], getBasis1=[0, 1, 0], getBasis2=[0, 0, 1])
    frame['class'] = frame.pop('class_')
    raw = dict(
        source_sha256=SOURCE, iteration=2000, cells=254574767,
        discovery=dict(cl='UC27 Cl',area='UC27 Area',scene='UC27 Bounds',region='UC27 Fluid',
                       ground='UC27 Floor',symmetry='UC27 Mirror',front='UC27 Front wheels',rear='UC27 Rear wheels',volume='Volume Mesh'),
        evaluated_cl=2.0, reference_area_m2=.5, reference_density_kg_m3=2.0,
        reference_velocity_m_s=10.0, force_n=[-5.0, 0.0, -100.0],
        location_m=[-.75, 0.0, 0.0], residual_moment_nm=[0.0, 0.0, 0.0],
        independent_origin_pitch_moment_nm=-75.0, reconstructed_origin_pitch_moment_nm=-75.0,
        cl_force_crosscheck_n=100.0, saved_cop_scalar=-.6, saved_cop_location_m=[-.6, -.3, .2],
        saved_cop_evaluation='available', cl_definition=dict(selection=selection,report=dict(name='UC27 Cl')),
        area_definition=dict(report=dict(name='UC27 Area')),
        saved_cop_definition=dict(
            units=dict(conversion=1, offset=0, dimensions='Length'),
            getCoordinateSystem=frame, getLocationOption='PartGeometry', selection=selection,
            getUseIdealization=False, getDirection=dict(getSIVector=[1, 0, 0])),
        transient_cop_definition=dict(reference_plane=dict(normal_si=[0, 0, 1], origin_si=[0, 0, 0])),
        geometry_evidence=dict(
            scene='UC27 Bounds',
            report_selection_bounds=box([-2, -1, 0], [1, 0, 1]),
            regions=[dict(name='UC27 Fluid', bounds=box([-10, -5, 0], [5, 0, 5]), boundaries=rows)],
            normalized_candidate=dict(
                status='saved_rotation_axis_origins_candidate', physical_axle_validation=False,
                front_origin_lab_m=[0, -.5, .2], rear_origin_lab_m=[-1.5, -.5, .2],
                axes_lab_unit=[[0, 1, 0], [0, 1, 0]])))
    selection_hash = hashlib.sha256(encode(selection)).hexdigest()
    candidate = dict(
        fixture_notice='EXPLICITLY SYNTHETIC: never an engineering measurement',
        schema_version=1, frame='laboratory', job_id='65441349', source=dict(sha256=SOURCE, bytes=72530808949,
                                      iteration=2000, cells=254574767),
        definition_sha256=hashlib.sha256(encode(raw)).hexdigest(),
        created_at='2026-10-15T23:45:12.123456789Z',
        extraction=dict(job_id='1234', macro_sha256='a' * 64, package_sha256='b' * 64,
                        original_unchanged=True, private_copy_unchanged=True),
        cl=dict(selection_sha256=selection_hash, value=2.0, area_m2=.5,
                rho_kg_m3=2.0, velocity_m_s=10.0,direction=[0,0,-1],idealization=False),
        cop=dict(selection_sha256=selection_hash, force_n=raw['force_n'], location_m=raw['location_m'],
                 residual_moment_nm=raw['residual_moment_nm'], independent_pitch_moment_nm=-75.0,
                 report_basis='derived-transient-report',direction=[1,0,0],report_frame_origin_m=[0,0,0],
                 location_option='ReferencePlane',reference_plane_origin_m=[0,0,0],reference_plane_normal=[0,0,1],idealization=False),
        saved_report_cop=dict(name='Full_Car_CoP', location_m=raw['saved_cop_location_m'], value_m=-.6,
                              location_option='PartGeometry', selection_sha256=selection_hash,
                              direction=[1,0,0],report_frame_origin_m=[0,0,0],idealization=False))
    complete = dict(source_sha256=SOURCE, read_only_postprocessing=True,
                    macro_sha256='a' * 64, package_sha256='b' * 64)
    return copy.deepcopy(candidate), copy.deepcopy(raw), complete


FULL_REASON='all full-domain conditions hold'


def domain_record(kind, reason, car_y, fluid_y, y0=0, unknown=0, symmetries=()):
    """Same shape as the macro's DomainKind.record (synthetic values)."""
    return dict(kind=kind, reason=reason, rule='synthetic copy of DomainKind.RULE', tolerance_m=.005, car_side_m=.1,
                car_y_m=car_y, fluid_y_m=fluid_y, y0_symmetry_boundaries=y0, unknown_symmetry_boundaries=unknown,
                symmetry_boundaries=list(symmetries))


def rehash(candidate, raw):
    candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()


def full_domain_fixture():
    """Synthetic whole car in a rotated tunnel (job 6012719 layout): no symmetry boundary; the old y=0 plane is a wall."""
    candidate,raw,complete=synthetic_fixture()
    g=raw['geometry_evidence'];region=g['regions'][0]
    region['boundaries']=[b for b in region['boundaries'] if b['name']!='UC27 Mirror']
    region['boundaries'][0]['bounds']=dict(initialized=True,lower_xyz_m=[-10,-5,0],upper_xyz_m=[5,5,0])
    region['bounds']=dict(initialized=True,lower_xyz_m=[-10,-5,0],upper_xyz_m=[5,5,5])
    g['report_selection_bounds']=dict(initialized=True,lower_xyz_m=[-2,-1,0],upper_xyz_m=[1,1,1])
    raw['discovery']['symmetry']=None
    raw['simulated_domain']=domain_record('full',FULL_REASON,[-1,1],[-5,5])
    candidate['domain']=dict(kind='full',reason=FULL_REASON)
    rehash(candidate,raw)
    return candidate,raw,complete


def half_domain_fixture():
    """The unchanged half car as a new macro records it: kind half, reason, symmetry boundary still required."""
    candidate,raw,complete=synthetic_fixture()
    reason='1 symmetry boundary(ies) on y=0'
    raw['simulated_domain']=domain_record('half',reason,[-1,0],[-5,0],y0=1,
                                          symmetries=[dict(region='UC27 Fluid',boundary='UC27 Mirror',y_m=[0,0],on_y0=True)])
    candidate['domain']=dict(kind='half',reason=reason)
    rehash(candidate,raw)
    return candidate,raw,complete


class DomainKindTests(unittest.TestCase):
    def test_full_domain_qualifies_without_symmetry_and_keeps_values_as_saved(self):
        candidate,raw,complete=full_domain_fixture()
        result=qualifier.qualify(copy.deepcopy(candidate),encode(raw),complete)
        g=result['geometry']
        self.assertEqual(g['scope'],'full-domain');self.assertIsNone(g['symmetry_y_m']);self.assertNotIn('symmetry_bounds_y_m',g)
        self.assertEqual(g['car_bounds_m'],[[-2,-1,0],[1,1,1]]);self.assertEqual(g['volume_bounds_m'],[-10,-5,0,5,5,5])
        self.assertEqual(result['domain'],dict(kind='full',reason=FULL_REASON))
        # Nothing is scaled: the qualified loads are the saved ones.
        self.assertEqual(result['cl'],candidate['cl']);self.assertEqual(result['cop'],candidate['cop'])

    def test_full_domain_evidence_must_agree_with_its_decision(self):
        def set_path(obj,path,value):
            for part in path[:-1]:obj=obj[part]
            obj[path[-1]]=value
        cases=[
            ('y0 symmetry recorded as full','raw',['simulated_domain','y0_symmetry_boundaries'],1,'disagrees with its evidence'),
            ('car short of y=0 recorded as full','raw',['simulated_domain','car_y_m'],[-1,.05],'disagrees with its evidence'),
            ('half reason with full kind','raw',['simulated_domain','reason'],'1 symmetry boundary(ies) on y=0','differs from native evidence'),
            ('free-form reason','raw',['simulated_domain','reason'],'domain detection failed (Error: /scratch/private)','Invalid simulated domain'),
            ('candidate kind','candidate',['domain','kind'],'half','differs from native evidence'),
            ('symmetry list disagrees with count','raw',['simulated_domain','symmetry_boundaries'],[dict(y_m=[0,0],on_y0=True)],'differs from its counts'),
            ('symmetry role named','raw',['discovery','symmetry'],'Former Sym Plane','no symmetry role'),
            ('car bounds differ','raw',['geometry_evidence','report_selection_bounds','upper_xyz_m'],[1,.05,1],'Domain car bounds differ'),
            ('fluid ends at the car','raw',['geometry_evidence','regions',0,'bounds','upper_xyz_m'],[5,1,5],'does not extend beyond the car'),
        ]
        for name,target,path,value,message in cases:
            with self.subTest(case=name):
                candidate,raw,complete=full_domain_fixture()
                set_path(candidate if target=='candidate' else raw,path,value)
                rehash(candidate,raw)
                with self.assertRaisesRegex(AssertionError,message):qualifier.qualify(candidate,encode(raw),complete)
        candidate,raw,complete=full_domain_fixture()
        raw['geometry_evidence']['regions'][0]['boundaries'].append(dict(name='Former Sym Plane',type='star.common.WallBoundary',
            bounds=dict(initialized=True,lower_xyz_m=[-10,0,0],upper_xyz_m=[5,0,5]),conditions=[]));rehash(candidate,raw)
        with self.assertRaisesRegex(AssertionError,'three discovered boundary roles'):qualifier.qualify(candidate,encode(raw),complete)
        candidate,raw,complete=full_domain_fixture();del raw['simulated_domain'];rehash(candidate,raw)
        with self.assertRaisesRegex(AssertionError,'without native domain evidence'):qualifier.qualify(candidate,encode(raw),complete)

    def test_half_car_still_requires_its_symmetry_boundary(self):
        candidate,raw,complete=half_domain_fixture()
        old_candidate,old_raw,old_complete=synthetic_fixture()
        legacy=qualifier.qualify(old_candidate,encode(old_raw),old_complete)
        result=qualifier.qualify(candidate,encode(raw),complete)
        self.assertEqual(result['geometry'],legacy['geometry'])  # half-car geometry is unchanged
        self.assertEqual(result['domain'],dict(kind='half',reason='1 symmetry boundary(ies) on y=0'))
        self.assertNotIn('domain',legacy)  # an older macro's snapshot records no domain
        # Not proven full (including a failed read): a missing or wrong symmetry boundary still fails as before.
        for reason in ('1 symmetry boundary(ies) on y=0','domain detection failed (IllegalStateException)'):
            with self.subTest(reason=reason):
                candidate,raw,complete=half_domain_fixture()
                if reason.startswith('domain'):
                    raw['simulated_domain']=dict(kind='half',reason=reason,rule='synthetic');candidate['domain']=dict(kind='half',reason=reason)
                del raw['discovery']['symmetry'];rehash(candidate,raw)
                with self.assertRaisesRegex(AssertionError,'Missing discovered name for role: symmetry'):qualifier.qualify(candidate,encode(raw),complete)
                candidate,raw,complete=half_domain_fixture()
                raw['geometry_evidence']['regions'][0]['boundaries'][1]['type']='star.common.WallBoundary';rehash(candidate,raw)
                with self.assertRaisesRegex(AssertionError,'wrong type'):qualifier.qualify(candidate,encode(raw),complete)
        candidate,raw,complete=half_domain_fixture()
        raw['simulated_domain']['kind']='full';candidate['domain']['kind']='full';rehash(candidate,raw)
        with self.assertRaises(AssertionError):qualifier.qualify(candidate,encode(raw),complete)

    def test_qualified_full_domain_passes_actual_website_validator_unscaled(self):
        candidate,raw,complete=full_domain_fixture()
        qualified=qualifier.qualify(candidate,encode(raw),complete)
        qualified['qualification']=dict(version=1,package_inspection_digest='9'*64,evidence_sha256=qualified['definition_sha256'])
        module=(Path(__file__).resolve().parents[2]/'postprocess/shared/engineering-results.mjs').as_uri()
        script='''import {readFileSync} from 'node:fs';
import {validateEngineeringResults,deriveEngineeringResults} from MODULE;
const raw=JSON.parse(readFileSync(0,'utf8')), snapshot=validateEngineeringResults(raw,'65441349'), d=deriveEngineeringResults(snapshot);
if (snapshot.geometry.scope!=='full-domain' || snapshot.geometry.symmetry_y_m!==null || snapshot.domain.kind!=='full') throw Error(JSON.stringify(snapshot.geometry));
if (d.vertical.whole_car_factor!==1 || d.vertical.whole_car_cla_m2!==d.vertical.domain_cla_m2 || d.vertical.domain_cla_m2!==1 || !/full car as saved/.test(d.vertical.scope)) throw Error(JSON.stringify(d.vertical));
if (d.drag.whole_car_factor!==1 || d.drag.whole_car_cda_m2!==d.drag.domain_cda_m2) throw Error(JSON.stringify(d.drag));
let refused=false; try { validateEngineeringResults({...raw,geometry:{...raw.geometry,symmetry_y_m:0}},'65441349'); } catch { refused=true; }
if (!refused) throw Error('full domain with a symmetry plane accepted');
console.log('Synthetic full domain: website validator passed; whole-car values are the saved values');'''.replace('MODULE',json.dumps(module))
        result=subprocess.run(['node','--input-type=module','-e',script],input=json.dumps(qualified),text=True,capture_output=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


class QualificationTests(unittest.TestCase):
    def test_discovery_names_are_required_and_bound_to_native_objects(self):
        for role in ('cl','area','scene','region','ground','symmetry','front','rear'):
            with self.subTest(role=role):
                candidate,raw,complete=synthetic_fixture()
                del raw['discovery'][role]
                candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaisesRegex(AssertionError,'Missing discovered name for role: '+role):
                    qualifier.qualify(candidate,encode(raw),complete)
        for role,message in (('cl','Cl report'),('area','area report'),('scene','geometry scene'),('region','geometry region'),('ground','four discovered boundary roles')):
            with self.subTest(mismatched_role=role):
                candidate,raw,complete=synthetic_fixture();raw['discovery'][role]='Other synthetic object'
                candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaisesRegex(AssertionError,message):qualifier.qualify(candidate,encode(raw),complete)

    def test_solution_identity_is_general_not_uc25_pinned(self):
        candidate,raw,complete=synthetic_fixture()
        candidate['source'].update(sha256='f'*64,bytes=12345,iteration=2300,cells=56789)
        raw.update(source_sha256='f'*64,iteration=2300,cells=56789)
        complete['source_sha256']='f'*64
        candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
        self.assertEqual(qualifier.qualify(candidate,encode(raw),complete)['geometry']['source_sha256'],'f'*64)

    def test_saved_report_cop_remains_optional_and_uses_contract_literal(self):
        candidate,raw,complete=synthetic_fixture()
        raw['saved_cop_evaluation']='unavailable';candidate['saved_report_cop']=None
        candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
        self.assertIsNone(qualifier.qualify(candidate,encode(raw),complete)['saved_report_cop'])
        candidate,raw,complete=synthetic_fixture();candidate['saved_report_cop']['name']='UC27 CoP'
        with self.assertRaises(AssertionError):qualifier.qualify(candidate,encode(raw),complete)

    def test_ground_flatness_allows_sub_millimetre_rise_and_keeps_lower_z(self):
        candidate,raw,complete=synthetic_fixture()
        raw['geometry_evidence']['regions'][0]['boundaries'][0]['bounds']['upper_xyz_m']=[5,0,0.000130958]
        candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
        self.assertEqual(qualifier.qualify(candidate,encode(raw),complete)['geometry']['ground_z_m'],0)
        for upper in (0.0011,0.01):
            with self.subTest(upper=upper):
                candidate,raw,complete=synthetic_fixture()
                raw['geometry_evidence']['regions'][0]['boundaries'][0]['bounds']['upper_xyz_m']=[5,0,upper]
                candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaisesRegex(AssertionError,'flatness limit'):
                    qualifier.qualify(candidate,encode(raw),complete)

    def test_symmetry_plane_allows_micron_mesh_noise_and_rejects_offset_planes(self):
        candidate,raw,complete=synthetic_fixture()
        raw['geometry_evidence']['regions'][0]['boundaries'][1]['bounds']['lower_xyz_m']=[-10,-1.4025e-06,0]
        candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
        self.assertEqual(qualifier.qualify(candidate,encode(raw),complete)['geometry']['ground_z_m'],0)
        for key,value in (('lower_xyz_m',[-10,-0.0002,0]),('upper_xyz_m',[5,0.0002,5])):
            with self.subTest(key=key):
                candidate,raw,complete=synthetic_fixture()
                raw['geometry_evidence']['regions'][0]['boundaries'][1]['bounds'][key]=value
                candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaisesRegex(AssertionError,'planarity limit'):
                    qualifier.qualify(candidate,encode(raw),complete)

    def test_accepts_explicit_synthetic_same_state_geometry_and_loads(self):
        candidate, raw, complete = synthetic_fixture()
        result = qualifier.qualify(candidate, encode(raw), complete)
        self.assertEqual(result['geometry']['scope'], 'simulated-half')
        self.assertEqual(result['geometry']['axle_basis'], 'saved-wheel-rotation-axes')
        self.assertEqual(result['geometry']['axle_axis_vectors'], [[0, 1, 0], [0, 1, 0]])
        self.assertEqual(result['saved_report_cop']['value_m'], -.6)
        self.assertEqual(result['cop']['location_m'][0], -.75)
        self.assertNotIn('qualification', result)  # Only CLI identity/package checks add this marker.

    def test_rejects_altered_numbers_definitions_and_physical_basis(self):
        def set_path(obj, path, value):
            for part in path[:-1]:
                obj = obj[part]
            obj[path[-1]] = value
        cases = [
            ('force', 'candidate', ['cop', 'force_n'], [-5, 0, -101]),
            ('saved-location', 'candidate', ['saved_report_cop', 'location_m'], [-.7, -.3, .2]),
            ('selection-fingerprint', 'candidate', ['cop', 'selection_sha256'], 'c' * 64),
            ('evidence-hash', 'candidate', ['definition_sha256'], 'd' * 64),
            ('physical-axle-promotion', 'raw', ['geometry_evidence', 'normalized_candidate', 'physical_axle_validation'], True),
            ('physical-plane', 'raw', ['transient_cop_definition', 'reference_plane', 'normal_si'], [0, 1, 0]),
            ('rotation-option', 'raw', ['geometry_evidence', 'regions', 0, 'boundaries', 2, 'conditions', 0, 'getSelectedElement'], 'FIXED'),
            ('symmetry-type', 'raw', ['geometry_evidence', 'regions', 0, 'boundaries', 1, 'type'], 'star.common.WallBoundary'),
            ('symmetry-plane', 'raw', ['geometry_evidence', 'regions', 0, 'boundaries', 1, 'bounds', 'upper_xyz_m'], [5, .1, 5]),
            ('saved-units', 'raw', ['saved_cop_definition', 'units', 'conversion'], .001),
            ('saved-frame', 'raw', ['saved_cop_definition', 'getCoordinateSystem', 'getOriginVector'], [1, 0, 0]),
            ('saved-selection', 'raw', ['saved_cop_definition', 'selection'], ['different synthetic wall']),
        ]
        for name, target, path, value in cases:
            with self.subTest(case=name):
                candidate, raw, complete = synthetic_fixture()
                set_path(candidate if target == 'candidate' else raw, path, value)
                if target == 'raw':
                    candidate['definition_sha256'] = hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaises(AssertionError):
                    qualifier.qualify(candidate, encode(raw), complete)

    def test_normalizes_nanoseconds_to_milliseconds_without_changing_original_fixture(self):
        original, raw, complete = synthetic_fixture()
        result = qualifier.qualify(copy.deepcopy(original), encode(raw), complete)
        self.assertEqual(result['created_at'], '2026-10-15T23:45:12.123Z')
        self.assertEqual(original['created_at'], '2026-10-15T23:45:12.123456789Z')

    def cli_fixture(self, root):
        candidate, raw, complete = synthetic_fixture()
        directory = root / 'extraction-1234'
        directory.mkdir()
        config=dict(job_id='65441349',date='20261017',result_path='/scratch/cfdreader/aero/synthetic/results/65441349/result.sim',
                    expected_size=72530808949,expected_sha256=SOURCE,expected_iteration=2000,expected_cells=254574767,
                    names=dict(cl='UC27 Cl'))
        (directory/'target.json').write_bytes(encode(config))
        entries = [dict(name=name, bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
                   for name in qualifier.target.NAMES
                   for body in [encode(config) if name=='target.json' else ('synthetic '+name).encode()]]
        reviewed = dict(files=entries, digest=hashlib.sha256(encode(entries)).hexdigest())
        manifest = ''.join(row['sha256'] + '  ' + row['name'] + '\n' for row in entries).encode()
        macro_hash = entries[0]['sha256']
        package_hash = hashlib.sha256(manifest).hexdigest()
        candidate['extraction'].update(macro_sha256=macro_hash, package_sha256=package_hash)
        complete.update(macro_sha256=macro_hash, package_sha256=package_hash)
        # These are synthetic identity JSON rows; no 72 GB source or SIM is created/read.
        identity = encode(dict(source_sha256=SOURCE, source_bytes=72530808949, mtime_ns=123,source_path=config['result_path']))
        for name in ('source.before.json', 'source.after.json', 'staged-copy.json', 'staged-copy.after.json'):
            (directory / name).write_bytes(identity)
        (directory / 'package.sha256').write_bytes(manifest)
        (directory / 'engineering-guarded.json').write_bytes(encode(candidate))
        (directory / 'native-evidence.json').write_bytes(encode(raw))
        (directory / 'job-complete').write_bytes(encode(complete))
        inspection = root / 'synthetic-package-inspection.json'
        inspection.write_bytes(encode(reviewed))
        return directory, inspection, root / 'qualified.json'

    def run_cli(self, directory, inspection, output):
        with patch.object(sys, 'argv', ['qualify_snapshot.py', str(directory), str(output),
                                      '--package-inspection', str(inspection)]):
            qualifier.main()

    def test_cli_adds_marker_only_after_identity_package_and_directory_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            directory, inspection, output = self.cli_fixture(Path(temp))
            self.run_cli(directory, inspection, output)
            qualified = json.loads(output.read_text())
            self.assertEqual(qualified['qualification']['version'], 1)
            self.assertEqual(qualified['qualification']['package_inspection_digest'],
                             json.loads(inspection.read_text())['digest'])
            original = json.loads((directory / 'engineering-guarded.json').read_text())
            self.assertNotIn('qualification', original)
            self.assertEqual(original['created_at'], '2026-10-15T23:45:12.123456789Z')
            with self.assertRaises(FileExistsError):
                self.run_cli(directory, inspection, output)

    @staticmethod
    def with_cooling(statuses=('available','available'),unexamined=0):
        """Synthetic cooling reports."""
        candidate,raw,complete=synthetic_fixture()
        rows=[dict(name='Radiator Upstream Mass Flow',kind='mass-flow',value=.42,unit='kg/s',si_value=.42,si_unit='kg/s',
                   parts_bounds_m=[[-.65,-.48,.06],[-.65,-.33,.3]]),
              dict(name='Radiator Pressure Drop',kind='pressure-drop',value=180.0,unit='Pa',si_value=180.0,si_unit='Pa',parts_bounds_m=None)]
        rows+=[dict(rows[0],name='Extra Mass Flow %d'%i) for i in range(len(statuses)-2)]
        raw['cooling_reports']=[dict(report=dict(name=row['name'],**{'class':'synthetic'}),status=status,**(dict(row=copy.deepcopy(row)) if status=='available' else dict(reason='evaluation-failed')))
                                for row,status in zip(rows,statuses)]
        raw['cooling_reports_unexamined']=unexamined
        available=[row for row,status in zip(rows,statuses) if status=='available']
        candidate['cooling_reports']=available[:8];candidate['cooling_reports_omitted']=len(available[8:])+unexamined
        candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
        return candidate,raw,complete

    def test_cooling_reports_are_optional_and_bound_to_native_evidence(self):
        candidate,raw,complete=synthetic_fixture()
        self.assertNotIn('cooling_reports',qualifier.qualify(candidate,encode(raw),complete))
        candidate,raw,complete=self.with_cooling()
        self.assertEqual([r['name'] for r in qualifier.qualify(candidate,encode(raw),complete)['cooling_reports']],
                         ['Radiator Upstream Mass Flow','Radiator Pressure Drop'])
        candidate,raw,complete=self.with_cooling(('unavailable','available'))
        self.assertEqual([r['name'] for r in qualifier.qualify(candidate,encode(raw),complete)['cooling_reports']],['Radiator Pressure Drop'])
        for edit in (lambda c,r:c['cooling_reports'][0].update(value=.84), lambda c,r:c['cooling_reports'].pop(),
                     lambda c,r:c.pop('cooling_reports'), lambda c,r:r['cooling_reports'][0].update(status='odd'),
                     lambda c,r:r['cooling_reports'].extend([dict(status='unavailable')]*63),
                     lambda c,r:c.update(cooling_reports_omitted=1), lambda c,r:r.pop('cooling_reports_unexamined'),
                     lambda c,r:r.update(cooling_reports_unexamined=-1)):
            with self.subTest(edit=edit):
                candidate,raw,complete=self.with_cooling();edit(candidate,raw)
                candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
                with self.assertRaises((AssertionError,KeyError)):qualifier.qualify(candidate,encode(raw),complete)

    def test_cooling_cap_keeps_successes_and_counts_omissions(self):
        # Sol's case: eight failures recorded before one valid report. The valid row is emitted, nothing is omitted.
        candidate,raw,complete=self.with_cooling(('unavailable',)*8+('available',))
        self.assertEqual(len(raw['cooling_reports']),9)
        qualified=qualifier.qualify(candidate,encode(raw),complete)
        self.assertEqual([r['name'] for r in qualified['cooling_reports']],['Extra Mass Flow 6'])
        self.assertEqual(qualified['cooling_reports_omitted'],0)
        # Eleven successes and three unexamined reports: eight shown, six counted as omitted.
        candidate,raw,complete=self.with_cooling(('unavailable',)+('available',)*11,unexamined=3)
        qualified=qualifier.qualify(candidate,encode(raw),complete)
        self.assertEqual(len(qualified['cooling_reports']),8);self.assertEqual(qualified['cooling_reports_omitted'],6)
        candidate['cooling_reports']=candidate['cooling_reports'][1:]+[candidate['cooling_reports'][0]]
        with self.assertRaisesRegex(AssertionError,'differ from native evidence'):qualifier.qualify(candidate,encode(raw),complete)

    def test_geometry_carries_the_measured_symmetry_plane_extent(self):
        candidate,raw,complete=synthetic_fixture()
        raw['geometry_evidence']['regions'][0]['boundaries'][1]['bounds']['lower_xyz_m']=[-10,-2e-06,0]
        raw['geometry_evidence']['regions'][0]['boundaries'][1]['bounds']['upper_xyz_m']=[5,-1e-06,5]
        candidate['definition_sha256']=hashlib.sha256(encode(raw)).hexdigest()
        self.assertEqual(qualifier.qualify(candidate,encode(raw),complete)['geometry']['symmetry_bounds_y_m'],[-2e-06,-1e-06])

    def test_qualified_cooling_reports_pass_actual_website_validator_without_doubling(self):
        candidate,raw,complete=self.with_cooling()
        qualified=qualifier.qualify(candidate,encode(raw),complete)
        qualified['qualification']=dict(version=1,package_inspection_digest='9'*64,evidence_sha256=qualified['definition_sha256'])
        module=(Path(__file__).resolve().parents[2]/'postprocess/shared/engineering-results.mjs').as_uri()
        script='''import {readFileSync} from 'node:fs';
import {validateEngineeringResults,deriveEngineeringResults} from MODULE;
const snapshot=validateEngineeringResults(JSON.parse(readFileSync(0,'utf8')),'65441349'), derived=deriveEngineeringResults(snapshot);
const [flow,drop]=derived.cooling;
if (JSON.stringify(snapshot.geometry.symmetry_bounds_y_m)!=='[0,0]' || snapshot.cooling_reports_omitted!==0) throw Error('plane or omission count lost');
if (derived.vertical.whole_car_factor!==2 || flow.si_value!==0.42 || flow.basis!=='one-side-device' || drop.si_value!==180 || drop.basis!=='pressure-difference') throw Error(JSON.stringify(derived.cooling));
console.log('Synthetic cooling rows: website validator passed; whole-car Cl doubled, cooling values not');'''.replace('MODULE',json.dumps(module))
        result=subprocess.run(['node','--input-type=module','-e',script],input=json.dumps(qualified),text=True,capture_output=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_qualified_uc27_fixture_passes_actual_website_validator(self):
        with tempfile.TemporaryDirectory() as temp:
            directory,inspection,output=self.cli_fixture(Path(temp))
            self.run_cli(directory,inspection,output)
            module=(Path(__file__).resolve().parents[2]/'postprocess/shared/engineering-results.mjs').as_uri()
            script='''import {readFileSync} from 'node:fs';
import {validateEngineeringResults,deriveEngineeringResults} from MODULE;
const snapshot=validateEngineeringResults(JSON.parse(readFileSync(0,'utf8')),'65441349');
const derived=deriveEngineeringResults(snapshot);
if (derived.vertical.whole_car_cla_m2!==2 || derived.vertical.whole_car_factor!==2 || derived.balance.front_percent!==50) throw Error('Synthetic equations changed');
console.log('Synthetic UC27 native fixture: website validator, whole-car factor and ground-plane balance passed');'''.replace('MODULE',json.dumps(module))
            result=subprocess.run(['node','--input-type=module','-e',script],input=output.read_text(),text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_cli_optional_hash_pin_uses_recorded_runtime_source(self):
        with tempfile.TemporaryDirectory() as temp:
            directory,inspection,output=self.cli_fixture(Path(temp))
            config=json.loads((directory/'target.json').read_bytes());config['expected_sha256']=None
            body=encode(config);(directory/'target.json').write_bytes(body)
            reviewed=json.loads(inspection.read_bytes())
            row=next(row for row in reviewed['files'] if row['name']=='target.json')
            row.update(bytes=len(body),sha256=hashlib.sha256(body).hexdigest())
            reviewed['digest']=hashlib.sha256(encode(reviewed['files'])).hexdigest();inspection.write_bytes(encode(reviewed))
            manifest=''.join(row['sha256']+'  '+row['name']+'\n' for row in reviewed['files']).encode()
            (directory/'package.sha256').write_bytes(manifest)
            for name in ('engineering-guarded.json','job-complete'):
                value=json.loads((directory/name).read_bytes())
                (value['extraction'] if name.startswith('engineering') else value)['package_sha256']=hashlib.sha256(manifest).hexdigest()
                (directory/name).write_bytes(encode(value))
            self.run_cli(directory,inspection,output)
            self.assertEqual(json.loads(output.read_bytes())['source']['sha256'],SOURCE)

    def test_cli_failed_guards_never_write_marker_or_output(self):
        for case in ('source_changed', 'copy_changed', 'wrong_source', 'changed_package', 'directory_mismatch',
                     'target_changed', 'target_size', 'target_path', 'candidate_source', 'candidate_job', 'manifest_duplicate'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                directory, inspection, output = self.cli_fixture(Path(temp))
                if case in ('source_changed', 'copy_changed'):
                    name = 'source.after.json' if case == 'source_changed' else 'staged-copy.after.json'
                    (directory / name).write_bytes(b'changed synthetic identity')
                elif case == 'wrong_source':
                    for name in ('source.before.json', 'source.after.json'):
                        (directory / name).write_bytes(encode(dict(source_sha256='0' * 64, source_bytes=72530808949)))
                elif case == 'changed_package':
                    (directory / 'package.sha256').write_bytes(b'0' * 64 + b'  ExtractEngineeringResults.java\n')
                elif case=='directory_mismatch':
                    renamed = directory.with_name('extraction-9999')
                    directory.rename(renamed)
                    directory = renamed
                elif case.startswith('target_'):
                    config=json.loads((directory/'target.json').read_bytes())
                    if case=='target_size':config['expected_size']+=1
                    elif case=='target_path':config['result_path']='/scratch/cfdreader/aero/other/results/65441349/result.sim'
                    else:config['expected_sha256']=None
                    (directory/'target.json').write_bytes(encode(config))
                elif case.startswith('candidate_'):
                    value=json.loads((directory/'engineering-guarded.json').read_bytes())
                    if case=='candidate_source':value['source']['sha256']='0'*64
                    else:value['job_id']='65483259'
                    (directory/'engineering-guarded.json').write_bytes(encode(value))
                elif case=='manifest_duplicate':
                    path=directory/'package.sha256';body=path.read_bytes();path.write_bytes(body+body.splitlines(keepends=True)[0])
                with self.assertRaises(AssertionError):
                    self.run_cli(directory, inspection, output)
                self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
