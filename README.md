# STAR-CCM+ aero tools

Scripts for running external aerodynamics in Simcenter STAR-CCM+ without babysitting it: mesh
and solve as cluster jobs, stop safely on errors, then pull out forces, pictures and videos.
A university Formula SAE team built them for its own car and cluster.

This is working code to start from, not a finished product. You need your own STAR-CCM+
licence and `.sim` file.

**Setting it up?** Open this folder in your AI coding tool and say:

> Read docs/START-WITH-AI.md and help me set this up.

## What is here

| Folder | What it does | Needs |
| --- | --- | --- |
| [`cluster-jobs/`](cluster-jobs/templates/README.md) | Builds Slurm jobs that mesh, solve, checkpoint and check the result. Also reads a `.sim` file's setup without changing it. | STAR-CCM+, Slurm, Node.js 24 |
| [`postprocess/completed-exports/`](postprocess/completed-exports/README.md) | Renders pressure, velocity and vorticity videos, stills and mesh views from a finished run | STAR-CCM+, Slurm, ffmpeg |
| [`postprocess/engineering-results-any/`](postprocess/engineering-results-any/README.md) | Gets downforce, drag, centre of pressure and ClA out of a finished run | STAR-CCM+, Slurm |
| [`viewer/`](viewer/README.md) | Shows a finished run as a web page on your own computer. Opens with a real example run. | Python 3 |
| [`workstation/star-pod.sh`](workstation/star-pod.sh) | Starts STAR-CCM+ with a Power-on-Demand key on one Linux or WSL computer | STAR-CCM+ |
| [`workstation/SmallSolve.java`](workstation/SmallSolve.java) | Runs exactly 5 iterations on a copy, to test a licence and time a run | STAR-CCM+ |
| [`tools/adapt_site.py`](tools/adapt_site.py) | Swaps the placeholder account and cluster names for yours | Python 3 |
| [`docs/`](docs/) | [Setup guide](docs/START-WITH-AI.md), [what to change](docs/ADAPTING.md), [run sizing](docs/run-sizing.md), [failures to avoid](docs/LESSONS.md) | nothing |

The viewer works on any computer. There is no ready-made way to run jobs on a single computer without
Slurm; the setup guide explains which parts still help there.

## Reading the code

- **Fir** is the cluster this was built on, run by the Digital Research Alliance of Canada. Names such as `FIR_REPORT`
  and `FirRun.java` come from it.
- **`cfdops`**, **`cfdreader`**, **`def-yourpi`** and **`login.cluster.example`** are placeholders. `cfdops` submits jobs;
  `cfdreader` is a second account that may read results. That sharing is off by default.
- **UC27**, **UC26** and similar are stand-in names for the team's cars.
- Comments mention job numbers, issue numbers, a website, a collector and a launcher. Those belong to
  the team's private project and are not included, apart from the page in `viewer/`. Car sizes and results in
  the tests are invented. The viewer's example run is real.

## Tests

They need Python 3.12 or newer, Node.js 24 and a JDK (21 is what STAR-CCM+ 20.04 uses). They do not need STAR-CCM+.
On Windows, install Git for Windows in its usual place and run these in Git Bash.

```sh
(cd cluster-jobs && npm test)
python -m unittest discover -s postprocess/completed-exports/field -p "test_*.py"
python -m unittest discover -s postprocess/completed-exports/mesh -p "test_*.py"
python -m unittest discover -s postprocess/completed-exports/operator -p "test_*.py"
python -m unittest discover -s postprocess/completed-exports -p "test_integration.py"
python -m unittest discover -s postprocess/engineering-results-any -p "test_*.py"
python -m unittest discover -s viewer -p "test_*.py"
```

Passing tests do not show that a macro works with your `.sim` file. Only a small real run does.

## Licence

[MIT](LICENSE). Not affiliated with or endorsed by Siemens. Simcenter STAR-CCM+ is a Siemens product and is not
included.
