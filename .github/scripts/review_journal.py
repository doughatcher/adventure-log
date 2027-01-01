"""Review the selected public page, build only public inputs, verify deployed bytes."""
import argparse, hashlib, html, os, re, shutil, subprocess, tempfile, time
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError
from xml.etree import ElementTree

ORIGIN = 'https://doughatcher.github.io/adventure-log/'
SESSION = re.compile(r'(courts-of-the-shadow-fey|shard-sea)/(20\d\d-\d\d-\d\d)-([01]\d|2[0-3])[0-5]\d')
PRIVATE = re.compile(r'(?im)^\s*(?:##\s+(?:Transcript|Private|Evidence for review)|(?:recorded_at|audio_file|speaker_affiliations|duration_seconds|active_app|speaker_confidence):|\*\*[^*\n]+:\*\*\s*\[\d+:)|/Users/|icloud drive|Slack [0-9]{10}\.|xox[baprs]-|BEGIN [A-Z ]*PRIVATE KEY|\.m4a\b|<script\b|\{\{[<%]')

def check(condition, message):
    if not condition:
        raise ValueError(message)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def review(root, session, expected):
    match=SESSION.fullmatch(session)
    check(match and re.fullmatch('[a-f0-9]{64}',expected),'expected exact campaign/date-time and SHA-256')
    game,day=match.group(1,2)
    date.fromisoformat(day)
    src=root/'content/sessions'/ (session+'.md')
    check(src.is_file() and not src.is_symlink(),'missing session page')
    raw=src.read_bytes()
    check(sha(raw)==expected,'source changed after review')
    text=raw.decode()
    check(len(raw)<48000 and not PRIVATE.search(text),'private material or unsupported markup')
    parts=text.split('---\n',2)
    check(len(parts)==3 and not parts[0],'bad front matter')
    fields={}
    for line in parts[1].splitlines():
        key,sep,val=line.partition(': ')
        check(sep and key not in fields and key in {'title','date','campaign','generated','location','notes_status'},'unapproved metadata')
        fields[key]=val.strip("'\"")
    check(fields.get('campaign')==game and fields.get('date')==day+'T00:00:00Z','wrong campaign or date')
    check(fields.get('generated')=='false' and fields.get('notes_status')=='complete','unfinished or generated session')
    title=fields.get('title','')
    check(len(title)>=4 and len(parts[2].strip())>=100,'empty journal entry')
    return title

def build(root,out,session,expected,commit,hugo='hugo'):
    check(re.fullmatch('[0-9a-f]{40}',commit),'missing commit')
    title=review(root,session,expected)
    check(not out.exists(),'destination must be new')
    with tempfile.TemporaryDirectory() as tmp:
        stage=Path(tmp)
        for item in ['hugo.toml','data/campaigns.yaml','content','layouts','static']:
            src=root/item
            check(src.exists() and not src.is_symlink(),'missing or linked source')
            files=src.rglob('*') if src.is_dir() else [src]
            for f in files:
                check(not f.is_symlink(),'links are forbidden')
                if f.is_dir():continue
                rel=f.relative_to(root)
                if item in ('content','layouts','static'):
                    check(f.suffix.lower() in {'content':{'.md'},'layouts':{'.html'},'static':{'.jpg','.webp','.png','.css','.svg','.ico'}}[item],'unexpected input type')
                check(f.is_file() and not any(s.startswith('.') for s in rel.parts),'unexpected input')
                if item=='content':
                    check(not re.search(r'(?im)^## Transcript\s*$|^recorded_at:|^\*\*[^*\n]+:\*\*\s*\[\d+:',f.read_text()),'raw transcript found')
                dest=stage/rel
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(f,dest)
        check(review(stage,session,expected)==title,'staged source drift')
        subprocess.run([hugo,'--source',str(stage),'--destination',str(out.resolve()),'--minify','--noBuildLock'],check=True)
    page=out/'sessions'/session/'index.html'
    url=ORIGIN+'sessions/'+session+'/'
    check(page.is_file() and '<h1>'+title+'</h1>' in html.unescape(page.read_text()),'expected heading missing')
    check(url in {n.text for n in ElementTree.parse(out/'sitemap.xml').iter() if n.tag.endswith('}loc')},'missing sitemap entry')
    check(all(not f.is_symlink() and (f.is_dir() or f.suffix in {'.jpg','.webp','.png','.css','.svg','.ico','.html','.xml','.txt'}) for f in out.rglob('*')),'unexpected output')
    # Embed a public revision marker, never a transcript digest.
    with page.open('ab') as f:
        f.write(('\n<!-- approved-journal '+commit+' '+expected+' -->\n').encode())
    return sha(page.read_bytes())

def verify(session,expected,fetch=None,delay=10,attempts=18):
    check(SESSION.fullmatch(session) and re.fullmatch('[a-f0-9]{64}',expected),'invalid verification target')
    url=ORIGIN+'sessions/'+session+'/'
    def read():
        req=Request(url+'?build='+expected,headers={'Cache-Control':'no-cache','Accept-Encoding':'identity'})
        with urlopen(req,timeout=10) as response:
            check(response.url.split('?')[0]==url,'unexpected redirect')
            return response.read(2000000)
    for n in range(attempts):
        try:
            if sha((fetch or read)())==expected:
                print('Verified '+url)
                return
        except (URLError,TimeoutError):
            pass
        if n+1<attempts:time.sleep(delay)
    raise ValueError('live page does not match deployment')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['build','verify'])
    args=parser.parse_args()
    if args.action=='build':
        value=build(Path.cwd(),Path('public'),os.environ['SESSION'],os.environ['APPROVED_SHA256'],os.environ['GITHUB_SHA'])
        print('Rendered SHA-256',value)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as f:print('rendered='+value,file=f)
    else:
        verify(os.environ['SESSION'],os.environ['RENDERED'])
