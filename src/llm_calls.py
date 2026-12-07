from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
import pandas as pd
import openai
import os
import json


class LLM(ABC):
    def __init__(self, api_key: str):
        self.api_key = api_key
        
    @abstractmethod
    def send_single_api_request(self, *args: Any, **kwargs: Any) -> str:
        "implementar"
    
    @abstractmethod
    def send_batch_api_request(self, *args: Any, **kwargs: Any) -> Any:
        "Implementar"
    
    @staticmethod
    def get_prompts_from_df(df_path: str, column_name: str) -> list[str]:
        suffix = Path(df_path).suffix.lower()
        if suffix == '.xlsx':
            df = pd.read_excel(df_path)
        elif suffix == '.csv':
            df = pd.read_csv(df_path)
        else:
            raise ValueError('A entrada deve ser XLSX ou CSV.')
        return df[column_name].to_list()


class NvidiaNIMLLM(LLM):
    """Chat Completions hospedado do NVIDIA NIM; não oferece Batch remoto."""

    DEFAULT_BASE_URL = 'https://integrate.api.nvidia.com/v1'

    def __init__(self, api_key: str | None = None, *, base_url: str = DEFAULT_BASE_URL,
                 client: Any | None = None):
        super().__init__(api_key or os.getenv('NVIDIA_NIM_KEY', ''))
        self.base_url = base_url.rstrip('/')
        self.client = client

    def _client(self) -> Any:
        if self.client is None:
            if not self.api_key:
                raise ValueError('NVIDIA_NIM_KEY ausente no .env.')
            self.client = openai.OpenAI(api_key=self.api_key, base_url=self.base_url,
                                        max_retries=0, timeout=120)
        return self.client

    def create_chat_completion(self, *, model: str, prompt: str,
                               response_format: dict[str, Any], temperature: float = 0,
                               max_tokens: int = 512, seed: int | None = None,
                               enable_thinking: bool | None = None) -> Any:
        if not model or '/' not in model or not prompt or not prompt.strip():
            raise ValueError('Modelo NIM completo e prompt não vazio são obrigatórios.')
        if response_format.get('type') != 'json_schema':
            raise ValueError('NVIDIA NIM exige json_schema neste fluxo.')
        kwargs: dict[str, Any] = {
            'model': model, 'messages': [{'role': 'user', 'content': prompt}],
            'temperature': temperature, 'max_tokens': max_tokens,
            'response_format': response_format, 'stream': False,
        }
        if seed is not None:
            kwargs['seed'] = seed
        if enable_thinking is not None:
            kwargs['extra_body'] = {'chat_template_kwargs': {'enable_thinking': enable_thinking}}
        return self._client().chat.completions.create(**kwargs)

    def send_single_api_request(self, prompt: str, model_identifier: str,
                                response_format: dict[str, Any], **kwargs: Any) -> str:
        response = self.create_chat_completion(model=model_identifier, prompt=prompt,
                                               response_format=response_format, **kwargs)
        return response.choices[0].message.content or ''

    def send_batch_api_request(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError('NVIDIA NIM neste fluxo usa chamadas individuais de chat.')

class Open_ia_llm(LLM):
    BATCH_ENDPOINT = "/v1/chat/completions"
    BATCH_INPUT_PATH = Path("open_ia_batch_file.jsonl")
    BATCH_INFO_PATH = Path("open_ia_batch_infos.json")
    BATCH_OUTPUT_PATH = Path("open_ia_batch_response.jsonl")

    def __init__(self, api_key: str | None = None, client: Any | None = None):
        super().__init__(api_key or os.getenv('OPENAI_API_KEY', ''))
        self.client = client

    def __set_client(self) -> openai.OpenAI:
        if not self.api_key:
            raise ValueError('OPENAI_API_KEY ausente. Defina a chave no .env antes de acessar a API.')
        return openai.OpenAI(api_key=self.api_key)

    def _client(self) -> openai.OpenAI:
        if self.client is None:
            self.client = self.__set_client()
        return self.client

    @staticmethod
    def _normalize_model_identifier(model_identifier: str) -> str:
        if not model_identifier or not model_identifier.strip():
            raise ValueError("model_identifier não pode ser vazio.")

        return (
            model_identifier.split("/", maxsplit=1)[1]
            if "/" in model_identifier
            else model_identifier
        )

    @staticmethod
    def _validate_prompts(prompts: list[str]) -> None:
        if not isinstance(prompts, list):
            raise TypeError("prompts deve ser uma lista de strings.")

        if not prompts:
            raise ValueError("A lista de prompts não pode estar vazia.")

        invalid_indexes = [
            index
            for index, prompt in enumerate(prompts)
            if not isinstance(prompt, str) or not prompt.strip()
        ]

        if invalid_indexes:
            raise ValueError(
                "Todos os prompts devem ser strings não vazias. "
                f"Índices inválidos: {invalid_indexes[:10]}"
            )

    @staticmethod
    def _save_json(path: str | Path, data: dict[str, Any]) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        with path.open("w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)

    @staticmethod
    def _read_json(path: str | Path) -> dict[str, Any]:
        with Path(path).open("r", encoding="utf-8") as file:
            return json.load(file)

    def create_jsonl_batch_file(
        self,
        model_identifier: str,
        temperature: float,
        prompts: list[str],
        file_path: str | Path = BATCH_INPUT_PATH,
        max_tokens: int | None = None,
        include_logprobs: bool = False,
        top_logprobs: int | None = None,
        custom_ids: list[str] | None = None,
        response_format: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
        max_completion_tokens: int | None = None,
    ) -> Path:
        """Cria entrada Batch para Chat Completions.

        ``reasoning_effort`` é emitido como parâmetro da Chat Completions API.
        Em níveis acima de ``none``, temperatura e logprobs são omitidos.
        Nenhum limite de saída ou logprobs é enviado por padrão; chamadores
        podem configurar esses parâmetros quando o modelo os aceitar.
        """
        self._validate_prompts(prompts)
        if custom_ids is not None and (len(custom_ids) != len(prompts) or len(set(custom_ids)) != len(custom_ids) or any(not item for item in custom_ids)):
            raise ValueError("custom_ids deve conter um ID único e não vazio por prompt.")
        if reasoning_effort is not None and reasoning_effort not in {
            "none", "minimal", "low", "medium", "high", "xhigh", "max",
        }:
            raise ValueError("reasoning_effort inválido para Chat Completions.")
        if max_tokens is not None and max_tokens <= 0:
            raise ValueError("max_tokens deve ser positivo.")
        if max_completion_tokens is not None and max_completion_tokens <= 0:
            raise ValueError("max_completion_tokens deve ser positivo.")

        model_name = self._normalize_model_identifier(model_identifier)
        file_path = Path(file_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        with file_path.open("w", encoding="utf-8") as file:
            for index, prompt in enumerate(prompts):
                body: dict[str, Any] = {
                    "model": model_name,
                    "messages": [
                        {
                            "role": "user",
                            "content": prompt,
                        }
                    ],
                }

                if reasoning_effort is None or reasoning_effort == "none":
                    body["temperature"] = temperature
                else:
                    body["reasoning_effort"] = reasoning_effort

                if max_completion_tokens is not None:
                    body["max_completion_tokens"] = max_completion_tokens
                elif max_tokens is not None:
                    body["max_tokens"] = max_tokens

                if include_logprobs and (reasoning_effort is None or reasoning_effort == "none"):
                    body["logprobs"] = True

                    if top_logprobs is not None:
                        body["top_logprobs"] = top_logprobs
                if response_format is not None:
                    body["response_format"] = response_format

                request = {
                    "custom_id": custom_ids[index] if custom_ids is not None else f"request-{index}",
                    "method": "POST",
                    "url": self.BATCH_ENDPOINT,
                    "body": body,
                }

                file.write(json.dumps(request, ensure_ascii=False) + "\n")

        return file_path

    def upload_batch_input_file(self, jsonl_file_path: str | Path) -> Any:
        jsonl_file_path = Path(jsonl_file_path)

        if not jsonl_file_path.exists():
            raise FileNotFoundError(f"Arquivo JSONL não encontrado: {jsonl_file_path}")

        with jsonl_file_path.open("rb") as file:
            return self._client().files.create(
                file=file,
                purpose="batch",
            )

    def create_batch(
        self,
        batch_input_file: Any,
        batch_name: str = "ic-llm",
        batch_info_path: str | Path | None = BATCH_INFO_PATH,
    ) -> Any:
        if not getattr(batch_input_file, "id", None):
            raise ValueError("batch_input_file precisa ter um atributo 'id' válido.")

        batch = self._client().batches.create(
            input_file_id=batch_input_file.id,
            endpoint=self.BATCH_ENDPOINT,
            completion_window="24h",
            metadata={
                "description": batch_name,
            },
        )

        if batch_info_path is not None:
            self._save_json(batch_info_path, batch.model_dump())
        return batch

    def check_batch_status(
        self,
        batch_id: str | None = None,
        batch_info_path: str | Path | None = BATCH_INFO_PATH,
    ) -> Any:
        if batch_id is None:
            if batch_info_path is None:
                raise ValueError("batch_id é obrigatório sem batch_info_path.")
            batch_info = self._read_json(batch_info_path)
            batch_id = batch_info["id"]

        batch_status = self._client().batches.retrieve(batch_id)
        if batch_info_path is not None:
            self._save_json(batch_info_path, batch_status.model_dump())

        return batch_status

    def download_batch_output(
        self,
        batch_id: str | None = None,
        output_path: str | Path | None = BATCH_OUTPUT_PATH,
        batch_info_path: str | Path | None = BATCH_INFO_PATH,
    ) -> list[dict[str, Any]]:
        if batch_id is None:
            if batch_info_path is None:
                raise ValueError("batch_id é obrigatório sem batch_info_path.")
            batch_info = self._read_json(batch_info_path)
            batch_id = batch_info["id"]

        batch = self._client().batches.retrieve(batch_id)

        if batch.status != "completed":
            raise RuntimeError(
                "O batch ainda não foi concluído. "
                f"Status atual: {batch.status}"
            )

        if not batch.output_file_id:
            raise RuntimeError("Batch concluído, mas sem output_file_id disponível.")

        file_response = self._client().files.content(batch.output_file_id)
        output_text = file_response.text

        if output_path is not None:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(output_text, encoding="utf-8")

        return [
            json.loads(line)
            for line in output_text.splitlines()
            if line.strip()
        ]

    @staticmethod
    def extract_answers_from_batch_results(
        results: list[dict[str, Any]],
    ) -> dict[str, str | None]:
        answers: dict[str, str | None] = {}

        for result in results:
            custom_id = result.get("custom_id")

            if not custom_id:
                continue

            if result.get("error") is not None:
                answers[custom_id] = None
                continue

            choices = (
                result.get("response", {})
                .get("body", {})
                .get("choices", [])
            )

            if not choices:
                answers[custom_id] = None
                continue

            answers[custom_id] = choices[0]["message"]["content"]

        return answers

    def send_single_api_request(
        self,
        model_identifier: str,
        userPrompt: str,
        temperature: float,
    ) -> str:
        model_name = self._normalize_model_identifier(model_identifier)

        response = self._client().chat.completions.create(
            model=model_name,
            messages=[
                {
                    "role": "user",
                    "content": userPrompt,
                }
            ],
            temperature=temperature,
            max_tokens=8000,
        )

        return response.choices[0].message.content

    def send_batch_api_request(
        self,
        model_identifier: str,
        temperature: float,
        prompts: list[str],
        batch_name: str = "ic-llm",
        file_path: str | Path = BATCH_INPUT_PATH,
        custom_ids: list[str] | None = None,
        response_format: dict[str, Any] | None = None,
        batch_info_path: str | Path | None = BATCH_INFO_PATH,
    ) -> Any:
        jsonl_file_path = self.create_jsonl_batch_file(
            model_identifier=model_identifier,
            temperature=temperature,
            prompts=prompts,
            file_path=file_path,
            custom_ids=custom_ids,
            response_format=response_format,
        )

        batch_input_file = self.upload_batch_input_file(jsonl_file_path)

        return self.create_batch(
            batch_input_file=batch_input_file,
            batch_name=batch_name,
            batch_info_path=batch_info_path,
        )

    def validate_jsonl_batch_file(
        self, file_path: str | Path, *, expected_ids: list[str],
        model: str, temperature: float, response_format: dict[str, Any],
    ) -> dict[str, Any]:
        path = Path(file_path)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError('JSONL ausente ou vazio.')
        if path.stat().st_size > 200_000_000:
            raise ValueError('JSONL excede 200 MB.')
        seen: list[str] = []
        with path.open(encoding='utf-8') as handle:
            for line_no, line in enumerate(handle, 1):
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f'JSONL inválido na linha {line_no}.') from exc
                cid = item.get('custom_id')
                body = item.get('body', {})
                messages = body.get('messages')
                if (not isinstance(cid, str) or not cid or cid in seen
                    or item.get('method') != 'POST' or item.get('url') != self.BATCH_ENDPOINT
                    or body.get('model') != model or body.get('temperature') != temperature
                    or body.get('response_format') != response_format
                    or not isinstance(messages, list) or len(messages) != 1
                    or messages[0].get('role') != 'user'
                    or not isinstance(messages[0].get('content'), str)
                    or not messages[0]['content'].strip()):
                    raise ValueError(f'Requisição inválida na linha {line_no}.')
                seen.append(cid)
        if seen != expected_ids:
            raise ValueError('IDs ou ordem do JSONL divergem da seleção.')
        return {'count': len(seen), 'bytes': path.stat().st_size}

    def download_batch_files(
        self, batch_id: str, output_path: str | Path, error_path: str | Path,
    ) -> Any:
        batch = self._client().batches.retrieve(batch_id)
        for file_id, path in ((batch.output_file_id, output_path),
                              (batch.error_file_id, error_path)):
            if file_id:
                destination = Path(path)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(self._client().files.content(file_id).content)
        return batch


OpenAILLM = Open_ia_llm

class Google_llm(LLM):
    BATCH_INPUT_PATH = Path("google_ia_batch_file.jsonl")
    BATCH_INFO_PATH = Path("google_ia_batch_infos.json")
    BATCH_OUTPUT_PATH = Path("google_ia_batch_output.json")
    BATCH_ERROR_PATH = Path("google_ia_batch_errors.json")

    COMPLETED_STATES = {
        "JOB_STATE_SUCCEEDED",
        "JOB_STATE_FAILED",
        "JOB_STATE_CANCELLED",
        "JOB_STATE_PAUSED",
    }

    def __init__(self, api_key: str):
        super().__init__(api_key)
        self.client = self.__set_client()

    def __set_client(self):
        from google import genai
        return genai.Client(api_key=self.api_key)

    @staticmethod
    def _normalize_model_identifier(model_identifier: str) -> str:
        if not model_identifier or not model_identifier.strip():
            raise ValueError("model_identifier não pode ser vazio.")

        return (
            model_identifier.split("/", maxsplit=1)[1]
            if "/" in model_identifier
            else model_identifier
        )

    @staticmethod
    def _validate_prompts(prompts: list[str]) -> None:
        if not isinstance(prompts, list):
            raise TypeError("prompts deve ser uma lista de strings.")

        if not prompts:
            raise ValueError("A lista de prompts não pode estar vazia.")

        invalid_indexes = [
            index
            for index, prompt in enumerate(prompts)
            if not isinstance(prompt, str) or not prompt.strip()
        ]

        if invalid_indexes:
            raise ValueError(
                "Todos os prompts devem ser strings não vazias. "
                f"Índices inválidos: {invalid_indexes[:10]}"
            )

    @staticmethod
    def _save_json(path: str | Path, data: Any) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        with path.open("w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)

    @staticmethod
    def _read_json(path: str | Path) -> dict[str, Any]:
        with Path(path).open("r", encoding="utf-8") as file:
            return json.load(file)

    def create_jsonl_batch_file(
        self,
        temperature: float,
        prompts: list[str],
        file_path: str | Path = BATCH_INPUT_PATH,
    ) -> Path:
        self._validate_prompts(prompts)

        file_path = Path(file_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        with file_path.open("w", encoding="utf-8") as file:
            for index, prompt in enumerate(prompts):
                jsonl = {
                    "key": f"request-{index}",
                    "request": {
                        "contents": [
                            {
                                "role": "user",
                                "parts": [
                                    {
                                        "text": prompt,
                                    }
                                ],
                            }
                        ],
                        "generation_config": {
                            "temperature": temperature,
                            "response_modalities": ["TEXT"],
                        },
                    },
                }
                file.write(json.dumps(jsonl, ensure_ascii=False) + "\n")

        return file_path

    def upload_batch_input_file(
        self,
        json_file_path: str | Path,
        display_name: str = "google-batch-requests",
    ) -> Any:
        from google.genai import types
        json_file_path = Path(json_file_path)

        if not json_file_path.exists():
            raise FileNotFoundError(f"Arquivo JSONL não encontrado: {json_file_path}")

        return self.client.files.upload(
            file=str(json_file_path),
            config=types.UploadFileConfig(
                display_name=display_name,
                mime_type="jsonl",
            ),
        )

    def create_batch(
        self,
        model_identifier: str,
        batch_input_file: Any,
        batch_name: str = "file-upload-job-1",
        batch_info_path: str | Path = BATCH_INFO_PATH,
    ) -> Any:
        model_name = self._normalize_model_identifier(model_identifier)

        file_name = getattr(batch_input_file, "name", None)
        if not file_name:
            raise ValueError("batch_input_file precisa ter um atributo 'name' válido.")

        batch = self.client.batches.create(
            model=model_name,
            src=file_name,
            config={
                "display_name": batch_name,
            },
        )

        raw_data = batch.model_dump() if hasattr(batch, "model_dump") else batch
        self._save_json(batch_info_path, raw_data)
        return batch

    def check_batch_status(
        self,
        batch_name: str | None = None,
        batch_info_path: str | Path = BATCH_INFO_PATH,
    ) -> Any:
        if batch_name is None:
            batch_info = self._read_json(batch_info_path)
            batch_name = batch_info["name"]

        batch_job = self.client.batches.get(name=batch_name)

        raw_data = batch_job.model_dump() if hasattr(batch_job, "model_dump") else batch_job
        self._save_json(batch_info_path, raw_data)

        return batch_job

    def download_batch_output(
        self,
        batch_name: str | None = None,
        output_path: str | Path = BATCH_OUTPUT_PATH,
        error_path: str | Path = BATCH_ERROR_PATH,
        batch_info_path: str | Path = BATCH_INFO_PATH,
    ) -> dict[str, Any]:
        batch_job = self.check_batch_status(
            batch_name=batch_name,
            batch_info_path=batch_info_path,
        )

        state = getattr(batch_job, "state", None)
        if state not in self.COMPLETED_STATES:
            raise RuntimeError(
                "O batch ainda não terminou. "
                f"Estado atual: {state}"
            )

        raw_data = batch_job.model_dump() if hasattr(batch_job, "model_dump") else batch_job

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._save_json(output_path, raw_data)

        metadata = raw_data.get("metadata", {}) if isinstance(raw_data, dict) else {}

        if state != "JOB_STATE_SUCCEEDED":
            error_payload = {
                "state": state,
                "metadata": metadata,
                "batch_job": raw_data,
            }
            self._save_json(error_path, error_payload)

        return raw_data

    @staticmethod
    def extract_answers_from_batch_results(
        batch_results: dict[str, Any],
    ) -> dict[str, str | None]:
        """
        Extrai respostas de um batch concluído.
        A estrutura exata do payload pode variar por versão do SDK/API,
        então esta função tenta alguns caminhos comuns.
        """
        answers: dict[str, str | None] = {}

        if not isinstance(batch_results, dict):
            return answers

        # Caminho 1: respostas inline em metadata.dest.responses
        metadata = batch_results.get("metadata", {})
        dest = metadata.get("dest", {}) if isinstance(metadata, dict) else {}
        responses = dest.get("responses", []) if isinstance(dest, dict) else []

        for item in responses:
            key = item.get("key")
            response_obj = item.get("response", {})
            if not key:
                continue

            text_value = None

            # Estrutura comum de generateContent
            candidates = response_obj.get("candidates", [])
            if candidates:
                content = candidates[0].get("content", {})
                parts = content.get("parts", [])
                if parts:
                    text_value = parts[0].get("text")

            answers[key] = text_value

        # Caminho 2: fallback genérico se existir outro campo parecido
        if answers:
            return answers

        # Alguns payloads podem ter src/dest mas sem responses inline.
        # Nesse caso, devolvemos vazio e você inspeciona o JSON salvo.
        return answers

    def send_single_api_request(self, model_identifier: str, userPrompt: str, temperature: int):
        from google.genai import types
        model_name = self._normalize_model_identifier(model_identifier)

        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(text=userPrompt),
                ],
            ),
        ]

        generate_content_config = types.GenerateContentConfig(
            temperature=temperature,
        )

        response = self.client.models.generate_content(
            model=model_name,
            contents=contents,
            config=generate_content_config,
        )

        return response.text

    def send_batch_api_request(
        self,
        model_identifier: str,
        temperature: float,
        prompts: list[str],
        batch_name: str = "google-batch-job",
    ) -> Any:
        jsonl_file_path = self.create_jsonl_batch_file(
            temperature=temperature,
            prompts=prompts,
        )

        batch_input_file = self.upload_batch_input_file(
            json_file_path=jsonl_file_path,
            display_name=batch_name,
        )

        return self.create_batch(
            model_identifier=model_identifier,
            batch_input_file=batch_input_file,
            batch_name=batch_name,
        )
class Maritaca_llm(Open_ia_llm):
    """Cliente Maritaca com o mesmo contrato Batch de Chat Completions."""

    BASE_URL = "https://chat.maritaca.ai/api"
    BATCH_INPUT_PATH = Path("maritaca_batch_file.jsonl")
    BATCH_INFO_PATH = Path("maritaca_batch_infos.json")
    BATCH_OUTPUT_PATH = Path("maritaca_batch_response.jsonl")

    def __init__(self, api_key: str | None = None, client: Any | None = None):
        LLM.__init__(self, api_key or os.getenv("MARITACA_API_KEY", ""))
        self.client = client

    def _client(self) -> openai.OpenAI:
        if self.client is None:
            if not self.api_key:
                raise ValueError(
                    "MARITACA_API_KEY ausente. Defina a chave no .env antes de acessar a API."
                )
            self.client = openai.OpenAI(api_key=self.api_key, base_url=self.BASE_URL)
        return self.client


MaritacaLLM = Maritaca_llm
