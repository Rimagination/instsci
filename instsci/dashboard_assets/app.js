'use strict'
const $ = id => document.getElementById(id)
const token = document.querySelector('meta[name="instsci"]').content
const headers = {'X-InstSci': token}
const text = {
  science:'Science', elsevier:'Elsevier', wiley:'Wiley', acs:'ACS', springer:'Springer',
  running:'进行中', queued:'排队中', waiting:'等待你操作', paused:'已暂停', pausing:'即将暂停',
  canceling:'正在取消', canceled:'已取消', completed:'已完成', failed:'执行出错',
  needs_attention:'待处理', stalled:'已中断', active:'处理中', verified:'已核验',
  unverified:'待复核', missing:'待补取', pending:'未开始', attachments:'已保存附件',
  'ego-lite':'EGO Lite', patchright:'Chrome', auto:'混合出版社', direct:'浏览器直连',
  system:'跟随系统', attached:'已连接外部窗口', unknown:'尚未确认', external:'外部浏览器',
  institution_login:'学校登录', article_challenge:'文章页验证', file_challenge:'PDF 文件页验证',
  article:'打开文章', sso:'机构登录', file:'获取 PDF', verifying:'核验正文',
  saving:'保存清单', starting:'准备浏览器', reconciling:'核对已有文件', retry_delay:'等待重试',
  header_title:'首页题名一致', header_doi:'文首 DOI 一致', no_text:'缺少可核对文本',
  non_article:'疑似附件或非正文', insufficient_identity:'正文身份依据不足',
  doi_in_body:'DOI 可能来自文内引用', incomplete_doi:'DOI 不完整',
  incomplete_pdf:'文件不完整', file_changed:'文件在核验时发生变化',
  conflicting_doi:'文首 DOI 与目标冲突', published:'正式版本', preprint:'预印本',
  accepted_manuscript:'作者接受稿', article_visible:'文章页可见', institution_banner:'页面显示机构信息',
  institution_required:'需要提供订阅机构', sso_required:'需要完成机构登录',
  challenge_or_viewer_timeout:'等待人工验证或阅读器超时', sso_redirect_stalled:'机构登录跳转未完成',
  unknown_publisher:'未能确认出版社，请检查 DOI 或指定出版社', browser_disconnected:'浏览器连接已中断',
  rate_limited:'出版社限流，请稍后补取', publisher_cooldown:'仍在冷却期', user_skipped:'已手动跳过',
  navigation_error:'页面未能加载', pdf_not_captured:'未取得正文文件', access_denied:'网站拒绝访问',
  institution_pdf_entitlement_missing:'此文未显示机构 PDF 权限', timeout:'访问超时',
  not_selected_for_resume:'本次未选入补取范围', transient:'暂时出错', human_action:'需人工处理',
  attention_required:'请检查下载记录'
}
const nameOf = value => Object.hasOwn(text, value) ? text[value] : (value || '—')
const el = (type, content = '', cls = '') => {
  const node = document.createElement(type)
  node.className = cls
  node.textContent = content
  return node
}
function button(title, fn, cls = '') {
  const node = el('button', title, cls)
  const symbol = {'暂停任务':'Pause','继续任务':'Play','复制续跑命令':'Copy','定位标签页':'ExternalLink','跳过此篇':'SkipForward'}[title]
  if (symbol) node.prepend(glyph(symbol))
  node.addEventListener('click', fn)
  return node
}
function badge(value, label = '') {
  const result = el('span', label || nameOf(value), 'badge ' + value)
  result.prepend(glyph(stages[value] || 'Clock3'))
  return result
}
function pair(node, title, detail) { node.append(el('dt', title), el('dd', detail)) }
function info(node, title, description) {
  const label = el('div')
  const heading = el('strong', title)
  heading.prepend(glyph(node.className === 'neutral' ? 'Files' : 'Clock3'))
  label.append(heading, el('p', description))
  node.append(label)
}
let selected = '', report, previous = '', currentFilter = 'all', limit = 60
let timer, loading = false, refreshAgain = false
let expanded = new Set()
const wide = window.matchMedia('(min-width: 840px)')
const dark = window.matchMedia('(prefers-color-scheme: dark)')
const reduce = window.matchMedia('(prefers-reduced-motion: reduce), (forced-colors: active)')
const themeModes = ['system','dark','light']
const themeLabels = {system:'跟随系统',dark:'深色',light:'浅色'}
let theme = 'system'
let compact = false
try {
  const saved = localStorage.getItem('instsci-appearance')
  if (themeModes.includes(saved)) theme = saved
  compact = localStorage.getItem('instsci-sidebar') === 'compact'
} catch {}
const stages = {
  verified:'CircleCheck', completed:'CircleCheck', attachments:'CircleCheck', running:'Loader',
  active:'Loader', paused:'Pause', waiting:'Clock3', canceled:'CircleX', failed:'CircleX',
  missing:'CircleAlert', unverified:'FileSearch', needs_attention:'CircleAlert', stalled:'CircleAlert'
}
function glyph(key) {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  const ref = document.createElementNS(ns, 'use')
  ref.setAttribute('href','/icons.svg#' + key)
  svg.setAttribute('viewBox','0 0 24 24')
  svg.setAttribute('aria-hidden','true')
  svg.classList.add('lucide')
  svg.append(ref)
  return svg
}
function animate(node, steps, duration=220) {
  if (reduce.matches || !node.animate) return
  node.animate(steps, {duration, easing:'cubic-bezier(.22,1,.36,1)'})
}
function enter(node) {
  animate(node,[{opacity:0,transform:'translateY(.65em)'},{opacity:1,transform:'translateY(0)'}])
}
function appearance() {
  const isDark = theme === 'system' ? dark.matches : theme === 'dark'
  document.documentElement.dataset.theme = isDark ? 'dark' : 'light'
  const next = themeModes[(themeModes.indexOf(theme)+1)%themeModes.length]
  const description = '外观' + themeLabels[theme] + '，切换至' + themeLabels[next]
  $('theme').setAttribute('aria-label',description)
  $('theme').title = description
  $('theme').replaceChildren(glyph({system:'Monitor',dark:'Moon',light:'Sun'}[theme]))
}
function resizePanels() {
  const closed = wide.matches && compact
  document.body.classList.toggle('compact',closed)
  $('recent').inert = closed
  $('sidebar').setAttribute('aria-expanded', String(!closed))
  const label = closed ? '展开任务栏' : '收起任务栏'
  $('sidebar').setAttribute('aria-label',label)
  $('sidebar').title = label
}
function positionFilter() {
  const current = $('filters').querySelector('[aria-pressed=true]')
  if (!current || !current.offsetWidth) return
  $('indicator').style.width = current.offsetWidth + 'px'
  $('indicator').style.transform = 'translateX(' + current.offsetLeft + 'px)'
}
function watchOverflow(node) {
  const check = () => {
    node.dataset.fade = node.scrollHeight - node.scrollTop - node.clientHeight > 1 ? '1' : '0'
  }
  node.addEventListener('scroll',check,{passive:true})
  new ResizeObserver(check).observe(node)
  new MutationObserver(check).observe(node,{childList:true,subtree:true,attributes:true,attributeFilter:['open','hidden']})
}
let lastJob = '', lastStage = ''
function ring(success, total, sameJob, attachments) {
  // A partial batch must never show 100%, even when only one of 1,000 is missing.
  const ratio = total ? success / total : 0
  const value = String(ratio < 1 ? Math.min(99, Math.round(100 * ratio)) : 100)
  const before = sameJob ? $('percent').textContent : ''
  const bar = $('progress')
  bar.setAttribute('aria-label',attachments ? '已取得附件的论文占比' : '已核验正文占比')
  bar.setAttribute('aria-valuenow',value)
  bar.setAttribute('aria-valuetext',success + ' / ' + total)
  bar.classList.toggle('steady', !sameJob)
  bar.style.setProperty('--ratio',100 * ratio + '%')
  if (before === value) return
  const digits = Array.from(value, (letter, i) => {
    const node = el('span', letter, 'digit')
    const old = before[before.length - value.length + i]
    if (old && old !== letter) {
      node.dataset.old = old
      animate(node,[{transform:'translateY(100%)'},{transform:'translateY(0)'}],320)
    }
    return node
  })
  $('percent').replaceChildren(...digits)
}
document.querySelectorAll('[data-icon]').forEach(node => node.prepend(glyph(node.dataset.icon)))
$('environment').open = wide.matches
wide.addEventListener('change', () => { $('environment').open = wide.matches; resizePanels() })
dark.addEventListener('change', appearance)
$('theme').onclick = () => {
  theme = themeModes[(themeModes.indexOf(theme)+1)%themeModes.length]
  try { localStorage.setItem('instsci-appearance',theme) } catch {}
  appearance()
  animate($('theme').firstChild, [{transform:'rotate(-30deg) scale(.8)'},{transform:'none'}])
}
$('sidebar').onclick = () => {
  compact = !compact
  try { localStorage.setItem('instsci-sidebar',compact ? 'compact' : 'open') } catch {}
  resizePanels()
}
watchOverflow($('jobs'))
watchOverflow($('content'))
new ResizeObserver(positionFilter).observe($('filters'))
appearance()
resizePanels()
function notify(message) {
  clearTimeout(timer)
  $('toast').textContent = message
  $('toast').hidden = false
  timer = setTimeout(() => { $('toast').hidden = true }, 3600)
}
async function copy(command, source) {
  const original = source.textContent
  if (original === '已复制') return
  try {
    await navigator.clipboard.writeText(command)
    source.replaceChildren(glyph('Check'), '已复制')
    animate(source.firstChild, [{transform:'scale(.6)'},{transform:'scale(1.12)'},{transform:'scale(1)'}])
    notify('已复制命令')
    setTimeout(() => { source.replaceChildren(glyph('Copy'), original) }, 1800)
  }
  catch { window.prompt('复制这条命令', command) }
}
async function send(job, action) {
  if (action === 'cancel' && !confirm('取消这份任务？已经保存的文件会保留。')) return
  if (action === 'skip' && !confirm('跳过 ' + job.progress.doi + '？之后可以单独补取。')) return
  try {
    const res = await fetch('/api/control', {
      method:'POST', headers:{...headers, 'Content-Type':'application/json'},
      body:JSON.stringify({job:job.id, action, wait_id:job.progress.wait_id || ''})
    })
    if (!res.ok) throw Error('changed')
    notify(action === 'focus' ? '已请求切回当前验证标签' : '操作已提交，等待任务响应')
  } catch { notify('操作未生效，请刷新确认当前任务状态') }
  refresh()
}
function select(id) {
  selected = id
  $('keyword').value = ''
  $('content').scrollTop = 0
  currentFilter = 'all'
  limit = 60
  expanded.clear()
  previous = ''
  refresh()
}
const jobName = j => (j.publisher === 'auto' ? '混合出版社' :
  j.publisher === 'acs' ? 'ACS' : (j.publisher || '').replace(/^./, c => c.toUpperCase()))
function renderSide(jobs, chosen, env) {
  $('job-count').textContent = jobs.length
  $('jobs').replaceChildren()
  $('pick').replaceChildren()
  $('pick').hidden = !jobs.length
  for (const job of jobs) {
    const node = button('', () => select(job.id), 'tc-conversation-row')
    const avatar = el('span','','avatar')
    avatar.dataset.state = job.status
    avatar.append(glyph(job.status === 'waiting' ? 'Clock3' : job.publisher === 'auto' ? 'Layers' : 'Files'))
    const lines = el('span','','job-info')
    node.setAttribute('aria-current', String(job.id === chosen))
    const line = el('div', '', 'job-line')
    const title = jobName(job)
    const date = (job.created_at || '').slice(5,16).replace('T',' ')
    const ratio = (job.supplementary_only ? job.completed : job.verified) + ' / ' + job.record_count
    line.append(el('span', title, 'tc-sidebar-row-title'), el('time', date))
    const minor = el('div', '', 'minor')
    minor.append(el('span',nameOf(job.status)), el('span',ratio))
    lines.append(line, minor)
    node.append(avatar,lines)
    $('jobs').append(node)
    $('pick').add(new Option([title, date, ratio].join('   '), job.id, false, job.id === chosen))
  }
  if (!jobs.length) $('jobs').append(el('p', '暂无下载任务', 'subtle'))
  const details = $('environment-list')
  details.replaceChildren()
  pair(details,'首选浏览器',nameOf(env.browser) + (env.available ? '' : '（不可用）'))
  pair(details,'新会话',nameOf(env.planned_route))
  pair(details,'机构设置',env.institution_configured ? '已配置' : '登录时指定')
  pair(details,'可复用会话',env.sessions.filter(s => s.compatible).length + ' 个')
  for (const [key, secs] of Object.entries(env.cooldown_seconds)) {
    pair(details, key + ' 冷却', '约 ' + Math.ceil(secs / 60) + ' 分钟')
  }
  const proxy = env.system_proxy || env.environment_proxy ? '检测到代理设置。' : ''
  $('route-note').textContent = proxy + (env.planned_route === 'direct'
    ? '浏览器直连仍可能受 VPN 或 TUN 影响。校园权限以出版社页面和文件核验为准。'
    : '当前网络出口由系统或现有窗口决定。机构登录状态和文件权限需分别确认。')
}
function updateElapsed() {
  const node = document.querySelector('#attention .elapsed')
  if (!node || document.hidden) return
  const seconds = Math.max(0, Math.floor(Date.now()/1000) - Number(node.dataset.start))
  const label = '已等待 ' + (seconds >= 60 ? Math.floor(seconds/60) + ' 分 ' : '') + seconds % 60 + ' 秒'
  if (node.textContent !== label) node.textContent = label
}
function renderTask(job, papers) {
  const live = job.progress
  $('name').textContent = jobName(job) + (job.supplementary_only ? ' 补充材料' : ' 正文下载')
  const date = (job.created_at || '').slice(0,16).replace('T',' ')
  const sameJob = lastJob === job.id
  $('task-date').replaceChildren(badge(job.status), ...[date, nameOf(job.browser), nameOf(job.network)].map(s => el('span',s)))
  $('job-id').textContent = 'ID ' + job.id
  const controls = $('controls')
  controls.replaceChildren()
  const paused = ['paused','pausing'].includes(job.status)
  if (['running','queued','waiting','paused','pausing'].includes(job.status)) {
    controls.append(button(paused ? '继续任务' : '暂停任务', () => send(job, paused ? 'continue' : 'pause'),'tc-btn-secondary'),
                    button('取消', () => send(job,'cancel'), 'danger'))
  }
  const counts = report.counts
  const total = papers.length
  const success = job.supplementary_only ? counts.attachments : counts.verified
  $('total').replaceChildren(el('strong',success || 0), document.createTextNode(' / ' + total +
    (job.supplementary_only ? ' 篇已取得附件' : ' 篇正文已核验')))
  $('stats').replaceChildren()
  for (const key of ['active','unverified','missing','pending']) {
    if (counts[key]) $('stats').append(el('span',nameOf(key) + ' ' + counts[key]))
  }
  const reused = papers.filter(p => p.recovered).length
  if (reused) $('stats').append(el('span','已复用 ' + reused))
  if (job.manual_waits && !live.wait_id) $('stats').append(el('span','等待人工操作 ' + job.manual_waits + ' 次'))
  ring(success || 0,total,sameJob,job.supplementary_only)
  const alert = $('attention')
  alert.replaceChildren()
  alert.hidden = false
  alert.className = ''
  const actions = el('div', '', 'actions')
  if (live.wait_id && ['waiting','paused','pausing'].includes(job.status)) {
    const where = [nameOf(live.publisher), live.host, live.doi].filter(Boolean).join('  ')
    info(alert, nameOf(live.stage) + (paused ? '，任务已暂停' : '，请在浏览器内完成'),
         where + (live.focus === 'unavailable' ? '，请手动切回浏览器' : ''))
    if (live.wait_started_at) {
      const clock = el('time', '', 'elapsed')
      clock.dataset.start = live.wait_started_at
      clock.setAttribute('aria-live','off')
      alert.firstChild.append(clock)
      updateElapsed()
    }
    actions.append(button('定位标签页',() => send(job,'focus'),'tc-btn-brand'))
    if (live.doi) actions.append(button('跳过此篇',() => send(job,'skip')))
  } else if (['needs_attention','stalled','failed','canceled'].includes(job.status)) {
    const needsSchool = !job.institution_configured && papers.some(p => p.reason === 'institution_required')
    const retry = 'instsci jobs resume ' + job.id + (needsSchool ? ' --institution "你的订阅机构"' : '')
    const onlyUnknown = papers.filter(p => p.status !== 'verified').every(p => p.reason === 'unknown_publisher')
    if (onlyUnknown && counts.missing) {
      info(alert,'请确认未识别条目的出版社','可以重新解析 DOI，或用 --unknown-publisher 指定这些论文的出版社。')
      actions.append(button('复制续跑命令', event => copy(retry + ' --resolve', event.currentTarget),'tc-btn-secondary'))
    } else {
      info(alert,needsSchool ? '需要指定订阅机构，请在命令中替换机构名' : '本次任务已停止，已核验的文件会保留',
           '在终端运行 ' + retry + '，仅补取未通过核验的论文。')
      actions.append(button('复制续跑命令', event => copy(retry, event.currentTarget),'tc-btn-secondary'))
    }
  } else if (job.status === 'paused' || job.status === 'pausing') {
    info(alert, nameOf(job.status), '继续后将在当前浏览器中接着处理。')
    alert.className = 'neutral'
  } else if (job.status === 'running' && live.stage) {
    info(alert,nameOf(live.stage),[live.publisher,live.doi].filter(Boolean).join('  '))
    alert.className = 'neutral'
  } else { alert.hidden = true }
  if (actions.childElementCount) alert.append(actions)
  const stage = [job.id, job.status, live.stage, live.doi].join('/')
  if (stage !== lastStage && !alert.hidden) enter(alert.firstChild)
  if (alert.className === 'neutral') alert.querySelector('strong').firstChild.replaceWith(glyph('Files'))
  lastStage = stage
  lastJob = job.id
}
function renderRow(paper) {
  const row = el('details', '', 'paper')
  row.dataset.key = paper.doi
  const line = el('summary', '', 'columns')
  const citation = el('span', '', 'citation')
  if (paper.title) citation.append(el('strong',paper.title))
  citation.append(el('code',paper.doi))
  line.append(citation, el('span',nameOf(paper.publisher),'publisher'),
              badge(paper.status, paper.category === 'human_action' && paper.status === 'missing' ? '待验证' : ''))
  line.append(glyph('ChevronDown'))
  const details = el('div','','details')
  const list = el('dl')
  pair(list,'文件核验',nameOf(paper.verification || paper.reason || paper.status))
  pair(list,'论文版本',nameOf(paper.version))
  pair(list,'访问线索', [nameOf(paper.network),nameOf(paper.access_signal),
    paper.sso_attempted ? '曾发起机构登录' : '',paper.recovered ? '复用已有文件' : ''].filter(Boolean).join('  '))
  if (paper.waiting_stage) pair(list,'曾等待',nameOf(paper.waiting_stage))
  if (paper.supplementary_count) pair(list,'补充材料',paper.supplementary_count + ' 个')
  details.append(list)
  if (paper.library) {
    const link = el('a','在机构图书馆查找全文')
    link.append(glyph('ArrowUpRight'))
    link.href = paper.library
    link.target = '_blank'
    link.rel = 'noreferrer noopener'
    details.append(link)
  }
  row.append(line,details)
  row.open = expanded.has(paper.doi)
  row.addEventListener('toggle', () => {
    if (!row.isConnected) return
    if (row.open && !expanded.has(paper.doi)) enter(details)
    row.open ? expanded.add(paper.doi) : expanded.delete(paper.doi)
  })
  return row
}
function renderPapers(move = false) {
  if (!report) return
  const q = $('keyword').value.trim().toLowerCase()
  const match = p => !q || [p.title,p.doi,p.publisher].join(' ').toLowerCase().includes(q)
  const filtered = report.papers.filter(p => match(p) && (currentFilter === 'all' ||
    (currentFilter === 'todo' ? ['missing','unverified'].includes(p.status) :
     currentFilter === 'verified' ? ['verified','attachments'].includes(p.status) :
     ['pending','active'].includes(p.status))))
  const list = $('papers')
  const before = new Map()
  if (move && !reduce.matches) {
    for (const row of list.querySelectorAll('details')) {
      before.set(row.dataset.key, row.getBoundingClientRect().top)
    }
  }
  list.replaceChildren(...filtered.slice(0,limit).map(renderRow))
  if (before.size) {
    for (const row of list.children) {
      const from = before.get(row.dataset.key)
      if (from == null) { enter(row); continue }
      const distance = from - row.getBoundingClientRect().top
      if (distance) animate(row,[{transform:'translateY(' + Math.min(96,Math.max(-96,distance)) + 'px)'},{transform:'none'}],250)
    }
  }
  if (!filtered.length) list.append(el('p','没有符合条件的论文','no-match'))
  $('more').hidden = filtered.length <= limit
  for (const item of $('filters').querySelectorAll('button')) item.setAttribute('aria-pressed', item.dataset.filter === currentFilter)
  positionFilter()
}
async function refresh() {
  if (loading) { refreshAgain = true; return }
  loading = true
  const requested = selected
  try {
    const res = await fetch('/api/progress?job=' + encodeURIComponent(requested), {headers, cache:'no-store'})
    if (res.status === 404 && requested) { select(''); return }
    if (!res.ok) throw Error('offline')
    const content = await res.text()
    if (requested !== selected) return
    if (content !== previous) {
      report = JSON.parse(content)
      const current = report.jobs.find(j => j.id === report.selected)
      renderSide(report.jobs,report.selected,report.environment)
      $('initial').hidden = true
      $('empty').hidden = Boolean(current)
      $('task').hidden = !current
      if (current) {
        renderTask(current,report.papers)
        renderPapers()
      }
      previous = content
    }
    $('connection').classList.remove('offline')
    $('sync').textContent = '本机同步  ' + new Date().toLocaleTimeString('zh-CN',{hour12:false})
  } catch {
    $('connection').classList.add('offline')
    $('sync').textContent = '同步中断  正在重试'
    $('initial').textContent = '暂时无法读取本机任务，请检查面板服务。'
  } finally {
    loading = false
    if (refreshAgain) { refreshAgain = false; refresh() }
  }
}
for (const [value, label] of Object.entries({all:'全部', pending:'进行中', verified:'已完成', todo:'待处理'})) {
  const b = button(label, () => { currentFilter = value; limit = 60; renderPapers(true) })
  b.dataset.filter = value
  $('filters').append(b)
}
$('keyword').addEventListener('input', () => { limit = 60; renderPapers() })
$('more').onclick = () => { limit += 60; renderPapers() }
$('pick').onchange = event => select(event.target.value)
$('reload').onclick = () => {
  animate($('reload').firstChild, [{transform:'rotate(0)'},{transform:'rotate(360deg)'}],320)
  refresh()
}
$('copy-example').onclick = () => copy(document.querySelector('.command code').textContent,$('copy-example'))
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh() })
refresh()
setInterval(() => { if (!document.hidden) { updateElapsed(); refresh() } }, 3000)
