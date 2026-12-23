<p align="center"><img src="docs/hero.png" alt="Slurm Arena" width="860"></p>

<p align="center">
  <a href="https://fengyee.github.io/slurm-arena/"><b>在线演示</b></a> ·
  <a href="#在你的集群上用">安装</a> ·
  <a href="#隐私">隐私</a> ·
  <a href="README.md">English</a>
</p>

我的任务挂了没？有空闲的 A100 吗？到底是谁把卡都占了？打开手机，三个问题一次看完。

![榜单、个人详情和浅色主题，全部是虚构数据](docs/screenshot.zh-CN.png)

- **我的任务**：正在跑的、在排队的（以及为什么排队）、昨晚失败的。
- **空闲 GPU**：按型号和分区列出，附最近 24 小时的变化。
- **GPU 竞技场**：三个榜，时间从 3 天到 1 年。有显卡稀有度、“捡漏王”“钉子户”等称号、每个人的热力图，还会告诉你离上一名差多少。
- **默认私密**：数据留在集群上，要有 key 才能看；别人只显示为 “Neon Fox 42” 这样的代号。
- **不用安装**：只用 Python 标准库，不需要 root 或管理员。

*图里的人和任务全是虚构的。*

> [!WARNING]
> **只能自己看。** 榜单会读取别人的任务记录。你在集群上看得到，不等于可以公开。
> 使用前请先确认学校或机构的规定；不要公开页面或链接，不要提交真实数据。详见[隐私](#隐私)。

## 先试试

打开[在线演示](https://fengyee.github.io/slurm-arena/)，或者自己运行（不需要 Slurm）：

```bash
uvx --from git+https://github.com/Fengyee/slurm-arena slurm-arena demo
```

## 在你的集群上用

在登录节点上运行：

```bash
git clone https://github.com/Fengyee/slurm-arena && cd slurm-arena
./slurm-arena init        # 生成 config.ini，并告诉你这个集群支持哪些功能
./slurm-arena serve       # 每 2 分钟采集一次，并告诉你怎么打开
```

`serve` 只监听登录节点本机，你通过 SSH 隧道访问，数据不离开集群。**推荐这种方式。**

想在 `serve` 没开时也继续采集，运行 `./slurm-arena install-cron`。有些集群的登录节点重启后会清空 crontab；如果页面提示数据太旧，重新运行一次即可。

### 集群需要满足什么

只要是 Slurm 集群就能用，不限 GPU 型号。`./slurm-arena check` 会逐项检查，而且不读取任何人的任务。

| 功能 | 需要 |
|---|---|
| 基本功能 | 登录节点上有 Python 3.9 以上、`squeue` 和 `sinfo` |
| 空闲 GPU | GPU 按常规方式配置为 `gres/gpu` |
| 最近失败的任务 | 有任务记录：`sacct` 加 slurmdbd |
| 榜单 | 另外需要 `AccountingStorageTRES` 包含 `gres/gpu`，且 `PrivateData` 没有隐藏别人的任务 |
| 后台采集 | 登录节点能用 `crontab`；不能用的话，只在 `serve` 运行时采集 |
| Cloudflare 页面 | Node.js 20 和免费的 Cloudflare 账号 |

缺哪一项，只影响对应的功能：没有任务记录，也能看排队情况和空闲 GPU；纯 CPU 集群也能看自己的任务。

**GPU 型号不一样？** 型号是从你的集群读出来的，不是写死的。内置约 60 条规则，能识别 NVIDIA、AMD 的常见显卡和 MIG 切片，各种写法基本都认（`a100`、`nvidia_a100`、`A100-SXM4-80GB`）。不认识的卡照样计入 GPU 小时，在算力榜上按 1.00 计算，并在页面上列出。可以在 `config.ini` 里设置它的速度：

```ini
[weights]
my-new-gpu = 1.5
```

如果你的集群只记录了 GPU 数量、没记录型号，会按任务所在的第一个节点来推断。

### 榜单

默认关闭。在 `config.ini` 的 `[leaderboard]` 里设 `enabled = yes` 才会打开。

- **三个榜**：卷王榜（GPU 小时）、算力榜（按卡的强弱折算）、豪华榜（平均用的卡有多好），时间从 3 天到 1 年。
- **第一次运行**：最多读一年的 `sacct` 记录，每次查一周，一次只发一个查询。在一个繁忙的大集群上不到 15 分钟；如果你的集群比较慢，可以调小 `history_days`。
- **占用空间**：只存“每人 × 每种 GPU × 每半天”的合计，几百人一年也只有几 MB。
- **统计的是占用时间**，不是利用率。
- **榜上只有你自己？** 说明你的集群不公开别人的任务（`PrivateData`）。这是管理规定，请不要绕过。

### 用 Cloudflare 在手机上看（可选）

页面会放在**你自己的**免费 Cloudflare 账号里，要有 key 才能打开。这意味着数据会离开学校；如果不确定是否允许，请用 `serve`。

1. 在 Cloudflare 打开一次 *Workers & Pages*，让账号获得 `workers.dev` 地址。然后用 “Edit Cloudflare Workers” 模板创建 API token，并加上 *Account → D1 → Edit* 权限。
2. 把两个值写进 `~/.config/slurm-arena/secrets.env`，并运行 `chmod 600` 设为仅自己可读：
   ```
   CLOUDFLARE_API_TOKEN=...
   CLOUDFLARE_ACCOUNT_ID=...
   ```
3. 装好 Node.js 20 以上，运行 `./slurm-arena deploy`。它会先列出要上传的内容，等你确认，最后给出解锁链接。
4. 运行 `./slurm-arena install-cron`。

`./slurm-arena purge-cloud` 会清空云端数据。请先运行 `uninstall-cron`，否则下次采集又会上传。Cloudflare 自己会保留 7 天（付费版 30 天）的数据库还原点，只有你的账号能用。

## 隐私

| | `serve` | Cloudflare |
|---|---|---|
| 数据在哪 | 你的 home 目录 | 还有你的 Cloudflare 账号 |
| 谁能打开页面 | 有 key 且能登录该节点的人 | 有 key 的人 |
| 你的任务编号、分区、状态、GPU 数 | 显示 | 上传 |
| 你的任务名 | 显示，除非 `job_names = no` | 上传，除非 `job_names = no` |
| 节点名 | 默认隐藏，`node_names = yes` 才显示 | 默认不上传，`node_names = yes` 才上传 |
| 别人的用户名 | **换成随机代号** | **上传前就在集群上换成代号** |
| 别人用的节点 | 会读取，不保存 | 从不上传 |
| 别人的任务名、真实姓名、账户 | 从不读取 | 从不读取 |

- **自己核对**：`./slurm-arena show status` 和 `show leaderboard` 会打印页面收到的全部内容。
- **代号不等于匿名。** 熟悉集群的人能从用量猜出 “Neon Fox 42” 是谁，请把这个页面当作个人信息对待。
- **收紧设置后，下次采集就生效。** 关掉榜单，或从真实用户名改回代号，旧榜单会从本地和云端一起撤下。
- **`names = real`** 会显示真实用户名，只有确定允许时才用。
- **链接就是密码。** `/?key=...` 会留在聊天记录和浏览器历史里。`serve` 每次启动都会换新 key。要更换云端的 key，从 `secrets.env` 删掉 `VIEW_KEY`，再重新 `deploy`。
- **截图也算分享。** 截图里别人仍是代号，但你的任务名会露出来。

如果你 fork 了这个仓库，推送前请先运行 `python3 scripts/leakcheck.py --history --authors`。它会查找邮箱、学校主机名、key，以及你写在 `~/.config/slurm-arena/denylist.txt` 里的词。

## 工作原理

**采集**：以你自己的身份运行普通的只读 Slurm 命令。不需要 root，不在计算节点上装任何东西，也不碰别人的文件。

| 命令 | 读什么 | 多久一次 |
|---|---|---|
| `squeue -u 你` | 你正在跑和排队的任务 | 每 2 分钟 |
| `sacct -u 你` | 你最近 24 小时结束的任务 | 每 2 分钟 |
| `sinfo` | 每个节点有几张 GPU、用了几张 | 每 2 分钟 |
| `sacct -a` | 所有人的 GPU 任务：用户、分区、状态、时间、GPU、节点 | 每天两次，仅在打开榜单时 |

**空闲 GPU** 只算还有空闲 CPU 的节点上没人用的卡。维护中、宕机或 CPU 已占满的节点调度不上去，所以不算。

**整理**：每个任务在中午和午夜处切开，把“GPU 数 × 时间”按人、按型号累加到对应的半天里。SQLite 里只存这些合计，不保存任务本身。每个榜都是若干个完整半天的总和，所以能和上一个周期比较名次。

**更新**：每天中午和午夜过后，补上刚结束的那半天，并重算最近三天，因为排队的任务要等开始运行后才会出现在记录里。更早的数据不会再变，也不会重读。第一次运行从今天往回读，每次一周，中断后会接着读。更新失败则 30 分钟后重试。

**显示**：页面打开时每分钟检查一次新数据；数据超过 5 分钟没更新就会提示。

## 其他

- **算力折算**：以 A100 40GB 为 1，取 FP16 算力之比和显存带宽之比的几何平均，数据来自公开规格。这是游戏分数，不是跑分。不认识的卡按 1.00 计算，并会在页面上列出；可以在 `[weights]` 里设置。
- **开发**：只用 Python 标准库，没有构建步骤。运行测试：`python3 -m unittest discover -s tests -t .`。代码结构见 [CLAUDE.md](CLAUDE.md)，参与方式见 [CONTRIBUTING.md](CONTRIBUTING.md)。

本项目与 SchedMD 和任何大学无关。[MIT](LICENSE) 许可。
