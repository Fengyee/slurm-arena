# Slurm Arena: notes for coding agents and contributors

A private dashboard for one person's Slurm jobs, the cluster's free GPUs, and a
GPU leaderboard. `README.md` explains how it collects and updates data; read its
"How it works" section first.

## Rules that must not break

1. **Real data never enters this repository.** That covers usernames, host,
   partition and job names, screenshots and test fixtures from a real cluster.
   Use `./slurm-arena demo`. Run `python3 scripts/leakcheck.py --history` before
   any commit or push.
2. **With `names = alias`, no real username leaves `board.py`:** not in a
   document, nor through an ordering or a tie-break. `names`, `aliases` and
   `document()` are the only places that handle both.
3. **Stricter settings apply at once.** `withdraw_board()` removes a leaderboard
   made under other settings, here and in the cloud. A new setting that shapes
   the leaderboard belongs in `board_settings()`.
4. **Slurm is only read.** No command that submits, changes or cancels anything.
   `slurmdbd` is shared: one `sacct` at a time by default, a week per call.
5. **Python 3.9, standard library only.** Login nodes are old, and users have no
   root. SQLite keeps its default journal, because WAL breaks on NFS.

## Map

| File | Job |
|---|---|
| `slurm_arena/__main__.py` | commands; `collect` is one round, `sync` uploads what changed |
| `slurm_arena/slurm.py` | every Slurm command and its parser |
| `slurm_arena/status.py` | the Jobs page's document |
| `slurm_arena/forecast.py` | when a waiting job starts: reasons, place in line, past waits |
| `slurm_arena/accuracy.py` | were those starts right: first estimates against real starts |
| `slurm_arena/storage.py` | what is kept on disk, for how long, and the size limit |
| `slurm_arena/board.py` | half-day totals, aliases, ranks, titles, the leaderboard's document |
| `slurm_arena/gpus.py` | GPU name patterns, speeds and rarity tiers |
| `slurm_arena/check.py` | what works on this cluster |
| `slurm_arena/server.py` | the local web server |
| `slurm_arena/worker/worker.js` | the same page and documents on Cloudflare |
| `slurm_arena/web/` | the page: plain JavaScript, no build; all text is in `i18n.js` |

A change to access control, response headers, caching or the data inside
`index.html` belongs in both `server.py` and `worker.js`. A new table needs an age
limit in `storage.py`. What Slurm says about other people's jobs leaves
`forecast.py` only as totals.

## Commands

```bash
python3 -m unittest discover -s tests -t .    # about 2 seconds, needs no Slurm
./slurm-arena demo                            # the page with invented data
./slurm-arena show status                     # exactly what the page would receive
```

To try changes on a cluster without touching your own setup, point
`SLURM_ARENA_CONFIG` and `SLURM_ARENA_STATE` at empty folders, and set
`history_days = 2`.

## Helping someone set it up

1. Run `./slurm-arena init`; it prints what works on their cluster. Explain each
   line marked `MISS` or `note`.
2. Let them choose the partitions in `config.ini`.
3. Leave the leaderboard off until they say that their site's policy allows it.
   Never set `names = real` or run `deploy` unless they ask for it.
4. Prefer `serve` with an SSH tunnel. Never print or commit `secrets.env`.
