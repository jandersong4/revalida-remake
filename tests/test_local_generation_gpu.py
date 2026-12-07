import unittest
from types import SimpleNamespace
from src.local_generation_gpu import select_gpu_profile,make_infer_batch

class GPUProfileTests(unittest.TestCase):
    def test_profiles(self):
        for profile,name,cap,size in [('T4','Tesla T4',(7,5),1),('L4','NVIDIA L4',(8,9),4),
                ('G4','NVIDIA RTX PRO 6000 Blackwell Server Edition',(12,0),32),('A100','NVIDIA A100-SXM4-40GB',(8,0),16)]:
            with self.subTest(profile=profile):
                options=select_gpu_profile(profile,name,cap,'12.8',32768,1300)
                self.assertEqual(options['max_num_seqs'],size)
                self.assertGreaterEqual(options['max_model_len'],4500)
                self.assertLess(options['max_model_len'],32768)
                self.assertTrue(options['enable_chunked_prefill'])
        with self.assertRaises(ValueError):select_gpu_profile('L4','T4',(7,5),'12.8',32768,100)
        with self.assertRaises(ValueError):select_gpu_profile('T4','Tesla T4',(7,5),'12.8',32768,100,model_type='gemma2')
        with self.assertRaises(ValueError):select_gpu_profile('G4','RTX PRO 6000 Blackwell',(12,0),'12.6',32768,100)
        with self.assertRaises(ValueError):select_gpu_profile('T4','Tesla T4',(7,5),'12.8',4096,1800)
        self.assertEqual(select_gpu_profile('L4','NVIDIA L4',(8,9),'12.8',8192,100,model_type='gemma2')['dtype'],'bfloat16')

    def test_tokenized_literal_prompts_and_per_item_budgets(self):
        seen=[]
        class Tokenizer:
            def apply_chat_template(self,messages,**kwargs):
                seen.append(messages)
                return [11]+list(messages[0]['content'].encode())+[12]
        class Engine:
            def generate(self,requests,params,**kwargs):
                self.requests=requests;self.params=params
                return [SimpleNamespace(prompt_token_ids=r['prompt_token_ids'],outputs=[SimpleNamespace(
                    text='{}',finish_reason='stop',token_ids=[1,2])]) for r in requests]
        engine=Engine();config={'seed':0,'chat_template_options':{}}
        infer=make_infer_batch(engine,Tokenizer(),config,lambda **kw:kw,lambda **kw:kw,{'type':'object'})
        jobs=[{'question ID':'q1','Revalida ID':'r','prompt':'  SOURCE\n\u00a0','max_tokens':1200},
              {'question ID':'q2','Revalida ID':'r','prompt':'OTHER','max_tokens':1600}]
        result=infer(jobs)
        self.assertEqual(seen,[[{'role':'user','content':j['prompt']}] for j in jobs])
        self.assertEqual([p['max_tokens'] for p in engine.params],[1200,1600])
        self.assertTrue(all(p['temperature']==0 for p in engine.params))
        self.assertEqual([r['question ID'] for r in result],['q1','q2'])
        infer(jobs);self.assertEqual(len(seen),2)  # tokenizer cache

if __name__=='__main__':unittest.main()
