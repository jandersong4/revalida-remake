# Revalida Remake

Este repositório reúne dados, notebooks e código para estudar o comportamento de modelos de linguagem em questões do Revalida e em versões transformadas dessas questões. O projeto prepara provas e prompts, executa modelos respondentes e explora como as respostas e os padrões de acerto mudam entre versões.

As análises são exploratórias. A concordância com o gabarito registrado não valida clinicamente questões geradas ou reconstruídas; os notebooks indicam quando há revisão clínica pendente. Os resultados e a cobertura variam entre modelos e versões.

## Base de dados

- [`data/all_questions.csv`](data/all_questions.csv): conjunto de 1.350 linhas de questões, com enunciado, alternativas, gabarito, identificadores e campos relativos a imagens e tabelas.
- [`data/2025.csv`](data/2025.csv): 100 questões de 2025. Há também uma versão XLSX. Algumas análises de respostas usam um subconjunto comum de 85 itens, conforme a cobertura disponível; consulte a configuração de cada notebook.
- [`data/sample_questions.csv`](data/sample_questions.csv): conjunto ampliado de 432 questões, também disponível em XLSX e usado como padrão em várias análises. Inclui campos de segmentação de frases e categoria. O conjunto inclui itens de 2025, portanto os recortes não são amostras independentes.
- `data/prontos/`: planilhas e arquivos de prompts preparados para geração e resposta, incluindo o recorte `sample_questions`.
- `data/results/`: respostas e registros de campanhas, organizados por dataset e modelo. `answer` representa a escolha do modelo; `correct_answer`, o gabarito de referência.
- `data/batches/` e `data/provenance/`: artefatos de processamento e registros de proveniência. `data/plots/` contém figuras disponíveis. As amostras grandes dos ajustes Rasch foram omitidas do GitHub.
- `data/Frases_prova_*.conllu`: arquivos de frases das provas de 2021 a 2025 em formato CoNLL-U.

Os campos `question_id` / `question ID` e `revalida_id` / `Revalida ID` ajudam a identificar e parear questões. As regras de cobertura, respostas ausentes e denominadores são específicas de cada análise: verifique-as antes de comparar gráficos ou tabelas.

## Versões das questões

As condições utilizadas em diferentes notebooks incluem:

| Versão | Descrição |
| --- | --- |
| `original` | Enunciado e alternativas originais A–D. |
| `original_e` | Original com a alternativa E: nenhuma das alternativas anteriores. |
| `shift1` | Enunciado refeito para deslocar o gabarito A→B→C→D→A, mantendo as alternativas A–D. |
| `shift1_e` | Versão `shift1` com a alternativa E. |
| `from_answers` | Enunciado gerado a partir das alternativas e do gabarito original. |
| `half_1`, `half_2` | Reconstruções a partir, respectivamente, da primeira ou segunda metade do enunciado e do gabarito original. |
| `new_original` | Nova questão gerada a partir dos prompts preparados para essa condição. |

Nem toda análise usa todas as versões. A alternativa E é tratada como incorreta quando o gabarito registrado é A–D. Os nomes das condições descrevem a geração e não garantem validade clínica ou preservação literal do conteúdo.

## Notebooks principais

### Preparação e execução

- [Build From Answers](Build%20From%20Answers.ipynb), [Build Half Questions](Build%20Half%20Questions.ipynb) e [Build New Questions](Build%20New%20Questions.ipynb): geram versões a partir de prompts preparados, com opções de execução via OpenAI Batch ou NVIDIA NIM conforme a configuração do notebook. Existem variantes locais para `from_answers` e `new_original`.
- [Answer Questions](Answer%20Questions.ipynb): prepara e envia campanhas para responder às versões selecionadas. [Answer Questions Local](Answer%20Questions%20Local.ipynb) usa vLLM; [Answer Questions NVIDIA NIM](Answer%20Questions%20NVIDIA%20NIM.ipynb) usa o serviço hospedado NIM.
- [Categorizar Questões](Categorizar%20Quest%C3%B5es.ipynb): prepara e executa a classificação de itens em áreas.
- [new_vllm-pipeline](new_vllm-pipeline.ipynb): pipeline de inferência local com vLLM, incluindo persistência parcial de resultados.

### Análise

- [Visualizar Resultados](Visualizar%20Resultados.ipynb): tabelas e gráficos exploratórios de acurácia e respostas por questão, modelo e versão.
- [Distribuição das mudanças de acerto](Distribui%C3%A7%C3%A3o%20das%20mudan%C3%A7as%20de%20acerto.ipynb): compara cada versão com a original no recorte de 85 itens de 2025 descrito no notebook.
- [Correlação de rankings entre versões](Correla%C3%A7%C3%A3o%20de%20rankings%20entre%20vers%C3%B5es.ipynb): compara acertos e posições dos modelos entre versões, incluindo correlações e inversões.
- [Escolha da alternativa E](Escolha%20da%20alternativa%20E.ipynb): examina a frequência de escolha de E em painéis de itens comuns.
- [perfil_map](perfil_map.ipynb): agrupa pares questão–versão por seus vetores exatos de acerto entre modelos.
- [PCA](PCA%20de%20padr%C3%B5es%20de%20acerto%20por%20quest%C3%A3o%20e%20vers%C3%A3o.ipynb), [t-SNE](t-SNE%20de%20padr%C3%B5es%20de%20acerto%20por%20quest%C3%A3o%20e%20vers%C3%A3o.ipynb) e [UMAP](UMAP%20de%20padr%C3%B5es%20de%20acerto%20por%20quest%C3%A3o%20e%20vers%C3%A3o.ipynb): projetam padrões de acerto por questão e versão. As projeções são descritivas e não demonstram mecanismos internos dos modelos.
- [Rasch: habilidade estável](rasch%20habilidade%20estavel.ipynb) e [Rasch: habilidade variável](rasch%20habilidade%20vari%C3%A1vel.ipynb): ajustam modelos exploratórios de habilidade e dificuldade com diferentes hipóteses sobre a habilidade entre versões. Consulte cobertura e diagnósticos antes de interpretar os ajustes.

## Como começar

Clone o repositório e abra os notebooks com Jupyter ou um ambiente compatível, usando a raiz do projeto como diretório de trabalho. Para as análises de projeção e Rasch, há arquivos de dependências separados:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-embeddings.txt
# Para as análises Rasch:
pip install -r requirements-rasch.txt
```

Selecione esse ambiente como kernel e siga as células de configuração do notebook escolhido. As listas acima não são um ambiente completo para todos os fluxos: notebooks de geração e inferência têm dependências próprias, informadas em suas células. Alguns exigem GPU, acesso a checkpoints, Google Drive ou credenciais para APIs. Chamadas a serviços externos podem gerar custos. Configure chaves no ambiente ou em um `.env` local, que é ignorado pelo Git.

Antes de executar uma campanha, confira o dataset, modelo, versão, caminhos, parâmetros e células de envio. Algumas células fazem chamadas reais ou gravam resultados; as células de preparação e envio são identificadas nos respectivos notebooks. O código compartilhado fica em [`src/`](src/) e os scripts auxiliares em [`scripts/`](scripts/). A lista de alguns checkpoints locais está em [`models.txt`](models.txt).
