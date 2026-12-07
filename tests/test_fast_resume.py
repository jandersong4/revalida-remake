import json
import ast
from pathlib import Path

import pytest
from openpyxl import load_workbook
from test_drive_new_original import ROOT, namespace


@pytest.fixture
def campaign(tmp_path):
    ns = namespace();ns['MODEL_ID']='org/model'
    folder=tmp_path/'results/model';folder.mkdir(parents=True)
    row=('revalida_2025_1','2025','Questão antiga','A','Prompt antigo','original',None)
    item={'question ID':row[0],'Revalida ID':row[1]}
    inputs={'original':{'path':str(tmp_path/'original.xlsx'),'items':[item]}}
    exams={'original':[row]}
    config={'model':'org/model','revision':'commit','engine':{'seed':0},'batching':{'size':4}}
    ns['RESPONSE_TABLES']={'original':{'records':{},'accepted':{}}}
    ns['save_workbook'](ns['output_path'](folder,'original'),'original',[row],{row[0]:('D','Resposta antiga')})
    return ns,folder,config,inputs,exams


def forbidden(*args,**kwargs):raise AssertionError('Auditoria executada no caminho normal')


def test_complete_ids_require_no_history_hashes_or_registry(campaign):
    ns,folder,config,inputs,exams=campaign
    ns['sha256']=ns['read_json']=ns['load_history']=ns['read_saved']=ns['audit_read_exams']=forbidden
    assert ns['resume_plan'](folder,inputs,exams)=={'original':set()}
    ns['run_campaign'](folder,config,inputs,exams,forbidden,forbidden,4096,resume_state=ns['RESUME_STATE'])


def test_new_ids_only_and_old_metadata_preserved(campaign):
    ns,folder,config,inputs,exams=campaign
    old=exams['original'][0]
    changed=(old[0],old[1],'Conteúdo alterado','B','Prompt alterado',old[5],None)
    new=('revalida_2025_2','2025','Questão nova','C','Prompt novo','original',None)
    exams={'original':[changed,new]}
    inputs={'original':{'path':inputs['original']['path'],'items':[
        {'question ID':row[0],'Revalida ID':row[1]} for row in exams['original']]}}
    assert ns['resume_plan'](folder,inputs,exams)=={'original':{new[0]}}
    ns['load_history']=ns['read_saved']=ns['audit_read_exams']=forbidden
    calls=[]
    def infer(jobs):
        calls.extend(jobs)
        return [{'text':'{"answer":"C","justification":"Nova"}','finish_reason':'stop'} for _ in jobs]
    ns['run_campaign'](folder,config,inputs,exams,infer,lambda p:1,4096,resume_state=ns['RESUME_STATE'])
    assert [job[0] for job in calls]==['Prompt novo']
    book=load_workbook(ns['output_path'](folder,'original'),read_only=True)
    rows=list(book.active.values);book.close()
    assert rows[1][:6]==old[:6]
    assert rows[1][6:8]==('D','Resposta antiga')
    assert rows[2][6:8]==('C','Nova')
    ns['resume_plan'](folder,inputs,exams)
    ns['run_campaign'](folder,config,inputs,exams,infer,lambda p:1,4096,resume_state=ns['RESUME_STATE'])
    assert len(calls)==1
    assert list((folder/'runs').glob('*/attempts/original/revalida_2025_2/1.json'))


def test_blank_answer_stays_pending(campaign):
    ns,folder,config,inputs,exams=campaign
    ns['RESPONSE_TABLES']['original']={'records':{},'accepted':{}}
    ns['save_workbook'](ns['output_path'](folder,'original'),'original',exams['original'],{})
    assert ns['resume_plan'](folder,inputs,exams)['original']=={exams['original'][0][0]}


def test_zero_pending_skips_gpu_and_dependencies():
    n=json.loads((ROOT/'data/drive/Answer Questions Local.ipynb').read_text())
    context={'PENDING_COUNT':0}
    for c in n['cells']:
        s=''.join(c['source'])
        if s.startswith('if PENDING_COUNT:'):exec(s,context)
    assert 'torch' not in context and 'engine' not in context and 'subprocess' not in context


def test_audit_is_optional_and_validates_saved_content(campaign):
    ns,folder,config,inputs,exams=campaign
    row=exams['original'][0];changed=(row[0],row[1],'Alterada',*row[3:])
    ns['audit_read_exams']=lambda root:({'original':[changed]},inputs)
    issues=ns['audit_campaign'](folder.parent.parent,folder,config)
    assert any('mudou' in issue['erro'] for issue in issues)
