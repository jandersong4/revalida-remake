"""GPU profiles and token-preserving vLLM adapter, shared by local generators."""
import re
from functools import lru_cache

GPU_PROFILES = {
    'T4': {'dtype':'float16', 'gpu_memory_utilization':0.90, 'max_num_seqs':1,
           'max_num_batched_tokens':1024, 'enable_chunked_prefill':True, 'enforce_eager':True},
    'L4': {'dtype':'auto', 'gpu_memory_utilization':0.96, 'max_num_seqs':4,
           'max_num_batched_tokens':2048, 'enable_chunked_prefill':True, 'enforce_eager':False,
           'compilation_config':{'cudagraph_capture_sizes':[1,2,4]}},
    'G4': {'dtype':'auto', 'gpu_memory_utilization':0.92, 'max_num_seqs':32,
           'max_num_batched_tokens':4096, 'enable_chunked_prefill':True, 'enforce_eager':False,
           'compilation_config':{'cudagraph_capture_sizes':[1,2,4,8,16,32]}},
    'A100': {'dtype':'float16', 'gpu_memory_utilization':0.92, 'max_num_seqs':16,
             'max_num_batched_tokens':4096, 'enable_chunked_prefill':True, 'enforce_eager':False,
             'compilation_config':{'cudagraph_capture_sizes':[1,2,4,8,16]}},
}


def select_gpu_profile(profile, gpu_name, capability, cuda_version, native_context, longest_prompt,
                       max_output=3200, requested_context=None, model_type=''):
    if profile not in GPU_PROFILES:
        raise ValueError('GPU_PROFILE deve ser T4, L4, G4 ou A100')
    if profile == 'G4':
        if 'RTX PRO 6000' not in gpu_name or 'Blackwell' not in gpu_name or capability[0] < 12:
            raise ValueError(f'Perfil G4 exige RTX PRO 6000 Blackwell; detectada {gpu_name}')
        if tuple(int(x) for x in (cuda_version or '0.0').split('.')[:2]) < (12,8):
            raise ValueError('G4 exige PyTorch/CUDA com suporte a Blackwell (CUDA >=12.8)')
    elif not re.search(r'\b'+profile+r'\b',gpu_name,re.I):
        raise ValueError(f'Perfil {profile} não corresponde à GPU detectada: {gpu_name}')
    if profile == 'L4' and tuple(capability) != (8,9):
        raise ValueError('Perfil L4 exige Ada SM 8.9')
    if type(native_context) is not int or native_context < 1:
        raise ValueError('Checkpoint não declara contexto válido')
    required = longest_prompt + max_output
    context = requested_context or ((required+255)//256)*256
    context = min(context,native_context)
    if context < required:
        raise ValueError(f'Prompt + reserva de saída exigem {required} tokens; contexto disponível {context}')
    # Allocate the required context instead of the checkpoint's potentially huge native limit.
    options = {**GPU_PROFILES[profile], 'max_model_len':context, 'tensor_parallel_size':1}
    if model_type == 'gemma2':
        if capability[0] < 8:
            raise ValueError('Gemma 2 exige BF16 neste perfil vLLM; selecione L4, G4 ou A100. Não converter para FP16 automaticamente.')
        options['dtype'] = 'bfloat16'
    return options


def make_infer_batch(engine, tokenizer, config, sampling_class, structured_class, schema):
    options = dict(config['chat_template_options'])
    @lru_cache(maxsize=512)
    def encode(prompt):
        return tuple(tokenizer.apply_chat_template([{'role':'user','content':prompt}],
                     tokenize=True,add_generation_prompt=True,return_dict=False,**options))
    def infer_batch(jobs):
        # Content is the literal XLSX cell; tokenization only adds the checkpoint chat template.
        requests = [{'prompt_token_ids':list(encode(job['prompt']))} for job in jobs]
        params = [sampling_class(temperature=0,max_tokens=job['max_tokens'],seed=config['seed'],
                  structured_outputs=structured_class(json=schema)) for job in jobs]
        outputs = engine.generate(requests,params,use_tqdm=False)
        if len(outputs) != len(jobs):
            raise ValueError('Quantidade inesperada de saídas')
        records = []
        for job, request, output in zip(jobs,requests,outputs):
            if list(getattr(output,'prompt_token_ids',[]) or []) != request['prompt_token_ids']:
                raise ValueError('Tokens da solicitação não correspondem ao retorno do motor')
            if len(output.outputs) != 1:
                raise ValueError('Motor deve retornar uma conclusão por solicitação')
            choice = output.outputs[0]
            records.append({'question ID':job['question ID'],'Revalida ID':job['Revalida ID'],
                            'text':choice.text,'finish_reason':choice.finish_reason,
                            'input_tokens':len(request['prompt_token_ids']), 'output_tokens':len(choice.token_ids)})
        return records
    return infer_batch
