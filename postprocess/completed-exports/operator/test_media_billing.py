"""Synthetic sacct allocation rows; no scheduler or remote calls."""
from pathlib import Path
import unittest
from unittest.mock import patch
import export_remote as remote


class BillingTests(unittest.TestCase):
    directory = Path('/scratch/cfdreader/aero/export-test')

    def row(self, **changes):
        fields = dict(job='456', state='COMPLETED', work=self.directory.as_posix(), seconds='844',
                      cpus='128', tres='billing=128000,cpu=128,mem=480G,node=1')
        fields.update(changes)
        return '|'.join(fields.values()) + '|\n'

    def bill(self, body):
        with patch.object(remote, 'command', return_value=body) as command:
            result = remote.billed_core_hours({'job_id':'456'}, self.directory)
            argv = command.call_args.args[0]
            self.assertIn('ElapsedRaw', argv[-1]); self.assertIn('AllocCPUS', argv[-1])
            self.assertIn('AllocTRES', argv[-1]); self.assertIn('-X', argv)
            self.assertNotIn('TotalCPU', argv[-1])
            return result

    def test_exact_terminal_elapsed_times_allocated_cpu_and_memory_equivalents(self):
        self.assertAlmostEqual(self.bill(self.row()), 128*844/3600)
        self.assertAlmostEqual(self.bill(self.row(seconds='1800', cpus='2', tres='cpu=2,mem=8G,billing=2000')), (8/3.9)*.5)
        for memory in ('8192', '8192M', '8388608K', '.0078125T'):
            if memory.startswith('.'):
                memory = '0' + memory
            self.assertAlmostEqual(self.bill(self.row(seconds='1800', cpus='2', tres='mem='+memory)), (8/3.9)*.5)
        self.assertEqual(self.bill(self.row(seconds='3600', tres='cpu=128,mem=480G,billing=192000')), 192)
        self.assertEqual(self.bill(self.row(seconds='0', state='CANCELLED by 123')), 0)

    def test_fir_billing_tres_is_thousandths_of_a_core(self):
        # Real Fir rows:
        # TRESBillingWeights=CPU=1000.0,Mem=250G with MAX_TRES.
        for seconds, cpus, tres in (('218', '192', 'billing=192000,cpu=192,mem=725G,node=1'),
                                    ('92', '2', 'billing=2000,cpu=2,mem=8G,node=1')):
            with self.subTest(tres=tres):
                memory = float(tres.split('mem=')[1].split('G')[0])
                expected = max(int(cpus), memory/3.9) * int(seconds) / 3600
                self.assertAlmostEqual(self.bill(self.row(seconds=seconds, cpus=cpus, tres=tres)), expected)

    def test_render_job_2865143_regression(self):
        # Nov 7 sacct: AllocCPUS 128, Elapsed 00:05:25, CPUTimeRAW 41600. The
        # unscaled billing TRES reported 11555.56, 1000x the real charge.
        value = self.bill(self.row(seconds='325', cpus='128', tres='billing=128000,cpu=128,mem=480G,node=1'))
        self.assertAlmostEqual(value, 41600/3600)
        self.assertAlmostEqual(value, 11.5556, places=4)

    def test_mis_scaled_billing_tres_is_unknown_not_a_silent_actual(self):
        for billing in ('128', '1000', '63999', '256001', '128000000'):
            with self.subTest(billing=billing):
                self.assertIsNone(self.bill(self.row(tres=f'billing={billing},cpu=128,mem=480G,node=1')))
        for billing, units in (('64000', 128), ('256000', 256)):
            with self.subTest(billing=billing):
                self.assertAlmostEqual(self.bill(self.row(seconds='3600', tres=f'billing={billing},cpu=128,mem=480G')), units)

    def test_missing_ambiguous_nonterminal_or_malformed_accounting_is_unknown(self):
        cases = ['', self.row()+self.row(), self.row(job='456.batch'), self.row(work='/wrong'),
                 self.row(state='RUNNING'), self.row(seconds='Unknown'), self.row(cpus='0'),
                 self.row(seconds='-1'), self.row(tres='cpu=128'), self.row(tres='mem=Unknown'),
                 self.row(tres='mem=8G,mem=480G'), self.row(tres='mem=8G,billing=Unknown'),
                 self.row(tres='mem=8G,billing=nan'), self.row(cpus='999999999999')]
        for body in cases:
            with self.subTest(body=body): self.assertIsNone(self.bill(body))
        self.assertAlmostEqual(self.bill(self.row()+self.row(job='456.batch')), 128*844/3600)


if __name__ == '__main__': unittest.main()
