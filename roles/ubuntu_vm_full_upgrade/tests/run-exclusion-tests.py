#!/usr/bin/python3
"""Run the real collector and Ansible classifier/apply against /tmp sensors."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import yaml
from exclusion_fixture import provision

REPO=Path(__file__).resolve().parents[3]
ROLE=REPO/'roles/ubuntu_vm_full_upgrade'
CASES={'only':{'unpinned':'\n'.join('Inst '+p+' [1] (2 fixture)' for p in ['grafana','loki','alloy','unpoller'])},
       'other':{'pinned':'Inst ordinary [1] (2 fixture)',
                'unpinned':'Inst grafana [13.3.4] (13.4.1 fixture)\nInst ordinary [1] (2 fixture)'},
       'related':{'pinned':'Inst grafana-foo [1] (2 fixture)',
                  'unpinned':'Inst grafana [13.3.4] (13.4.1 fixture)\nInst grafana-foo [1] (2 fixture)'},
       'same':{'pinned':'Inst unpoller [3.3.1+git] (3.3.1+git fixture)',
               'unpinned':'Inst unpoller [3.3.1+git] (3.3.1+git fixture)'},
       'none':{'unpinned':''},'temp_fail':{},'config_fail':{'config_fail':True},
       'leak':{'pinned':'Inst grafana [13.3.4] (13.4.1 fixture)'},
       'remove':{'pinned':'Remv loki [3.8.0]'},
       'remove_successor':{'pinned':'Remv loki [3.8.0]\nInst loki [3.8.0] (3.8.0 fixture)'},
       'etc_slash':{'etc':'etc/apt/'},
       'existing':{},'config':{'pref':'other'},'etc':{'etc':'custom'},
       'query_fail':{'query_fail':True},'empty':{'installed':{'grafana':''}},
       'absent':{'installed':{'loki':'1:3.8.0'}}, 'unpinned_fail':{'unpinned_rc':100},
       'pinned_fail':{'pinned_rc':100},'other_authy':{},'other_quory':{},'other_ansy':{},
       'malformed':{'pinned':'Inst grafana'},
       'fresh_version_leak':{'installed':{'grafana':'13.3.5'},'pinned':'Inst grafana [13.3.5] (13.4.1 fixture)'}}


def run(name, config, workspace):
 root=workspace/name;root.mkdir();(root/'playbooks').mkdir();provision(root)
 other_host=name.startswith('other_')
 if name=='temp_fail':
  (root/'bin/mktemp').write_text('#!/bin/sh\nexit 1\n');(root/'bin/mktemp').chmod(0o755)
 for source in ROLE.joinpath('files').glob('ubuntu-full-upgrade-*'):
  shutil.copyfile(source,root/source.name)
 (root/'config.json').write_text(json.dumps({'installed':{'grafana':'13.3.4'}} if name=='fresh_version_leak' else config))
 if name=='existing':(root/'preferences').touch()
 env={**os.environ,'EXCLUSION_ROOT':str(root),'PATH':str(root/'bin')+':'+os.environ['PATH'],
      'UBUNTU_PIN_PREFERENCES':str(root/'preferences'),'ANSIBLE_PIPELINING':'true'}
 products=yaml.safe_load((ROLE/'defaults/main.yml').read_text())['ubuntu_vm_full_upgrade_weekly_packages']
 cmd=['bash',str(root/'ubuntu-full-upgrade-simulate.sh')]+([] if other_host else products)
 raw=subprocess.run(cmd,env=env,text=True,capture_output=True,check=True)
 data=json.loads(raw.stdout);(root/'observation.json').write_text(raw.stdout)
 assert data['simulation']['hold']==['grafana']
 if name in ['other','related']:
  assert len(data['unpinned']['inst_detail'])==2
 calls=[json.loads(line) for line in (root/'calls.jsonl').read_text().splitlines()]
 assert sum(c[0]=='apt-get' and c[1]==['update'] for c in calls)==1
 assert sum(c[0]=='apt-get' and '-s' in c[1] for c in calls)==(1 if other_host or name in ['existing','config','etc','query_fail','empty','temp_fail','config_fail'] else 2)
 if other_host:assert not any(c[0] in ['apt-config','dpkg-query'] for c in calls)
 if (root/'pins.jsonl').exists():
  for line in (root/'pins.jsonl').read_text().splitlines():
   path,content=json.loads(line);assert not Path(path).parent.exists()
   assert 'Pin-Priority: 999' in content and '1001' not in content
   installed=config.get('installed',{'grafana':'13.3.4','loki':'1:3.8.0','alloy':'1.23.0-1','unpoller':'3.3.1+git'})
   if name=='fresh_version_leak':installed={'grafana':'13.3.4'}
   assert content==''.join(f'Package: {p}\nPin: version {v}\nPin-Priority: 999\n\n' for p,v in installed.items())
   if name=='absent': assert 'Package: grafana' not in content
 defaults=yaml.safe_load((ROLE/'defaults/main.yml').read_text())
 vars_={**defaults,'inventory_hostname':name[len('other_'):] if other_host else 'monnie',
        'ubuntu_vm_full_upgrade_sim':data,'ubuntu_vm_full_upgrade_nonapt_results':[],
        'ubuntu_vm_full_upgrade_expected_codename':'','ansible_facts':{'distribution_release':'fixture','date_time':{'iso8601_basic_short':'fixture'}},
        'ubuntu_vm_full_upgrade_product_impact_block':'','ubuntu_vm_full_upgrade_product_impact':[],
        'ubuntu_vm_full_upgrade_effective_operation':'inspect',
        'ubuntu_vm_full_upgrade_reboot_required':False,'ubuntu_vm_full_upgrade_postreboot_criticals':[],
        'ubuntu_vm_full_upgrade_ansible_managed_by':'apt'}
 report=next(t for t in yaml.safe_load((ROLE/'tasks/main.yml').read_text()) if 'block' in t)['block']
 report_task=next(t for t in report if t['name']=='Save per-host report')
 render_tasks=[t for t in report if t['name'] in ['Build per-package version detail block for notifications',
                                                               'Build per-product impact block (with versions) for notifications']]
 inspect_notice=next(t for t in report if t['name']=='Send per-node report notification')
 summary=next(t for t in yaml.safe_load((ROLE/'tasks/reboot_local.yml').read_text())[0]['block'] if t['name']=='Send apply summary notification')
 inspect_notice['vars']['fixture_notice_kind']='inspect'
 summary['vars']['fixture_notice_kind']='apply'
 notify=root/'roles/common_slack/tasks';notify.mkdir(parents=True)
 (notify/'notify.yml').write_text(yaml.safe_dump([{'name':'Capture actual notification body', 'ansible.builtin.copy':{
   'dest':str(root/'{{ fixture_notice_kind }}.json'),'mode':'0600',
   'content':"{{ {'message':slack_message,'channel':slack_channel,'status':slack_status} | to_json }}"}}]))
 vars_['ubuntu_vm_full_upgrade_report_dir']=str(root)
 play=[{'hosts':'localhost','connection':'local','gather_facts':False,'vars':vars_,'tasks':[
  {'name':'Actual classification','ansible.builtin.import_tasks':str(ROLE/'tasks/classify.yml')},*render_tasks,
  {'name':'Actual weekly notice','ansible.builtin.import_tasks':str(ROLE/'tasks/weekly_notice.yml')},report_task,inspect_notice,summary,
  {'name':'Save outcome','ansible.builtin.copy':{'dest':str(root/'result.json'), 'mode':'0600',
   'content':"{{ {'status':ubuntu_vm_full_upgrade_status,'reason':ubuntu_vm_full_upgrade_status_reason,'notice':ubuntu_vm_full_upgrade_product_impact_block} | to_json }}"}}]}]
 pb=root/'playbooks/check.yml';pb.write_text(yaml.safe_dump(play,sort_keys=False))
 p=subprocess.run(['ansible-playbook','-i','localhost,',str(pb)],env=env,text=True,capture_output=True)
 (root/'ansible.log').write_text(p.stdout+p.stderr);assert p.returncode==0,root
 result=json.loads((root/'result.json').read_text())
 expected='BLOCKED' if name in ['leak','remove','remove_successor','existing','config','etc','query_fail','empty','unpinned_fail','pinned_fail','malformed','temp_fail','config_fail'] else 'REVIEW_REQUIRED' if name in ['related','same'] else 'UPGRADE_READY' if name=='other' or other_host else 'NO_UPDATES'
 assert result['status']==expected,(name,result,root)
 if not other_host and name!='none':assert '月次では版を変えない' in result['notice']
 assert 'None' not in result['notice']
 for kind in ['inspect','apply']:
  message=json.loads((root/(kind+'.json')).read_text())['message']
  assert ('月次では版を変えない' in message)==(not other_host and name!='none'),(name,kind,message)
  assert '\\n' not in message
  if name=='only':assert 'install=0 remove=0' in message and 'grafana 1 → 2' in message
  if name=='other':assert 'install=1 remove=0' in message
 if name=='only':
  saved=json.loads(next(root.glob('monnie_*.json')).read_text());assert not saved['inst'] and len(saved['weekly_handled'])==4
 if name=='same': assert 'unpoller' in data['simulation']['inst']
 if name in ['other','related']:
  saved=json.loads(next(root.glob('monnie_*.json')).read_text())
  assert [row['name'] for row in saved['weekly_handled']]==['grafana']
  assert saved['inst']==(['ordinary'] if name=='other' else ['grafana-foo'])
  if name=='related': assert saved['inst_important']==['grafana-foo']
 if other_host:return
 # Actual prepare task, with a fixture lock as held by apply. No update command is allowed here.
 (root/'lock').mkdir()
 if name=='fresh_version_leak': (root/'config.json').write_text(json.dumps(config))
 vars_.update({'ubuntu_vm_full_upgrade_pin_helper':str(root/'ubuntu-full-upgrade-pin.py'),
               'ubuntu_vm_full_upgrade_preferences':str(root/'preferences')})
 prepare=[{'hosts':'localhost','connection':'local','gather_facts':False,'vars':vars_,'environment':{'PATH':env['PATH']},'tasks':[
  {'name':'Actual apply preflight', 'block':[{'name':'Prepare','ansible.builtin.include_tasks':str(ROLE/'tasks/prepare_pin.yml')}],
   'always':[{'name':'Cleanup','ansible.builtin.file':{'path':'{{ ubuntu_vm_full_upgrade_pin_dir.path }}','state':'absent'}}]}]}]
 pb.write_text(yaml.safe_dump(prepare,sort_keys=False))
 p=subprocess.run(['ansible-playbook','-i','localhost,',str(pb)],env=env,text=True,capture_output=True)
 (root/'prepare.log').write_text(p.stdout+p.stderr)
 if name=='fresh_version_leak':
  snapshots=[json.loads(x)[1] for x in (root/'pins.jsonl').read_text().splitlines()]
  assert '13.3.4' in snapshots[0] and '13.3.5' in snapshots[-1]
 assert (p.returncode!=0)==(name in ['leak','remove','remove_successor','existing','config','etc','query_fail','empty','pinned_fail','fresh_version_leak','malformed','config_fail']),root
 calls_after=[json.loads(line) for line in (root/'calls.jsonl').read_text().splitlines()]
 assert sum(c[0]=='apt-get' and c[1]==['update'] for c in calls_after)==1
 for line in (root/'pins.jsonl').read_text().splitlines() if (root/'pins.jsonl').exists() else []:
  assert not Path(json.loads(line)[0]).parent.exists()
 if p.returncode==0 and name!='temp_fail':
  snapshots=[json.loads(line) for line in (root/'pins.jsonl').read_text().splitlines()]
  assert len(snapshots)==2 and snapshots[0][0]!=snapshots[1][0]
  assert snapshots[0][1]==snapshots[1][1]


if __name__=='__main__':
 expected={v['package'] for v in yaml.safe_load((REPO/'roles/monnie_package_update/defaults/main.yml').read_text())['monnie_package_update_products'].values()}
 assert set(yaml.safe_load((ROLE/'defaults/main.yml').read_text())['ubuntu_vm_full_upgrade_weekly_packages'])==expected
 workspace=Path(tempfile.mkdtemp(prefix='monthly-exclusion-'));print(workspace,flush=True)
 failed=[]
 with ThreadPoolExecutor(max_workers=4) as pool:
  futures={pool.submit(run,n,c,workspace):n for n,c in CASES.items()}
  for f in as_completed(futures):
   try:f.result();print('PASS',futures[f],flush=True)
   except Exception as e:failed.append(futures[f]);print('FAIL',futures[f],repr(e),flush=True)
 print(len(CASES)-len(failed),'/',len(CASES),flush=True)
 raise SystemExit(bool(failed))
