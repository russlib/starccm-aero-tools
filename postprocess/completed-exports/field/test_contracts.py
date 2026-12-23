"""Offline source-bound synthetic checks; no STAR, scheduler, or network use."""
import copy
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid
import builder

ROOT = Path(__file__).resolve().parent


def load_module(path):
    name = "synthetic_field_" + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def write_json(path,value):path.write_text(json.dumps(value),encoding="utf-8")


def velocity_range_record(auto, saved, air, used, source):
    """The velocity_look range fields ExportResultSweep4K records, with its legend labels for the range used."""
    fallback = None if air is None else float(__import__('math').floor(2 * __import__('math').hypot(*air) + .5))
    texts = {(0.0, 25.0): ('%.0f', ['0', '5', '10', '15', '20', '25']), (0.0, 28.0): ('%.0f', ['0', '7', '14', '21', '28']),
             (5.0, 61.0): ('%.0f', ['5', '16', '27', '38', '50', '61']), (0.0, 1.0): ('%.1f', ['0.0', '0.2', '0.4', '0.6', '0.8', '1.0'])}
    fmt, labels = texts.get(tuple(used), ('%.0f', ['0', '12', '24', '37', '49', '61']))
    return dict(range=list(used), range_source=source, saved_range_auto=auto, saved_range=saved, air_speed_si_m_s=air,
                air_speed_problem=None if air is not None else 'Air_Speed [NaN, 0.0, 0.0] m/s gives no positive velocity range',
                fallback_max_m_s=fallback if fallback is not None else 'NaN', legend_labels=len(labels), legend_label_format=fmt,
                legend_label_texts=labels)

class ContractTests(unittest.TestCase):
    SOURCE = dict(job_id="72000123", path="/scratch/cfdreader/aero/coarse/results/72000123/result.sim",
                  sha256="c"*64, bytes=123456789, iteration=1500, cells=35200427)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="synthetic-sweep-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.render=self.root/"render";self.render.mkdir()
        self.target=None;self.config=None;self.serial=0

    def fixture(self,sweep):
        self.serial += 1
        self.package=self.root/f"package-{self.serial}"
        builder.prepare(self.SOURCE,sweep,self.package)
        self.encoder=load_module(self.package/"encode_video.py")
        self.target=json.loads((self.package/"contracts"/(sweep+".json")).read_text())
        for name in ("quantity-metadata.txt","saved-scene-metadata.txt","package.sha256"):(self.render/name).write_text("SYNTHETIC ONLY "+sweep)
        axis=self.target["axis_index"];normal=[0,0,0];normal[axis]=1
        self.config=dict(source_job=self.encoder.SOURCE["job"],source_sha256=self.encoder.SOURCE["sha256"],source_path=self.SOURCE["path"],source_bytes=self.SOURCE["bytes"],iteration=self.SOURCE["iteration"],cells=self.encoder.SOURCE["cells"],
            width=3840,height=2160,frames=self.target["frames"],fps=30,sweep_id=sweep,axis=self.target["axis"],quantity=self.target["quantity"],units=self.target["units"],
            saved_region="Region 1",saved_representation=self.target["representation"],saved_representation_class="star.common.FvRepresentation",export_representation=self.target["representation"],
            representation_resolution=dict(method="bounded ProxyRepresentation.getRepresentation chain; installed SDK resolve semantics",max_hops=8,status="resolved",resolved_to_volume_mesh=True,resolved=dict(name="Volume Mesh",**{"class":"star.common.FvRepresentation"}),chain=[dict(name="Volume Mesh",**{"class":"star.common.FvRepresentation"})]),car_boundary_count=13,
            saved_scene=self.target["scene"],saved_displayer=self.target["saved_displayer"],saved_input=self.target["saved_input"],
            screen_right=self.target["screen_right"],screen_up=self.target["screen_up"],saved_plane_frame="Laboratory [star.common.LabCoordinateSystem] origin=[0,0,0]",
            saved_plane_normal=normal,field="SYNTHETIC",field_class="star.common."+self.target["field_class_simple_name"],range=self.target["range"] or [-5,5],
            spatial_sweep=True,body_visible=False,data_domain="actual simulated half-domain, no mirroring",coordinate_start_m=2.0,coordinate_end_m=-1.0,
            target_contract_sha256=self.encoder.sha256_file(self.package/"contracts"/(sweep+".json")),macro_sha256="a"*64,runtime_package_sha256=self.encoder.sha256_file(self.render/"package.sha256"),
            quantity_metadata_sha256=self.encoder.sha256_file(self.render/"quantity-metadata.txt"),scene_metadata_sha256=self.encoder.sha256_file(self.render/"saved-scene-metadata.txt"),
            component_root="VorticityVector",component_root_presentation="Vorticity",component_root_class="star.flow.VorticityVectorFunction",component_journal="((VectorComponentFieldFunction) null.getComponentFunction(0))",component_index=0,component_object_matches=True,
            component_frame="Laboratory; exact built-in VorticityVectorFunction, root component0 object identity, installed SDK default-component contract")
        if sweep.startswith(("pressure-", "velocity-")):
            (self.render/"pressure-axis-bounds.txt").write_text("SYNTHETIC ONLY region bounds")
            self.config.update(crop_lower_xyz_m=[-1.,-1.,-1.],crop_upper_xyz_m=[2.,2.,2.],pressure_axis_clip=dict(
                policy=self.target["axis_clip_policy"],inset_m=1e-4,requested_start_m=2.,requested_end_m=-1.,
                volume_lower_xyz_m=[-10.,-10.,-10.],volume_upper_xyz_m=[10.,10.,10.],lower_clamped=False,upper_clamped=False,
                export_start_m=2.,export_end_m=-1.,legend_position=list(self.target["legend_position"]),bounds_metadata_sha256=self.encoder.sha256_file(self.render/"pressure-axis-bounds.txt")))
        if sweep.startswith("pressure-"):
            self.config.update(pressure_look=dict(look="scalar",path="scalar-plane",saved_displayer=self.target["saved_displayer"],lic_displayer=self.target["lic_displayer"],lic_displayer_saved=False))
        if sweep.startswith("velocity-"):
            look=self.target["velocity_look"]
            # The range used is the run's own (here a saved 2 x 110 kph); the contract fixes only the rule.
            used=[0.0,2*110/3.6]
            self.config.update(field="VelocityMagnitude",velocity_root="Velocity",velocity_magnitude_object_matches=True,colourmap=look["colourmap"],colourmap_reverse=False,range=used,
                velocity_look=dict(path="saved-scene",requested_scene=look["scene"],display_mode="VECTOR_DISPLAY_MODE_LIC",colour_mode="SCALAR",colour_field="VelocityMagnitude",colourmap=look["colourmap"],
                                   **velocity_range_record("MIN",["NaN",2*110/3.6],[-110/3.6,0.0,0.0],used,"saved-max")))
        self.write_config()
        self.write_coordinates()

    def write_coordinates(self,domain="actual simulated half-domain"):
        sweep=self.config["sweep_id"]
        start,end=self.config["coordinate_start_m"],self.config["coordinate_end_m"]
        with (self.render/"frame-metadata.csv").open("w",newline="") as stream:
            writer=csv.writer(stream);writer.writerow(["frame","coordinate_m","axis","job","iteration","quantity","units","sweep_id","data_domain"])
            for i in range(self.target["frames"]):writer.writerow([i,f"{start+(end-start)*i/(self.target["frames"]-1):.9f}",self.target["axis"],self.SOURCE["job_id"],self.SOURCE["iteration"],self.target["quantity"],self.target["units"],sweep,domain])

    def write_config(self):
        write_json(self.render/"render-config.json",self.config)
        digest=self.encoder.sha256_file(self.render/"render-config.json")
        (self.render/"render-config.sha256").write_text(digest+"\n")
        (self.render/"render-complete").write_text(f"{self.target['frames']} frames; iteration and cell count unchanged; config {digest}\n")
        for stale in ("effective-fill.json","display-mode-after-print.json"):(self.render/stale).unlink(missing_ok=True)
        if self.config["sweep_id"].startswith("velocity-"):write_json(self.render/"display-mode-after-print.json",dict(display_mode_after_print="VECTOR_DISPLAY_MODE_LIC",checked="after_first_frame",render_config_sha256=digest))
        else:write_json(self.render/"effective-fill.json",dict(effective_fill="NODE_FILLED",effective_fill_checked="after_first_frame",effective_fill_after_init="UNKNOWN",render_config_sha256=digest))
        write_json(self.render/"job-complete",dict(mode="render",source_path=self.SOURCE["path"],source_job=self.SOURCE["job_id"],iteration=self.SOURCE["iteration"],cells=self.SOURCE["cells"],source_sha256=self.encoder.SOURCE["sha256"],source_bytes=self.encoder.SOURCE["bytes"],render_config_sha256=digest,
            executed_macro_sha256=self.config["macro_sha256"],runtime_package_sha256=self.config["runtime_package_sha256"],sweep_id=self.config["sweep_id"],target_contract_sha256=self.config["target_contract_sha256"]))

    def test_velocity_magnitude_identity_clipping_and_hidden_body(self):
        for target in ('velocity-x', 'velocity-y', 'velocity-z'):
            self.fixture(target)
            self.encoder._validate_contract(self.render, self.package)
            for key, wrong in [('velocity_root', 'VorticityVector'), ('velocity_magnitude_object_matches', False),
                               ('units', 'km/h'), ('range', [0, 40]), ('range', [0, 100]), ('body_visible', True),
                               ('colourmap', 'blue-red'), ('colourmap_reverse', True)]:
                original = self.config[key]; self.config[key] = wrong; self.write_config()
                with self.assertRaises(ValueError):
                    self.encoder._validate_contract(self.render, self.package)
                self.config[key] = original
            self.write_config()
            self.config.pop('pressure_axis_clip'); self.write_config()
            with self.assertRaisesRegex(ValueError, 'clipping evidence'):
                self.encoder._validate_contract(self.render, self.package)

    def test_velocity_render_must_record_the_lic_look_and_paths(self):
        for target in ('velocity-x', 'velocity-y', 'velocity-z'):
            self.fixture(target)
            good = copy.deepcopy(self.config)
            for path in ('saved-scene', 'saved-scene-partial', 'explicit'):
                self.config['velocity_look']['path'] = path; self.write_config()
                self.encoder._validate_contract(self.render, self.package)
            # Each range that follows the rule from what the macro read encodes: an old 50 kph sim saved at 0-25, the UC27
            # 110 kph planes (min automatic, max 2 x Air_Speed), a fixed min with an automatic max, and the fallbacks.
            kph50, kph110 = [-50/3.6, 0.0, 0.0], [-110/3.6, 0.0, 0.0]
            for auto, saved, air, used, source in (('NONE', [0.0, 25.0], kph50, [0.0, 25.0], 'saved'),
                                                   ('NONE', [0.0, 25.0], None, [0.0, 25.0], 'saved'),  # Air_Speed unusable, not needed
                                                   ('MIN', ['NaN', 2*110/3.6], None, [0.0, 2*110/3.6], 'saved-max'),  # an automatic min takes 0
                                                   ('MIN', ['NaN', 2*110/3.6], kph110, [0.0, 2*110/3.6], 'saved-max'),
                                                   ('MAX', [5.0, 'NaN'], kph110, [5.0, 61.0], 'saved-min'),
                                                   ('BOTH', ['NaN', 'NaN'], kph110, [0.0, 61.0], 'fallback'),
                                                   ('BOTH', ['NaN', 'NaN'], kph50, [0.0, 28.0], 'fallback'),
                                                   (None, None, kph110, [0.0, 61.0], 'fallback'),
                                                   ('NONE', [-5.0, 25.0], kph110, [0.0, 61.0], 'fallback'),
                                                   ('NONE', [5.0, 'Infinity'], kph110, [0.0, 61.0], 'fallback')):
                self.config = copy.deepcopy(good); self.config['range'] = list(used)
                self.config['velocity_look'].update(velocity_range_record(auto, saved, air, used, source)); self.write_config()
                self.encoder._validate_contract(self.render, self.package)
            # Counterexamples: the original 0-25 cap at 110 kph however it is labelled, a mislabelled source, an invalid fixed
            # endpoint passed through, a fallback without Air_Speed, a fallback max that is not 2 x |Air_Speed|, duplicate labels.
            for auto, saved, air, used, source, extra in (('MIN', ['NaN', 2*110/3.6], kph110, [0.0, 25.0], 'fallback', {}),
                                                          ('MIN', ['NaN', 2*110/3.6], kph110, [0.0, 25.0], 'saved-max', {}),
                                                          ('BOTH', ['NaN', 'NaN'], kph110, [0.0, 25.0], 'fallback', {}),
                                                          ('MIN', ['NaN', 2*110/3.6], kph110, [0.0, 2*110/3.6], 'saved', {}),
                                                          ('NONE', [-5.0, 25.0], kph110, [-5.0, 25.0], 'saved', {}),
                                                          ('NONE', [5.0, 'Infinity'], kph110, [5.0, 61.0], 'saved-min', {}),
                                                          ('BOTH', ['NaN', 'NaN'], None, [0.0, 61.0], 'fallback', {}),
                                                          ('MAX', [5.0, 'NaN'], None, [5.0, 61.0], 'saved-min', {}),
                                                          ('NONE', [0.0, 25.0], None, [0.0, 25.0], 'saved', {'air_speed_problem': None}),
                                                          ('NONE', [0.0, 25.0], None, [0.0, 25.0], 'saved', {'air_speed_problem': ''}),
                                                          ('NONE', [0.0, 25.0], kph50, [0.0, 25.0], 'saved', {'air_speed_problem': 'stale'}),
                                                          ('BOTH', ['NaN', 'NaN'], kph110, [0.0, 61.0], 'fallback', {'fallback_max_m_s': 25.0}),
                                                          ('NONE', [0.0, 1.0], kph110, [0.0, 1.0], 'saved',
                                                           {'legend_labels': 6, 'legend_label_format': '%.0f', 'legend_label_texts': ['0', '0', '0', '1', '1', '1']})):
                self.config = copy.deepcopy(good); self.config['range'] = list(used)
                self.config['velocity_look'].update(velocity_range_record(auto, saved, air, used, source), **extra); self.write_config()
                with self.assertRaisesRegex(ValueError, 'Velocity (range differs from the saved range rule|legend labels are not distinct)'):
                    self.encoder._validate_contract(self.render, self.package)
            for key, wrong in [('path', 'failed'), ('path', None), ('requested_scene', 'Total Pressure Coefficient'),
                               ('display_mode', 'VECTOR_DISPLAY_MODE_GLYPH'), ('colour_mode', 'VECTOR'),
                               ('colour_field', 'Pressure'), ('colourmap', 'blue-red'), ('range', [0, 40]), ('range', [0, 25])]:
                self.config = copy.deepcopy(good); self.config['velocity_look'][key] = wrong; self.write_config()
                with self.assertRaisesRegex(ValueError, 'Velocity plane look'):
                    self.encoder._validate_contract(self.render, self.package)
            self.config = copy.deepcopy(good); self.config.pop('velocity_look'); self.write_config()
            with self.assertRaisesRegex(ValueError, 'Velocity plane look'):
                self.encoder._validate_contract(self.render, self.package)
            self.config = good; self.write_config()
            # The LIC re-read replaces the fill check for velocity, bound to this exact config.
            path = self.render / 'display-mode-after-print.json'; record = json.loads(path.read_text())
            for key, wrong in [('display_mode_after_print', 'VECTOR_DISPLAY_MODE_GLYPH'), ('checked', 'never'), ('render_config_sha256', '0' * 64)]:
                write_json(path, dict(record, **{key: wrong}))
                with self.assertRaisesRegex(ValueError, 'LIC display mode check'):
                    self.encoder._validate_contract(self.render, self.package)
            path.unlink()
            with self.assertRaisesRegex(ValueError, 'Missing LIC display mode'):
                self.encoder._validate_contract(self.render, self.package)

    def test_pressure_and_vorticity_keep_their_scalar_contract_and_fill_check(self):
        for target in ('pressure-x', 'pressure-y', 'pressure-z', 'vorticity-x'):
            self.fixture(target)
            self.assertNotIn('velocity_look', self.target)
            self.encoder._validate_contract(self.render, self.package)
            (self.render / 'effective-fill.json').unlink()
            write_json(self.render / 'display-mode-after-print.json', dict(display_mode_after_print='VECTOR_DISPLAY_MODE_LIC', checked='after_first_frame', render_config_sha256=self.encoder.sha256_file(self.render / 'render-config.json')))
            with self.assertRaisesRegex(ValueError, 'Missing effective Smooth Filled'):
                self.encoder._validate_contract(self.render, self.package)


    def test_pressure_render_records_its_look_and_a_lic_look_needs_the_lic_check(self):
        for target in ('pressure-x', 'pressure-y', 'pressure-z'):
            self.fixture(target)
            scalar = copy.deepcopy(self.config)
            # The scalar plane keeps the contract range; it can't claim the saved LIC displayer.
            for key, wrong in [('look', 'glyph'), ('path', 'saved-scene'), ('saved_displayer', self.target['lic_displayer']), ('lic_displayer', 'X Plane'), ('lic_displayer_saved', True)]:
                self.config = copy.deepcopy(scalar); self.config['pressure_look'][key] = wrong; self.write_config()
                with self.assertRaisesRegex(ValueError, 'Pressure look differs'):
                    self.encoder._validate_contract(self.render, self.package)
            self.config = copy.deepcopy(scalar); self.config.pop('pressure_look'); self.write_config()
            with self.assertRaisesRegex(ValueError, 'Pressure look differs'):
                self.encoder._validate_contract(self.render, self.package)
            self.config = copy.deepcopy(scalar); self.config['range'] = [-0.8, 1.2]; self.write_config()
            with self.assertRaisesRegex(ValueError, 'Wrong pressure display range'):
                self.encoder._validate_contract(self.render, self.package)
            # The LIC look: its own saved fixed range, its colour map, and the display mode re-read instead of the fill check.
            lic = copy.deepcopy(scalar)
            lic.update(range=[-0.8, 1.2], colourmap='blue-yellow-red', colourmap_reverse=False, field='TotalPressureCoefficient', pressure_look=dict(
                look='lic', path='saved-scene', scene=self.target['scene'], saved_displayer=self.target['lic_displayer'], display_mode='VECTOR_DISPLAY_MODE_LIC',
                colour_mode='SCALAR', colour_field='TotalPressureCoefficient', range=[-0.8, 1.2], colourmap='blue-yellow-red', colourmap_reverse=False,
                vector_field='Velocity', lic=dict(intensity=0.25, noise_frequency=0.5, line_length=0.5)))
            self.config = copy.deepcopy(lic); self.write_config()
            with self.assertRaisesRegex(ValueError, 'Missing LIC display mode'):
                self.encoder._validate_contract(self.render, self.package)
            digest = self.encoder.sha256_file(self.render / 'render-config.json')
            write_json(self.render / 'display-mode-after-print.json', dict(display_mode_after_print='VECTOR_DISPLAY_MODE_LIC', checked='after_first_frame', render_config_sha256=digest))
            (self.render / 'effective-fill.json').unlink()
            self.encoder._validate_contract(self.render, self.package)
            # The whole encode, not only the contract check: a LIC render has no effective-fill.json to hash.
            output = self.encode_with_synthetic_tools(target, dict(SLURM_JOB_ID='4242'), fixture=False)
            self.assertTrue((output / 'encode-complete').is_file())
            self.assertIn('display-mode-after-print.json', (output / 'manifest.json').read_text())
            for key, wrong in [('path', 'failed'), ('scene', 'Velocity Planes and Surface Pressure'), ('saved_displayer', 'X Plane'), ('display_mode', 'VECTOR_DISPLAY_MODE_GLYPH'),
                               ('colour_mode', 'VECTOR'), ('colour_field', 'VelocityMagnitude'), ('range', [-1, 1]), ('colourmap', 'spectrum'),
                               ('colourmap_reverse', True), ('vector_field', 'WallShearStress'), ('lic', None)]:
                self.config = copy.deepcopy(lic); self.config['pressure_look'][key] = wrong; self.write_config()
                digest = self.encoder.sha256_file(self.render / 'render-config.json')
                write_json(self.render / 'display-mode-after-print.json', dict(display_mode_after_print='VECTOR_DISPLAY_MODE_LIC', checked='after_first_frame', render_config_sha256=digest))
                with self.assertRaisesRegex(ValueError, 'Pressure LIC look differs'):
                    self.encoder._validate_contract(self.render, self.package)

    def test_four_independent_axis_quantity_contracts(self):
        for sweep in builder.SWEEPS:
            with self.subTest(sweep=sweep):
                self.fixture(sweep);result=self.encoder._validate_contract(self.render,self.package)
                self.assertEqual(result["target"]["sweep_id"],sweep);self.assertEqual(len(result["coordinates"]),self.target["frames"])

    def test_pressure_interval_clips_actual_shifted_fluid_boundaries_and_keeps_crop(self):
        cases=[("pressure-x",-.8,.15,-2.,0.,-.8,-.0001,False,True),
               ("pressure-y",-.8,.15,-2.,0.,-.8,-.0001,False,True),
               ("pressure-z",-.1,1.2,0.,3.,.0001,1.2,True,False),
               ("pressure-y",3.,7.,4.,6.,4.0001,5.9999,True,True),
               ("pressure-z",4.,6.,4.,6.,4.0001,5.9999,True,True)]
        for sweep,req_low,req_high,fluid_low,fluid_high,end,start,low_clamped,high_clamped in cases:
            with self.subTest(sweep=sweep,fluid_low=fluid_low):
                self.fixture(sweep);axis=self.target["axis_index"];clip=self.config["pressure_axis_clip"]
                clip.update(requested_start_m=req_high,requested_end_m=req_low,export_start_m=start,export_end_m=end,lower_clamped=low_clamped,upper_clamped=high_clamped)
                clip["volume_lower_xyz_m"][axis]=fluid_low;clip["volume_upper_xyz_m"][axis]=fluid_high
                self.config["crop_lower_xyz_m"][axis]=req_low;self.config["crop_upper_xyz_m"][axis]=req_high
                self.config.update(coordinate_start_m=start,coordinate_end_m=end);self.write_config();self.write_coordinates()
                self.encoder._validate_contract(self.render,self.package)
                self.assertEqual((self.config["crop_lower_xyz_m"][axis],self.config["crop_upper_xyz_m"][axis]),(req_low,req_high))
                import copy
                correct=copy.deepcopy(self.config)
                for key,value in [("inset_m",0),("policy","unclipped"),("legend_position",[.85 if sweep=="pressure-x" else .64,.24]),("upper_clamped",not high_clamped),("export_start_m",req_high+.1),("requested_start_m",req_high+.1),("volume_lower_xyz_m",[float("nan")]*3),("volume_upper_xyz_m",clip["volume_lower_xyz_m"])]:
                    self.config=copy.deepcopy(correct);self.config["pressure_axis_clip"][key]=value;self.write_config()
                    with self.assertRaises(ValueError):self.encoder._validate_contract(self.render,self.package)
                self.config=copy.deepcopy(correct);self.config.pop("pressure_axis_clip");self.write_config()
                with self.assertRaisesRegex(ValueError,"Missing pressure"):self.encoder._validate_contract(self.render,self.package)
        self.fixture("pressure-y");clip=self.config["pressure_axis_clip"]
        clip["volume_lower_xyz_m"][1]=3.;clip["volume_upper_xyz_m"][1]=4.;self.write_config()
        with self.assertRaisesRegex(ValueError,"clipping formula"):self.encoder._validate_contract(self.render,self.package)
        self.fixture("pressure-z");(self.render/"pressure-axis-bounds.txt").write_text("tampered")
        with self.assertRaisesRegex(ValueError,"bounds inspection hash"):self.encoder._validate_contract(self.render,self.package)

    def legend_boxes(self,x):
        """The macro's legend estimate: bar .24-.86 with labels .04 right of it, a 30-character title centred on its right edge."""
        edge,half=x+.025,30*.0052/2
        return [[x,edge+.04,.23,.86],[edge-half,edge+half,.86,.905]]

    def make_full_domain(self,section=(.3,.25,.6)):
        """The render as the macro writes it for a full-domain sim: crop, camera, section, legend, clipping and evidence consistent.
        section is (x0, y0, height) in frame fractions; the camera is solved so the crop lands exactly there."""
        full=self.target["full_domain"];axis=self.target["axis_index"];u,v=(1 if axis==0 else 0),(2 if axis!=2 else 1)
        crop_low,crop_high=[-1.,-1.,-1.],[2.,2.,2.]   # the fixture crop: car y from -0.85 to 1.85 m
        aspect=3840/2160;x0,y0,fh=section;fw=fh*(crop_high[u]-crop_low[u])/((crop_high[v]-crop_low[v])*aspect)
        scale=(crop_high[v]-crop_low[v])/(2*fh);focal=[(a+b)/2 for a,b in zip(crop_low,crop_high)]
        focal[u]-=(x0+fw/2-.5)*2*scale*aspect;focal[v]-=(y0+fh/2-.5)*2*scale
        frame=self.encoder._section_frame(dict(crop_lower_xyz_m=crop_low,crop_upper_xyz_m=crop_high,camera_focal=focal,parallel_scale=scale),axis)
        legend_x=frame[1]+full["legend_gap"]+(30*.0052/2-.025)
        self.config.update(data_domain=full["data_domain"],crop_lower_xyz_m=crop_low,crop_upper_xyz_m=crop_high,camera_focal=focal,parallel_scale=scale,
            simulated_domain=dict(kind="full",rule=full["detection"],tolerance_m=full["tolerance_m"],car_side_m=full["car_side_m"],
                car_y_m=[crop_low[1]+.15,crop_high[1]-.15],fluid_y_m=[-10.,10.],y0_symmetry_boundaries=0,unknown_symmetry_boundaries=0,
                symmetry_boundaries=[dict(region="External Flow",boundary="Sky",y_m=[-10.,10.],on_y0=False)]),
            legend_layout=dict(legend_x=legend_x,boxes_x0_x1_y0_y1=self.legend_boxes(legend_x),section_frame_x0_x1_y0_y1=frame,
                label_band_top=full["label_band_top"],window_x0_x1_y0_y1=[.24,.804,.1,.98]),
            fluid_attitude=[dict(label="Yaw",parameter="Yaw_Angle",value="8",units="deg",units_source="parameter units",definition="2 * 4",value_si=.1396)])
        if "pressure_axis_clip" in self.config:self.config["pressure_axis_clip"]["legend_position"]=[legend_x,full["legend_y"]]
        self.write_config();self.write_coordinates(full["frame_data_domain"])

    def test_full_domain_render_validates_with_full_domain_wording(self):
        for sweep in builder.SWEEPS:
            with self.subTest(sweep=sweep):
                self.fixture(sweep);self.make_full_domain()
                self.assertEqual(self.config["data_domain"],"actual simulated full domain, no mirroring")
                self.encoder._validate_contract(self.render,self.package)
                good=copy.deepcopy(self.config)
                def refused(pattern,change,frames="actual simulated full domain"):
                    self.config=copy.deepcopy(good);change(self.config);self.write_config();self.write_coordinates(frames)
                    with self.assertRaisesRegex(ValueError,pattern):self.encoder._validate_contract(self.render,self.package)
                evidence=lambda c:c["simulated_domain"]
                refused("simulated_domain evidence",lambda c:c.pop("simulated_domain"))
                refused("simulated_domain evidence",lambda c:evidence(c).update(kind="half"))
                refused("simulated_domain evidence",lambda c:evidence(c).update(rule="operator flag"))
                refused("simulated_domain evidence",lambda c:evidence(c).update(tolerance_m=.5))
                refused("simulated_domain evidence",lambda c:evidence(c).update(car_side_m=.001))
                refused("detection rule",lambda c:evidence(c).update(y0_symmetry_boundaries=1))
                refused("detection rule",lambda c:evidence(c).update(unknown_symmetry_boundaries=1))
                refused("detection rule",lambda c:evidence(c)["symmetry_boundaries"].append(dict(boundary="Sym Plane",y_m=None,on_y0=False)))
                # Reviewer fixture: a symmetry boundary lying on y=0 recorded as off it; the flag is derived from its extents.
                refused("detection rule",lambda c:evidence(c)["symmetry_boundaries"].append(dict(boundary="Sym Plane",y_m=[0.,0.],on_y0=False)))
                refused("detection rule",lambda c:evidence(c)["symmetry_boundaries"].append(dict(boundary="Sym Plane",y_m=[-.004,.003],on_y0=False)))
                refused("detection rule",lambda c:evidence(c).update(car_y_m=[-.718,.006]))
                refused("detection rule",lambda c:evidence(c).update(fluid_y_m=[-10.,.006]))
                refused("detection rule",lambda c:evidence(c).update(fluid_y_m=[-10.,1.853]))
                if sweep[-1]!="y":
                    # A narrow but real fluid margin is full (an extended, rotated former half tunnel).
                    self.config=copy.deepcopy(good);evidence(self.config).update(fluid_y_m=[-.86,10.])
                    if "pressure_axis_clip" in self.config:self.config["pressure_axis_clip"]["volume_lower_xyz_m"][1]=-.86
                    self.write_config();self.write_coordinates("actual simulated full domain");self.encoder._validate_contract(self.render,self.package)
                refused("recorded crop",lambda c:evidence(c).update(car_y_m=[-.95,1.85]))
                refused("legend layout",lambda c:c.pop("legend_layout"))
                refused("legend overlaps the section",lambda c:c["legend_layout"].update(legend_x=.64))
                refused("legend overlaps the section",lambda c:c["legend_layout"].update(legend_x=.5,boxes_x0_x1_y0_y1=self.legend_boxes(.5)))
                refused("legend layout",lambda c:c["legend_layout"].update(label_band_top=0))
                refused("section frame differs",lambda c:c["legend_layout"].update(section_frame_x0_x1_y0_y1=[.2,.9,.18,.92]))
                refused("section frame differs",lambda c:c.update(parallel_scale=c["parallel_scale"]/2))
                refused("leaves the frame",lambda c:c["legend_layout"].update(legend_x=.9,boxes_x0_x1_y0_y1=self.legend_boxes(.9)))
                refused("leaves the frame",lambda c:c["legend_layout"].update(boxes_x0_x1_y0_y1=[c["legend_layout"]["boxes_x0_x1_y0_y1"][0][:2]+[.1,.86],c["legend_layout"]["boxes_x0_x1_y0_y1"][1]]))
                refused("data_domain",lambda c:c.update(data_domain="actual simulated half-domain, no mirroring"))
                refused("data_domain",lambda c:c.update(data_domain="actual simulated full-domain"))
                refused("frame metadata",lambda c:None,frames="actual simulated half-domain")
                if "pressure_axis_clip" in good:
                    # Reviewer fixture: clipping bounds that end at y=0 while the evidence claims a full domain.
                    refused("recorded clipping bounds",lambda c:c["pressure_axis_clip"].update(volume_upper_xyz_m=[10.,0.,10.]) if sweep[-1]!="y" else
                            c["pressure_axis_clip"].update(volume_upper_xyz_m=[10.,0.,10.],upper_clamped=True))
                    refused("clipping formula/legend mismatch",lambda c:c["pressure_axis_clip"].update(legend_position=list(self.target["legend_position"])) if sweep.endswith("-x") else c["pressure_axis_clip"].update(legend_position=[.64,.24]))

    def test_full_domain_section_across_the_legend_fails(self):
        # Reviewer fixture: a recorded section reaching across the legend. Disagreeing with the crop and camera fails; a crop and
        # camera rebuilt to agree with it still fail on the overlap itself.
        self.fixture("pressure-x");self.make_full_domain()
        legend_x=self.config["legend_layout"]["legend_x"]
        self.config["legend_layout"]["section_frame_x0_x1_y0_y1"]=[.3,legend_x+.05,.25,.85];self.write_config()
        with self.assertRaisesRegex(ValueError,"section frame differs"):self.encoder._validate_contract(self.render,self.package)
        width=2*self.config["parallel_scale"]*3840/2160;focal=self.config["camera_focal"]
        self.config["crop_upper_xyz_m"][1]=focal[1]+(legend_x+.05-.5)*width                       # crop reaches past the legend bar
        self.config["simulated_domain"]["car_y_m"][1]=self.config["crop_upper_xyz_m"][1]-.15
        self.config["legend_layout"]["section_frame_x0_x1_y0_y1"]=self.encoder._section_frame(self.config,0)
        self.write_config()
        with self.assertRaisesRegex(ValueError,"legend overlaps the section"):self.encoder._validate_contract(self.render,self.package)

    def test_full_domain_section_must_clear_the_margin_and_reserved_areas(self):
        for section,why in (((.1,.3,.66),"watermark"),((452/1920,1-895/1080,(895-22)/1080),"watermark at the fa06b38 slice"),((.24,.04,.6),"caption"),((.05,.15,.5),"triad"),((.3,.25,.74),"margin")):
            with self.subTest(why=why):
                self.fixture("pressure-x");self.make_full_domain(section)
                with self.assertRaisesRegex(ValueError,"section leaves the frame margin or covers the caption, triad or watermark"):
                    self.encoder._validate_contract(self.render,self.package)
        # The layout the macro computes for the UC27 full-domain X crop passes (see test_full_domain for the computation).
        self.fixture("pressure-x");self.make_full_domain((.25,.12,.6));self.encoder._validate_contract(self.render,self.package)

    def test_half_domain_render_refuses_full_domain_metadata(self):
        for sweep in ("pressure-x","velocity-y","vorticity-x"):
            with self.subTest(sweep=sweep):
                self.fixture(sweep);self.encoder._validate_contract(self.render,self.package)
                self.write_coordinates("actual simulated full domain")
                with self.assertRaisesRegex(ValueError,"frame metadata"):self.encoder._validate_contract(self.render,self.package)
                self.write_coordinates();self.config["simulated_domain"]=dict(kind="half");self.write_config()
                with self.assertRaisesRegex(ValueError,"data_domain"):self.encoder._validate_contract(self.render,self.package)

    def test_axis_specific_pressure_legend_positions_accept_only_their_contract(self):
        for sweep,expected_x,wrong_x in (("pressure-x",.64,.85),("pressure-y",.85,.64),("pressure-z",.85,.64)):
            with self.subTest(sweep=sweep):
                self.fixture(sweep)
                self.assertEqual(self.target["legend_position"],[expected_x,.24])
                self.encoder._validate_contract(self.render,self.package)
                self.config["pressure_axis_clip"]["legend_position"]=[wrong_x,.24]
                self.write_config()
                with self.assertRaisesRegex(ValueError,"clipping formula/legend mismatch"):
                    self.encoder._validate_contract(self.render,self.package)

    def test_existing_vorticity_contract_needs_no_pressure_fields(self):
        self.fixture("vorticity-x")
        self.assertNotIn("pressure_axis_clip",self.config)
        self.assertFalse((self.render/"pressure-axis-bounds.txt").exists())
        self.encoder._validate_contract(self.render,self.package)

    def test_observed_proxy_is_accepted_only_with_bounded_verified_volume_target(self):
        self.fixture("pressure-y")
        proxy={"name":"Latest Surface/Volume","class":"star.meshing.LatestMeshProxyRepresentation"}
        self.config.update(saved_representation=proxy["name"],saved_representation_class=proxy["class"])
        proof=self.config["representation_resolution"];volume=proof["resolved"]
        proof["chain"]=[proxy,volume]
        self.write_config();self.encoder._validate_contract(self.render,self.package)
        import copy
        correct=copy.deepcopy(self.config)
        mutations=[("status","cycle"),("status","depth-limit"),("resolved_to_volume_mesh",False),("resolved",dict(name="Surface Mesh",**{"class":"star.common.FvRepresentation"})),("chain",[proxy,proxy,volume]),("chain",[proxy]*8+[volume]),("chain",[volume])]
        for key,value in mutations:
            with self.subTest(key=key,value=value):
                self.config=copy.deepcopy(correct);self.config["representation_resolution"][key]=value;self.write_config()
                with self.assertRaisesRegex(ValueError,"representation resolution"):self.encoder._validate_contract(self.render,self.package)
        self.config=copy.deepcopy(correct);self.config["saved_representation_class"]="unknown.Proxy";self.write_config()
        with self.assertRaisesRegex(ValueError,"representation resolution"):self.encoder._validate_contract(self.render,self.package)

    def test_wrong_axis_quantity_units_frame_component_and_source_fail_closed(self):
        for sweep in builder.SWEEPS:
            self.fixture(sweep)
            patches=dict(source_job="999",source_path="/scratch/wrong/results/999/result.sim",source_bytes=1,iteration=42,cells=13,sweep_id="pressure-other",runtime_package_sha256="0"*64,saved_region="other",saved_representation="Latest",car_boundary_count=14,axis="WRONG",quantity="Pressure",units="Pa",source_sha256="0"*64,saved_input="wrong plane",body_visible=True,frames=5,
                target_contract_sha256="0"*64,saved_plane_normal=[1,1,0],saved_plane_frame="rotated",coordinate_end_m=3.0,screen_up="wrong")
            if sweep=="vorticity-x":patches.update(component_index=1,component_object_matches=False,component_root="Velocity",component_root_presentation="Velocity",component_root_class="unknown.Class",component_frame="unknown")
            for key,value in patches.items():
                with self.subTest(sweep=sweep,key=key):
                    original=self.config[key];self.config[key]=value;self.write_config()
                    with self.assertRaises(ValueError):self.encoder._validate_contract(self.render,self.package)
                    self.config[key]=original
            self.write_config()

    def test_x_plane_accepts_only_its_listed_saved_names(self):
        # Teammates renamed "X Normal Velocity Plane" to "X Normal Plane" (job 4302776); both are listed, nothing else passes.
        for sweep in ("pressure-x","velocity-x","vorticity-x"):
            with self.subTest(sweep=sweep):
                self.fixture(sweep)
                self.assertEqual(self.target["saved_input_names"],["X Normal Velocity Plane","X Normal Plane"])
                for name in ("X Normal Velocity Plane","X Normal Plane"):
                    self.config["saved_input"]=name;self.write_config()
                    self.encoder._validate_contract(self.render,self.package)
                for name in ("x normal plane","X Normal Plane 2","Y Normal Plane","X Plane","",None):
                    self.config["saved_input"]=name;self.write_config()
                    with self.assertRaisesRegex(ValueError,"saved_input"):self.encoder._validate_contract(self.render,self.package)
        # Y and Z keep their single exact name.
        for sweep,wrong_alias in (("pressure-y","Y Normal Velocity Plane"),("velocity-z","Z Normal Velocity PLane")):
            with self.subTest(sweep=sweep):
                self.fixture(sweep)
                self.assertNotIn("saved_input_names",self.target)
                self.encoder._validate_contract(self.render,self.package)
                for wrong in ("X Normal Plane","X Normal Velocity Plane",wrong_alias):
                    self.config["saved_input"]=wrong;self.write_config()
                    with self.assertRaisesRegex(ValueError,"saved_input"):self.encoder._validate_contract(self.render,self.package)

    def test_multi_region_car_region_and_section_regions(self):
        # A porous radiator/fan sim: the car region keeps its own name and the plane cuts every fluid region.
        for sweep in ("pressure-x","velocity-y","vorticity-x"):
            with self.subTest(sweep=sweep):
                self.fixture(sweep)
                self.config.update(saved_region="Air",plane_regions=["Air","Radiator","Fan"]);self.write_config()
                self.encoder._validate_contract(self.render,self.package)
                self.config.update(saved_region="Region 1",plane_regions=["Region 1"]);self.write_config()
                self.encoder._validate_contract(self.render,self.package)
                for region,regions in (("Radiator Core",["Air","Radiator"]),("Air",["Air","Air"]),("Air",[]),("Air","Air"),("",[""]),(None,["Air"]),("Air",["Air",1])):
                    self.config.update(saved_region=region,plane_regions=regions);self.write_config()
                    with self.assertRaisesRegex(ValueError,"saved_region"):self.encoder._validate_contract(self.render,self.package)
                # Configs written before multi-region support have no region list and keep the exact Region 1 contract.
                self.config.pop("plane_regions");self.config["saved_region"]="Air";self.write_config()
                with self.assertRaisesRegex(ValueError,"saved_region"):self.encoder._validate_contract(self.render,self.package)
                self.config["saved_region"]="Region 1";self.write_config()
                self.encoder._validate_contract(self.render,self.package)

    def test_builtin_vorticity_uses_object_identity_even_with_null_journal_symbol(self):
        self.fixture("vorticity-x")
        self.encoder._validate_contract(self.render,self.package)
        for key,value in (("component_object_matches",False),("component_index",1),("component_root_class","star.common.PrimitiveFieldFunction"),("component_root","Velocity")):
            previous=self.config[key];self.config[key]=value;self.write_config()
            with self.assertRaisesRegex(ValueError,"vorticity component/frame"):self.encoder._validate_contract(self.render,self.package)
            self.config[key]=previous

    def test_preview_and_missing_post_guard_cannot_encode(self):
        self.fixture("pressure-y")
        (self.render/"preview-complete").write_text("5 synthetic frames")
        with self.assertRaisesRegex(ValueError,"Preview"):self.encoder._validate_contract(self.render,self.package)
        (self.render/"preview-complete").unlink();(self.render/"job-complete").unlink()
        with self.assertRaises(FileNotFoundError):self.encoder._validate_contract(self.render,self.package)

    def test_render_without_confirmed_smooth_filled_contours_cannot_encode(self):
        # #167: the exporter records STAR's effective style once the first frame confirms it.
        self.fixture("pressure-x")
        self.encoder._validate_contract(self.render,self.package)
        path=self.render/"effective-fill.json";record=json.loads(path.read_text())
        for key,value in (("effective_fill","CELL_FILLED"),("effective_fill","UNKNOWN"),("effective_fill_checked","never"),("effective_fill_checked","after_init"),("render_config_sha256","0"*64)):
            write_json(path,dict(record,**{key:value}))
            with self.assertRaisesRegex(ValueError,"Effective Smooth Filled"):self.encoder._validate_contract(self.render,self.package)
        path.unlink()
        with self.assertRaisesRegex(ValueError,"Missing effective Smooth Filled"):self.encoder._validate_contract(self.render,self.package)

    def encode_with_synthetic_tools(self,sweep,environment,fixture=True):
        if fixture:self.fixture(sweep)
        with patch.object(self.encoder,"_validate_frames",return_value=[]),patch.object(self.encoder,"_encode_variant",side_effect=[{"synthetic":1},{"synthetic":2}]),patch.object(self.encoder.shutil,"which",return_value="synthetic"),patch.dict(os.environ,environment):
            return self.encoder.encode(self.render,package=self.package)

    def test_encoded_directory_names_the_job_that_wrote_it(self):
        # #243: a directory is bound through what its own encode wrote, not through whichever receipt completed.
        for sweep in ("velocity-x","pressure-x"):
            output=self.encode_with_synthetic_tools(sweep,dict(SLURM_JOB_ID="4242"))
            self.assertEqual(json.loads((output/"manifest.json").read_text())["encode_job"],"4242")
            self.assertTrue((output/"encode-complete").is_file())

    def test_encode_outside_a_scheduler_job_is_never_marked_complete(self):
        for value in ("","not-a-job","0"):
            with self.assertRaisesRegex(ValueError,"Slurm job"):
                self.encode_with_synthetic_tools("velocity-x",dict(SLURM_JOB_ID=value))
            output=sorted(self.render.glob("encoded-*"))[-1]
            self.assertTrue((output/"encode-failed.json").is_file())
            self.assertFalse((output/"encode-complete").exists())
            self.setUp()

    def test_coordinate_and_quantity_metadata_tampering_rejected(self):
        self.fixture("vorticity-x")
        path=self.render/"frame-metadata.csv";path.write_text(path.read_text().replace("0,2.000000000","0,9.000000000"))
        with self.assertRaisesRegex(ValueError,"coordinate"):self.encoder._validate_contract(self.render,self.package)
        self.fixture("vorticity-x");(self.render/"quantity-metadata.txt").write_text("tampered")
        with self.assertRaisesRegex(ValueError,"inspection hash"):self.encoder._validate_contract(self.render,self.package)

    def test_stale_config_hash_target_and_frame_source_are_rejected(self):
        self.fixture("pressure-x")
        config_path=self.render/"render-config.json"
        config_path.write_text(config_path.read_text()+" ")
        with self.assertRaisesRegex(ValueError,"configuration hash mismatch"):
            self.encoder._validate_contract(self.render,self.package)
        self.fixture("pressure-x")
        self.config["sweep_id"]="pressure-y";self.write_config()
        with self.assertRaisesRegex(ValueError,"Unknown axis/quantity"):
            self.encoder._validate_contract(self.render,self.package)
        self.fixture("pressure-x")
        coordinates=self.render/"frame-metadata.csv"
        coordinates.write_text(coordinates.read_text().replace(self.SOURCE["job_id"],"999"))
        with self.assertRaisesRegex(ValueError,"frame metadata"):
            self.encoder._validate_contract(self.render,self.package)

    def test_failed_second_variant_never_marks_encoding_complete(self):
        self.fixture("pressure-z")
        with patch.object(self.encoder,"_validate_frames",return_value=[]),patch.object(self.encoder,"_encode_variant",side_effect=[{"synthetic":True},RuntimeError("second variant")]),patch.object(self.encoder.shutil,"which",return_value="synthetic"):
            with self.assertRaisesRegex(RuntimeError,"second variant"):self.encoder.encode(self.render,package=self.package)
        output=next(self.render.glob("encoded-*"));self.assertTrue((output/"encode-failed.json").is_file());self.assertFalse((output/"encode-complete").exists())



class FineContractTests(ContractTests):
    SOURCE = dict(job_id="82000456", path="/scratch/cfdreader/aero/fine/results/82000456/result.sim",
                  sha256="f"*64, bytes=98765432101, iteration=1000, cells=254574767)


if __name__ == "__main__":
    unittest.main()
