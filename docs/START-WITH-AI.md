# Set this up with your AI

**For the person:** open this folder in your AI coding tool and say:

> Read docs/START-WITH-AI.md and help me set this up.

You need basic computer skills, your own STAR-CCM+ licence and a `.sim` file you know.
You do not need to read the code. Your AI does the technical work and asks you for the rest.

**Everything below is for the AI.**

## Your job

Get this person to one small, real result on their own machine, then build from there. They
know their simulations; do not expect them to know Slurm, Git or Java. Explain choices in plain
words, recommend one, and do everything you can yourself.

This is one Formula SAE team's working toolset, not an installer. Take the parts that fit.
[ADAPTING.md](ADAPTING.md) says what each part is and what has to change.

## 1. Look before you ask

Find these out yourself, read-only:

- operating system, CPU cores (physical, not threads), RAM, free disk space, and whether WSL is there;
- where STAR-CCM+ is installed and which versions. On Windows look in `C:\Program Files\Siemens`;
  on Linux try `which starccm+`, `~/Siemens` and `/opt`;
- whether `sbatch` exists, which suggests a Slurm cluster (having it does not prove they have an account);
- whether Git, Python 3 and Java are installed. Install only what the chosen route needs.

## 2. Ask the person

Ask these together, skip any you already know, and say why each matters. If they do not know an
answer, tell them where to look.

1. **What do you want first?** For example: run cases unattended, compare designs, get forces
   out, make videos.
2. **Where will it run?** This computer, another one, or a cluster. For a cluster: its name, their
   username and the account that jobs are charged to. Whether a second account needs to read the
   results; usually not.
3. **What licence do you have?** Where it comes from (a Power-on-Demand key, or a licence server like `port@server`)
   and which licence they pick when STAR-CCM+ opens. Their STAR-CCM+ administrator or Siemens account has this.
   Ask how many cores it allows, whether coworkers
   share it, and whether it needs a VPN. Also ask whether it covers this work: an academic licence
   usually does not cover company work.
4. **Which `.sim` file can we test on?** Small, and one whose answer they already know. Work on a copy.
   Ask whether it needs meshing, starts fresh or continues a saved solution, and when it counts as finished.
5. **What counts as a right answer?** Which reports matter (drag, downforce or others), their
   expected values, and whether the model is a half or full car.
6. **What are the limits?** Hours the computer can be busy, disk space, and licence or cluster cost.

Only the person can do these. Tell them exactly what to click or type, then wait:

- sign in, approve two-factor prompts and accept licence terms;
- put a licence key in its file. Never ask for a key or password in chat, and never print or commit one;
- approve administrator prompts;
- approve every paid step, and any long run, after you tell them its likely time and cost;
- judge whether a result makes engineering sense.

## 3. Pick a route

**One computer, no Slurm.** This is the usual case for a small company. The team's job scripts need
Slurm, so do not start with them, and skip `tools/adapt_site.py`.

*Protect the file first.* Record the original `.sim` file's SHA-256. Make a new folder outside this one, copy the
file into it and check that the copy's hash matches. Use only the copy from here on.

*Look inside it. This uses no licence.*

1. Build the read-only setup report. `InspectSetup.java` needs its helper in the same file, so join them, keeping
   the name (`WORK` is your new folder):
   `cat cluster-jobs/InspectSetup.java cluster-jobs/SavedStateContract.java > WORK/InspectSetup.java`.
   On Windows use Git Bash for that, because `>` in Windows PowerShell 5.1 writes UTF-16, which Java rejects.
2. In `WORK`, run `starccm+ -readonly -np 1 -noretry -batch InspectSetup.java copy.sim`. On Windows the program is
   `star\bin\starccm+.bat` inside the install folder. If it stops because it cannot find a licence server, add
   `-licpath port@server`; leave any Power-on-Demand key out of this step. In WSL, also add `-fabric tcp`.
3. It worked only if the program exits with 0 and the output contains `AERO_INSPECT_END`. That shows STAR-CCM+
   starts and can read the file. It does not test the licence.

`cluster-jobs/inspect.ps1` shows the full Windows method, including compiling first. All of this was tested on
20.04.007-R8 only. If their version rejects the report, write a tiny macro that prints the region, boundary and
report names instead.

*Then go straight to what they asked for.* Do not make someone who already has a finished result pay for a solve.
Anything that uses the licence can cost money, and Power-on-Demand also charges for post-processing time. Before each
such step, say what it will probably cost and wait for a yes.

- **Forces from a finished run:** write a small macro that prints one report whose answer they know, and try it with
  `-readonly` first. The macros in `postprocess/` show how the team does it, but they expect Slurm and the team's
  names.
- **Pictures or video:** make one picture first.
- **Solving:** copy `workstation/SmallSolve.java` into `WORK` and run it there on the copy, with a new log file. It advances exactly 5 iterations, saves
  `small-solve.sim` and stops. It needs a steady case that already has a volume mesh. It compiles against
  20.04.007-R8 but has not been run on a real case yet. Set a time limit outside STAR-CCM+ too. It worked only if
  the program exits with 0 and that log contains `SMALL_SOLVE_OK`. This shows that it ran and saved, not that the answer
  is right. Check that the copy's hash has not changed. Work out the time and cost of the full run from it, then ask before starting that.

  Never start a solve by just leaving out the macro. A plain `-batch` run goes to the file's own stopping point, which
  can take days, and can save over the file it opened.

*Licence options for paid steps.* Ask which licence they pick when they open STAR-CCM+ normally, and use the
same one. Check `starccm+ -help` for the options their version has, and drop `-readonly`.

- `-licpath port@server` says where the licence is. `-power` asks for a Power Session. They are separate: a company
  licence server can need both. If nobody knows, ask their STAR-CCM+ administrator; do not guess.
- Power-on-Demand: the person sets `LM_PROJECT` (the key) and `CDLMD_LICENSE_FILE` (the server) as their own
  environment variables, then you add `-power` and `-licpath` with that server. This keeps the key out of
  the command. The team's cluster jobs work this way; it has not been tried here on Windows or a single computer.
- Power-on-Demand on Linux or WSL can also use `workstation/star-pod.sh`, which the team has run. It needs STAR-CCM+
  for Linux; a Windows install will not work with it. Set `STARCCM_BIN` to their install. It puts the key in the
  process list while STAR-CCM+ runs, so never use it on a shared computer.
- Create any key file empty and private (`chmod 600`) before the person pastes the key into it.
- Never print or save a full process list, the environment variables or an unchecked log.

*Once one small thing works,* write a run script for their machine: copy the input, run, keep the log, save
checkpoints under new names, and stop on errors. `FirRun.java`, `run_job.py` and `job.template.sh` in
`cluster-jobs/templates/` show how the team did each of these. Borrow the ideas; they will not run unchanged
without Slurm. The part names to change are listed in [ADAPTING.md](ADAPTING.md).

To see what a finished run can look like, start [`viewer/`](../viewer/README.md). It opens with the team's
example run. Putting the person's own run in it is not automated yet; its README describes the files.

**A Slurm cluster.** Follow the steps in [ADAPTING.md](ADAPTING.md). Never run STAR-CCM+ on a login
node. Before the first job, read that cluster's own rules on job size and cost. Settle the licence options as
above. Anyone who only wants forces or pictures from a finished run can skip the solve.

**Only learning from it.** Read [run sizing](run-sizing.md) and
[failures to avoid](LESSONS.md). The numbers come from one car on one cluster, so check them
against the person's own cases.

## 4. Before you say it works

- The original `.sim` file is unchanged: compare its hash from before and after.
- What they asked for ran for real, on their file, and its log has no errors.
- The numbers match the answer the person already trusts, or you have explained the difference.
- The person can start it again themselves with one command.

A finished run is not automatically a correct one. Say plainly what you have not tested.

## 5. Leave notes for next time

Keep `MY-SETUP.md` in the person's copy: machine, STAR-CCM+ version, licence type (never the key), the
command that works, the test case with its expected numbers, and what is left. Read it first in every
later session, and put this person's own working rules there too. Git ignores this file.

Keep the copy private if it holds company work. Never commit `.sim` files, results, keys or `my-site.json`.
