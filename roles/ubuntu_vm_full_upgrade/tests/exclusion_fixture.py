"""Local-only package sensors shared by monthly fixtures."""
from pathlib import Path

STUB = r'''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
r=Path(os.environ.get('EXCLUSION_ROOT', os.environ.get('MONTHLY_FIXTURE_ROOT')))
c=json.loads((r/'config.json').read_text()) if (r/'config.json').exists() else {}
a=sys.argv[1:]; name=Path(sys.argv[0]).name
with (r/'calls.jsonl').open('a') as f: f.write(json.dumps([name,a])+'\n')
if name=='apt-config':
 print('dIR::eTC "'+c.get('etc','etc/apt')+'";\nDir::Etc::Preferences "'+c.get('pref','preferences')+'";')
 if c.get('config_fail'): sys.exit(2)
elif name=='dpkg-query':
 if c.get('query_fail'): sys.exit(2)
 for pkg,ver in c.get('installed', {'grafana':'13.3.4','loki':'1:3.8.0','alloy':'1.23.0-1','unpoller':'3.3.1+git'}).items():
  print(pkg+'|installed|'+ver)
elif name=='apt-mark':
 assert a==['showhold']; print('grafana')
elif name=='apt-cache': pass
elif name=='apt-get':
 pinned=[x.split('=',1)[1] for x in a if x.startswith('Dir::Etc::Preferences=')]
 if '-s' in a:
  if pinned:
   p=Path(pinned[0]); assert p.exists()
   assert p.parent.stat().st_mode & 0o777 == 0o700
   with (r/'pins.jsonl').open('a') as f: f.write(json.dumps([str(p),p.read_text()])+'\n')
  print(c.get('pinned','') if pinned else c.get('unpinned','Inst grafana [13.3.4] (13.4.1 fixture)'))
  sys.exit(c.get('pinned_rc',0) if pinned else c.get('unpinned_rc',0))
 elif 'full-upgrade' in a:
  (r/'apt.json').write_text(json.dumps({'args':a,'locked':(r/'lock').exists(),
     'pin_content':Path(pinned[0]).read_text() if pinned else ''}))
  if pinned:
   assert Path(pinned[0]).exists()
  sys.exit(int(os.environ.get('MONTHLY_FIXTURE_RC','0')))
'''


def provision(root):
    (root/'bin').mkdir(exist_ok=True)
    for name in ['apt-get','apt-cache','apt-config','dpkg-query','apt-mark']:
        p=root/'bin'/name
        p.write_text(STUB)
        p.chmod(0o755)
