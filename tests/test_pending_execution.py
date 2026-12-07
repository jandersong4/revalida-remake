from test_fast_resume import campaign, forbidden


def test_new_version_does_not_reopen_complete_versions(campaign):
    ns,folder,config,inputs,exams=campaign
    row=('revalida_2025_2','2025','Nova','B','Prompt novo','original',None)
    current={**inputs,'new_original':{'path':'new_original.xlsx','items':[{'question ID':row[0],'Revalida ID':row[1]}]}}
    exams={**exams,'new_original':[row]}
    ns['resume_plan'](folder,current,exams)
    ns['read_response_table']=ns['load_history']=ns['read_saved']=forbidden
    calls=[]
    def infer(jobs):
        calls.extend(jobs)
        return [{'text':'{"answer":"B","justification":"Nova"}','finish_reason':'stop'} for _ in jobs]
    ns['run_campaign'](folder,config,current,exams,infer,lambda p:1,4096,resume_state=ns['RESUME_STATE'])
    assert len(calls)==1
