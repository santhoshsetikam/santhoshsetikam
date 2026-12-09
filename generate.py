#!/usr/bin/env python3
"""Generate an SVG/XML GitHub metrics dashboard from actual GitHub API data.
No third-party dependencies. Requires GITHUB_TOKEN for authenticated requests.
"""
import os,json,urllib.request,urllib.error,datetime,collections,html,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
cfg=json.loads((ROOT/'config.json').read_text())
user=cfg['github_username'].strip(); token=os.getenv('GITHUB_TOKEN','')
if not user or user=='YOUR_GITHUB_USERNAME':sys.exit('Set github_username in config.json first.')
if not token.strip():sys.exit('Set GITHUB_TOKEN to a valid GitHub token before generating metrics.')
max_repos=cfg.get('max_repos',100)
if type(max_repos) is not int or not 1<=max_repos<=100:sys.exit('max_repos must be an integer between 1 and 100.')
def graphql(q,variables):
 req=urllib.request.Request('https://api.github.com/graphql',data=json.dumps({'query':q,'variables':variables}).encode(),headers={'Accept':'application/json','Content-Type':'application/json','Authorization':'Bearer '+token,'User-Agent':'profile-metrics-dashboard'})
 try:
  with urllib.request.urlopen(req,timeout=40) as r: data=json.load(r)
 except urllib.error.HTTPError as e:
  if e.code==401:sys.exit('GitHub rejected the token (HTTP 401). Create a new personal access token and update the PROFILE_METRICS secret.')
  raise
 if data.get('errors'):raise RuntimeError(str(data['errors']))
 return data['data']
def esc(x):return html.escape(str(x),quote=True)
# GitHub GraphQL provides actual aggregate contributions, including private totals if the token has access.
q="""query($login:String!,$from:DateTime!,$to:DateTime!,$maxRepos:Int!){user(login:$login){contributionsCollection(from:$from,to:$to){totalCommitContributions totalPullRequestContributions totalIssueContributions totalPullRequestReviewContributions restrictedContributionsCount contributionCalendar{totalContributions weeks{contributionDays{date contributionCount color}}}} repositories(first:$maxRepos,ownerAffiliations:OWNER,orderBy:{field:UPDATED_AT,direction:DESC}){nodes{isPrivate isFork primaryLanguage{name} stargazerCount}}}}"""
now=datetime.datetime.now(datetime.timezone.utc); start=now-datetime.timedelta(days=365)
data=graphql(q,{'login':user,'from':start.isoformat(),'to':now.isoformat(),'maxRepos':max_repos})
if not data.get('user'):sys.exit('GitHub user not found in GraphQL')
c=data['user']['contributionsCollection'] if data else None
repos=data['user']['repositories']['nodes'] if data else []
langs=collections.Counter(r['primaryLanguage']['name'] for r in repos if r.get('primaryLanguage') and not r['isFork'])
issues=c['totalIssueContributions'] if c else None
prs=c['totalPullRequestContributions'] if c else None
reviews=c['totalPullRequestReviewContributions'] if c else None
commits=c['totalCommitContributions'] if c else None
contrib=c['contributionCalendar']['totalContributions'] if c else None
restricted=c['restrictedContributionsCount'] if c else None
stars=sum(r['stargazerCount'] for r in repos) if c else None
# PR merged, additions/deletions and files changed are not in the contributionsCollection aggregate.
# Never invent these numbers; the source does not provide them.
metrics=[('Commits',commits),('Pull requests',prs),('PR reviews',reviews),('Issues',issues),('Contributions',contrib),('Repo stars*',stars)]
parts=["""<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="800" viewBox="0 0 1000 800" role="img" aria-labelledby="title desc"><title id="title">GitHub engineering metrics</title><desc id="desc">Metrics based on GitHub API contributions over the last 365 days</desc><defs><linearGradient id="bg" x2="1" y2="1"><stop stop-color="#0b1326"/><stop offset="1" stop-color="#183b56"/></linearGradient></defs><rect width="1000" height="800" rx="24" fill="url(#bg)"/><style>text{font-family:Arial,Helvetica,sans-serif}.label{fill:#a6c1da;font-size:18px}.value{fill:#fff;font-size:34px;font-weight:bold}</style>"""]
parts += [f'<text x="48" y="70" fill="#64ead1" font-size="19">ENGINEERING ACTIVITY · LAST 365 DAYS</text><text x="48" y="130" fill="#fff" font-size="37" font-weight="bold">{esc(cfg["display_name"])}</text><text x="48" y="169" fill="#b6c9e2" font-size="21">{esc(cfg["title"])} · @{esc(user)}</text>']
for i,(label,val) in enumerate(metrics):
 x=48+(i%3)*309;y=211+(i//3)*125
 parts += [f'<rect x="{x}" y="{y}" width="287" height="106" rx="16" fill="#1c3351" stroke="#345575"/><text x="{x+19}" y="{y+32}" class="label">{esc(label)}</text><text x="{x+19}" y="{y+79}" class="value">{val if val is not None else "N/A"}</text>']
parts += ['<text x="48" y="500" fill="#fff" font-size="23" font-weight="bold">Contribution calendar</text>']
if c:
 weeks=c['contributionCalendar']['weeks']
 for wi,w in enumerate(weeks[-53:]):
  for di,d in enumerate(w['contributionDays']):
   n=d['contributionCount'];col=['#263a50','#155e63','#0d9488','#2dd4bf','#99f6e4'][min(4,0 if n==0 else 1 if n<3 else 2 if n<6 else 3 if n<10 else 4)]
   parts.append(f'<rect x="{48+wi*17}" y="{525+di*17}" width="13" height="13" rx="2" fill="{col}"/>')
else:parts.append('<text x="48" y="555" fill="#fbbf24" font-size="19">Set GITHUB_TOKEN to enable contribution statistics.</text>')
parts += ['<text x="48" y="685" fill="#fff" font-size="22" font-weight="bold">Primary languages in recent owned repositories</text>']
if langs:
 total=sum(langs.values());pos=48
 for lang,count in langs.most_common(5):
  width=round(900*count/total)
  parts.append(f'<rect x="{pos}" y="708" width="{width}" height="13" fill="{["#5eead4","#60a5fa","#a78bfa","#f59e0b","#fb7185"][len(parts)%5]}"/>');pos+=width
 parts.append(f'<text x="48" y="751" fill="#c5d7e8" font-size="17">{esc(" · ".join(f"{k} {v}" for k,v in langs.most_common(5)))}</text>')
else:parts.append('<text x="48" y="748" fill="#b6c9e2" font-size="17">No language data available</text>')
parts.append(f'<text x="48" y="780" fill="#8eabc4" font-size="14">Updated {now.strftime("%Y-%m-%d %H:%M UTC")} · *Stars across up to 100 recent owned repos · Private data depends on token access</text></svg>')
out=ROOT/'assets'/'metrics.xml';out.write_text(''.join(parts),encoding='utf-8')
(ROOT/'assets'/'metrics.svg').write_text(''.join(parts),encoding='utf-8')
print('Wrote',out)
