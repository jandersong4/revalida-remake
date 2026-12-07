if hf_token:
    os.environ["HF_TOKEN"] = hf_token

import torch
from huggingface_hub import HfApi
from vllm import LLM, SamplingParams
from transformers import AutoConfig, AutoTokenizer

if not torch.cuda.is_available():
    raise RuntimeError("Ative um runtime com GPU CUDA antes de carregar o modelo.")

free_bytes, total_bytes = torch.cuda.mem_get_info()
print(f"GPU: {torch.cuda.get_device_name(0)}")
print(f"VRAM livre antes do modelo: {free_bytes / 2**30:.1f} de {total_bytes / 2**30:.1f} GiB")
print(f"vLLM: {package_version('vllm')}")
if EXPECTED_GPU_NAME and EXPECTED_GPU_NAME.lower() not in torch.cuda.get_device_name(0).lower():
    raise RuntimeError(
        f"GPU conectada: {torch.cuda.get_device_name(0)} "
        f"({total_bytes / 2**30:.1f} GiB). Esta campanha foi configurada para "
        f"{EXPECTED_GPU_NAME}. Selecione esse acelerador no Colab, reinicie o runtime "
        "e execute o notebook desde o início."
    )

if GPU_PROFILE == "L4":
    gpu_name = torch.cuda.get_device_name(0)
    if not re.search(r"\bL4\b", gpu_name, flags=re.IGNORECASE):
        raise RuntimeError(f"O perfil L4 exige NVIDIA L4; GPU recebida: {gpu_name}.")
    if torch.cuda.get_device_capability(0) != (8, 9):
        raise RuntimeError("O dispositivo do perfil L4 deve usar a arquitetura Ada SM 8.9.")

# G4 é o nome da máquina no Colab; o dispositivo CUDA é RTX PRO 6000 Blackwell.
if GPU_PROFILE == "G4":
    gpu_name = torch.cuda.get_device_name(0)
    capability = torch.cuda.get_device_capability(0)
    if "Blackwell" not in gpu_name or capability[0] < 12:
        raise RuntimeError(f"O perfil G4 exige RTX PRO 6000 Blackwell; GPU recebida: {gpu_name}.")
    cuda_version = tuple(int(part) for part in (torch.version.cuda or "0.0").split(".")[:2])
    if cuda_version < (12, 8):
        raise RuntimeError(
            f"G4/Blackwell exige PyTorch com CUDA 12.8 ou superior; encontrado {torch.version.cuda}. "
            "Atualize o conjunto compatível de PyTorch e vLLM e reinicie o runtime.")
    # Confere se o binário PyTorch executa operações CUDA na arquitetura recebida.
    try:
        probe = torch.ones((16, 16), device="cuda", dtype=torch.bfloat16)
        probe_result = probe @ probe
        torch.cuda.synchronize()
        del probe, probe_result
    except RuntimeError as exc:
        raise RuntimeError(
            "O PyTorch instalado não executou a operação BF16 na G4. "
            "Use uma distribuição com suporte a Blackwell e reinicie o runtime.") from exc

existing_path = folder / "local_campaign.json"
existing = read_json(existing_path)["config"] if existing_path.is_file() else None
requested = {
    "model": MODEL_ID, "requested_revision": MODEL_REVISION,
    "expected_gpu_name": EXPECTED_GPU_NAME, "gpu_profile": GPU_PROFILE,
    "engine": ENGINE_OPTIONS, "chat_template_options": CHAT_TEMPLATE_OPTIONS,
    "policy": POLICY, "generation_config": "vllm",
    "batching": {"size": BATCH_SIZE, "strategy": "input_order_windows_v1",
                 "retry_order": "rounds_within_window", "gpu_profile": GPU_PROFILE,
                 "approval": "2026-11-25: lotes fixos por GPU; parâmetros preservados"},
    "vllm_env": {"VLLM_ENABLE_V1_MULTIPROCESSING": os.environ["VLLM_ENABLE_V1_MULTIPROCESSING"]},
    "libraries": {name: package_version(name) for name in (
        "vllm", "torch", "transformers", "huggingface_hub", "openpyxl")},
    "cuda": torch.version.cuda,
    "gpus": [{"name": gpu.name, "memory_bytes": gpu.total_memory}
             for gpu in map(torch.cuda.get_device_properties, range(torch.cuda.device_count()))],
}
if existing and existing["model"] != MODEL_ID:
    raise ValueError("Modelo diverge da campanha registrada.")

revision = existing["revision"] if existing else MODEL_REVISION
revision = HfApi().model_info(MODEL_ID, revision=revision, token=hf_token).sha
if not revision:
    raise RuntimeError("O Hugging Face Hub não informou o commit do checkpoint.")

# Dimensiona o contexto pelo texto real, incluindo o template de chat.
preflight_tokenizer = AutoTokenizer.from_pretrained(
    MODEL_ID, revision=revision, token=hf_token, trust_remote_code=False)
hf_config = AutoConfig.from_pretrained(
    MODEL_ID, revision=revision, token=hf_token, trust_remote_code=False)
# Consulta as restrições da versão do vLLM instalada antes de carregar pesos.
from vllm.config.model import _FLOAT16_NOT_SUPPORTED_MODELS
model_type = getattr(getattr(hf_config, "text_config", hf_config), "model_type", hf_config.model_type)
quantization = getattr(hf_config, "quantization_config", None) or {}
requires_stable_dtype = model_type in _FLOAT16_NOT_SUPPORTED_MODELS
if requires_stable_dtype:
    if torch.cuda.get_device_capability(0)[0] < 8:
        raise RuntimeError(
            f"{model_type} exige BF16 ou FP32 no vLLM instalado. "
            "A GPU conectada não oferece o suporte BF16 necessário a este perfil. "
            "Selecione G4, L4 ou A100 no Colab e confira GPU_PROFILE.")
    ENGINE_OPTIONS["dtype"] = "bfloat16"
    if quantization.get("quant_method", "").lower() == "awq":
        from vllm.model_executor.layers.quantization.awq_marlin import AWQMarlinConfig
        if (torch.bfloat16 not in AWQMarlinConfig.get_supported_act_dtypes()
                or not AWQMarlinConfig.is_awq_marlin_compatible(quantization)):
            raise RuntimeError(
                "O vLLM instalado não oferece AWQ Marlin BF16 compatível "
                "com este checkpoint e GPU. Confira a versão do motor.")
        ENGINE_OPTIONS["quantization"] = "awq_marlin"

longest_prompt = max(
    len(preflight_tokenizer.apply_chat_template(
        [{"role": "user", "content": row[4]}], tokenize=True,
        add_generation_prompt=True, return_dict=False, **CHAT_TEMPLATE_OPTIONS))
    for rows in exams.values() for row in rows)
text_config = getattr(hf_config, "text_config", hf_config)
native_context = getattr(text_config, "max_position_embeddings", None)
if not isinstance(native_context, int) or native_context < 1:
    raise ValueError("O checkpoint não informa max_position_embeddings.")
required_context = longest_prompt + POLICY["initial_max_tokens"]
if required_context > native_context:
    raise ValueError(
        f"Prompt mais longo + saída inicial exigem {required_context} tokens, "
        f"mas o checkpoint permite {native_context}.")
# Limite da L4 aprovado para evitar excesso de memória; retentativas respeitam o contexto.
context_target = 4096 if GPU_PROFILE == "L4" else 8192
if required_context > context_target and GPU_PROFILE == "L4":
    raise ValueError(
        f"L4 configurada para contexto de 4096 tokens, mas o maior prompt "
        f"e a saída inicial exigem {required_context}.")
ENGINE_OPTIONS["max_model_len"] = min(
    native_context, max(context_target, ((required_context + 255) // 256) * 256))
requested["engine"] = dict(ENGINE_OPTIONS)
print(f"Perfil {GPU_PROFILE}: {json.dumps(ENGINE_OPTIONS, ensure_ascii=False)}")
print(f"Maior prompt: {longest_prompt} tokens; contexto: {ENGINE_OPTIONS['max_model_len']}")
print("Quantização do checkpoint:", quantization or "sem quantização declarada")
info = HfApi().model_info(MODEL_ID, revision=revision, token=hf_token, files_metadata=True)
weight_bytes = sum(item.size or 0 for item in info.siblings
                   if item.rfilename.endswith(".safetensors"))
if weight_bytes:
    print(f"Arquivos de pesos: {weight_bytes / 2**30:.1f} GiB "
          "(tamanho em disco; uso de VRAM depende do formato e do motor).")
if free_bytes < total_bytes * ENGINE_OPTIONS["gpu_memory_utilization"]:
    raise RuntimeError(
        "A GPU já está ocupada além da margem do perfil. Reinicie o runtime "
        "antes de carregar o checkpoint novamente.")
try:
    engine = LLM(model=MODEL_ID, revision=revision, tokenizer_revision=revision,
                 generation_config="vllm", trust_remote_code=False, **ENGINE_OPTIONS)
except Exception as exc:
    raise RuntimeError(
        f"Falha ao carregar {MODEL_ID} no perfil {GPU_PROFILE}. "
        "Causa original: " + str(exc) + ". "
        "Verifique a compatibilidade de arquitetura, dtype, quantização e memória. "
        "Ao escolher outro checkpoint, use seu ID completo em MODEL_ID.") from exc
tokenizer = engine.get_tokenizer()
model_config = engine.llm_engine.model_config
context = model_config.max_model_len
config = {**requested, "revision": revision, "max_model_len": context,
          "effective_dtype": str(model_config.dtype),
          "effective_quantization": model_config.quantization}


from functools import lru_cache


@lru_cache(maxsize=512)
def cached_prompt_tokens(prompt):
    tokens = tokenizer.apply_chat_template(
        [{"role": "user", "content": prompt}], tokenize=True,
        add_generation_prompt=True, return_dict=False, **config["chat_template_options"])
    return tuple(tokens)


def encode_prompt(prompt):
    # Retorna uma cópia para que o motor não altere o conteúdo do cache.
    return list(cached_prompt_tokens(prompt))


def infer_batch(jobs):
    requests = [{"prompt_token_ids": encode_prompt(prompt)}
                for prompt, _, _ in jobs]
    params = [SamplingParams(temperature=temperature, max_tokens=cap,
                             seed=config["engine"]["seed"])
              for _, temperature, cap in jobs]
    results = engine.generate(requests, params, use_tqdm=False)
    if len(results) != len(requests):
        raise RuntimeError("O motor retornou uma quantidade inesperada de pedidos.")
    outputs = []
    # LLM.generate devolve os pedidos na ordem de entrada.
    for request, result in zip(requests, results):
        observed_tokens = getattr(result, "prompt_token_ids", None)
        if observed_tokens is not None and list(observed_tokens) != request["prompt_token_ids"]:
            raise RuntimeError("O motor retornou um prompt diferente do pedido do lote.")
        if not result.outputs:
            outputs.append({"text": None, "finish_reason": None, "error": "geração vazia"})
            continue
        completion = result.outputs[0]
        metrics = getattr(result, "metrics", None)
        arrived = getattr(metrics, "arrival_time", None)
        finished = getattr(metrics, "finished_time", None)
        duration = max(0.0, finished - arrived) if arrived is not None and finished is not None else None
        outputs.append({"text": completion.text, "finish_reason": completion.finish_reason,
                        "output_tokens": len(completion.token_ids),
                        "request_duration_seconds": duration})
    return outputs


print(f"{MODEL_ID} · revisão {revision} · contexto {context} tokens")