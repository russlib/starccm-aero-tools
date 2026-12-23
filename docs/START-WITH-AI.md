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
3. **What licence do you have?** A Power-on-Demand key, or a licence server (`port@server`). Their
   STAR-CCM+ administrator or Siemens account has this. Ask how many cores it allows, whether coworkers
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
- approve the first long or paid run, after you tell them its likely time and cost;
- judge whether a result makes engineering sense.

## 3. Pick a route

**One computer, no Slurm.** This is the usual case for a small company. The team's job scripts need
Slurm, so do not start with them, and skip `tools/adapt_site.py`.

1. Open the test copy without using a licence:
   `starccm+ -readonly -np 1 -noretry -batch macro.java copy.sim`. On Windows the program is
   `star\bin\starccm+.bat` inside the install folder. This shows that STAR-CCM+ starts and can read the
   file. It does not test the licence. If it stops because it cannot find a licence server, add
   `-licpath port@server`; leave any Power-on-Demand key out of this step. In WSL, also add `-fabric tcp`.
2. For `macro.java`, use the read-only setup report. `InspectSetup.java` needs its helper in the same
   file, so join them in a new folder outside this one, here `work`, keeping the name:
   `mkdir -p ../work && cat cluster-jobs/InspectSetup.java cluster-jobs/SavedStateContract.java > ../work/InspectSetup.java`.
   On Windows use Git Bash for that, because `>` in Windows PowerShell 5.1 writes UTF-16, which Java rejects.
   `cluster-jobs/inspect.ps1` shows the full Windows method, including compiling first. It was tested
   on 20.04.007-R8 only. If their version rejects it, write a tiny macro that prints the region,
   boundary and report names instead.
3. After the person agrees, solve the copy for a few iterations. This is the first real licence test, and
   even a short Power-on-Demand solve costs money. Then run it to its normal length. A plain batch run can
   save over the file it opened, so never give it the original. Check `starccm+ -help` for the options
   their version has, and drop `-readonly`.
   - Licence server: add `-licpath port@server`.
   - Power-on-Demand: the person sets `LM_PROJECT` (the key) and `CDLMD_LICENSE_FILE` (the server) as
     their own environment variables, then you add `-power` and `-licpath` with that server. This keeps
     the key out of the command. The team's cluster jobs work this way; it has not been tried here on
     Windows or a single computer.
   - Power-on-Demand on Linux or WSL can also use `workstation/star-pod.sh`, which the team has run.
     It explains why WSL needs `-fabric tcp`. Set `STARCCM_BIN` to their install. It puts the key in the
     process list while STAR-CCM+ runs, so never use it on a shared computer.
   - Never print or save a full process list, the environment variables or an unchecked log.
4. Write a small run script for their machine: copy the input, run, keep the log, save checkpoints
   under new names, and stop on errors. `FirRun.java`, `run_job.py` and
   `job.template.sh` in `cluster-jobs/templates/` show how the team did each of these. Borrow the
   ideas; they will not run unchanged without Slurm.
5. Then add what they asked for in question 1. The macros in `postprocess/` hold the team's car part
   names, listed in [ADAPTING.md](ADAPTING.md).
6. To see what a finished run can look like, start [`viewer/`](../viewer/README.md). It opens with the team's
   example run. Putting the person's own run in it is not automated yet; its README describes the files.

**A Slurm cluster.** Follow the steps in [ADAPTING.md](ADAPTING.md). Never run STAR-CCM+ on a login
node. Before the first job, read that cluster's own rules on job size and cost.

**Only learning from it.** Read [run sizing](run-sizing.md) and
[failures to avoid](LESSONS.md). The numbers come from one car on one cluster, so check them
against the person's own cases.

## 4. Before you say it works

- The original `.sim` file is unchanged: compare its hash from before and after.
- A real run finished and its log has no errors.
- The numbers match the answer the person already trusts, or you have explained the difference.
- Another run can be started with one command, and the person has done it themselves.

A finished run is not automatically a correct one. Say plainly what you have not tested.

## 5. Leave notes for next time

Keep `MY-SETUP.md` in the person's copy: machine, STAR-CCM+ version, licence type (never the key), the
command that works, the test case with its expected numbers, and what is left. Read it first in every
later session, and put this person's own working rules there too. Git ignores this file.

Keep the copy private if it holds company work. Never commit `.sim` files, results, keys or `my-site.json`.
