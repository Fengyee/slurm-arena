<p align="center"><img src="docs/hero.png" alt="Slurm Arena: your jobs, free GPUs, and a neon GPU leaderboard" width="860"></p>

<p align="center">
  <a href="https://fengyee.github.io/slurm-arena/"><b>Live demo</b></a> ·
  <a href="#use-it-on-your-cluster">Install</a> ·
  <a href="#privacy">Privacy</a> ·
  <a href="README.zh-CN.md">中文</a>
</p>

<p align="center">
  <a href="https://github.com/Fengyee/slurm-arena/actions/workflows/test.yml"><img src="https://github.com/Fengyee/slurm-arena/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/python-3.9+-8b5cf6" alt="Python 3.9 or newer">
  <img src="https://img.shields.io/badge/dependencies-none-ff2e93" alt="No dependencies">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0ea5c6" alt="MIT license"></a>
</p>

When does my job start? Is an A100 free? And who on earth is using all the GPUs?
Slurm Arena answers all three on your phone.

<img src="docs/demo.gif" alt="The three leaderboards, a player's details and the jobs page" width="300" align="right">

- **Your jobs:** when each one should start or end, on one time axis, and why:
  Slurm's plan, your place in line, how long similar jobs waited.
- **Free GPUs:** by model and partition, the most on one node, and the usual wait.
- **The Arena:** three boards over five time spans, from 3 days to a year, with
  GPU rarity tiers, titles like *Scavenger* and *Marathoner*, a heatmap for each
  player, and how far you are behind the next one.
- **Private by default:** the data stays on the cluster, behind a key, and other
  people appear as "Neon Fox 42".
- **Nothing to install:** Python's standard library, and no root or admin.

*Everyone and everything in the pictures is invented.*

<br clear="right">

> [!WARNING]
> **For your own eyes only.** The leaderboard reads other people's job
> accounting. That you can see it on the cluster does not mean you may publish
> it. Check your site's policy first, never make the page or its link public,
> and never commit real data. See [Privacy](#privacy).

## Try it

Open the [live demo](https://fengyee.github.io/slurm-arena/), or run it yourself. It
needs no Slurm:

```bash
uvx --from git+https://github.com/Fengyee/slurm-arena slurm-arena demo
```

## Use it on your cluster

On a login node:

```bash
git clone https://github.com/Fengyee/slurm-arena && cd slurm-arena
./slurm-arena init        # writes config.ini and tells you what works here
./slurm-arena serve       # collects every 2 minutes and prints how to open it
```

`serve` listens on the login node's loopback only. You reach it through an SSH
tunnel, and the data never leaves the cluster. This is the recommended way.

To keep collecting while `serve` is not running, use `./slurm-arena
install-cron`. Some sites wipe crontabs when a login node reboots; if the page
says its data is old, run it again.

### What your cluster needs

Any Slurm cluster will do, whatever its GPUs are. `./slurm-arena check` tests all
of this and reads no one's jobs.

| For | You need |
|---|---|
| Anything | a login node with Python 3.9 or newer, `squeue` and `sinfo` |
| Free GPUs | GPUs set up as `gres/gpu`, the usual way |
| Recent failures, usual waits | job accounting: `sacct` with slurmdbd |
| Your place in line | other people's jobs not hidden by `PrivateData` |
| The leaderboard | also `gres/gpu` in `AccountingStorageTRES`, and other people's jobs not hidden by `PrivateData` |
| Background collection | `crontab` on the login node; otherwise data is collected while `serve` runs |
| The Cloudflare page | Node.js 20 and a free Cloudflare account |

A missing part switches off only its own feature: without accounting you still
see your queue and the free GPUs, and a CPU-only cluster still shows your jobs.

**Different GPUs?** Models come from your cluster, not from a fixed list. About 60
patterns for NVIDIA and AMD cards, and MIG slices, are recognised in most
spellings (`a100`, `nvidia_a100`, `A100-SXM4-80GB`). A card it does not know still
counts in GPU-hours, scores 1.00 on the Power board, and is named on the page.
Set its speed in `config.ini`:

```ini
[weights]
my-new-gpu = 1.5
```

If your accounting records only how many GPUs a job had, the model is taken from
the job's first node.

### When will my job start?

Tap a waiting job to see what its estimate rests on. The first of these that is
available sets the time on the page:

1. **Slurm's own plan**, the expected start in `squeue`. It assumes that every job
   runs to its time limit, and Slurm plans only the first jobs in line.
2. **Your own limit**: if a per-user quota holds the job back, when enough of your
   running jobs have ended, by their time limits.
3. **Similar jobs** of the last 14 days: same partition, GPU model and size, and
   only those that had waited at least as long as yours has. With the leaderboard on,
   everyone's jobs count (as totals, without names); otherwise only your own do.
4. **Time limits**: when enough GPUs come free for you and those ahead of you, if
   every running job uses its whole limit.

The band on the time axis reaches to where 9 in 10 similar jobs had started. These are
estimates, not promises: someone with a higher priority can always submit. A job that cannot start as submitted, or that is on
hold, says so instead of showing a time.

**Were they right?** The first estimate for each job is compared with when it really
started. After five results, the line under your jobs says how far off they were; tap
it for each source. A job still waiting past its estimate counts as late, and a sweep
counts once, so the score does not flatter itself.

### Fewer cards on the list

On preemptible partitions, cards slower than a Titan XP or faster than an A100 are
folded away, unless a job of yours uses them. One tap shows them. To change the
range, or leave a side open:

```ini
[gpus]
hide_below = titan_xp
hide_above =
```

### The leaderboard

It is off until you set `enabled = yes` under `[leaderboard]` in `config.ini`.

- **Boards:** Grind (GPU-hours), Power (hours weighted by card speed), Luxury
  (average card), each over 3 days to 1 year.
- **First run:** reads up to a year of `sacct`, a week at a time and one call at
  a time. On a large, busy cluster that took under 15 minutes;
  lower `history_days` if yours is slower.
- **Size:** only totals per person, GPU model and half-day are kept, a few
  megabytes for a year of a few hundred people.
- **What it measures:** time GPUs were allocated, not how busy they were.
- **Only you on the board?** Your site hides other users' jobs (`PrivateData`).
  That is a policy, so please don't work around it.

### On your phone, through Cloudflare (optional)

This puts the page behind a key on **your own** free Cloudflare account, which
means the data leaves your institution. If that is not clearly allowed, stay
with `serve`.

1. In Cloudflare, open *Workers & Pages* once, so that your account gets a
   `workers.dev` address. Then create an API token from the "Edit Cloudflare
   Workers" template and add *Account → D1 → Edit* to it.
2. Put both values in `~/.config/slurm-arena/secrets.env` and make the file
   private with `chmod 600`:
   ```
   CLOUDFLARE_API_TOKEN=...
   CLOUDFLARE_ACCOUNT_ID=...
   ```
3. With Node.js 20 or newer, run `./slurm-arena deploy`. It says what will be
   uploaded, asks you to confirm, and prints your unlock link.
4. Run `./slurm-arena install-cron`.

`./slurm-arena purge-cloud` erases the stored data. Run `uninstall-cron` first, or
the next collection uploads it again. Cloudflare keeps restore points of a
database for 7 days (30 on a paid plan), which only your account can use.

## Privacy

| | `serve` | Cloudflare |
|---|---|---|
| Where the data is | your home folder | also your Cloudflare account |
| Who can open the page | whoever has the key and can log in to that node | whoever has the key |
| Your job ids, partitions, states, GPU counts | shown | uploaded |
| Your job names | shown unless `job_names = no` | uploaded unless `job_names = no` |
| Node names | hidden unless `node_names = yes` | not uploaded unless `node_names = yes` |
| Your place in line: how many jobs and GPUs are ahead | shown unless `queue_position = no` | uploaded unless `queue_position = no` |
| How good the estimates for your jobs were | shown, as totals | uploaded, as totals |
| Other people's usernames | **replaced by random aliases** | **replaced on the cluster, before upload** |
| Other people's nodes, priorities and time limits | read, never stored | never uploaded |
| Other people's job names, real names, accounts | never read | never read |

- **See for yourself:** `./slurm-arena show status` and `show leaderboard` print
  exactly what the page receives.
- **Aliases are not anonymity.** Someone who knows the cluster can guess who
  "Neon Fox 42" is from their usage. Treat the page as personal data.
- **Stricter settings apply at the next collection.** Turning the leaderboard off, or
  real names back into aliases, takes the old one down here and in the cloud.
- **`names = real`** turns aliases off. Use it only where you are sure you may.
- **The link is a password.** `/?key=...` stays in chat logs and browser history.
  `serve` makes a new one each time it starts. To change the cloud one, delete
  `VIEW_KEY` from `secrets.env` and run `deploy` again.
- **Screenshots count as sharing.** Aliases stay on in them; your job names do too.

If you fork this repository, run `python3 scripts/leakcheck.py --history --authors`
before you push. It looks for e-mail addresses, school host names, keys and the words
in your own `~/.config/slurm-arena/denylist.txt`.

## How it works

```mermaid
flowchart LR
  subgraph cluster [Your login node]
    Q[squeue, sinfo] --> J[status.json]
    A[sacct] --> D[(half-day totals)] --> N[aliases] --> L[leaderboard.json]
    J --> S[serve]
    L --> S
  end
  S -- SSH tunnel --> P[your browser]
  J -. optional .-> W[your Cloudflare Worker]
  L -. optional .-> W
  W -. key .-> P
```

**Collecting.** It runs ordinary read-only Slurm commands as you, with no root, no
daemon on the compute nodes and no access to other people's files.

| Command | Reads | How often |
|---|---|---|
| `squeue -u you` | your running and waiting jobs | every 2 minutes |
| `sacct -u you` | your jobs that ended in the last 24 hours | every 2 minutes |
| `sinfo` | GPUs per node, and how many are in use | every 2 minutes |
| `squeue`, all users | partition, priority, reason, GPUs, end time and nodes; no names or job ids | every 2 minutes, only while a job of yours waits |
| `sacct -u you` | your GPU jobs of the last 14 days, for the usual waits | every 6 hours, only with the leaderboard off |
| `sacct -a` | everyone's GPU jobs: user, partition, state, times, GPUs, nodes | twice a day, only with the leaderboard on |

**Free GPUs** are the idle GPUs on nodes that still have free CPUs. GPUs on
drained, down or fully allocated nodes cannot be scheduled, so they do not count.

**The leaderboard's totals.** Each job is cut at noon and midnight, and *GPUs × time*
is added to its half-day, per person and GPU model. Only those totals are kept, in
one SQLite file; the jobs are thrown away. Every board is a sum over whole
half-days, which is why the arrows can compare it with the period before.

**Updating.** Shortly after each noon and midnight, the collector adds the half-day
that just ended. It also redoes the last three days, because a job that waited in
the queue shows up only once it starts. Older half-days never change and are not
read again. The first run works backwards from today, a week at a time, and picks
up where it stopped if interrupted. A failed update is retried after 30 minutes.

**Storing.** Everything on disk has an age limit, and the database a size limit
(`max_mb`, 100 by default); over it, the oldest leaderboard history goes first.
`./slurm-arena storage` lists what is kept, and `storage --tidy` cleans up at once. It
otherwise happens daily. The cloud keeps only the latest two documents.

| Kept | For |
|---|---|
| leaderboard totals | 370 days |
| waits, as counts per half-day, partition, model and size | 14 days |
| your jobs' ids, expected and real starts | 90 days |
| free GPUs, every 5 minutes | 24 hours |
| your jobs' places in line | 1 hour |

**Showing.** The page arrives with its data inside, about 25 KB in all, and the
leaderboard's code and data load afterwards. It asks for changes every minute while it
is open, gets an empty answer when there are none, and says so when the data is more
than 5 minutes old. Your data is never stored in the browser.

## GPU speeds

"Power" compares each card with an A100 40GB: the geometric mean of the FP16
compute ratio and the memory-bandwidth ratio, from public spec sheets. It
ignores memory size and is a game score, not a benchmark. Cards it does not know
count as 1.00 and are named on the page; set them under `[weights]`, or add a
line to [`slurm_arena/gpus.py`](slurm_arena/gpus.py).

## Development

Python standard library only; no build step. GPU models, titles and translations
are easy first contributions: see [CONTRIBUTING.md](CONTRIBUTING.md).
[CLAUDE.md](CLAUDE.md) maps the code for coding agents and people alike.

```bash
python3 -m unittest discover -s tests -t .
```

Not affiliated with SchedMD or any university. [MIT](LICENSE).
