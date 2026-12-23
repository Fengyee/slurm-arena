# Contributing

Bug reports, GPU models, translations and new titles are all welcome.

- **Never include real data.** No usernames, host names, partition or job names
  from your cluster, in code, tests, issues or screenshots. Use
  `./slurm-arena demo` for screenshots, and run
  `python3 scripts/leakcheck.py --history` before you push.
- **A GPU model** is one line in `slurm_arena/gpus.py`: a pattern, dense FP16
  TFLOPS and memory bandwidth, with a link to the data sheet in the pull request.
- **A title** needs a rule in `titles()` in `slurm_arena/board.py`, a test, and
  its text in both languages in `slurm_arena/web/i18n.js`. Keep it kind: the
  people on the board did not sign up for it.
- **A language** is one more block in `i18n.js`.
- Standard library only, Python 3.9 and up. Run
  `python3 -m unittest discover -s tests -t .`

Found a way to see the page without the key, or a real name in a document that
should hold aliases? Please report it
[privately](https://github.com/Fengyee/slurm-arena/security/advisories/new).
