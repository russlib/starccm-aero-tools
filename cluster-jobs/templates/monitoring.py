"""Bounded, credential-free telemetry for future STAR batch runs."""
import csv
from datetime import datetime, timezone
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import time

RESIDUALS = {'Continuity', 'X-momentum', 'Y-momentum', 'Z-momentum',
             'Energy', 'Tke', 'Tdr', 'Sdr', 'Omega', 'Epsilon'}
CHECKPOINT = re.compile(r'FIR_SAVE_(START|COMPLETE): (checkpoint-[01]\.sim|result\.sim|meshed\.sim)$')
NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][+-]?\d+)?'
# Exact saved identities, never aliases or inferred report definitions. Current
# UC27 definitions: cluster-jobs/templates/README.md. The lower-case
# undertray spelling is separately observed in some saved files.
REPORT_DEFINITIONS = {
    'Full_Car_Downforce': dict(unit='N', quantity='force'),
    'Total_Car_Drag': dict(unit='N', quantity='force'),
    'Full_Car_Cl': dict(unit='1', quantity='coefficient'),
    'Full_Car_Cd': dict(unit='1', quantity='coefficient'),
    'Downforce_Front_Wing': dict(unit='N', quantity='force'),
    'Downforce_Rear_Wing': dict(unit='N', quantity='force'),
    'Downforce_Undertray': dict(unit='N', quantity='force'),
    'Downforce_undertray': dict(unit='N', quantity='force'),
}
CORE_REPORTS = frozenset(('Full_Car_Downforce', 'Total_Car_Drag', 'Full_Car_Cl', 'Full_Car_Cd'))
REGION_PREFIX = 'Aero_Region_Downforce__'
CAR_BOUNDARIES = frozenset(('Bodywork', 'Chassis', 'Flow Conditioning', 'Front Tires', 'Front Wing',
    'Nose Cone', 'Percy', 'Rear Tires', 'Rear Wing', 'Rear Wing Mounting', 'Undertray',
    'UC22 Powertrain', 'UC26 Suspention'))
# Listed names are matched exactly, so underscores and hyphens work. The general form keeps unlisted names recognised and ignored.
REGION_NAME = (REGION_PREFIX + '(?:' + '|'.join(map(re.escape, sorted(CAR_BOUNDARIES, key=len, reverse=True)))
               + r'|[A-Za-z][A-Za-z0-9]*(?: [A-Za-z0-9]+)*)')
CLA_NAME = 'Whole-car ClA (2 × half-domain Cl × reference area)'
CLA_FULL_NAME = 'Whole-car ClA (full-domain Cl × reference area)'
# Undetermined domain: the simulated domain's own Cl x area, never called whole-car. Its exact label is also the
# site's fallback evidence when an older collector drops the domain record.
CLA_DOMAIN_NAME = 'Simulated-domain ClA (Cl × reference area; domain undetermined)'
CL_AREA = re.compile(r'FIR_CL_REFERENCE_AREA_M2: (' + NUMBER + r')$')
# Half car or full domain, decided on the desktop by the launcher's inspection of the saved sim before submission
# (InspectSetup.java, a pinned copy of the engineering extraction's DomainKind rule) and carried in plan.json as
# simulated_domain. Nothing is queried on Fir. Only these fixed reasons are accepted.
DOMAIN_REASON = re.compile(r'all full-domain conditions hold|car or fluid y bounds unreadable'
                           r'|[1-9][0-9]{0,5} symmetry boundary\(ies\) (?:on y=0|of unknown extent)'
                           r'|car does not reach 0\.1 m to each side of y=0'
                           r'|fluid does not extend beyond the car on both sides in y'
                           r'|domain detection failed \([A-Za-z][A-Za-z0-9]{0,79}\)')
HALF_EVIDENCE = re.compile(r'[1-9][0-9]{0,5} symmetry boundary\(ies\) on y=0')
DOMAIN_NOTES = {
    2: 'Report values retain the saved simulation-domain selection and sign; '
       'no symmetry multiplier applied. Half-domain forces remain half-domain.',
    1: 'Report values retain the saved simulation-domain selection and sign; '
       'full domain (no symmetry plane): forces are whole-car values, nothing scaled.',
    None: 'Report values retain the saved simulation-domain selection and sign; '
          'no symmetry multiplier applied. Half car or full domain is undetermined.',
}
DOMAIN_UNDETERMINED = 'Whole-car ClA unavailable: half car or full domain is undetermined ('
# The live whole-car ClA source when the desktop inspection found it (plan.json cla_report): the saved "Full Car CLA"
# force coefficient report, sampled on Fir as STAR computes it with the reference area the team set (0.5 m^2 for a half
# car against a y=0 symmetry plane, 1 m^2 for a full domain), so its value is the whole-car ClA. No factor is applied.
# The geometry decision only warns. Same rule and wording as cluster-jobs/lib/cla-report.mjs. Without the report the
# trend falls back to the Full_Car_Cl derivation above, labelled as a fallback; a plan without the field is unchanged.
CLA_REPORT_NAME = re.compile(r'full[ _]{1,3}car[ _]{1,3}cla', re.IGNORECASE)
CLA_REPORT_AREA = re.compile(r'FIR_CLA_REFERENCE_AREA_M2: (' + NUMBER + r')$')
CLA_REPORT_SAMPLE = re.compile(r'FIR_CLA_REPORT: iteration=(\d+) value=(' + NUMBER + r')$')
CLA_REPORT_UNAVAILABLE = re.compile(r'FIR_CLA_REPORT_UNAVAILABLE: (lookup-failed|missing|ambiguous|wrong-type|wrong-direction|direction-unreadable'
                                    r'|evaluation-failed|non-finite)$')
# A plan without an inspected record ({status: 'discover'}): Fir names the report it found by the same rule.
CLA_REPORT_FOUND = re.compile(r'FIR_CLA_REPORT_NAME: (full[ _]{1,3}car[ _]{1,3}cla)$', re.IGNORECASE)
CLA_PARTS_DIFFER = 'FIR_CLA_PARTS_DIFFER'
CLA_PARTS_WARNING = 'The Full Car CLA report does not cover the same parts as Full_Car_Cl. The value is shown as the report gives it.'
CLA_FALLBACK = {
    'missing': 'no Full Car CLA report in this file',
    'ambiguous': 'more than one Full Car CLA report in this file',
    'wrong-type': 'the Full Car CLA report is not a force coefficient report',
    'wrong-direction': 'the Full Car CLA report was found but its direction is not downforce (laboratory -z), so it was not used',
    'direction-unreadable': 'the Full Car CLA report was found but its direction could not be read, so it was not used',
    'unreadable': 'the Full Car CLA reference area could not be read',
    'unavailable-on-fir': 'the Full Car CLA report could not be read on Fir',
    'sample-failed': 'the Full Car CLA report sample failed on Fir, so the rest of the run uses the fallback',
}
CLA_AREA_TOLERANCE = 1e-6


def cla_report_record(record):
    """plan.json cla_report -> dict(status='found', name, reference_area_m2[, parts]), dict(status='discover') (Fir finds
    the report itself) or dict(status=<fallback>); None when absent. Anything malformed is 'unreadable' (a fallback),
    never a guessed report."""
    if record is None:
        return None
    if not isinstance(record, dict):
        return dict(status='unreadable')
    status = record.get('status')
    if status == 'discover':
        return dict(status='discover')
    if status == 'found':
        name, area = record.get('name'), record.get('reference_area_m2')
        if (isinstance(name, str) and CLA_REPORT_NAME.fullmatch(name) and type(area) in (int, float)
                and math.isfinite(area) and 0 < area <= 1e6):
            return dict(status='found', name=name, reference_area_m2=float(area),
                        **({'parts': record['parts']} if record.get('parts') in ('same', 'differ') else {}))
        return dict(status='unreadable')
    return (dict(status=status) if status in ('missing', 'ambiguous', 'wrong-type', 'wrong-direction', 'direction-unreadable', 'unreadable')
            else dict(status='unreadable'))


def area_text(area):
    return format(area, '.12g')


def cla_series_name(area):
    return 'Whole-car ClA (Full Car CLA report, reference area ' + area_text(area) + ' m^2)'


def cla_expected_area(domain, raw_domain):
    """the team's convention against the inspected geometry: 0.5 for a proven half car, 1 for a proven full domain or no
    symmetry boundary at all (a completed read's count), None (not checked) otherwise."""
    if domain['kind'] == 'half':
        return 'half', .5
    count = raw_domain.get('symmetry_boundaries') if isinstance(raw_domain, dict) else None
    if domain['kind'] == 'full' or (type(count) is int and count == 0):
        return 'full', 1
    return 'undetermined', None


def cla_mismatch_message(area, basis):
    return ('Full Car CLA reference area is ' + area_text(area) + ' m², but the setup has ' +
            ('a symmetry plane on y=0 (half car: 0.5 m² expected)' if basis == 'half'
             else 'no symmetry plane (full domain: 1 m² expected)') + '. The value is shown as the report gives it.')


def cla_fallback_message(reason):
    return 'Whole-car ClA fallback (' + CLA_FALLBACK[reason] + '): trend derived from Full_Car_Cl × reference area × domain factor.'


def domain_record(record):
    """plan.json simulated_domain {kind, reason[, detail]} -> dict(kind, reason, whole_car_factor). The factor is 2
    only for a symmetry boundary on y=0 (positive half-car evidence), 1 only for a full domain, otherwise None
    (undetermined). The kind must agree with the reason; the inspection's detail stays in plan.json."""
    if record is None:
        return dict(kind='undetermined', reason='domain not recorded', whole_car_factor=None)
    kind = record.get('kind') if isinstance(record, dict) else None
    reason = record.get('reason') if isinstance(record, dict) else None
    if kind not in ('half', 'full', 'undetermined') or not isinstance(reason, str) or not DOMAIN_REASON.fullmatch(reason):
        return dict(kind='undetermined', reason='domain record unreadable', whole_car_factor=None)
    if reason == 'all full-domain conditions hold':
        return (dict(kind='full', reason=reason, whole_car_factor=1) if kind == 'full'
                else dict(kind='undetermined', reason='domain record unreadable', whole_car_factor=None))
    if HALF_EVIDENCE.fullmatch(reason):
        return (dict(kind='half', reason=reason, whole_car_factor=2) if kind == 'half'
                else dict(kind='undetermined', reason='domain record unreadable', whole_car_factor=None))
    if kind == 'full':
        return dict(kind='undetermined', reason='domain record unreadable', whole_car_factor=None)
    return dict(kind='undetermined', reason=reason, whole_car_factor=None)


def region_report(name):
    return (isinstance(name, str) and len(name) <= 80 and re.fullmatch(REGION_NAME, name) is not None
            and name[len(REGION_PREFIX):] in CAR_BOUNDARIES)


REPORT = re.compile(r'FIR_REPORT: iteration=(\d+) name=(' +
    '|'.join(map(re.escape, REPORT_DEFINITIONS)) + '|' + REGION_NAME + r') value=(' + NUMBER + r')$')
REPORT_UNAVAILABLE = re.compile(r'FIR_REPORT_UNAVAILABLE: (' +
    '|'.join(re.escape(name) for name in REPORT_DEFINITIONS if name not in CORE_REPORTS) +
    '|' + REGION_NAME + r') (lookup-failed|evaluation-failed|non-finite|name-collision|boundary-missing|creation-failed)$')
REGION_UNAVAILABLE = re.compile(r'FIR_REGION_REPORTS_UNAVAILABLE: ([1-9][0-9]? (?:lookup-failed|evaluation-failed|non-finite|name-collision|boundary-missing|creation-failed|region-count)(?:, [1-9][0-9]? (?:lookup-failed|evaluation-failed|non-finite|name-collision|boundary-missing|creation-failed|region-count))*)$')
REGION_WARNING = 'Report sample unavailable: region reports ('
TIMING = re.compile(r'FIR_SOLVE_CHUNK: from=(\d+) to=(\d+) seconds=(' + NUMBER + r')$')

def iteration_header(line):
    """Normalize observed STAR labels, retaining every column and its position."""
    line = re.sub(r'\bIteration\s+Time\s+\(s\)', 'Iteration_Time_s', line)
    line = re.sub(r'\b([A-Za-z_][A-Za-z0-9_]*)\s+\(N\)', r'\1', line)
    # A named monitor is a separate label, not an inferred force report.
    line = re.sub(r'\b([A-Za-z_][A-Za-z0-9_]*)\s+Monitor\b', r'\1_Monitor', line)
    columns = line.split()
    if (not columns or columns[0] != 'Iteration' or len(columns) != len(set(columns))
            or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', column) for column in columns)):
        return None
    return columns

def utc(timestamp=None):
    return datetime.fromtimestamp(time.time() if timestamp is None else timestamp,
                                  timezone.utc).isoformat()

def force_columns(raw):
    """Explicit mappings only; never infer force units or sign from names."""
    rows = json.loads(raw or '[]')
    if not isinstance(rows, list) or len(rows) > 6:
        raise ValueError('Force mapping must be a list of at most six columns')
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'column', 'name', 'unit'}:
            raise ValueError('Force mapping requires column, name and unit')
        if any(not isinstance(row[k], str) or not re.fullmatch(r'[A-Za-z0-9_(). /+^-]{1,64}', row[k])
               for k in row):
            raise ValueError('Invalid force mapping label')
    if len({r['column'] for r in rows}) != len(rows) or len({r['name'] for r in rows}) != len(rows):
        raise ValueError('Force columns and names must be unique')
    return rows

class Collector:
    def __init__(self, results, job_id, wall_seconds=None, forces=None):
        self.results = Path(results)
        self.directory = self.results / 'monitoring'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.start = time.monotonic()
        self.header = None
        self.solve_iterations = 0
        self.solve_seconds = 0.0
        self.last_timed_iteration = 0
        self.forces = {r['column']: r for r in (forces or [])}
        self.series = {}
        self.retention = {}
        self.completed = False
        self.unavailable_reports = set()
        self.cl_reference_area = None
        self.cl_area_seen = False
        self.domain = domain_record(None)
        self.domain_note = None
        # None: the plan has no Full Car CLA record (older plans), so the derived trend is unchanged.
        self.cla = None
        self.csv_signature = None
        self.status = dict(schema_version=1, job_id=str(job_id), updated_at=utc(),
                           started_at=utc(), last_solver_update_at=None, iteration=None, elapsed_seconds=0,
                           wall_seconds=wall_seconds, state='running', series=[],
                           checkpoint=None, snapshots=[], errors=[], warnings=[], domain=dict(self.domain))

    def warn(self, message):
        if message not in self.status['warnings']:
            self.status['warnings'].append(message)

    def error(self, message):
        if message not in self.status['errors']:
            self.status['errors'].append(message)

    def row(self, header, values, history=False):
        if not header or len(header) != len(values) or header[0] != 'Iteration':
            return
        try:
            iteration = int(values[0])
            numeric = [float(v.replace('D', 'E').replace('d', 'e')) for v in values[1:]]
        except (ValueError, AttributeError):
            return
        if iteration < 0 or any(not math.isfinite(v) for v in numeric):
            return
        if not history and self.status['iteration'] is not None and iteration < self.status['iteration']:
            self.warn('Iteration counter reset; lower iteration samples omitted.')
            return
        self.status['iteration'] = max(iteration, self.status['iteration'] or 0)
        for column, value in zip(header[1:], numeric):
            if column in self.forces:
                name, kind, unit = self.forces[column]['name'], 'force', self.forces[column]['unit']
            elif column in RESIDUALS:
                name, kind, unit = column, 'residual', ''
            else:
                continue
            key = (kind, name)
            if key not in self.series:
                if len(self.series) >= 32:
                    continue
                self.series[key] = dict(name=name, kind=kind, unit=unit, points=[])
                definition = REPORT_DEFINITIONS.get(column)
                if definition and name == column and unit == definition['unit']:
                    self.note_domain()
            points = self.series[key]['points']
            if points and points[-1][0] > iteration:
                continue
            if points and points[-1][0] == iteration:
                if points[-1][1] == value:
                    continue
                points[-1] = [iteration, value]
            else:
                points.append([iteration, value])
                # Thin by sample ordinal, so sparse report intervals work too.
                # Keep the first sample and the latest 20 at full resolution.
                state = self.retention.setdefault(key, dict(count=0, stride=1, indices=[]))
                state['indices'].append(state['count'])
                state['count'] += 1
                if len(points) > 20 and state['indices'][-21] % state['stride']:
                    del points[-21]
                    del state['indices'][-21]
                if len(points) > 500:
                    state['stride'] *= 2
                    keep = [i for i, ordinal in enumerate(state['indices'])
                            if ordinal % state['stride'] == 0 or i >= len(points) - 20]
                    points[:] = [points[i] for i in keep]
                    state['indices'] = [state['indices'][i] for i in keep]
            self.status['last_solver_update_at'] = utc()

    def factor(self):
        return self.domain['whole_car_factor']

    def set_domain(self, record):
        """The launcher's decision from plan.json; set by run_job before the solver starts."""
        self.domain = domain_record(record)
        self.status['domain'] = dict(self.domain)
        if self.domain_note is not None:
            self.note_domain()

    def set_cla_report(self, record, raw_domain=None):
        """The launcher's Full Car CLA record from plan.json, set by run_job after set_domain and before the solver
        starts. A found report waits for Fir to confirm it (FIR_CLA_REFERENCE_AREA_M2); anything else is the fallback."""
        record = cla_report_record(record)
        if record is None:
            self.cla = None
            return
        if record['status'] not in ('found', 'discover'):
            self.cla_fallback(record['status'])
            return
        basis, expected = cla_expected_area(self.domain, raw_domain)
        # Discovery: no name or area from before submit; Fir names the report (FIR_CLA_REPORT_NAME) before its area.
        self.cla = dict(state='pending', name=record.get('name'), inspected_area=record.get('reference_area_m2'),
                        basis=basis, expected=expected)
        if record.get('parts') == 'differ':
            self.warn(CLA_PARTS_WARNING)

    def cla_fallback(self, reason):
        self.cla = dict(state='fallback', reason=reason)
        self.status['cla_report'] = dict(source='fallback', reason=reason)
        self.warn(cla_fallback_message(reason))

    def cla_confirmed(self, area):
        """Fir read the named report's reference area: its samples become the whole-car ClA series, labelled with it."""
        cla = self.cla
        expected = cla['expected']
        check = ('unchecked' if expected is None else
                 'match' if abs(area - expected) <= CLA_AREA_TOLERANCE * expected else 'mismatch')
        cla.update(state='report', area=area, label=cla_series_name(area))
        self.status['cla_report'] = dict(source='report', name=cla['name'], reference_area_m2=area,
                                         expected_area_m2=expected, check=check)
        if check == 'mismatch':
            self.warn(cla_mismatch_message(area, cla['basis']))
        if cla['inspected_area'] is not None and abs(area - cla['inspected_area']) > CLA_AREA_TOLERANCE * cla['inspected_area']:
            self.warn('Full Car CLA reference area on Fir is ' + area_text(area) + ' m², not the ' +
                      area_text(cla['inspected_area']) + ' m² read before submit; the label uses the value on Fir.')

    def note_domain(self):
        """One note on what the saved report values cover; replaced in place if the domain arrives later."""
        message = DOMAIN_NOTES[self.factor()]
        if self.domain_note in self.status['warnings']:
            self.status['warnings'][self.status['warnings'].index(self.domain_note)] = message
        else:
            self.warn(message)
        self.domain_note = message

    def consume(self, line):
        line = line.strip()
        if line.startswith('FIR_CLA_'):
            # Only a run whose plan named a Full Car CLA report uses these markers; no marker text enters telemetry.
            cla = self.cla
            if cla is None or cla['state'] == 'fallback':
                return
            area, sample, unavailable = (CLA_REPORT_AREA.fullmatch(line), CLA_REPORT_SAMPLE.fullmatch(line),
                                         CLA_REPORT_UNAVAILABLE.fullmatch(line))
            if line == CLA_PARTS_DIFFER:
                # Warning only: Fir read both part selections and they differ.
                self.warn(CLA_PARTS_WARNING)
            elif cla['state'] == 'pending':
                found = CLA_REPORT_FOUND.fullmatch(line)
                value = float(area[1].replace('D', 'E').replace('d', 'e')) if area else math.nan
                if found:
                    cla['name'] = cla['name'] or found[1]
                elif area and math.isfinite(value) and 0 < value <= 1e6 and cla['name'] is not None:
                    self.cla_confirmed(value)
                elif unavailable and unavailable[1] in ('missing', 'ambiguous', 'wrong-type', 'wrong-direction', 'direction-unreadable'):
                    # Fir's own finding (discovery), or a report whose saved force direction is not laboratory -z.
                    self.cla_fallback(unavailable[1])
                elif area or unavailable:
                    self.cla_fallback('unavailable-on-fir')
            elif sample:
                self.forces[cla['label']] = dict(name=cla['label'], unit='m^2')
                self.row(['Iteration', cla['label']], list(sample.groups()))
            elif unavailable and unavailable[1] in ('evaluation-failed', 'non-finite'):
                # Fir prints this before the same iteration's Full_Car_Cl sample, so from this iteration on the trend is
                # the labelled fallback series (never mixed into the report's series) and the record says so.
                self.warn('Report sample unavailable: Full Car CLA report (' + unavailable[1] + ').')
                self.cla_fallback('sample-failed')
            return
        if line.startswith('FIR_CL_REFERENCE_AREA_'):
            if not self.cl_area_seen:
                self.cl_area_seen = True
                marker = CL_AREA.fullmatch(line)
                if marker:
                    area = float(marker[1].replace('D', 'E').replace('d', 'e'))
                    if math.isfinite(area) and area > 0:
                        self.cl_reference_area = area
            return
        if line.startswith('FIR_REGION_REPORTS_UNAVAILABLE:'):
            unavailable = REGION_UNAVAILABLE.fullmatch(line)
            if unavailable and sum(int(item.split()[0]) for item in unavailable[1].split(', ')) <= len(CAR_BOUNDARIES):
                message = REGION_WARNING + unavailable[1] + ').'
                for index, warning in enumerate(self.status['warnings']):
                    if warning.startswith(REGION_WARNING):
                        self.status['warnings'][index] = message
                        break
                else:
                    self.warn(message)
            return
        if line.startswith('FIR_REPORT_UNAVAILABLE:'):
            unavailable = REPORT_UNAVAILABLE.fullmatch(line)
            if unavailable:
                name, reason = unavailable.groups()
                if (name in self.forces or region_report(name)) and name not in self.unavailable_reports:
                    self.unavailable_reports.add(name)
                    self.warn('Report sample unavailable: ' + name + ' (' + reason + ').')
            # No arbitrary marker text enters telemetry or solver error detection.
            return
        sample = REPORT.fullmatch(line)
        if sample:
            iteration, name, value = sample.groups()
            if name.startswith(REGION_PREFIX):
                if not region_report(name):
                    return
                self.forces[name] = dict(name=name, unit='N')
            self.row(['Iteration', name], [iteration, value])
            if name == 'Full_Car_Cl':
                factor = self.factor()
                if self.cla is not None and self.cla['state'] == 'pending':
                    # Fir never confirmed the named report before the first sample: today's trend, labelled.
                    self.cla_fallback('unavailable-on-fir')
                if self.cla is not None and self.cla['state'] == 'report':
                    # The Full Car CLA report is the whole-car ClA; nothing is derived from Full_Car_Cl.
                    return
                if self.cl_reference_area is None:
                    self.warn('Whole-car ClA unavailable: Full_Car_Cl reference area was not supplied by this run.')
                else:
                    if factor is None:
                        self.warn(DOMAIN_UNDETERMINED + self.domain['reason'] + ').')
                    # Half car: 2 x the simulated half. Full domain: the saved value already covers the whole car.
                    # Undetermined: the simulated domain's own value, labelled as such and never scaled.
                    label = CLA_NAME if factor == 2 else CLA_FULL_NAME if factor == 1 else CLA_DOMAIN_NAME
                    derived = (factor or 1) * float(value.replace('D', 'E').replace('d', 'e')) * self.cl_reference_area
                    self.forces[label] = dict(name=label, unit='m^2')
                    self.row(['Iteration', label], [iteration, str(derived)])
            return
        timing = TIMING.fullmatch(line)
        if timing:
            before, after, seconds = timing.groups()
            before, after, seconds = int(before), int(after), float(seconds.replace('D', 'E').replace('d', 'e'))
            if after > before and before >= self.last_timed_iteration and math.isfinite(seconds) and seconds >= 0:
                self.solve_iterations += after - before
                self.solve_seconds += seconds
                self.last_timed_iteration = after
                self.status['solve_timing'] = dict(iterations=self.solve_iterations,
                    seconds=self.solve_seconds, seconds_per_iteration=self.solve_seconds / self.solve_iterations,
                    last_iteration_seconds=seconds / (after - before),
                    excludes_checkpoint_io=True)
            return
        if line.startswith('FIR_REPORT_FAILED: '):
            name = line[len('FIR_REPORT_FAILED: '):]
            if name in self.forces:
                self.warn('Report sample unavailable: ' + self.forces[name]['name'] + '.')
            return
        marker = CHECKPOINT.fullmatch(line)
        if marker:
            action, name = marker.groups()
            if action == 'START':
                if self.status['checkpoint'] and self.status['checkpoint']['name'] == name:
                    self.status['checkpoint'] = None
            else:
                path = self.results / name
                try:
                    info = path.stat(follow_symlinks=False)
                except FileNotFoundError:   # replaced or removed since STAR reported it
                    info = None
                if info is not None and stat.S_ISREG(info.st_mode) and info.st_size:
                    self.status['checkpoint'] = dict(name=name, size_bytes=info.st_size,
                                                      modified_at=utc(info.st_mtime), complete=True)
            return
        if line == 'FIR_MACRO_COMPLETED: result.sim saved':
            self.completed = True
        elif line in ('FIR_SCENE_FAILED: pressure', 'FIR_SCENE_FAILED: velocity'):
            self.warn('Scene export unavailable: ' + line.rsplit(' ', 1)[1] + '.')
        elif line in ('FIR_SCENE_COMPLETE: pressure.png', 'FIR_SCENE_COMPLETE: velocity.png'):
            name = line.rsplit(' ', 1)[1]
            path = self.directory / name
            if path.is_file() and not path.is_symlink():
                self.status['snapshots'] = [s for s in self.status['snapshots'] if s['name'] != name]
                self.status['snapshots'].append(dict(name=name, updated_at=utc(path.stat().st_mtime)))
        # No free-form log messages, filenames, license text or credentials retained.
        lower = line.lower()
        if 'floating point exception' in lower or 'floating-point exception' in lower:
            self.error('Solver reported a floating-point exception.')
        if 'outofmemoryerror' in lower or 'out of memory' in lower:
            self.error('Solver reported insufficient memory.')
        if 'license checkout failed' in lower or 'license server does not support' in lower:
            self.error('Solver reported a license checkout failure.')
        columns = line.split()
        if columns and columns[0] == 'Iteration':
            self.header = iteration_header(line)
        elif columns and re.fullmatch(r'\d+', columns[0]):
            if all(re.fullmatch(NUMBER, value) for value in columns[1:]):
                # Exact width required: never truncate a row or guess residual positions.
                self.row(self.header, columns)
        # Keep a known header through report/checkpoint and other solver messages.

    def read_csv(self):
        """Optional externally exported CSV. Fixed path and 2 MiB cap."""
        path = self.directory / 'monitors.csv'
        if not path.is_file() or path.is_symlink():
            return
        info = path.stat()
        if info.st_size > 2 * 1024 * 1024:
            self.warn('Monitor CSV exceeds 2 MiB; use a rolling export.')
            return
        signature = (info.st_mtime_ns, info.st_size)
        if signature == self.csv_signature:
            return
        self.csv_signature = signature
        try:
            raw = path.read_text(encoding='utf-8')
            raw = raw[:raw.rfind('\n') + 1]
            rows = csv.reader(io.StringIO(raw))
            header = next(rows, None)
            if header and len(header) == len(set(header)):
                for row in rows:
                    self.row(header, row, history=True)
        except (OSError, UnicodeError, csv.Error):
            self.warn('Monitor CSV could not be read.')

    def write(self):
        self.read_csv()
        self.status['updated_at'] = utc()
        self.status['elapsed_seconds'] = round(time.monotonic() - self.start, 1)
        self.status['series'] = list(self.series.values())
        transient = []
        if not any(s['kind'] == 'residual' for s in self.series.values()):
            transient.append('Residual data unavailable; no supported iteration table received.')
        if not any(s['kind'] == 'force' for s in self.series.values()):
            transient.append('Force data unavailable; configure explicit monitor columns and units.')
        payload = dict(self.status, warnings=self.status['warnings'] + transient)
        temporary = self.directory / 'status.json.tmp'
        temporary.write_text(json.dumps(payload, allow_nan=False, separators=(',', ':')), encoding='utf-8')
        os.replace(temporary, self.directory / 'status.json')

    def finish(self, code):
        checkpoint = self.status['checkpoint']
        success = code == 0 and self.completed and checkpoint and checkpoint['name'] == 'result.sim'
        self.status['state'] = 'finished' if success else 'failed'
        if not success:
            self.error('Solver process failed or a complete final save was not confirmed.')
        self.publish()
        return 0 if success else (code or 1)

    def publish(self):
        # A monitoring filesystem failure must not abort an otherwise valid solve.
        # The last successfully written heartbeat will age out in the dashboard.
        try:
            self.write()
            return True
        except OSError:
            self.warn('Monitoring file could not be written; dashboard data may be stale.')
            return False
