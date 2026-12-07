from pathlib import Path
ROOT=Path.cwd()
profiles='''| Perfil | GPU CUDA esperada | Lote / `max_num_seqs` | Dtype inicial | Fração de VRAM | Tokens por passo de prefill | Execução |
| --- | --- | ---: | --- | ---: | ---: | --- |
| T4 | Tesla/NVIDIA T4 | 1 | `float16` | 0,90 | 1.024 | eager |
| L4 | NVIDIA L4, SM 8.9 | 4 | `auto` | 0,96 | 2.048 | CUDA graphs 1/2/4 |
| G4 | RTX PRO 6000 Blackwell | 32 | `auto` | 0,92 | 4.096 | CUDA graphs 1/2/4/8/16/32 |
| A100 | NVIDIA A100 | 16 | `float16` | 0,92 | 4.096 | CUDA graphs 1/2/4/8/16 |
'''
for shift in (True,False):
 name='Build New Question Local' if shift else 'Build From Answers Local'
 version='shift1' if shift else 'from_answers'
 input_name='New Revalida Prompts.xlsx' if shift else 'From Answers Prompts.xlsx'
 sha='7d9d55b61ac55edcb9e364cb785ad38bc7e5ffaabb3bcdd3f55239d63fd204a4' if shift else 'fa9bcbf40911ce1ea26f2073325a9a3c6ebbc722013fc759953938a28494f856'
 module='local_question_generation.py' if shift else 'local_from_answers.py'
 wrapper='build_local_question_notebook.py' if shift else 'build_from_answers_local_notebook.py'
 url='https://drive.google.com/file/d/16OIMsjtDnf3662hIydMlaQioYmofoE6t/view' if shift else 'https://drive.google.com/file/d/1t_Iuy-JkU6fvrSgDnCkIMO-uIxCskHfj/view'
 text=f'''# {name}

**Estado:** implementada; revisão em 27/11/2026 para cumprir a instrução do usuário de usar os prompts dos XLSX e acrescentar perfis de GPU. [Notebook no Drive]({url}). Os 18 testes combinados dos dois fluxos e perfis de GPU passaram com saídas simuladas; as células compilam. Não houve geração real nem validação do desempenho em GPU nesta alteração.

Esta revisão substitui as regras anteriores que mandavam incorporar ou reconstruir templates no notebook. Cópias locais e remotas anteriores, caminhos e hashes estão em `data/provenance/local_generation_prompts_gpu_20261127/`. Os insumos e resultados históricos permanecem preservados.

## 1. Objetivo e decisões

'''
 text+=('''Gerar `shift1` e derivar `shift1_e` para os 432 itens do sample. O alvo segue A→B→C→D→A. Alterar o enunciado mantendo A–D. A versão E é uma transformação determinística da Shift 1, sem outra geração pelo modelo.

A seleção `google/gemma-2-9b-it` encontrada no notebook remoto foi preservada. O runtime remoto estava marcado como T4; o seletor começa em T4 para refletir essa escolha, mas o perfil informa incompatibilidade de Gemma 2 com FP16/T4. Escolher um acelerador compatível não troca o checkpoint automaticamente.
''' if shift else '''Gerar somente `from_answers` para os 432 itens do sample. O gerador recebe as alternativas A–D e a letra original, sem o enunciado original. O alvo e `correct_answer` são `Original Answer`, sem shift. Não gerar E nem uma versão `from_answers_e`. `MODEL_ID` permanece selecionável e sem checkpoint padrão.
''')
 text+='''
Decisões do usuário preservadas: temperatura sempre 0; limite inicial de 1.200 tokens; incremento de 400 somente quando o limite for atingido; até cinco retentativas desse tipo. Alternativas modificadas sem truncamento ficam pendentes para revisão, sem correção ou reenvio automático. Revisão clínica permanece pendente.

## 2. Fonte única dos prompts

'''
 text+=f'''Entrada local: `data/prontos/sample_questions/{input_name}`, aba `Questions`, 432 itens. Entrada no Drive: `prontos/sample_questions/{input_name}` sob a raiz do projeto. SHA-256 aprovado: `{sha}`.

O arquivo homônimo diretamente em `data/prontos/` contém os 85 itens históricos e não é a entrada desta campanha. A planilha de 432 itens tem as sete colunas abaixo, mas somente as cinco primeiras são usadas como insumo:

```text
question ID | Revalida ID | original question | Original Answer | prompt | New Question | correct_answer
```

`New Question` e `correct_answer` da entrada são gerações anteriores do GPT-4.1 e devem ser ignoradas. Para o gerador escolhido, os campos de trabalho começam vazios nos 432 IDs. Não alterar o XLSX de entrada nem aproveitar respostas de outro gerador.

**Enviar literalmente `row['prompt']` ao modelo.** Preservar espaços, Unicode, quebras de linha e qualquer outro conteúdo da célula. Não aplicar `strip`, normalização de itálico, montagem de alternativas, substituições de letra, interpolação ou mensagens extras ao prompt. Não manter cópias de instruções de geração ou resposta no código. Não exigir reconstrução do template para aceitar a entrada: o hash do XLSX aprovado, os campos obrigatórios, os IDs e os hashes individuais dos prompts garantem a rastreabilidade.

A [Spec {1 if shift else 6}](Spec%20{1 if shift else 6}.md) explica a preparação histórica desse insumo. Serve como documentação; o notebook não a lê nem copia seu template. O `original question` serve para validação estrutural das saídas; sua presença no prompt de geração é a que já foi definida no XLSX de cada versão.

## 3. Referências de prompts das provas finais

O prompt de geração e o prompt para responder à questão gerada têm funções distintas. Não copiar a instrução de geração para o campo `prompt` da prova final.

Ler a coluna `prompt` da prova original existente, associada pelo par de IDs e pela ordem:

- `ORIGINAL_PROOF_PATH`: padrão `PROJECT_ROOT / 'original question.xlsx'`, 432 itens, para a apresentação A–D.
'''
 if shift:text+="- `ORIGINAL_E_PROOF_PATH`: padrão `PROJECT_ROOT / 'original question_E.xlsx'`, 432 itens, para a apresentação A–E.\n"
 text+='''
Esses XLSX já estão na raiz do projeto do Drive, conforme as consultas anteriores. Tornar os caminhos configuráveis. Para execução no repositório local, apontar para `data/Teacher Questions/`. Eles são dependências da publicação, além do XLSX de geração. Não usar uma cópia histórica de 85 itens.

Conferir IDs/ordem, `model = original`, gabarito original, alternativas pareadas e uma única ocorrência literal de `question` no `prompt` de referência. Na exportação, substituir **somente essa ocorrência da questão** pelo texto gerado; preservar todas as instruções ao redor. Nenhum novo texto de instrução é criado no código. Essa substituição compõe o prompt de resposta da nova prova, nunca altera o prompt de geração enviado ao modelo.

Registrar caminhos e hashes dessas referências em `response_sources`, no manifesto e na proveniência da publicação. Se uma referência mudar, bloquear a retomada/publicação até investigar.

## 4. Configuração das GPUs

Expor `GPU_PROFILE` como seletor Colab com `T4`, `L4`, `G4` e `A100`. A escolha não provisiona hardware: o acelerador no menu do Colab deve corresponder ao perfil. Verificar nome CUDA e arquitetura antes dos pesos. Reutilizar os perfis L4/G4/A100 do notebook `data/drive/Answer Questions Local.ipynb`; T4 recebe perfil conservador com uma sequência.

'''+profiles+'''
Todos usam chunked prefill, uma GPU (`tensor_parallel_size = 1`), seed 0 e `generation_config = vllm`. Usar uma instância do motor durante a campanha. Registrar parâmetros efetivos, versões de bibliotecas, nome/capacidade da GPU, CUDA, revisão do checkpoint, tamanho do lote e estratégia de ordenação. O tamanho do lote é o máximo do perfil; a última janela pode conter menos itens.

G4 é a máquina Colab cujo dispositivo é RTX PRO 6000 Blackwell. Exigir suporte CUDA >=12.8 e executar uma operação BF16 pequena antes dos pesos para detectar incompatibilidade do binário PyTorch. L4 exige Ada SM 8.9. Para Gemma 2, usar BF16 em L4/G4/A100; T4 produz diagnóstico de incompatibilidade. Dtype não altera checkpoint ou quantização. `DTYPE_OVERRIDE` e `QUANTIZATION` são opções explícitas, registradas; não usar fallback silencioso para contornar falha.

Dimensionar `max_model_len` pelo maior prompt tokenizado com o chat template do checkpoint, mais a reserva integral de 3.200 tokens de saída, arredondado em blocos de 256, respeitando o limite nativo. Não alocar automaticamente todo o contexto nativo se ele for muito maior que o necessário. O orçamento de prefill por passo não é o limite de contexto: o chunked prefill permite processar prompts maiores em partes, sem descartar seu conteúdo.

Se `MAX_MODEL_LEN` for explícito, verificar se cabe o prompt inteiro e a reserva. Falta de contexto, memória ou suporte do checkpoint deve parar com diagnóstico; nunca truncar prompt, reduzir orçamento de saída, quantizar ou mudar o modelo automaticamente. Verificar VRAM livre antes de carregar. Os perfis são configurações operacionais inspiradas no notebook de respostas, não benchmarks de eficiência ou garantia de que qualquer checkpoint caiba em todas as GPUs.

## 5. Lotes e retentativas

Tokenizar uma mensagem `user` cujo conteúdo é a célula literal do XLSX, usando apenas o chat template do checkpoint. Cachear os tokens por prompt e enviar `prompt_token_ids` ao vLLM. Não acrescentar mensagem de sistema ou instruções. Verificar que os tokens retornados pelo motor correspondem aos enviados.

Dividir os itens em janelas na ordem de entrada, com tamanho 1/4/32/16 conforme o perfil. Fazer rodadas dentro de cada janela. A primeira rodada contém somente pendentes elegíveis; as seguintes contêm somente truncamentos ou itens sem saída concluída por erro de infraestrutura retomado explicitamente. Cada item pode ter seu próprio orçamento dentro do mesmo lote. Aceitos e falhas de conteúdo não são reenviados.

A política de saída por item é:

| Tentativa por limite | Tokens máximos | Temperatura |
| --- | ---: | ---: |
| Inicial | 1.200 | 0 |
| Retentativa 1 | 1.600 | 0 |
| Retentativa 2 | 2.000 | 0 |
| Retentativa 3 | 2.400 | 0 |
| Retentativa 4 | 2.800 | 0 |
| Retentativa 5 | 3.200 | 0 |

Término por comprimento ou contagem de tokens gerados maior ou igual ao orçamento significa limite atingido, mesmo com JSON aparentemente válido. Salvar o bruto e repetir o mesmo prompt inteiro com mais 400 tokens, sem feedback ou continuação. Após truncar em 3.200 tokens, marcar `truncation_exhausted` e manter pendente. Reiniciar runtime/célula não reinicia essa contagem.

Falhas de infraestrutura são registradas e interrompem a execução. Uma retomada explícita conserva o orçamento e conta separadamente esses erros. Saídas devem carregar IDs conhecidos e únicos; reconciliar por IDs, inclusive quando a ordem de retorno for diferente. Não atribuir conteúdo pela posição arbitrária de um retorno não verificado.

## 6. Aceitação, trabalho e proveniência

Usar saída estruturada com objeto JSON contendo somente a string `question`, chave obrigatória e `additionalProperties = false`. O schema é uma restrição de formato, não uma instrução textual acrescentada ao prompt. Rejeitar texto externo, chaves duplicadas/extras, esquema inválido, término incompleto e metadados insuficientes.

Exigir enunciado não vazio e exatamente A–D na ordem. Comparar alternativas com a tolerância existente de itálico Markdown e quebras internas equivalentes a espaço; outras alterações ficam pendentes. Essa comparação não muda o prompt da fonte nem autoriza corrigir a geração. Validar limites/caracteres XLSX sem cortar textos.

Manter os dois identificadores em todas as linhas de `working.xlsx` e `working.csv`, incluindo pendentes. Preencher `New Question` e `correct_answer` juntos somente nos estruturalmente aceitos. Registrar o alvo esperado no relatório também nos pendentes. Preservar o bruto antes de atualizar as tabelas. Usar escrita temporária, reabertura e publicação controlada, com exclusão de escritores simultâneos.

'''
 text+=f'''As campanhas novas ficam em `generation/<model-name>/{version}/<run-id>/`, com snapshot do insumo, manifesto, prompts literais em JSONL, tentativas, trabalho, relatório e publicação. O nome do modelo é o componente após a última barra em minúsculas; `model_identity.json` preserva o ID completo. Rejeitar colisões de IDs completos. Separar campanhas e bloqueios por versão; a presença de outra versão não bloqueia esta.

Retomada exige mesma entrada, IDs, prompts, referências de resposta, checkpoint/revisão, implementação, perfil de GPU e parâmetros. As configurações antigas sem perfis/lotes diferem desta revisão e **não devem ser convertidas silenciosamente**. Preservar seus arquivos. Se uma campanha antiga existir, diagnosticar a divergência e decidir sua continuação antes de iniciar outra. Não apagar tentativas ou provas para liberar a execução.

## 7. Publicação

Publicar somente quando os 432 itens estiverem estruturalmente aceitos. Aba `Questions`, exatamente seis colunas:

```text
question ID | Revalida ID | question | correct_answer | prompt | model
```

'''
 text+=('''Criar `Teacher Questions/<model-name>/<model-name>_shift1.xlsx` e `<model-name>_shift1_e.xlsx`. Em Shift 1, remover somente os delimitadores de itálico do texto gerado, conforme a regra histórica; manter o bruto. `correct_answer` é o alvo cíclico derivado de `Original Answer`.

Para Shift 1E, reabrir e conferir o hash da Shift 1 publicada, depois acrescentar literalmente uma única linha `E) Nenhuma das alternativas anteriores está correta.` após D. Não alterar o restante da questão. Copiar IDs, ordem, gerador e gabarito; E nunca é o gabarito. O prompt de resposta usa a referência Original + E, substituindo apenas sua questão inteira pela nova questão com E.
''' if shift else '''Criar somente `Teacher Questions/<model-name>/<model-name>_from_answers.xlsx`. `question` deve preservar o texto aceito de `New Question`, sem remoção global adicional de itálico. `correct_answer` copia `Original Answer`, sempre A–D. O prompt de resposta vem da referência Original, substituindo apenas a questão inteira pelo texto gerado.
''')
 text+='''
`model` identifica o gerador pelo ID completo, nunca o respondente. Não acrescentar `answer`, `justification`, `Version` ou `categoria` às seis colunas da prova. Em resultados futuros, `answer` continuará sendo a escolha do respondente e `Version` virá após `justification`, com o código canônico da versão.

Reabrir e comparar todas as células antes de considerar publicada. Registrar hashes, IDs, fonte dos prompts, referências e revisão clínica pendente em `publication.json`. Bloquear nova campanha quando já houver a mesma versão para o gerador. A mesma campanha pode conferir publicação idêntica ou concluir uma publicação interrompida demonstravelmente correspondente; não sobrescrever conteúdo divergente.

## 8. Notebook, implementação e testes

Sequência: configuração; dependências; montagem do Drive; funções/perfis; leitura dos XLSX; resolução do checkpoint e diagnóstico/contexto; preparo ou retomada; carregamento único; inferência em lote explícita; resumo; publicação. Instalação pode exigir reinício. Nenhuma geração acontece ao importar módulos ou preparar arquivos.

'''
 text+=f'''Código mantido em `src/{module}` e `src/local_generation_gpu.py`. O construtor comum é `scripts/local_generation_notebook.py`, acionado por `scripts/{wrapper}`. O notebook incorpora as funções e não importa `src/` durante a execução no Colab.

Testes combinados em `tests/test_local_from_answers.py`, `tests/test_local_question_generation.py`, `tests/local_generation_cases.py` e `tests/test_local_generation_gpu.py` verificam:

- Preservação literal de células com espaços, Unicode, quebras e chaves, sem templates embutidos.
- Metadados e associação por ID em lotes e retornos fora de ordem; rejeição de IDs desconhecidos/duplicados.
- Gabaritos próprios de cada versão, geração anterior ignorada, parser estrito e falhas sem reparo automático.
- Retentativas somente dos truncamentos, teto persistido e recuperação de infraestrutura sem orçamento adicional.
- Perfis T4/L4/G4/A100, incompatibilidades de GPU/contexto e cache de tokens.
- Publicação simulada de 432 itens, prompts de resposta derivados das referências XLSX, preservação do insumo e retomada sem sobrescrita.
- Compilação e ausência de instruções de prompt fixadas nas células dos dois notebooks.

Os testes usam saídas simuladas. O notebook de respostas não foi alterado: sua seleção de caminhos/gerador precisará reconhecer as novas provas antes de campanhas de resposta. Não renomear questões para GPT-4.1 nem alterar `model` para contornar validadores.

## 9. Pendências científicas

A revisão clínica independente continua pendente. A aceitação estrutural e o alvo registrado não comprovam gabarito, unicidade, plausibilidade, equivalência clínica ou preservação do construto. Antes de gerar ou selecionar itens para um experimento científico, acordar o protocolo exigido por `AGENTS.md`, incluindo julgamento, cegamento e resolução de discordâncias.

'''
 text+=('''O shift cíclico e a opção E reproduzem as condições existentes. Investigar efeitos da posição das alternativas e não interpretar a escolha de E como evidência clínica suficiente de invalidade.
''' if shift else '''From Answers pode gerar um cenário que preserve a letra, mas avalie outro conhecimento. Investigar a preservação do construto e possíveis pistas ou reconhecimento de questões pelas alternativas. A correção manual histórica registrada na Spec 6 não autoriza correção automática neste fluxo.
''')
 text+='''
Registrar lote, GPU e orçamento efetivo por item permite investigar variação entre configurações e seleção por falhas. Temperatura zero não garante identidade de resultados entre GPUs ou lotes. Qualidade clínica, construto, dificuldade e ranking permanecem dimensões distintas; não se fixam aqui exclusões por falha, métrica única, TRI ou conclusão esperada.
'''
 (ROOT/'Specs'/(name+'.md')).write_text(text)
