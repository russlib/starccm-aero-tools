"""Exercise the exact Java image/config acceptance helper without STAR or Fir."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

import builder
from test_builder import SOURCE


def png(path, varying=True, width=3840, height=2160, rects=None):
    """Write an RGB PNG. ``rects`` paints (x0, x1, y0, y1, colour-or-gradient)
    in STAR frame fractions (y up) over a white background."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    if rects is None:
        rects = [(0, .5, 0, 1, (30, 30, 30)), (.5, 1, 0, 1, (220, 220, 220))] if varying else []
    rows = []
    for y in range(height):
        row = bytearray(b'\xff' * (width * 3))
        up = 1 - (y + .5) / height
        for x0, x1, y0, y1, colour in rects:
            if y0 <= up < y1:
                a, b = int(x0 * width), min(width, int(x1 * width))
                if callable(colour):
                    row[a*3:b*3] = b''.join(bytes(colour((x + .5) / width, up)) for x in range(a, b))
                else:
                    row[a*3:b*3] = bytes(colour) * (b - a)
        rows.append(b'\0' + bytes(row))
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) +
                     chunk(b'IDAT', zlib.compress(b''.join(rows))) + chunk(b'IEND', b''))


def legend(x):
    """Vertical colour bar, dark tick labels and title like the STAR legend at ``x``."""
    bar = lambda u, v: (int(255 * (v - .24) / .62), 40, int(255 * (1 - (v - .24) / .62)))
    labels = [(x + .03, x + .07, .24 + k * .155, .24 + k * .155 + .012, (30, 38, 46)) for k in range(5)]
    return [(x, x + .025, .24, .86, bar), (x, x + .19, .875, .89, (30, 38, 46))] + labels


# STAR's lower-left axis triad (r4 stills: x .047-.110, y .097-.211).
TRIAD = [(.047, .110, .097, .211, (40, 40, 40))]


def stills_legend(y, title_chars):
    # #209 geometry: bar at STILLS_LEGEND_X=.87, width .025, height .30; title centred
    # on the bar's right edge at <=.0052 frame width per character, ~.04 above the bar.
    half = title_chars * .0052 / 2
    bar = lambda u, v: (int(255 * (v - y) / .30), 40, int(255 * (1 - (v - y) / .30)))
    labels = [(.90, .924, y + k * .07, y + k * .07 + .012, (30, 38, 46)) for k in range(5)]
    return [(.87, .895, y, y + .30, bar), (.895 - half, .895 + half, y + .32, y + .335, (30, 38, 46))] + labels


STILLS_LEGENDS = stills_legend(.56, len('Pressure (Pa)')) + stills_legend(.12, len('Velocity: Magnitude (m/s)'))
# streamline-stills-velocity: one velocity legend, centred at y .35-.65.
STILLS_VELOCITY_LEGEND = stills_legend(.35, len('Velocity: Magnitude (m/s)'))


def bottom_legend():
    """#216 horizontal legend: bar x .30-.70 at y .05-.075, labels below, title above, all under y .14."""
    bar = lambda u, v: (int(255 * (u - .30) / .40), 40, int(255 * (1 - (u - .30) / .40)))
    labels = [(.29 + k * .0667, .31 + k * .0667, .025, .043, (30, 38, 46)) for k in range(7)]
    return [(.30, .70, .05, .075, bar), (.42, .58, .085, .104, (30, 38, 46))] + labels


# The two-line bottom-left frame annotation (white background, dark text).
ANNOTATION = [(.02, .48, .03, .05, (30, 38, 46)), (.02, .40, .07, .09, (30, 38, 46))]


def field(x0, x1):
    """A smooth coloured plane section over part of the scene, like a real frame."""
    return [(x0, x1, .2, .9, lambda u, v: (int(255 * (u - x0) / (x1 - x0)), int(200 * (v - .2) / .7), 120))]


class AutomaticAcceptanceTests(unittest.TestCase):
    def test_all_auto_targets_use_bounded_envelope_and_manual_path_keeps_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for target in builder.TARGETS:
                folder = root / target
                plan = builder.prepare(SOURCE, target, folder, auto=True)
                self.assertTrue(plan['auto_accept'])
                job = (folder/'job.sh').read_text()
                limit = ('01:30:00' if target in builder.SWEEPS else '00:08:00' if target in builder.REAR_WING_STILLS else '00:20:00' if target in builder.BOTTOM_STILLS
                         else '00:15:00' if target in builder.CP_SWEEP else '00:10:00' if target in builder.RADIATOR_STILLS else '01:00:00')
                cpus, memory = ('64', '240') if target in builder.SWEEPS or target in builder.CP_SWEEP else ('32', '160')
                for expected in ('--cpus-per-task=' + cpus, '--mem=%sG' % memory, '--time=' + limit):
                    self.assertIn(expected, job)
            retry = builder.prepare(SOURCE, 'velocity-x', root/'retry', auto=True, auto_attempt=1)
            first = json.loads((root/'velocity-x/export-plan.json').read_text())
            self.assertNotEqual(hashlib.sha256(json.dumps(first, sort_keys=True).encode()).hexdigest(), hashlib.sha256(json.dumps(retry, sort_keys=True).encode()).hexdigest())
            manual = root/'manual'
            self.assertNotIn('auto_accept', builder.prepare(SOURCE, 'pressure-x', manual))
            java = (manual/'ExportResultSweep4K.java').read_text()
            self.assertIn('mode.equals("render")&&!autoAccept()', java)
            self.assertIn('AERO_APPROVED_CONFIG_SHA256', java)
            runner = (manual/'run_render.py').read_text()
            self.assertIn('time.monotonic() + FIRST_FRAME_SECONDS', runner)
            self.assertIn('FIRST_FRAME_SECONDS = 720', runner)

    def test_every_operator_retry_is_a_distinct_bounded_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plans = [builder.prepare(SOURCE, 'pressure-y', root/str(n), auto=True, auto_attempt=n) for n in (0, 1, 2, builder.MAX_AUTO_ATTEMPT)]
            self.assertEqual([p['automatic_attempt'] for p in plans], [0, 1, 2, builder.MAX_AUTO_ATTEMPT])
            digests = {hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest() for p in plans}
            self.assertEqual(len(digests), len(plans))
            for bad in (-1, builder.MAX_AUTO_ATTEMPT + 1, True, 2.0, '2', None):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'Automatic attempt'):
                    builder.prepare(SOURCE, 'pressure-y', root/('bad-' + repr(bad)), auto=True, auto_attempt=bad)
                self.assertFalse((root/('bad-' + repr(bad))).exists())

    def test_each_layout_passes_its_own_legend_position(self):
        java = (builder.TEMPLATES/'ExportResultSweep4K.java').read_text()
        self.assertIn('double legendX=axis==0?.64:.85;', java)
        self.assertIn('legend.setPositionCoordinate(new DoubleVector(new double[]{legendX,.24}))', java)
        self.assertIn('acceptImage(out.resolve("frames/frame-0000.png"),legendX)', java)
        # Stills (#209): two legends at STILLS_LEGEND_X; the exclusion starts at the
        # leftmost measured legend box, i.e. the centred velocity title. The velocity-only
        # variant has one legend (no pressure title) and excludes just that box's column.
        self.assertIn('legend.setPositionCoordinate(new DoubleVector(new double[]{STILLS_LEGEND_X,STILLS_PRESSURE_LEGEND_Y}))', java)
        self.assertIn('speedLegend.setPositionCoordinate(new DoubleVector(new double[]{STILLS_LEGEND_X,velocityLegendY}))', java)
        self.assertIn('double stillsLegendStart=stillsLegendStart(pressureTitle,velocityTitle);', java)
        start = java[java.index('  private static double stillsLegendStart('):java.index('  private static boolean overlaps(')]
        self.assertIn('double start=stillsLegendBox(stillsVelocityLegendY(pressureTitle),velocityTitle)[0];', start)
        self.assertIn('return pressureTitle==null?start:Math.min(start,stillsLegendBox(STILLS_PRESSURE_LEGEND_Y,pressureTitle)[0]);', start)
        self.assertIn('acceptImage(image,stillsLegendStart)', java)
        # Bottom stills (#216): the horizontal legend lies in the skipped bottom band; no column is excluded.
        self.assertIn('acceptImage(image,BOTTOM_GATE_LEGEND_X)', java)
        self.assertIn('BOTTOM_GATE_LEGEND_X=2;', java)
        # The radiator still: a vertical legend at the right, its column excluded as the streamline stills' is.
        self.assertIn('acceptImage(image,RADIATOR_LEGEND_X)', java)
        self.assertEqual(java.count('acceptImage('), 5)

    @unittest.skipUnless(shutil.which('java'), 'JDK required for native Java acceptance helper')
    def test_exact_native_helper_rejects_blank_wrong_size_and_changed_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            java = (builder.TEMPLATES/'ExportResultSweep4K.java').read_text()
            helpers = java[java.index('  private static boolean autoAccept()'):java.index('  // End automatic acceptance helpers')]
            # The exact stills legend geometry: constants and measured box from the template.
            legends = java[java.index('  private static final double STILLS_LEGEND_X='):java.index('  private static boolean overlaps(')]
            source = ('import java.nio.file.*;import java.security.*;import java.util.*;\n'
                'class CheckImage {static final int WIDTH=3840,HEIGHT=2160;\n'
                'static String sha(byte[] b)throws Exception{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));}\n' + helpers + legends +
                'public static void main(String[] args)throws Exception{double x=args[3].equals("stills")?'
                'stillsLegendStart("Pressure (Pa)","Velocity: Magnitude (m/s)"):args[3].equals("stills-velocity")?'
                'stillsLegendStart(null,"Velocity: Magnitude (m/s)"):Double.parseDouble(args[3]);'
                'System.out.println(x);acceptImage(Paths.get(args[0]),x);acceptedConfig(Paths.get(args[1]),args[2]);}}')
            script = root/'CheckImage.java'; script.write_text(source, encoding='utf8')
            config = root/'render-config.json'; config.write_bytes(b'{"source":"pinned"}')
            digest = hashlib.sha256(config.read_bytes()).hexdigest()
            images = {}
            def image(name, **kwargs):
                images[name] = root/(name + '.png'); png(images[name], **kwargs)
            image('good'); image('blank', varying=False); image('small', width=32, height=18)
            # Every target layout: X sweeps (legend .64); Y/Z sweeps and stills (legend .85).
            for x in (.64, .85):
                image(f'legend-{x}', rects=legend(x) + ANNOTATION + TRIAD)
                image(f'field-{x}', rects=field(.05, x - .05) + legend(x) + ANNOTATION + TRIAD)
            image('legend-stills', rects=STILLS_LEGENDS + TRIAD)
            image('field-stills', rects=field(.05, .80) + STILLS_LEGENDS + TRIAD)
            image('legend-stills-velocity', rects=STILLS_VELOCITY_LEGEND + TRIAD)
            # Grey car body (constant colour) with coloured lines, as the velocity-only variant renders.
            image('field-stills-velocity', rects=[(.10, .78, .30, .62, (199, 199, 199))] +
                  [(.05, .80, .66 + k * .02, .665 + k * .02, (33, 64, 200) if k % 2 else (214, 32, 32)) for k in range(12)] +
                  STILLS_VELOCITY_LEGEND + TRIAD)
            # Bottom still: the car from below fills the width; alone, the bottom-band legend and triad must fail.
            image('legend-bottom', rects=bottom_legend() + TRIAD)
            image('field-bottom', rects=[(.02, .98, .40, .83, lambda u, v: (int(255 * u), int(200 * (v - .4) / .43), 90))] + bottom_legend() + TRIAD)
            bottom_x = re.search(r'BOTTOM_GATE_LEGEND_X=([0-9.]+);', java).group(1)
            env = dict(os.environ, AERO_AUTO_ACCEPT='1')
            def check(name, legend_x=.85, fingerprint=digest):
                return subprocess.run(['java', str(script), str(images[name]), str(root), fingerprint, str(legend_x)],
                    env=env, capture_output=True, timeout=60)
            self.assertEqual(check('good').returncode, 0)
            self.assertEqual((root/'machine-accepted').read_text().strip(), digest)
            for name in ('blank', 'small'):
                self.assertNotEqual(check(name).returncode, 0, name)
            self.assertNotEqual(check('good', fingerprint='0'*64).returncode, 0)
            stills = check('legend-stills', 'stills')
            self.assertNotEqual(stills.returncode, 0)
            self.assertIn(b'near uniform', stills.stderr)
            # The velocity title box starts at .83 (where sampling stops is
            # test_scene_sample_boundaries_follow_legend_start_and_triad_box).
            self.assertAlmostEqual(float(stills.stdout), .83, places=9)
            accepted = check('field-stills', 'stills')
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            # One centred legend: the same column starts at the velocity title box (.83), and its legend alone fails.
            single = check('legend-stills-velocity', 'stills-velocity')
            self.assertNotEqual(single.returncode, 0)
            self.assertIn(b'near uniform', single.stderr)
            self.assertAlmostEqual(float(single.stdout), .83, places=9)
            accepted = check('field-stills-velocity', 'stills-velocity')
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            rejected = check('legend-bottom', bottom_x)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn(b'near uniform', rejected.stderr)
            accepted = check('field-bottom', bottom_x)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            for x in (.64, .85):
                with self.subTest(legend_x=x):
                    # A white frame with only the legend and annotation text must fail.
                    rejected = check(f'legend-{x}', x)
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertIn(b'near uniform', rejected.stderr)
                    accepted = check(f'field-{x}', x)
                    self.assertEqual(accepted.returncode, 0, accepted.stderr)

    @unittest.skipUnless(shutil.which('java'), 'JDK required for native Java acceptance helper')
    def test_scene_sample_boundaries_follow_legend_start_and_triad_box(self):
        # sceneSample writes the triad as x<.13&&y<.24. Rather than edit the Fir macro (which
        # would change every render's package hash), probe it just inside and outside the
        # STILLS_TRIAD_BOX that the legend-overlap checks use, and around the legend column,
        # so the two cannot drift apart unnoticed (#210).
        java = (builder.TEMPLATES/'ExportResultSweep4K.java').read_text()
        helpers = java[java.index('  private static boolean autoAccept()'):java.index('  // End automatic acceptance helpers')]
        legends = java[java.index('  private static final double STILLS_LEGEND_X='):java.index('  private static boolean overlaps(')]
        x0, x1, y0, y1 = (float(v) for v in re.search(r'STILLS_TRIAD_BOX=\{([-.\d,]+)\};', java).group(1).split(','))
        self.assertEqual((x0, y0), (0, 0), 'the probes below assume the triad box is anchored at the lower-left corner')
        e = 1e-6
        legend_far = 2.0  # No legend column inside the frame.
        triad_probes = [
            ((x1 - e, y1 - e), False), ((x1 - e, (y1 + .14) / 2), False),  # inside, near its corner and right edge
            ((x1 + e, y1 - e), True), ((x1 / 2, y1 + e), True),            # just right of it, just above it
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = ('import java.nio.file.*;import java.security.*;import java.util.*;\n'
                'class Probe {static final int WIDTH=3840,HEIGHT=2160;\n'
                'static String sha(byte[] b)throws Exception{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));}\n'
                + helpers + legends +
                'public static void main(String[] args){double stills=stillsLegendStart("Pressure (Pa)","Velocity: Magnitude (m/s)");'
                'System.out.println(stills);for(int i=0;i+2<args.length;i+=3){double legend=args[i+2].equals("stills")?stills:Double.parseDouble(args[i+2]);'
                'System.out.println(sceneSample(Double.parseDouble(args[i]),Double.parseDouble(args[i+1]),legend));}}}')
            script = root/'Probe.java'; script.write_text(source, encoding='utf8')
            legend_probes = [
                ((.83 - .02 - e, .5), 'stills', True),   # just left of the legend column
                ((.83 - .02 + e, .5), 'stills', False),  # inside it
                ((.83 + .10, .5), 'stills', False),
            ]
            probes = [(x, y, str(legend_far), want) for (x, y), want in triad_probes] + \
                     [(x, y, legend, want) for (x, y), legend, want in legend_probes]
            args = [str(v) for x, y, legend, _ in probes for v in (repr(x), repr(y), legend)]
            result = subprocess.run(['java', str(script)] + args, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = result.stdout.split()
            self.assertAlmostEqual(float(lines[0]), .83, places=9)
            for (x, y, legend, want), got in zip(probes, lines[1:], strict=True):
                with self.subTest(x=x, y=y, legend=legend):
                    self.assertEqual(got, 'true' if want else 'false')


if __name__ == '__main__': unittest.main()
