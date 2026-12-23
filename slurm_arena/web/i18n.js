'use strict'
// Every visible string, in both languages. t(key, ...args) picks one.
if (localStorage.getItem('theme') === 'light') document.documentElement.dataset.theme = 'light'

const STRINGS = {
  en: {
    other_language: '中文', theme: 'Light / dark', lock: 'Lock',
    jobs_tab: 'Jobs', arena_tab: 'GPU Arena', my_jobs: 'My jobs', failed_h2: 'Failed in the last 24 h',
    running: 'Running', pending: 'Pending', failed: 'Failed 24 h', completed: 'Completed 24 h',
    no_accounting: 'Job accounting (sacct) is not available right now.',
    demo: 'This is a demo. Every person, job and number here is invented.',
    loading: 'Loading…', no_data: 'No data yet. The collector on the cluster has not sent any.',
    updated: a => `Updated ${a} ago`, stale: a => `Data is ${a} old. Is the collector running?`,
    unreachable: m => `Can't reach the server (${m}); showing the last data`,
    no_jobs: 'No running or pending jobs.', none: 'None.', left: a => `${a} left`, at_limit: 'at limit',
    elapsed: a => `${a} elapsed`, waiting: a => `waiting ${a}`, reason: r => `reason: ${r}`, on: 'on',
    last: 'last', exit: 'exit', more_names: n => `${n} more job names`, cut: (n, m) => `Grouped from the latest ${n} of ${m} failures.`,
    pool: p => p === '*' ? 'Free GPUs · all partitions' : `Free GPUs · ${p}`, type: 'Type', free_of: 'Free of total', free_total: 'Free / total',
    free_24h: 'Free, last 24 h', no_gpus: 'No GPUs reported for this partition.', n_free: n => `${n} free`, observed: d => `Observed ${d}`,

    mask: 'Hide names', d3: '3 d', d7: '7 d', d30: '30 d', d180: '6 mo', d365: '1 yr', range: 'Time range', board: 'Board',
    hours: 'Grind', hours_sub: 'Who held GPUs the longest',
    power: 'Power', power_sub: 'Hours weighted by how fast the card is',
    lux: 'Luxury', lux_sub: 'Who used the best cards on average',
    mythic: 'Mythic', legendary: 'Legendary', epic: 'Epic', rare: 'Rare', common: 'Common',
    zone0: ['The Abyss', '16 or more cards on average'], zone1: ['Neon Depths', '8 to 16 cards'],
    zone2: ['Dance Floor', '2 to 8 cards'], zone3: ['Entrance', 'under 2 cards'],
    title_rising: ['Rising Star', r => `Climbed ${r.prev.hours - r.rank.hours} places, more than anyone`],
    title_spare: ['Scavenger', (r, n) => `${n(r.spare)} GPU·h on preemptible partitions, the most`],
    title_night: ['Night Owl', (r, n) => `Submitted ${n(r.night)} times between 0:00 and 6:00, the most`],
    title_phoenix: ['Phoenix', (r, n) => `Preempted ${n(r.preempted)} times, the most, and still going`],
    title_collector: ['Collector', r => `Used ${Object.keys(r.gpus).length} GPU models, the most`],
    title_nail: ['Marathoner', (r, n, dur) => `Ran one job for ${dur(r.longest)}, the longest`],
    title_streak: ['Every Day', () => 'Had a GPU running every single day'],
    title_burst: ['One Big Day', (r, n) => `Over half of the total in one day (${n(r.best_day)} GPU·h)`],
    title_archaeologist: ['Archaeologist', () => 'Spends most hours on Common cards. Old GPUs never die, they just throttle.'],
    title_loyal: ['Loyal', r => `Uses ${Object.keys(r.gpus)[0]} and practically nothing else`],
    new: 'new', same: 'no change', up: n => `up ${n}`, down: n => `down ${n}`,
    summary: (u, h, c) => `${u} people · ${h} GPU·h · ${c} cards busy`,
    until: d => `Up to ${d}, updated twice a day`, partial: ' (history is still being read)',
    show_rest: n => `Show the other ${n}`, board_empty: 'Nobody has qualified for this board yet.',
    board_off: 'No leaderboard yet. The first run can take a while.', board_error: m => `Could not load the leaderboard: ${m}`,
    unranked: 'Unranked', no_usage: 'You used no GPUs in this period', lux_min: (n, h) => `Luxury needs ${n} GPU·h; you have ${h}`,
    first: 'You are first', lux_next: s => `The next one up averages ${s}×`, catch_up: (n, unit, place) => `${n} ${unit} more to catch #${place}`,
    how_power: 'How are cards compared?',
    how_power_text: 'Speed relative to an A100 40GB: the geometric mean of the FP16 compute ratio and the memory-bandwidth ratio. It comes from public spec sheets, ignores memory size, and real training speed will differ.',
    unrated: l => `Not in the table, counted as 1.00: ${l}. Set a value under [weights] in config.ini.`,
    not_utilisation: 'This counts the time GPUs were allocated, not how busy they were.',
    aliased: 'Names are aliases made up on the cluster; real usernames were never sent here. Someone who knows the cluster may still recognise a pattern, so keep this page to yourself.',
    not_aliased: 'This page shows real usernames. Keep it to yourself.',
    only_me: 'Your cluster hides other people’s jobs (PrivateData), so only yours are here.',
    tier: 'Tier', factor: 'Factor', share: 'Share', close: 'Close', avg_cards: 'Average cards', avg_quality: 'Average card', submits: 'Submissions',
    preempted: 'Preempted', longest: 'Longest job', which_cards: d => `Cards used (last ${d})`, heat: 'Average cards per day, last 6 months',
    heat_under: 'under 2 cards', heat_over: '16 or more', player: n => `Player #${n}`,
  },
  zh: {
    other_language: 'English', theme: '浅色 / 深色', lock: '锁定',
    jobs_tab: '我的任务', arena_tab: 'GPU 竞技场', my_jobs: '我的任务', failed_h2: '最近 24 小时失败的任务',
    running: '运行中', pending: '排队中', failed: '24 小时内失败', completed: '24 小时内完成',
    no_accounting: '现在读不到任务记录（sacct）。',
    demo: '这是演示页面，所有的人、任务和数字都是虚构的。',
    loading: '加载中…', no_data: '还没有数据：集群上的采集程序还没发过。',
    updated: a => `${a}前更新`, stale: a => `数据已经是 ${a}前的了，采集程序还在运行吗？`,
    unreachable: m => `连不上服务器（${m}），显示的是上次的数据`,
    no_jobs: '没有运行或排队的任务。', none: '没有。', left: a => `还剩 ${a}`, at_limit: '到时限了',
    elapsed: a => `已运行 ${a}`, waiting: a => `已等 ${a}`, reason: r => `原因：${r}`, on: '节点',
    last: '最近', exit: '退出码', more_names: n => `还有 ${n} 个任务名`, cut: (n, m) => `按最近 ${n} 个失败归类，共 ${m} 个。`,
    pool: p => p === '*' ? '空闲 GPU · 全部分区' : `空闲 GPU · ${p}`, type: '型号', free_of: '空闲占比', free_total: '空闲 / 总数',
    free_24h: '最近 24 小时空闲', no_gpus: '这个分区没有 GPU。', n_free: n => `空闲 ${n}`, observed: d => `采集于 ${d}`,

    mask: '截图打码', d3: '3 天', d7: '7 天', d30: '30 天', d180: '半年', d365: '1 年', range: '时间范围', board: '榜单',
    hours: '卷王榜', hours_sub: '谁占的 GPU 时间最长',
    power: '算力榜', power_sub: '按卡的强弱折算后的时间',
    lux: '豪华榜', lux_sub: '谁平均用的卡最好',
    mythic: '神器', legendary: '传说', epic: '史诗', rare: '稀有', common: '普通',
    zone0: ['深渊底', '平均 16 张卡以上'], zone1: ['霓虹层', '平均 8–16 张'], zone2: ['舞池', '平均 2–8 张'], zone3: ['入口', '平均不到 2 张'],
    title_rising: ['深渊新星', r => `比上一期上升 ${r.prev.hours - r.rank.hours} 名，全场最快`],
    title_spare: ['捡漏王', (r, n) => `在可抢占分区上捡了 ${n(r.spare)} GPU·h，全场最多`],
    title_night: ['夜猫子', (r, n) => `0–6 点提交了 ${n(r.night)} 次，全场最多`],
    title_phoenix: ['打不死的小强', (r, n) => `被抢占 ${n(r.preempted)} 次，全场最多`],
    title_collector: ['显卡收藏家', r => `用过 ${Object.keys(r.gpus).length} 种 GPU，全场最多`],
    title_nail: ['钉子户', (r, n, dur) => `单个任务跑了 ${dur(r.longest)}，全场最长`],
    title_streak: ['全勤玩家', () => '每天都有 GPU 在跑'],
    title_burst: ['一夜爆肝', (r, n) => `最猛的一天就占了总量的一半以上（${n(r.best_day)} GPU·h）`],
    title_archaeologist: ['考古学家', () => '一半以上时间在用普通档的老卡：老卡不死，只是降频'],
    title_loyal: ['专情玩家', r => `几乎只用 ${Object.keys(r.gpus)[0]}`],
    new: '新上榜', same: '名次不变', up: n => `上升 ${n} 名`, down: n => `下降 ${n} 名`,
    summary: (u, h, c) => `${u} 人 · ${h} GPU·h · 平均 ${c} 张卡在跑`,
    until: d => `截至 ${d}，半天更新一次`, partial: '（历史还没读完）',
    show_rest: n => `展开剩下的 ${n} 人`, board_empty: '这个榜还没有人达标。',
    board_off: '还没有榜单数据，第一次统计要等一会儿。', board_error: m => `榜单加载失败：${m}`,
    unranked: '未上榜', no_usage: '这段时间你没有用过 GPU', lux_min: (n, h) => `满 ${n} GPU·h 才能上豪华榜，你现在 ${h}`,
    first: '你就是第一', lux_next: s => `前一名平均用 ${s}× 的卡`, catch_up: (n, unit, place) => `再跑 ${n} ${unit} 就能追上第 ${place} 名`,
    how_power: '算力是怎么折算的',
    how_power_text: '每种卡相对 A100 40GB 的倍数，取“FP16 算力之比”和“显存带宽之比”的几何平均。只看公开规格，不考虑显存大小，和实际训练速度会有出入。',
    unrated: l => `不在规格表里、暂按 1.00 计算：${l}。可以在 config.ini 的 [weights] 里设置。`,
    not_utilisation: '统计的是占用时间，不是利用率。',
    aliased: '名字都是在集群上随机起的代号，真实用户名没有发到这里。但熟悉集群的人仍可能从用量猜出是谁，所以这个页面请只自己看。',
    not_aliased: '这个页面显示的是真实用户名，请只自己看。',
    only_me: '你的集群不公开别人的任务（PrivateData），所以这里只有你自己。',
    tier: '档次', factor: '倍数', share: '占比', close: '关闭', avg_cards: '平均占卡', avg_quality: '平均档次', submits: '提交次数',
    preempted: '被抢占', longest: '最长任务', which_cards: d => `用了哪些卡（最近 ${d}）`, heat: '最近半年，每天平均占几张卡',
    heat_under: '不到 2 张卡', heat_over: '16 以上', player: n => `玩家 #${n}`,
  },
}

let language = 'en'
function chooseLanguage(preferred) {
  const saved = localStorage.getItem('lang')
  const wanted = saved || (preferred && preferred !== 'auto' ? preferred : navigator.language)
  language = String(wanted).toLowerCase().startsWith('zh') ? 'zh' : 'en'
  document.documentElement.lang = language === 'zh' ? 'zh-CN' : 'en'
}
function t(key, ...args) {
  const entry = STRINGS[language][key]
  return typeof entry === 'function' ? entry(...args) : entry
}
chooseLanguage()
