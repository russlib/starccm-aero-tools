Source-bound mesh export packages are created offline with
`builder.prepare(source, "mesh-x", destination_path)`. The destination must not
exist. Source metadata has exactly `job_id`, `path`, `sha256`, `bytes`,
`iteration`, `cells`, and `type`; iteration is zero and cells are the mesh's
cell count, which the render checks natively. `meshed` selects that job's canonical `meshed.sim`;
`shared-coarse-input` is restricted to the original 65070578 input.

The generated plan hashes all runtime files. Preview and render use separate
allocations and create-only outputs. Both require `AERO_SWEEP_ID=mesh-x`.
Preview produces five sweep frames, seven isolated component images and an
eighth full-car context image. If context validation or rendering fails, the
seven component views will be published without the full-car view; the failure
is recorded in artifact-validation.json. A full
450-frame render requires the exact reviewed preview configuration bytes and
SHA-256. The configuration includes the frozen runtime package hash, so runtime
changes require another preview. Encoding uses a separate allocation and rejects previews.
A context setup failure's error text is part of the approved preview configuration, so the full render must reproduce it; re-preview if STAR's message changes.

Half car or full domain is decided from the sim before any image, by the field
pipeline's rule, copied byte for byte from `ExportResultSweep4K.java` (between
the `Begin shared domain rule` and `End shared domain rule` lines; tests in both
folders pin the copy and run both on the same cases). A source is a full domain
only when no symmetry boundary of the fluid regions lies on y=0, the car reaches
at least 0.1 m to each side of y=0 and the fluid extends beyond the car on both
sides; anything else, including a failed read, is a half car. The job log gets
one `AERO_DOMAIN_KIND=` line with the evidence. `Former Sym Plane`, the old y=0
boundary a full-domain sim keeps as an ordinary slip wall, is excluded like the
other tunnel walls and never counts as symmetry. A car that spans y=0 but is not a
full domain is refused before any image, with the reason.

A half car renders exactly as before: same camera, labels, config bytes and
validation. A full domain (the team, 2026-11-25; first source Fir job 6012719) changes:

- the X sweep frame shows the whole car width centred across the frame. The
  section (the 0.15 m-padded crop) is as large as fits, inside a 0.02 margin and
  clear of the two-line caption (x up to 0.53, y up to 0.08), STAR's axis triad
  (x up to 0.13, y up to 0.24) and its watermark (x up to 0.245, y from 0.93),
  the field pipeline's full-domain reserved areas. Every horizontal band bounded
  by those areas is tried, and the band giving the tallest centred section wins.
  For a car 1.6 m wide and 1.3 m tall the section is x 0.230-0.770, y 0.10-0.91 of the frame,
  slightly taller than the half car's 0.78, so mesh lines are drawn at least as
  large. Frame size, line width and colours are unchanged;
- labels, `frame-metadata.csv` rows and `data_domain` say `actual simulated full
  domain` / `actual full domain`; `render-config.json` adds `simulated_domain`
  (the evidence) and `full_domain_layout` (the checked section) after the
  historical sweep fields. The layout is checked before the config and any image;
- the seven component gallery views render as usual. The full-car context view is
  built around the half car's Sym Plane, so a full domain records it as not drawn
  (the existing failed-context path) and the seven views publish without it.

The validator and encoder accept the half-domain record as before, or a full
domain whose evidence satisfies the rule, whose crop matches the evidence's car
bounds and whose recorded section matches the crop and camera, stays clear of the
reserved areas and is centred, with the context view not drawn. Any mix fails.
Not verified natively: no full-domain mesh X preview has been rendered yet; the
first one must be checked by eye.

Original source and private input hashes are checked before and after STAR.
The renderer and encoder execute frozen private scripts and verify package
hashes. Mesh state must remain at iteration zero and uninitialized; solving and
saving are absent. The memory monitor fails closed, including its final sample.
These are preparation and visualization controls, not mesh quality acceptance.
No remote access, scheduler operation, or publication occurs during preparation.

Offline checks: `py -3 -m unittest discover -s postprocess/completed-exports/mesh -p "test_*.py"`
from the repository root. Native STAR compilation and real rendering require
the intended desktop/Fir environment.
