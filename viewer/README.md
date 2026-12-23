# Run viewer

A web page for one finished run: forces, convergence plots, aero balance, pictures and videos. It is a
local copy of the page a Formula SAE team uses for its own runs. It needs Python 3 and a browser, not STAR-CCM+.

- **Windows:** double-click `start.cmd`.
- **Any computer:** `python viewer/start.py`

It opens with a real example run from the team's car. Only this computer can open the page, and nothing is uploaded.
The videos are on YouTube, so they need internet.

## Your own runs

**There is no script for this yet.** A run is a folder in `site/runs/`, laid out like `site/runs/example/`:

- `run.json` (required) gives the job number, up to 18 digits, and lists the data files the run has.
- `runs.json` (required) holds the run's details. `history.json` is its force history and `engineering.json` its final
  numbers. Any other file can be left out, and that part of the page stays empty.
- `images/` holds the pictures. The `*-stills*.json` files say which picture goes where.

Every data file except `chains.json` names its job number. The page refuses a file whose number differs from `run.json` and says so at
the top. It also says so when the force history is missing.

Open it with `python viewer/start.py --run NAME`. Names use lowercase letters and numbers, with single hyphens between them.

Start from an empty folder, not a copy of the example. Copy numbers from your own STAR-CCM+ reports: if an example
value is left under your job number, the page cannot tell. Git ignores every run folder except the example, so yours
are not uploaded by accident. The car drawing in the aero balance section is the team's car, whatever run is open.

`site/` still contains code for the team's sign-in and job list. The viewer does not use it.
