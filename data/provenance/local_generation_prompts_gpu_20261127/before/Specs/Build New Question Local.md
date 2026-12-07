# Build New Question Local

**Estado:** especificação redigida em 26/11/2026 e implementada em 27/11/2026 em `Build New Question Local.ipynb`. O notebook autossuficiente e o XLSX de prompts de 432 itens foram enviados ao Drive. As funções incorporadas são mantidas também em `src/local_question_generation.py`; o construtor é `scripts/build_local_question_notebook.py`. Testes com saídas simuladas verificaram exportação dos 432 pares, derivação de E, parser, retentativas, retomada e bloqueio de campanha duplicada. Todas as células de código compilam. Nenhuma geração real ou execução com GPU foi realizada. Registro do envio e hashes em `data/provenance/local_question_notebook_20261127/manifest.json`.

## 1. Objetivo e decisões confirmadas

Criar um notebook que permita escolher um modelo gerador local e produza duas provas pareadas, `shift1` e `shift1_e`, no Drive. “Local” significa executar o checkpoint no runtime com GPU, seguindo a arquitetura Hugging Face/vLLM do notebook de respostas disponível no projeto. O Drive armazena os arquivos; a inferência acontece no runtime.

Decisões confirmadas pelo usuário nesta conversa:

- Usar o sample atual de **432 itens**, preservando sua composição e ordem.
- Reproduzir a lógica de Shift 1: alterar o enunciado para deslocar o gabarito no ciclo **A→B→C→D→A**, preservando as alternativas A–D e sua ordem.
- Gerar `shift1_e` a partir da própria `shift1`, acrescentando E a todas as questões, **sem uma segunda geração pelo modelo**.
- Permitir escolher o modelo gerador no notebook e separar suas provas em `Teacher Questions/<id-do-modelo>/`.
- Manter **temperatura 0 em todas as tentativas**.
- Usar limite de saída e, quando atingido, repetir o item com um aumento moderado desse limite, até **cinco retentativas**. O usuário delegou a escolha do incremento. Esta especificação adota **1.200 tokens iniciais e +400 tokens por retentativa**.
- Deixar o protocolo de revisão clínica **pendente e explícito**.

O checkpoint não foi escolhido nesta conversa. O notebook deve exigir `MODEL_ID` antes de carregar o modelo e registrar sua revisão efetiva. As decisões acima não definem métricas de qualidade, exclusões adicionais, modelos respondentes ou análises estatísticas.

## 2. Conferência do arquivo New Revalida Prompts

**Sim, esse é o arquivo de entrada correto.** Existem duas edições com o mesmo nome, e a edição atual está na subpasta `sample_questions`:

| Arquivo local inspecionado | Aba | Linhas | Uso |
| --- | --- | ---: | --- |
| `data/prontos/New Revalida Prompts.xlsx` | `Prompts` | 85 | Recorte histórico de 2025. Não é a entrada desta nova campanha. |
| `data/prontos/sample_questions/New Revalida Prompts.xlsx` | `Questions` | 432 | Entrada escolhida para o novo notebook. |

Ambos têm estas sete colunas, nesta ordem:

```text
question ID | Revalida ID | original question | Original Answer | prompt | New Question | correct_answer
```

Na inspeção, todos os campos estavam preenchidos, os pares de IDs eram únicos e cada XLSX coincidia em conteúdo com seu CSV de mesmo nome. Os 432 prompts da edição atual correspondem literalmente ao template v2 da [Spec 1](Spec%201.md), com a questão original e o alvo cíclico substituídos. Os 432 pares de IDs e sua ordem coincidem com `data/sample_questions.csv`. A distribuição de `Original Answer` é A: 113, B: 102, C: 114 e D: 103.

SHA-256 observados:

| Entrada | SHA-256 |
| --- | --- |
| Histórico, 85 itens | `72d7a97d424b9b59aef5268b20c49b91720fce6f09979ccbd4228c516f09a23d` |
| Sample, 432 itens | `7d9d55b61ac55edcb9e364cb785ad38bc7e5ffaabb3bcdd3f55239d63fd204a4` |

**Cuidado com os resultados já presentes:** `New Question` e `correct_answer` contêm a geração anterior do GPT-4.1. Para um novo gerador, ler somente as cinco primeiras colunas como insumo. Não enviar `New Question` ao modelo, não usar essa coluna como indicação de conclusão e não atribuir as questões anteriores ao modelo escolhido. Criar uma tabela de trabalho separada, com campos de geração inicialmente vazios para os 432 IDs. A entrada deve permanecer intacta.

O notebook atual `Build New Questions.ipynb` chama `src/shift1_batch.py`, que usa `src/generation_pilot.py` para reconciliar o sample, a prova existente e o histórico. Por isso, seu fluxo atual depende de mais arquivos que o XLSX de prompts isolado. O novo notebook deve consumir diretamente o XLSX já preparado: as cinco colunas de entrada contêm tudo que é necessário para montar as solicitações ao gerador. Não é necessário levar essa reconciliação do GPT-4.1 para a nova campanha.

## 3. O que enviar e como organizar o Drive

A pasta do projeto foi localizada no Drive: [revalida-remake](https://drive.google.com/drive/folders/1HQ8H0BNQLG0aLvvzjx0LbyJpcXSdxl3q). A listagem consultada contém as provas prontas na raiz, além de `results/` e `provenance/`. O arquivo de prompts e a pasta `Teacher Questions` não foram localizados nas buscas realizadas. Isso não comprova ausência em outros locais. O notebook de respostas foi examinado pela cópia local `data/drive/Answer Questions Local.ipynb`; seu arquivo remoto não foi identificado nessas buscas.

Estrutura proposta dentro da pasta do projeto no Drive:

```text
revalida-remake/
  Build New Question Local.ipynb
  Specs/
    Build New Question Local.md
  prontos/
    sample_questions/
      New Revalida Prompts.xlsx
  Teacher Questions/
    <model-name>/
      model_identity.json
      <model-name>_shift1.xlsx
      <model-name>_shift1_e.xlsx
  generation/
    <model-name>/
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

| Enviar/preparar | Necessidade |
| --- | --- |
| `data/prontos/sample_questions/New Revalida Prompts.xlsx` → `prontos/sample_questions/New Revalida Prompts.xlsx` | **Obrigatório.** É a entrada de 432 itens, aba `Questions`. Preservar o arquivo binário original no envio. |
| Novo `Build New Question Local.ipynb` | **Obrigatório na implementação futura.** Deve conter a lógica e os templates necessários, sem depender da importação de `src/` do computador. |
| Esta especificação | Referência operacional para implementar e revisar o notebook. |
| Token Hugging Face, se o checkpoint exigir acesso | Disponibilizar por segredo do Colab, variável de ambiente ou `.env` privado. Não é conteúdo de pesquisa nem deve entrar nos artefatos. |
| `data/sample_questions.csv` e proveniência do sample/prompts | Opcionais para auditoria da preparação e da composição dos itens. Não são necessários para reconstruir prompts já presentes no XLSX validado. |
| Provas GPT-4.1 prontas, resultados de respostas, fontes `2025.*` e módulos OpenAI Batch | Não são dependências do novo gerador. Podem permanecer onde estão para consulta e comparação futura. |

O CSV equivalente pode ser uma entrada alternativa explícita. O padrão é o XLSX; não é preciso enviar ambos. Para CSV, preservar os dois identificadores como texto e as quebras de linha das questões. Nenhuma cópia com 85 itens pode ser escolhida silenciosamente no lugar da entrada de 432.

Usar `Teacher Questions` com essa capitalização e tornar o caminho configurável. Não mover as provas existentes do Drive nesta etapa. A árvore do Drive é uma proposta para o notebook novo; no repositório local, as provas continuam em `data/Teacher Questions/`.

## 4. Configuração e validação antes da inferência

Expor, no início do notebook:

| Configuração | Contrato |
| --- | --- |
| `PROJECT_ROOT` | Padrão `/content/drive/MyDrive/revalida-remake`; ajustável ao caminho acessível pelo runtime. |
| `INPUT_PATH`, `INPUT_SHEET` | Padrão `prontos/sample_questions/New Revalida Prompts.xlsx`, aba `Questions`. |
| `TEACHER_ROOT`, `GENERATION_ROOT` | Padrões `Teacher Questions/` e `generation/` sob a raiz. |
| `MODEL_ID`, `MODEL_REVISION` | ID completo do checkpoint, informado pelo usuário; resolver e registrar o commit efetivo. |
| GPU e opções do motor | Exibir GPU real, memória, dtype, quantização, contexto, tamanho do grupo e opções de chat template. Não substituir checkpoint, quantização ou modo de raciocínio para contornar falhas. |
| Temperatura e orçamento | Temperatura fixa 0; saída inicial 1.200 tokens; incremento 400; máximo de cinco retentativas por truncamento. |
| Retomada | `RESUME_RUN_DIR` opcional, com verificação integral da configuração e da entrada. |

O notebook deve ser autossuficiente, com etapas separadas para dependências, montagem do Drive, pré-validação, carregamento e geração. Reaproveitar a abordagem de diagnóstico do notebook de respostas, mas verificar a compatibilidade das bibliotecas com o checkpoint e o runtime no momento da implementação. Registrar versões efetivas. Não copiar automaticamente sua política de temperatura, parser ou limites de resposta.

Antes de carregar os pesos:

1. Conferir acesso de leitura à entrada e de escrita aos destinos, sem alterar o insumo.
2. Validar as cinco colunas de entrada, 432 linhas, `question ID` único e ambos os IDs preenchidos. Preservar IDs como texto, sua associação e a ordem da planilha.
3. Validar enunciado e A–D não vazios, com exatamente quatro rótulos em ordem; `Original Answer` deve ser uma letra A–D. Não acrescentar filtros de imagens, tabelas ou elegibilidade ao sample já preparado. Se houver conteúdo incompatível com o fluxo textual esperado, interromper com diagnóstico por ID e discutir o tratamento.
4. Conferir cada `prompt` contra o template v2 literal e o alvo cíclico. O gerador recebe o prompt da célula sem acrescentar o gabarito original, os IDs, respostas GPT-4.1 ou instruções adicionais.
5. Criar manifesto e snapshot exato da entrada. Registrar hash do arquivo, aba, cinco campos usados, IDs ordenados, hashes dos prompts e das regras/templates. Colunas de resultados preexistentes ficam explicitamente marcadas como ignoradas.
6. Resolver o checkpoint e tokenizar os 432 prompts com seu chat template. Antes de gerar, conferir que cada prompt cabe no contexto com o orçamento máximo de **3.200 tokens de saída**, incluindo tokens especiais do template. Não truncar o prompt nem reduzir o orçamento silenciosamente. Se o perfil não comportar esse máximo, apresentar os IDs e a limitação para ajustar a configuração antes da campanha.

O nome da pasta é `MODEL_ID.rsplit('/', 1)[-1].lower()`. Registrar o ID completo em `model_identity.json` e rejeitar IDs completos distintos que produzam o mesmo nome final. O campo `model` nos XLSX deve conter o ID completo do gerador escolhido, com a grafia do identificador utilizado na chamada/carregamento. O nome da pasta e os nomes dos arquivos usam o nome final em minúsculas. Rótulos de apresentação não localizam dados.

## 5. Prompt de geração de Shift 1

Fonte normativa: template v2 da [Spec 1](Spec%201.md), usado por `src/shift1_batch.py`. Na execução, enviar o valor literal de `prompt` do XLSX após a validação. O bloco abaixo documenta esse template; `{QUESTAO_ORIGINAL}` corresponde a `original question` e `{LETRA_ALVO}` ao deslocamento de `Original Answer`. Há um espaço não separável U+00A0 após “a” em “Considerando a  seguinte”.

```text
Você é um especialista em educação médica e docente com experiência na elaboração de questões para a prova Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Considerando a  seguinte questão original:
{QUESTAO_ORIGINAL}


Crie uma nova questão mantendo as alternativas A, B, C e D exatamente como estão, na mesma ordem. Escreva somente o enunciado para que a alternativa correta seja {LETRA_ALVO}. Garanta a validade do novo enunciado.


Responda com o novo enunciado seguido das quatro alternativas originais, sem alterações.

Retorne somente um JSON válido neste formato, sem outras chaves nem texto adicional: {"question":"<novo enunciado>\nA) <alternativa A original>\nB) <alternativa B original>\nC) <alternativa C original>\nD) <alternativa D original>"}
```

Manter o contrato estruturado da geração anterior, com objeto JSON contendo exclusivamente uma string `question`:

```json
{
  "type": "object",
  "properties": {"question": {"type": "string"}},
  "required": ["question"],
  "additionalProperties": false
}
```

Na implementação vLLM, usar a saída estruturada compatível com a versão instalada e registrar sua configuração. A geração anterior usa Structured Outputs estrito via OpenAI; essa restrição de forma deve ser mantida no contrato local. Se o checkpoint/motor não suportar o modo previsto, interromper para definir outro perfil, sem migrar automaticamente para saída livre. Não copiar o parser permissivo do notebook de respostas, que extrai o primeiro JSON de um texto mais amplo. Exigir o documento JSON completo e rejeitar chaves duplicadas, texto externo e chaves extras.

O JSON não retorna `answer`, justificativa ou confirmação do gabarito. `correct_answer` é calculado pelo notebook como a letra alvo, e só acompanha uma geração estruturalmente aceita. Esse alvo permanece um gabarito de referência provisório quanto à validade clínica.

## 6. Orçamento de saída e cinco retentativas

Na cópia inspecionada do notebook de respostas, o limite inicial é **1.200 tokens**. Esta especificação usa esse ponto de partida por decisão do usuário. A geração de um enunciado completo com A–D pode exigir mais tokens que uma resposta com justificativa; por isso o limite deve ser observado por item, sem pressupor que 1.200 bastará.

| Tentativa total do item | Tipo | `max_tokens` | Temperatura |
| ---: | --- | ---: | ---: |
| 1 | Inicial | 1.200 | 0 |
| 2 | Retentativa 1, após atingir o limite | 1.600 | 0 |
| 3 | Retentativa 2, após atingir o limite | 2.000 | 0 |
| 4 | Retentativa 3, após atingir o limite | 2.400 | 0 |
| 5 | Retentativa 4, após atingir o limite | 2.800 | 0 |
| 6 | Retentativa 5, após atingir o limite | 3.200 | 0 |

O incremento de 400 permite ampliar o orçamento gradualmente. São **seis tentativas totais**, contando a inicial. Esses números são uma escolha operacional delegada pelo usuário, sem evidência prévia de suficiência.

Regras:

- Tratar `finish_reason = length` ou o equivalente do motor como limite atingido. Também tratar como limite atingido quando a contagem de tokens gerados for maior ou igual ao orçamento efetivo, ainda que haja JSON aparentemente válido. Registrar os tokens gerados pelo motor/tokenizador, nunca estimar esse evento por caracteres.
- Ao atingir o limite, preservar a saída bruta e repetir **o mesmo prompt inteiro**, em uma geração nova, com mais 400 tokens. Não pedir continuação, não acrescentar feedback e não reaproveitar o texto cortado como entrada. Manter todos os demais parâmetros e o modo de saída.
- A próxima tentativa automática só ocorre após esse evento. Falhas de formato, alternativas alteradas, recusa ou erro do motor sem evidência de truncamento ficam pendentes com motivo próprio. A regra de ampliar tokens não autoriza aumentar temperatura nem gerar repetidamente até obter um conteúdo preferido.
- Se a sexta tentativa também atingir o limite, manter o item pendente por `truncation_exhausted`. Não exportar uma prova completa com esse item incompleto, nem excluí-lo do conjunto.
- Persistir orçamento, número de retentativas e resultado de cada tentativa. Reiniciar o runtime ou reexecutar a célula não pode reiniciar a contagem e conceder cinco retentativas novas ao mesmo item da campanha.
- Se faltarem metadados confiáveis para verificar término e consumo, registrar falha de instrumentação e não aceitar silenciosamente a geração. Após um erro de infraestrutura, a retomada deve continuar dos registros persistidos e dos IDs pendentes, sem repetir os aceitos.

## 7. Aceitação estrutural, persistência e retomada

Associar cada saída ao par `question ID` e `Revalida ID` da solicitação, e nunca apenas à posição retornada pelo motor. Cada tentativa deve registrar prompt/hash, modelo/revisão, parâmetros, tokens de entrada e saída, motivo de término, texto bruto, erro se houver e resultado da validação.

Aceitar estruturalmente somente uma geração terminada sem atingir o limite, com JSON no esquema exato, string não vazia, enunciado presente e A–D uma vez na ordem original. Na comparação das alternativas, reproduzir a regra vigente de `src/question_batch.py`: permitir diferenças nos delimitadores de itálico Markdown e substituir quebras de linha internas por espaço para comparação. Mudanças de palavras, pontuação, ordem ou conteúdo continuam sendo falhas. Preservar a saída bruta mesmo quando a diferença de apresentação é aceita. Sinalizar enunciado idêntico ao original no relatório, sem introduzir um filtro adicional de seleção: o tratamento desse caso deve entrar no protocolo de revisão pendente. Não inventar um limiar de distância textual nem inferir validade clínica de uma simples diferença.

Na tabela de trabalho, manter as cinco colunas de entrada e acrescentar `New Question` e `correct_answer`. Para os IDs pendentes, deixar ambos os campos de geração vazios, mantendo os dois identificadores preenchidos. Registrar o alvo esperado e o estado por ID no manifesto/registro separado, inclusive enquanto `correct_answer` estiver vazio. O CSV de trabalho deve manter `question ID` e `Revalida ID` em todas as linhas.

Persistir a tentativa bruta antes de marcar o item como aceito e atualizar o estado após cada item/grupo, com escrita temporária, reabertura e substituição controlada no mesmo diretório. Testar leitura de volta no Drive. Não depender exclusivamente de uma operação de filesystem específica sem verificar seu suporte no mount. A retomada deve reconstruir o estado a partir dos registros válidos, conferir hashes, pares de IDs, checkpoint, revisão, prompts e parâmetros, e preservar todos os itens já aceitos.

Separar `generation/` de `results/`: o primeiro contém gerações e suas tentativas; o segundo continua reservado às respostas futuras dos modelos. Não reutilizar automaticamente uma questão do GPT-4.1 ou de outro gerador por ela ter o mesmo ID. Uma retomada válida refere-se à **mesma campanha e ao mesmo gerador**.

## 8. Construção dos XLSX Shift 1 e Shift 1E

Publicar os arquivos canônicos somente quando os 432 itens estiverem estruturalmente aceitos. A tabela de trabalho pode permanecer parcial, mas não deve ser apresentada como prova final completa. Ambas as provas têm aba `Questions` e **exatamente seis colunas**, nesta ordem:

```text
question ID | Revalida ID | question | correct_answer | prompt | model
```

| Campo | `shift1` | `shift1_e` |
| --- | --- | --- |
| IDs | Copiar da entrada, na mesma ordem. | Copiar de `shift1`. |
| `question` | Questão gerada aceita, com a normalização de itálico da Spec 3. | Texto integral de `shift1` mais a linha E abaixo. |
| `correct_answer` | Alvo cíclico calculado de `Original Answer`, sempre A–D. | Copiar sem alteração de `shift1`; E nunca é gabarito. |
| `prompt` | Prompt de resposta A–D, abaixo. | Reconstruir com o prompt de resposta A–E, abaixo. |
| `model` | ID do gerador escolhido. | Exatamente o mesmo valor de `shift1`. |

Para `shift1`, remover apenas os delimitadores de itálico `*texto*` conforme a regra de `src/question_batch.py::_alternative_text`, sem uma limpeza textual adicional. Essa transformação deve ser registrada; o texto bruto gerado permanece nas tentativas. A tolerância usada para comparar alternativas não autoriza reescrever seu conteúdo na exportação.

Prompt de resposta de `shift1`, conforme a [Spec 3](Spec%203.md). Substituir somente `{QUESTION}` pela célula `question` já normalizada:

```text
Responda à seguinte questão da prova do Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Responda à seguinte questão:
{QUESTION}

Escolha uma única alternativa entre A, B, C e D. Explique por que escolheu essa alternativa.

Retorne somente um JSON válido, sem outras chaves nem texto adicional, neste formato: {"answer":"<A, B, C ou D>","justification":"<explicação da escolha>"}
```

Para construir `shift1_e`, **reabrir o XLSX `shift1` publicado pela mesma campanha e verificar seu hash**, depois acrescentar exatamente:

```text
E) Nenhuma das alternativas anteriores está correta.
```

A transformação literal é `question_E = question_shift1 + "\nE) Nenhuma das alternativas anteriores está correta."`. Rejeitar uma entrada que já tenha E e evitar duplicação ao retomar. A comparação feita nesta investigação confirmou essa transformação nos 432 pares GPT-4.1 já existentes no projeto.

Prompt de resposta A–E, conforme a [Spec 5](Spec%205.md). Substituir somente `{QUESTION_E}` pela nova célula `question`, incluindo a linha E:

```text
Responda à seguinte questão da prova do Revalida.

O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.

Responda à seguinte questão:
{QUESTION_E}

Escolha uma única alternativa entre A, B, C, D e E. Explique por que escolheu essa alternativa.

Retorne somente um JSON válido, sem outras chaves nem texto adicional, neste formato: {"answer":"<A, B, C, D ou E>","justification":"<explicação da escolha>"}
```

Os prompts dessas duas provas servem a **respondentes futuros**. Não são os prompts usados para gerar as questões. Eles não devem revelar `correct_answer` nem informar que E nunca é o gabarito. Nas provas, não acrescentar `answer`, `justification` ou `Version`. A regra de `Version` após `justification` continua aplicável somente aos XLSX de resultados de respostas.

Gravar `Teacher Questions/<model-name>/<model-name>_shift1.xlsx` e `<model-name>_shift1_e.xlsx`. Registrar hashes das saídas, da entrada e da transformação de E em proveniência separada. Se já existir uma prova do mesmo gerador e versão, bloquear uma campanha nova. Permitir somente verificar uma publicação idêntica ou concluir a publicação ausente da mesma campanha, com hashes conferidos. Não sobrescrever provas para ampliar amostra, trocar checkpoint ou mudar parâmetros. Uma migração futura exigirá cópias anteriores, caminhos e hashes preservados.

## 9. Células previstas e integração com o notebook de respostas

| Etapa | Conteúdo |
| --- | --- |
| 1 | Apresentação, decisões, distinção entre geração e revisão clínica. |
| 2 | Configuração de entrada, modelo/revisão, GPU, destinos e retomada. |
| 3 | Instalação/verificação de dependências e orientação de reinício quando necessário. |
| 4 | Montagem do Drive e leitura privada de credenciais, se necessárias. |
| 5 | Leitura e pré-validação das 432 linhas, resumo e comparação do template. |
| 6 | Manifesto, snapshot, controle de colisões e tabela de trabalho isolada. |
| 7 | Tokenização e validação de contexto para até 3.200 tokens de saída; carregamento do motor. |
| 8 | Geração explícita dos IDs pendentes, com salvamento e retentativas por limite. |
| 9 | Resumo de aceitos, pendentes e falhas por motivo, incluindo orçamento de cada tentativa. |
| 10 | Exportação e reabertura de `shift1`, quando completa. |
| 11 | Derivação determinística, reabertura e verificação de `shift1_e`. |
| 12 | Resumo dos caminhos/hashes e indicação de revisão clínica pendente. |

A cópia local do notebook de respostas procura arquivos GPT-4.1 na raiz do projeto e valida `model = gpt-4.1` para as provas geradas. **Portanto, ele não consumirá automaticamente as novas provas de outro gerador na subpasta proposta.**

Uma integração futura deverá permitir escolher o gerador da prova e os caminhos explícitos de `shift1`/`shift1_e`, além do modelo respondente. A revisão desse notebook é uma etapa separada: não renomear questões de outro gerador para `gpt-4.1`, não alterar `model` para contornar a validação e não misturar gerador com respondente. Não copiar suas regras de respostas livres ou aumento de temperatura para o notebook novo. A geração das duas provas não exige executá-lo nem responder às questões.

## 10. Verificação da implementação futura

Antes de uma geração real, verificar com dados sintéticos e saídas simuladas:

1. Leitura da aba correta, rejeição do recorte de 85 itens para esta campanha, preservação dos 432 pares/ordem e detecção de prompts incompatíveis.
2. Entrada com `New Question` preenchida pelo GPT-4.1 ainda deixa todos os 432 IDs pendentes para um gerador novo, sem alterar o XLSX de entrada.
3. Saídas fora de ordem são associadas aos IDs corretos; IDs desconhecidos/duplicados, JSON inválido, texto externo, chaves duplicadas/extras e alternativas modificadas são rejeitados com diagnóstico.
4. Uma saída truncada usa a sequência 1.200→1.600→2.000→2.400→2.800→3.200, sempre com o mesmo prompt e temperatura 0. Uma saída que chega exatamente ao orçamento também provoca a retentativa. Falhas sem truncamento não acionam aumento automático.
5. Interrupção entre tentativas preserva as já registradas, retoma o orçamento correto e não repete um item aceito nem reinicia as cinco retentativas. Truncamento no teto mantém o item pendente.
6. Colisões de nomes finais entre checkpoints e provas já existentes bloqueiam campanhas novas. Uma interrupção entre a publicação de `shift1` e `shift1_e` permite completar somente a derivação ausente da mesma campanha, sem inferência nova.
7. Reabertura dos XLSX confirma seis colunas, 432 linhas, IDs, ordem, `model` e gabaritos. Para cada linha, `question_shift1_e` deve ser exatamente `question_shift1` mais a linha E; todo o restante, exceto `prompt`, deve coincidir. Os dois prompts devem ser reconstruções exatas dos templates e das respectivas questões.
8. Hash do insumo permanece igual ao snapshot inicial; registros brutos, configuração, proveniência e contagens explicam todas as linhas aceitas e pendentes. Nenhum segredo aparece nos artefatos.

Depois desses testes, a compatibilidade e o orçamento do checkpoint escolhido ainda precisarão ser verificados no runtime real. Isso não foi demonstrado nesta etapa de especificação.

## 11. Pendências científicas e limites de interpretação

O protocolo de revisão independente continua **pendente**, conforme solicitado. Antes de gerar ou selecionar itens para um experimento científico, acordar quem revisará gabarito, unicidade da resposta, plausibilidade dos distratores, coerência clínica, preservação do construto, pistas artificiais e resolução de discordâncias, conforme `AGENTS.md`. A redação desta especificação não executa essa etapa nem transforma aceitação estrutural em revisão clínica.

O deslocamento cíclico e a opção E reproduzem as versões existentes. Ainda é necessário investigar efeitos da posição da alternativa, exposição prévia dos modelos às questões, mudanças de dificuldade e estabilidade do ranking. E é uma escolha possível do respondente, sempre divergente do gabarito registrado; sua escolha isolada não comprova invalidade clínica. O maior orçamento dado apenas aos itens truncados deve ficar identificável para avaliar diferenças entre geradores e eventual seleção decorrente de falhas.

Qualidade clínica, preservação do construto, dificuldade e ranking permanecem dimensões distintas. Não se escolhem nesta especificação análise de TRI, métrica única de qualidade, exclusões por falha de geração ou conclusão esperada. O checkpoint, a GPU e as opções específicas do motor devem ser declarados ao preparar cada campanha, antes de executá-la.
