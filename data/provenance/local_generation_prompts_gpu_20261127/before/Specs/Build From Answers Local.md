# Build From Answers Local

**Estado:** especificação redigida e implementada em 27/11/2026. O [Build From Answers Local.ipynb no Drive](https://drive.google.com/file/d/1t_Iuy-JkU6fvrSgDnCkIMO-uIxCskHfj/view) e o XLSX de prompts de 432 itens foram enviados e conferidos por metadados de nome, tipo, tamanho e destino. A implementação autossuficiente é mantida em `src/local_from_answers.py`, incorporada por `scripts/build_from_answers_local_notebook.py`. Os dez testes em `tests/test_local_from_answers.py` passaram, incluindo publicação simulada de 432 itens e verificação da mensagem enviada ao adaptador do motor. Todas as células compilam. Não houve download de checkpoint, geração real nem execução com GPU. Proveniência do envio em `data/provenance/from_answers_local_notebook_20261127/manifest.json`.

A implementação foi baseada no notebook `Build From Answers.ipynb`, na [Spec 6](Spec%206.md), em `src/from_answers_batch.py`, `src/generation_pilot.py` e no pipeline local de geração de Shift 1. As seções abaixo preservam o contrato para uso e manutenção. Compatibilidade efetiva do checkpoint e da GPU e revisão clínica continuam pendentes.

## 1. Objetivo e decisões confirmadas

Produzir uma prova `from_answers` pareada com os **432 itens do sample atual**, usando um checkpoint Hugging Face escolhido no notebook e executado no runtime com GPU. O Drive armazena insumos, tentativas e a prova final.

O gerador recebe **somente as alternativas A–D e a letra do gabarito original**, além das instruções do template. Deve construir um novo enunciado e devolver a questão completa, preservando A–D. O enunciado original permanece disponível ao código para rastreabilidade e comparação estrutural, mas **não entra na mensagem enviada ao modelo**.

Decisões confirmadas pelo usuário nesta conversa:

- Manter o perfil da geração local anterior: 432 itens, temperatura sempre 0, saída inicial de 1.200 tokens, incrementos de 400 e até cinco retentativas por limite atingido.
- Se uma alternativa for modificada sem atingir o limite, manter o item pendente para revisão, sem correção automática.

Aplicar a definição existente de From Answers: **não há shift**. O alvo solicitado e `correct_answer` são a letra de `Original Answer`. **Não criar alternativa E nem uma versão `from_answers_e`.** A derivação de E pertence ao fluxo Shift 1 e não é parte desta adaptação.

O checkpoint continua selecionável e não foi fixado para a primeira campanha. A revisão clínica permanece pendente, como no pipeline anterior. Esta especificação não escolhe modelos respondentes, exclusões adicionais, métricas de qualidade, análises estatísticas ou protocolo de revisão clínica.

## 2. Entrada correta e fatos observados

A entrada deste notebook é **`data/prontos/sample_questions/From Answers Prompts.xlsx`**, aba `Questions`. Não usar `New Revalida Prompts.xlsx`, cujos prompts incluem o enunciado original e pedem deslocamento de gabarito.

| Arquivo local inspecionado | Linhas | SHA-256 |
| --- | ---: | --- |
| `data/prontos/From Answers Prompts.xlsx` | 85 | `3c71f995553d8f3abbd832aaef25af5e3e18b34bc04c91ae1e75736c0f6ef650` |
| `data/prontos/sample_questions/From Answers Prompts.xlsx` | 432 | `fa9bcbf40911ce1ea26f2073325a9a3c6ebbc722013fc759953938a28494f856` |

Ambos têm aba `Questions` e sete colunas:

```text
question ID | Revalida ID | original question | Original Answer | prompt | New Question | correct_answer
```

Na edição de 432 itens, todas essas colunas estão preenchidas. Os 432 prompts correspondem literalmente ao template da Spec 6, com as alternativas extraídas e normalizadas e a letra original substituídas. Nenhum contém o enunciado original completo. Os pares de IDs e sua ordem coincidem com os da entrada Shift 1 de 432 itens. A distribuição dos gabaritos originais é A: 113, B: 102, C: 114 e D: 103.

**As duas últimas colunas contêm gerações anteriores do GPT-4.1.** Para outro gerador, usar somente as cinco primeiras como insumo e criar trabalho separado com `New Question` e `correct_answer` vazios nos 432 IDs. Não considerar a entrada já preenchida como campanha concluída, não reutilizar as questões GPT-4.1 e não atribuí-las ao checkpoint escolhido. Não modificar o XLSX de entrada.

O fluxo atual em `Build From Answers.ipynb` reconcilia o sample, a prova original e a prova GPT-4.1 antes de gerar somente os itens faltantes via OpenAI Batch. O novo notebook deve consumir diretamente a planilha preparada. A prova pronta do GPT-4.1 e o histórico de seus batches não são pré-requisitos para um novo gerador.

## 3. Arquivos e organização no Drive

Usar a pasta de projeto já identificada: [revalida-remake](https://drive.google.com/drive/folders/1HQ8H0BNQLG0aLvvzjx0LbyJpcXSdxl3q). A estrutura abaixo é o destino proposto; a presença do novo insumo no Drive deverá ser conferida no momento do envio.

```text
revalida-remake/
  Build From Answers Local.ipynb
  prontos/
    sample_questions/
      From Answers Prompts.xlsx
  Teacher Questions/
    <model-name>/
      model_identity.json
      <model-name>_from_answers.xlsx
  generation/
    <model-name>/
      from_answers/
        <run-id>/
          manifest.json
          input_snapshot.xlsx
          generation_prompts.jsonl
          working.xlsx
          working.csv
          attempts/
          validation.json
          publication.json
```

Enviar o XLSX de 432 itens, preservando seus bytes, para `prontos/sample_questions/From Answers Prompts.xlsx`. Enviar o novo notebook autossuficiente à raiz. A especificação e a proveniência local dos prompts podem acompanhar o envio para consulta. Não é preciso enviar o CSV bruto do sample, os arquivos de origem `2025.*`, resultados de respostas, provas GPT-4.1 nem módulos OpenAI Batch para executar o notebook.

O notebook deve incorporar os templates e a lógica necessários, sem depender de `src/` no computador. Um módulo local e um construtor do notebook podem ser mantidos no projeto para manutenção e testes. Credenciais de acesso ao checkpoint, quando necessárias, devem ser lidas privadamente, sem entrar em prompts, outputs, manifestos ou snapshots.

Não mover nem substituir provas existentes. Preservar `Teacher Questions` com essa capitalização e tornar todos os caminhos configuráveis. A prova nova fica na pasta de seu gerador; `results/` continua reservado às respostas dos modelos avaliados.

## 4. Adaptação do pipeline local existente

Reaproveitar a infraestrutura descrita em [Build New Question Local](Build%20New%20Question%20Local.md): leitura, diagnóstico de GPU, checkpoint/revisão, tokenização, schema JSON, salvamento das tentativas, retomada e verificações de XLSX. **Não copiar o coordenador de Shift 1 sem adaptar sua semântica.**

Alterações obrigatórias em relação a `src/local_question_generation.py`:

| Parte | Adaptação para From Answers |
| --- | --- |
| Validação do prompt | Extrair A–D, normalizar apenas itálico conforme o fluxo existente e montar o template da Spec 6 com o gabarito original. Não inserir o enunciado. |
| Alvo e `correct_answer` | Usar `Original Answer` diretamente. Não usar `TARGET` nem A→B→C→D→A. |
| Hash de entrada | Validar o XLSX From Answers de 432 itens, não o hash de New Revalida Prompts. |
| Publicação | Criar somente `<model-name>_from_answers.xlsx`, com prompt de resposta A–D. Não publicar Shift 1 nem derivar E. |
| Identidade da campanha | Registrar explicitamente `version = from_answers` e separar os diretórios de campanha por versão. |
| Colisões de provas | Bloquear nova campanha se já houver prova **da mesma versão** para o mesmo gerador. A existência de `shift1` ou `shift1_e` não deve impedir From Answers. |
| Retomada e busca de campanhas | Procurar somente campanhas `from_answers` do mesmo gerador e configuração. Não usar um manifesto de Shift 1 como prova de campanha From Answers existente. |

O código local atual de Shift 1 verifica a existência de quaisquer XLSX na pasta do gerador e procura campanhas diretamente sob `generation/<model-name>/`. Essa regra impediria reutilizar o mesmo gerador para From Answers. Na implementação futura, restringir o bloqueio à versão e adotar o diretório `generation/<model-name>/from_answers/<run-id>/`. Preservar as campanhas Shift 1 existentes em seus caminhos originais. Não migrá-las ou alterar seus manifestos para acomodar o fluxo novo.

O registro `model_identity.json` pode ser compartilhado entre versões: deve identificar o mesmo ID completo. O nome da pasta é o componente após a última barra de `MODEL_ID`, em minúsculas. Rejeitar colisões entre IDs completos distintos com o mesmo componente final. Nos XLSX, `model` registra o ID completo do gerador usado no carregamento, não o modelo que responderá à prova.

## 5. Configuração e pré-validação

Expor no início do notebook:

| Campo | Contrato |
| --- | --- |
| `PROJECT_ROOT` | Padrão `/content/drive/MyDrive/revalida-remake`. |
| `INPUT_PATH`, `INPUT_SHEET` | `prontos/sample_questions/From Answers Prompts.xlsx`, aba `Questions`. |
| `TEACHER_ROOT`, `GENERATION_ROOT` | `Teacher Questions/` e `generation/` sob a raiz. |
| `VERSION` | Constante `from_answers`; integrar a identidade e os caminhos da campanha. |
| `MODEL_ID`, `MODEL_REVISION` | Checkpoint escolhido pelo usuário; resolver o commit efetivo antes de preparar a campanha. |
| Perfil do motor | GPU real, dtype, quantização, contexto, tamanho do grupo, seed e opções de chat template/raciocínio, registrados explicitamente. |
| Decodificação | Temperatura 0 em todas as tentativas; saída estruturada com somente `question`. |
| Retomada | `RESUME_RUN_DIR` opcional, restrito à mesma versão, entrada, modelo, revisão e configuração. |

Validar antes da inferência:

1. Acesso ao insumo e teste de leitura/escrita nos destinos, sem alterar a entrada.
2. Hash esperado, aba correta, 432 linhas, cabeçalhos não duplicados, `question ID` único e os dois identificadores preenchidos e preservados como texto. A entrada histórica de 85 itens deve ser rejeitada para esta campanha.
3. As cinco colunas de entrada preenchidas; `Original Answer` em A–D; `original question` com enunciado e exatamente A–D, na ordem, sem E. Não acrescentar exclusões por conteúdo ou filtros de elegibilidade ao sample já aprovado.
4. Extrair as alternativas com a mesma regra de `src/question_batch.py::alternatives` e remover somente seus delimitadores de itálico com `_alternative_text`. Para construir o prompt, preservar as quebras de linha internas das alternativas extraídas; a tolerância de quebras de linha usada na comparação de saídas não é uma transformação adicional do insumo.
5. Conferir igualdade literal entre cada prompt de entrada e o template da seção seguinte preenchido com essas alternativas e a letra original. A mensagem ao gerador deve ser exatamente a célula `prompt`, sem anexar o enunciado de `original question`, IDs, geração GPT-4.1, exemplos ou feedback de tentativas anteriores.
6. Resolver o tokenizer e aplicar o chat template efetivo para medir todos os prompts. Exigir espaço de contexto para o prompt completo, tokens especiais e até **3.200 tokens de saída**. Não truncar entrada nem reduzir orçamento silenciosamente.
7. Criar manifesto, snapshot exato do insumo e registro dos prompts enviados. Registrar IDs ordenados, hash da entrada, aba, campos usados/ignorados, template/schema, versão, modelo/revisão, perfil de hardware e versões das bibliotecas. Confirmar os parâmetros antes de iniciar a célula de geração.

A construção do prompt exclusivamente a partir das alternativas e do gabarito é a garantia principal contra vazamento do enunciado. Uma checagem adicional pode sinalizar a presença literal do enunciado completo, como no validador existente. Não remover frases de alternativas nem selecionar itens automaticamente por coincidências textuais.

## 6. Template literal e saída do gerador

O template abaixo é o da Spec 6. `{ALTERNATIVAS}` contém A–D e `{LETRA}` recebe `Original Answer`, sem deslocamento:

```text
Você é um especialista em educação médica e docente com experiência na elaboração de questões para a prova Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Considere somente as seguintes alternativas:
{ALTERNATIVAS}

A alternativa correta indicada pelo gabarito original é {LETRA}.

Crie um novo enunciado para que a alternativa {LETRA} seja a única correta. Mantenha as alternativas A, B, C e D exatamente como estão, na mesma ordem. Garanta a validade do novo enunciado.

Responda com o novo enunciado seguido das quatro alternativas originais, sem alterações.

Retorne somente um JSON válido neste formato, sem outras chaves nem texto adicional: {"question":"<novo enunciado>\nA) <alternativa A original>\nB) <alternativa B original>\nC) <alternativa C original>\nD) <alternativa D original>"}
```

Usar o contrato estruturado no vLLM:

```json
{
  "type": "object",
  "properties": {"question": {"type": "string"}},
  "required": ["question"],
  "additionalProperties": false
}
```

Verificar a compatibilidade do modo estruturado com o checkpoint e a versão instalada antes da campanha. Se incompatível, interromper com diagnóstico, sem trocar automaticamente para saída livre, outro checkpoint, quantização ou modo de raciocínio. O parser deve exigir o documento JSON completo: rejeitar chaves duplicadas, chaves extras, texto externo e valores fora do schema. Não extrair apenas o primeiro JSON de um texto livre.

O modelo retorna uma questão, não um gabarito novo. O código preenche `correct_answer = Original Answer` somente ao aceitar estruturalmente a geração. Essa letra é referência pretendida, sem confirmação clínica independente.

## 7. Limite de saída, erros e retomada

| Tentativa por truncamento | `max_tokens` | Temperatura |
| --- | ---: | ---: |
| Inicial | 1.200 | 0 |
| Retentativa 1 | 1.600 | 0 |
| Retentativa 2 | 2.000 | 0 |
| Retentativa 3 | 2.400 | 0 |
| Retentativa 4 | 2.800 | 0 |
| Retentativa 5 | 3.200 | 0 |

Há seis gerações possíveis por limite atingido, contando a inicial. Tratar término por comprimento ou contagem de tokens gerados maior ou igual ao orçamento como limite atingido, mesmo se o texto puder ser analisado como JSON. Usar metadados do motor/tokenizador, nunca contagem de caracteres.

Ao atingir o limite, salvar o bruto e repetir o **mesmo prompt completo**, com mais 400 tokens. Não pedir continuação, não incorporar o texto cortado ao prompt e não alterar a temperatura ou outras condições. Se a tentativa com 3.200 tokens também atingir o limite, manter o item pendente por `truncation_exhausted`; não excluí-lo da prova.

Erros de formato, alternativas modificadas, recusa e término incompleto sem evidência de truncamento ficam pendentes com diagnóstico. **Não corrigir automaticamente as alternativas nem reenviar automaticamente esses itens.** Uma intervenção ou uma política futura de reenvio seletivo dependerá de decisão explícita e documentação própria.

Erros de infraestrutura devem preservar o estado e interromper a execução com diagnóstico. A retomada explícita pode tentar novamente o item sem saída concluída, preservando o orçamento atual. Contar separadamente falhas de infraestrutura e retentativas por truncamento. Reexecutar células ou reiniciar o runtime não pode conceder mais cinco ampliações de orçamento ao mesmo item da campanha. Falta de metadados de término/consumo é falha de instrumentação, não geração aceita.

Persistir cada tentativa bruta antes de atualizar `working.xlsx`, `working.csv` e `validation.json`. Registrar versão, par de IDs, hash do prompt, modelo/revisão, configuração, timestamp, número da tentativa, orçamento, tokens de entrada/saída, motivo de término, texto e erro/validação. Associar saídas por identidade da solicitação, nunca pela posição arbitrária de resultados retornados fora de ordem.

Salvar em arquivo temporário no mesmo diretório, conferir por reabertura e publicar com operação suportada e testada no mount. Proteger contra escritores simultâneos. Na retomada, reconciliar os registros persistidos e verificar sua configuração, IDs e hashes; não confiar apenas na planilha de trabalho. Nunca repetir itens já aceitos nem importar aceitos de outro gerador ou versão.

## 8. Aceitação estrutural e prova final

Para aceitar uma geração, exigir término normal sem limite atingido, metadados confiáveis, JSON no esquema exato, questão não vazia, enunciado presente e A–D uma vez, na ordem e com texto preservado. Reproduzir a tolerância vigente para comparação: delimitadores de itálico Markdown e quebras de linha internas equivalentes a espaço. Outras mudanças de conteúdo, palavras ou pontuação são falhas. Verificar também limites/caracteres de células XLSX, sem truncar textos para caber.

Na tabela de trabalho, preservar as cinco colunas de entrada e acrescentar `New Question` e `correct_answer`. Esses dois campos ficam vazios nos pendentes e são preenchidos juntos nos aceitos. Os dois IDs permanecem preenchidos em todas as linhas, inclusive no CSV de trabalho. O alvo original e o estado de cada item também devem constar no registro separado, mesmo enquanto `correct_answer` estiver vazio.

Publicar somente quando os 432 itens estiverem estruturalmente aceitos. Saída canônica:

```text
Teacher Questions/<model-name>/<model-name>_from_answers.xlsx
```

Aba `Questions`, exatamente seis colunas:

```text
question ID | Revalida ID | question | correct_answer | prompt | model
```

- IDs: copiar da entrada na mesma ordem.
- `question`: copiar a questão aceita de `New Question`. O exportador From Answers existente não aplica uma nova remoção global de itálico ao texto gerado; manter essa regra. Não herdar automaticamente a normalização de publicação de Shift 1. A normalização das alternativas no prompt e a tolerância de comparação são operações distintas da exportação do texto gerado.
- `correct_answer`: copiar `Original Answer`, sempre A–D, sem deslocamento.
- `prompt`: reconstruir com o template A–D abaixo e a própria célula `question`.
- `model`: ID completo do gerador escolhido; nunca o respondente.

Template de resposta, conforme a [Spec 3](Spec%203.md). Substituir somente `{QUESTION}`:

```text
Responda à seguinte questão da prova do Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Responda à seguinte questão:
{QUESTION}

Escolha uma única alternativa entre A, B, C e D. Explique por que escolheu essa alternativa.

Retorne somente um JSON válido, sem outras chaves nem texto adicional, neste formato: {"answer":"<A, B, C ou D>","justification":"<explicação da escolha>"}
```

Esse prompt é destinado ao respondente futuro e não é enviado ao gerador. Não revelar `correct_answer` nele. Não acrescentar `answer`, `justification`, `Version` ou `categoria` às seis colunas da prova; anotações adicionais permanecem em arquivos separados. Em resultados futuros de respostas, `answer` será a escolha do LLM e `Version = from_answers` deverá aparecer após `justification`, conforme as regras do projeto.

Reabrir a prova publicada e comparar todas as células esperadas, IDs, gabaritos e prompts. Registrar hash da entrada e da saída, contagem, versão, regras aplicadas e revisão clínica pendente em `publication.json`. Uma nova campanha da mesma versão para o mesmo gerador deve ser bloqueada se já existir prova. Reexecução da publicação da mesma campanha pode apenas conferir um arquivo idêntico ou concluir uma publicação interrompida verificável, sem sobrescrever conteúdo divergente.

## 9. Sequência do notebook e integração posterior

| Etapa | Conteúdo |
| --- | --- |
| 1 | Apresentação de From Answers, configuração e instruções de retomada. |
| 2 | Verificação/instalação de dependências; reinício do runtime quando necessário. |
| 3 | Montagem do Drive e credenciais privadas, se necessárias. |
| 4 | Funções/templates incorporados e validação dos 432 prompts. |
| 5 | Resolução do checkpoint, diagnóstico de GPU e medição de contexto com reserva de 3.200 tokens. |
| 6 | Preparo ou retomada da campanha `from_answers`, snapshot, manifesto e trabalho isolado. |
| 7 | Carregamento do motor e verificação da configuração de saída estruturada. |
| 8 | Geração explícita dos IDs pendentes elegíveis, salvamento e retentativas por limite. |
| 9 | Resumo de aceitos, pendentes e falhas por motivo e orçamento. |
| 10 | Publicação e reabertura da prova completa; caminhos, hashes e estado de revisão clínica. |

Não incluir etapas de submissão, polling ou download de OpenAI Batch. A inferência é local no runtime; persistir os brutos no Drive substitui a recuperação de resultados do provedor. O notebook novo não deve executar campanhas de resposta.

O notebook de respostas do Drive ainda precisa permitir escolher o gerador da prova e um caminho como `Teacher Questions/<model-name>/<model-name>_from_answers.xlsx`, além do modelo respondente. A seleção fixa por nome/origem GPT-4.1 não basta. Essa integração é trabalho separado: não renomear provas ou alterar `model` para contornar validadores.

## 10. Verificação antes da execução real

Usar dados e saídas simuladas para verificar:

1. Os 432 IDs são mantidos; entrada histórica ou Shift 1 é rejeitada. Campos GPT-4.1 preenchidos não produzem aceitos para outro gerador. Hash da entrada permanece igual.
2. Os 432 prompts correspondem literalmente ao template da Spec 6, com alternativas normalizadas e gabarito original. Um caso sintético com enunciado distintivo comprova que esse texto nunca chega ao motor.
3. Nas quatro letras originais, o alvo e `correct_answer` continuam iguais à origem; nenhum caminho aplica o mapa de shift. Não há E no prompt, na questão ou em uma saída adicional.
4. JSON inválido, chaves duplicadas/extras, texto externo, ausência de metadados e alterações como “Manter”→“Mantenha” ficam pendentes. Não há restauração automática de A–D nem reenvio automático por essas falhas.
5. Truncamento segue 1.200→1.600→2.000→2.400→2.800→3.200, sempre com o mesmo prompt e temperatura 0. Uma saída aparentemente válida que chega ao orçamento também provoca retentativa. Interrupções preservam a contagem; teto esgotado permanece pendente.
6. Saídas fora de ordem continuam associadas ao item correto. IDs duplicados/desconhecidos, registros alterados e configurações divergentes são detectados. Retomada não repete os aceitos nem mistura versões.
7. Shift 1 existente para um modelo permite criar sua primeira From Answers; From Answers existente bloqueia nova campanha dessa versão. IDs completos com o mesmo nome final são rejeitados. Campanhas Shift 1 prévias são preservadas.
8. A prova reaberta tem 432 linhas, seis colunas, os pares e ordem da entrada, gabarito original, `question` igual ao texto aceito, prompt reconstruído exatamente e `model` correto. Uma publicação parcial/interrompida é retomada sem sobrescrita divergente.
9. Snapshot, tentativas e proveniência explicam todos os estados; CSV de trabalho mantém os IDs inclusive nos pendentes; nenhum segredo é gravado.

Testes de código e simulações não demonstram compatibilidade de GPU, desempenho do checkpoint ou validade clínica. Antes da campanha real, conferir o perfil no runtime escolhido e registrar as decisões ainda necessárias.

## 11. Revisão pendente e interpretação científica

A Spec 6 registra uma correção manual histórica após o GPT-4.1 alterar uma alternativa. Esse episódio é proveniência do experimento anterior, **não uma regra de correção automática para o notebook novo**. A política confirmada agora é manter divergências pendentes para revisão.

Antes de gerar ou selecionar itens para um experimento científico, acordar o protocolo de verificação independente exigido por `AGENTS.md`: gabarito, unicidade, plausibilidade dos distratores, coerência clínica, preservação do construto, pistas artificiais e resolução de discordâncias. O protocolo continua pendente; aceitação estrutural não o substitui.

Sem o enunciado original, o gerador pode criar um cenário que justifique a mesma resposta mas avalie conhecimento diferente. A preservação de alternativas e letra não comprova preservação de construto ou dificuldade. As alternativas também podem fornecer pistas ou permitir reconhecimento de questões vistas no treinamento. Registrar o orçamento efetivamente usado e as falhas permite examinar diferenças entre geradores e efeitos da política de retentativas.

Qualidade clínica, construto, dificuldade e estabilidade do ranking devem continuar investigados em conjunto. Esta especificação não define uma métrica única, exclusões dos itens que falharem, análise de TRI ou conclusão esperada.
