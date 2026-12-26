# 🌍 Observatório de Plantios Ilícitos no Brasil

> **Uma iniciativa do Núcleo de Estudos de Violência, Direitos Humanos e Políticas Públicas sobre Drogas (NEVIDH)**
> *Programa de Pós-Graduação em Ciências Sociais (PPGCSO) — Universidade Federal de Juiz de Fora (UFJF)*

---

## 📌 Sobre o Projeto

Este repositório sedia a infraestrutura tecnológica e metodológica do **Centro Informacional Georreferenciado**, o núcleo duro do nosso Observatório de Pesquisa. O sistema foi desenvolvido para atuar como um **repositório científico vivo**, cujo objetivo é mapear, catalogar e espacializar o fenômeno dos plantios ilícitos no território brasileiro (com foco na cannabis), as dinâmicas de sua erradicação e a relação com os processos institucionais de criminalização.

A plataforma rompe com a lógica de dados estáticos ou relatórios lineares em PDF. Aqui, a cartografia digital atua como a interface principal de difusão científica, com dois produtos:

1. **Atlas (`index.html`):** mapa das ocorrências noticiadas de erradicação, com data, agência, quantidade de pés, armamento, resumo e link para a fonte documental de cada registro.
2. **Dashboard (`dashboard.html`):** estatística descritiva e inferencial das mesmas ocorrências (séries anuais, comparação entre UFs e regiões, porte das ocorrências).

A integração da literatura científica do NEVIDH/UFJF aos lugares do mapa está em desenvolvimento.

---

## 🛠️ Como o Atlas é construído

O script `gerador_mapa.py` lê as bases, harmoniza nomes de municípios e UFs, atribui coordenadas e grava o `index.html`. As decisões que dependem de leitura humana da matéria ficam em **listas curadas** (CSVs editáveis em planilha), nunca em busca automática por palavras no texto.

```
[ dados_antigos.csv + dados_novos.csv + dados_complementares.csv ]
                              │
              correções de registro, eventos repetidos
                              │
         ┌────────────────────┼────────────────────┬────────────────────┐
         ▼                    ▼                    ▼                    ▼
  [ Ponto no mapa ]   [ Alerta de TI ]     [ Alerta fluvial ]    [ Modalidade ]
  sede do município,  alertas_ti.csv +     alertas_fluviais.csv + modalidade_cultivo.csv
  ou coordenada       polígonos FUNAI      traçado do rio (ANA)
  própria conferida
```

### 📍 Posição dos pontos

- **Regra geral:** o ponto fica na sede do município citado na matéria (coordenadas do IBGE, via repositório `kelvins/municipios-brasileiros`). O popup informa a precisão do ponto (município, bairro ou terra indígena).
- **Coordenada própria (`coordenadas_proprias.csv`):** só quando a matéria identifica o lugar sem ambiguidade (por exemplo, uma ilha ou aldeia nomeada) e o lugar foi conferido em base cartográfica. Cada linha registra a precisão, o nome do lugar e a fonte da coordenada; o popup mostra "Posição do ponto".
- **Operações em vários municípios:** cada município citado recebe um ponto, e o popup traz o aviso "Abrangência compartilhada" com a lista completa. Em `dados_complementares.csv`, os municípios vão na mesma célula, separados por ` | `; no dashboard a operação conta uma vez só.
- **Registros excluídos:** sai do Atlas e do dashboard o registro cuja matéria não foi encontrada, nem em segundo veículo, ou que junta o link de uma matéria ao conteúdo de outra. `registros_excluidos.csv` guarda o link, o motivo e a decisão. Com `municipio` vazio sai a notícia inteira; preenchido, só o registro daquele município. O registro de matéria não localizada volta se a fonte aparecer.
- **Sem coordenada:** registros cujo município não pôde ser identificado ficam fora do mapa e são listados em `sem_coordenada.csv`.

### 🪶 Alerta de Terra Indígena

O aviso "Território originário" aparece **somente** nos pontos listados em `alertas_ti.csv`: a matéria afirma que o plantio estava em terra indígena **e** a TI citada consta da base oficial da FUNAI (`tis_poligonais`). A lista registra a TI, a fase do procedimento na FUNAI e o trecho da matéria que sustenta o alerta.

Os polígonos oficiais dessas TIs estão em `tis_alerta.geojson` (geometria simplificada para exibição) e aparecem como camada do mapa. O da TI Apyterewa veio dos dados da FUNAI republicados pelo INPE (TerraBrasilis). O ponto na sede do município, sozinho, nunca basta para dizer que a roça estava dentro da TI.

### 🌊 Alerta fluvial

`alertas_fluviais.csv` separa dois casos:

- **`fluvial`:** a matéria diz que o plantio estava em ilha ou na margem de rio.
- **`embarcacao`:** apreensão de droga em barco ou balsa; não é plantio e recebe um rótulo próprio.

Quando a matéria fala genericamente em "ilhas do rio São Francisco" numa operação com vários municípios, o alerta vai só para os municípios efetivamente banhados pelo rio, conferidos no traçado oficial da ANA (Base Hidrográfica Ottocodificada 2017, escala 1:50.000, curso d'água 76). Esse traçado está em `rio_sao_francisco.geojson` e aparece como camada do mapa. A mesma camada mostra os demais rios e riachos que as matérias relacionam a erradicações (`rios_citados.geojson`: Canindé, Jacaré-Guaçu, Abacaxis, Riacho Pequeno, Riacho Madeira e Riacho do Olho-d'Água; ANA, BHO 6, 2022). Estar na camada não gera alerta: o alerta exige plantio em ilha ou margem. A base da ANA serve como contexto e filtro, nunca para inventar rota de escoamento.

### 🌱 Modalidade de cultivo

`modalidade_cultivo.csv` classifica cada notícia pelo ambiente em que as plantas cresciam. A mesma lista alimenta o Atlas (cor da folha, popup, filtro na legenda e busca) e o dashboard.

| Valor | Quando usar |
|---|---|
| `externo` | cultivo a céu aberto: roça, ilha, caatinga, mata, terreno, quintal |
| `indoor` | ambiente protegido: estufa, cômodo, prédio |
| `misto` | a mesma operação encontrou os dois |
| `nao_informado` | a fonte não permite saber, inclusive balanço agregado e textos que só dizem "casa" ou "sítio" |
| `sem_plantio` | apreensão, transporte ou estatística, sem plantio no local |

- **`evidencia`:** `explicita` quando a fonte descreve o ambiente (ou a lavoura em covas ou hectares). `inferida` quando não descreve, mas o contexto indica campo aberto: em geral, mil pés ou mais, toneladas ou várias áreas em zona rural. O popup avisa quando a modalidade é inferida.
- **`trecho_fonte` e `origem_trecho`:** o trecho que sustenta a decisão e de onde ele saiu, do registro do Observatório ou da matéria aberta para conferência.
- **`municipio`:** fica vazio quando a classificação vale para toda a matéria. Preenchido, vale só para aquele município (mesma matéria com fatos diferentes) e prevalece sobre a linha geral.
- Notícia nova sem linha na lista aparece como "não informado", e os dois geradores avisam no terminal.
- A coluna `tipo_cultivo` de `dados_complementares.csv` é a anotação da coleta; a classificação que vale é a desta lista.

Os casos indoor vieram sobretudo da busca complementar, que procurou esse tipo de ocorrência. A proporção entre modalidades descreve a base, não os plantios do país.

### 🗺️ Demais elementos do mapa

- Máscara fora do território brasileiro e travamento do enquadramento no Brasil.
- Polígono da área de concentração histórica (Submédio São Francisco).
- Seletor de camadas: erradicações, terras indígenas citadas (FUNAI) e rios citados nas matérias (ANA).
- Barra de pesquisa ao lado do título: busca municípios, pontos (por data, agência, localidade ou trecho do resumo), terras indígenas e rios citados; ao escolher um resultado, o mapa vai até ele e abre o popup. A interface da barra e o tema visual do Atlas (claro e escuro) ficam em `busca_mapa.html`, e o índice de busca é montado pelo `gerador_mapa.py` a cada execução.
- Botão com as fórmulas estruturais de THC e CBD (na borda esquerda, acima do seletor de camadas) que leva ao dashboard. Desenho em `moleculas.html`, a partir das coordenadas 2D do PubChem, sem estereoquímica. O cabeçalho do dashboard mostra também CBG e CBN.
- Com o mapa aproximado, o botão das fórmulas some e a legenda recolhe; ao voltar à vista geral (rosa dos ventos ou zoom), os dois reaparecem.
- Botão de tema claro/escuro ao lado do título, também presente no dashboard. O escuro é o padrão, e a escolha fica salva no navegador.
- Mapa-base do OpenStreetMap a partir do zoom 6; na vista geral aparecem só o contorno do Brasil e o das UFs.

---

## 📊 Dashboard estatístico

O `dashboard.html` é atualizado por `gerador_dashboard.py`, que lê as mesmas bases do Atlas, monta a lista de eventos com quantidade de pés, calcula a estatística descritiva e inferencial e regrava só o bloco de dados da página.

As regras de leitura da quantidade de pés, da UF e do ano estão no cabeçalho de `gerador_dashboard.py`. O ano corrente aparece marcado como parcial, com a data da última atualização.

---

## 📈 Como executar

Requisitos: Python 3 com `pandas`, `numpy`, `scipy`, `folium`, `shapely` e `requests`. É preciso conexão com a internet (coordenadas dos municípios e contorno do Brasil são baixados na execução).

```
python gerador_mapa.py        # regenera o Atlas (index.html)
python gerador_dashboard.py   # regenera os dados do dashboard (dashboard.html)
```

**Atenção no Windows:** se o Git converter o `dashboard.html` para fim de linha CRLF, o `gerador_dashboard.py` não encontra o bloco de dados ("Bloco 'const D' não localizado"). Converta o arquivo para LF antes de rodar.

---

## 💾 Estrutura do Repositório

```text
├── README.md
├── gerador_mapa.py              # gera o Atlas (index.html)
├── gerador_dashboard.py         # gera os dados do dashboard (dashboard.html)
├── index.html                   # Atlas (produto final)
├── dashboard.html               # Dashboard (produto final)
├── busca_mapa.html              # barra de pesquisa e temas claro/escuro do Atlas (embutido no index.html)
├── folha_*.svg                  # folhas dos pontos, agrupamentos e legenda, uma cor por modalidade
├── moleculas.html               # fórmulas estruturais dos canabinoides (botão do dashboard)
│
│   Bases de ocorrências
├── dados_antigos.csv            # base histórica consolidada
├── dados_novos.csv              # novas inserções (exportadas da planilha de coleta)
├── dados_complementares.csv     # inserções conferidas na fonte pelo pesquisador
│
│   Listas curadas (editáveis em planilha)
├── correcoes_registros.csv      # correção pontual de campo de um registro, com fonte e decisão
├── eventos_repetidos.csv        # mesmo fato em dois veículos: qual notícia sai e qual fica
├── registros_excluidos.csv      # registros retirados por decisão do pesquisador, com o motivo
├── coordenadas_proprias.csv     # coordenada própria para lugar identificado sem ambiguidade
├── alertas_ti.csv               # pontos com alerta de terra indígena
├── alertas_fluviais.csv         # pontos com alerta fluvial ou de embarcação
├── modalidade_cultivo.csv       # ambiente do cultivo (externo, indoor, misto), com o trecho da fonte
├── ajustes_dashboard.csv        # registros que entram no dashboard por decisão manual
│
│   Camadas geográficas (simplificadas para exibição)
├── tis_alerta.geojson           # polígonos FUNAI das terras indígenas citadas
├── rio_sao_francisco.geojson    # traçado do rio São Francisco (ANA, BHO 2017)
├── rios_citados.geojson         # demais rios e riachos citados nas matérias (ANA, BHO 6)
│
│   Saídas de auditoria (regravadas a cada execução)
├── eventos_dashboard.csv        # um registro por linha: se virou evento e por qual regra
├── pontos_repetidos.csv         # pontos retirados por repetição da mesma notícia
└── sem_coordenada.csv           # registros que ficaram fora do mapa
```

### Princípios de governança dos dados

- **Bases brutas intactas:** `dados_antigos.csv` e `dados_novos.csv` não são editados pelo script. Harmonização, correções e retirada de repetidos acontecem na memória durante a execução.
- **Decisão humana registrada:** toda correção, coordenada própria ou alerta fica numa linha de CSV com o trecho da fonte ou a justificativa. Assim, a decisão sobrevive à reimportação da planilha e pode ser auditada.
- **Nenhum alerta por palavra-chave:** alertas de terra indígena e fluviais só entram depois da leitura da matéria.

---

## 🎓 Contribuição Acadêmica e Créditos

Este projeto constitui parte fundamental da produção científica e da infraestrutura de pesquisa do doutorado de Alessandro Carneiro, sob orientação/coordenação do Prof. Dr. Paulo Cesar Pontes Fraga.

Para citações, referências teóricas ou parcerias institucionais entre universidades e laboratórios de segurança pública, entre em contato com o coordenador do núcleo ou envie um e-mail institucional via PPGCSO/UFJF.
