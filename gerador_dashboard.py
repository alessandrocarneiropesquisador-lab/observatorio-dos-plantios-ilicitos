#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
=========================================================================================
OBSERVATÓRIO DOS PLANTIOS ILÍCITOS NO BRASIL
Gerador do dashboard estatístico (dashboard.html)
Pesquisador: Prof. Me. Alessandro Carneiro | NEVIDH - UFJF 2026
=========================================================================================
Lê as mesmas bases do Atlas (dados_antigos.csv, dados_novos.csv, dados_complementares.csv),
monta a lista de eventos com quantidade de pés, calcula as estatísticas e regrava o bloco
de dados dentro de dashboard.html. O restante da página (layout, gráficos, textos) não muda.

Uso:  python gerador_dashboard.py
Saídas: dashboard.html (atualizado) e eventos_dashboard.csv (auditoria, um evento por linha).

REGRAS DE CONSTRUÇÃO DO EVENTO
1. Duplicatas: mesma chave do Atlas (data, município, instituição, título); depois, a mesma
   notícia repetida nos dois arquivos de origem (mesmo link, data e quantidade); por fim, a
   lista curada de eventos_repetidos.csv (mesmo fato noticiado por dois veículos).
2. Ficam fora os balanços agregados: data com "mensuração" ou município "Aparato geral".
   Exceção: operação nomeada, com período e locais definidos, conta como um evento e entra
   por ajustes_dashboard.csv (regra 6).
3. UF: o campo Estado precisa citar exatamente uma UF ("Norte da Bahia." vale Bahia;
   "Pernambuco e Paraíba" fica fora).
4. Ano: o da data; em data parcial, o único ano citado no campo.
5. Pés: só quantidade expressa em pés. "Cerca de" vale como ponto, "mais de" como piso,
   "entre A e B" como ponto médio, "mil" sem número como 1.000. Quando a célula traz pés e
   mudas, contam só os pés. Ficam fora: só mudas, toneladas, quilos, hectares, áreas,
   "milhares", "dezenas" e "Sem informações".
6. Ajustes manuais: ajustes_dashboard.csv força a entrada de um registro (pelo link) com a
   quantidade de pés indicada, passando por cima das regras 2 e 5. Cada linha traz o motivo.
7. Modalidade: externo, indoor, misto ou não informado, conforme modalidade_cultivo.csv (lista
   conferida na leitura da matéria, a mesma do Atlas). Não altera a seleção nem a soma de pés.
"""
import json
import logging
import os
import re
import sys

import numpy as np
import pandas as pd
from scipy import stats

logging.basicConfig(level=logging.INFO, format='%(asctime)s [ %(levelname)s ] %(message)s', datefmt='%H:%M:%S')
logger = logging.getLogger(__name__)

ARQ_ANTIGO = 'dados_antigos.csv'
ARQ_NOVO = 'dados_novos.csv'
ARQ_COMPLEMENTAR = 'dados_complementares.csv'
ARQ_EVENTOS_REPETIDOS = 'eventos_repetidos.csv'
ARQ_EXCLUIDOS = 'registros_excluidos.csv'
ARQ_AJUSTES = 'ajustes_dashboard.csv'
ARQ_MODALIDADE = 'modalidade_cultivo.csv'
ARQ_DASHBOARD = 'dashboard.html'
ARQ_AUDITORIA = 'eventos_dashboard.csv'

# População residente por UF: IBGE, Censo Demográfico 2022
POPULACAO = {
    'São Paulo': 44411238, 'Minas Gerais': 20539989, 'Rio de Janeiro': 16055174, 'Bahia': 14141626,
    'Paraná': 11444380, 'Rio Grande do Sul': 10882965, 'Pernambuco': 9058931, 'Ceará': 8794957,
    'Pará': 8121025, 'Santa Catarina': 7610361, 'Goiás': 7056495, 'Maranhão': 6775805,
    'Paraíba': 3974687, 'Amazonas': 3941613, 'Espírito Santo': 3833486, 'Mato Grosso': 3658649,
    'Rio Grande do Norte': 3302729, 'Piauí': 3272199, 'Alagoas': 3127683, 'Distrito Federal': 2817381,
    'Mato Grosso do Sul': 2756700, 'Sergipe': 2209558, 'Rondônia': 1581196, 'Tocantins': 1511459,
    'Acre': 830018, 'Amapá': 733759, 'Roraima': 636303,
}
REGIAO = {
    'Acre': 'Norte', 'Amapá': 'Norte', 'Amazonas': 'Norte', 'Pará': 'Norte', 'Rondônia': 'Norte',
    'Roraima': 'Norte', 'Tocantins': 'Norte',
    'Alagoas': 'Nordeste', 'Bahia': 'Nordeste', 'Ceará': 'Nordeste', 'Maranhão': 'Nordeste',
    'Paraíba': 'Nordeste', 'Pernambuco': 'Nordeste', 'Piauí': 'Nordeste',
    'Rio Grande do Norte': 'Nordeste', 'Sergipe': 'Nordeste',
    'Espírito Santo': 'Sudeste', 'Minas Gerais': 'Sudeste', 'Rio de Janeiro': 'Sudeste', 'São Paulo': 'Sudeste',
    'Paraná': 'Sul', 'Rio Grande do Sul': 'Sul', 'Santa Catarina': 'Sul',
    'Distrito Federal': 'Centro-Oeste', 'Goiás': 'Centro-Oeste', 'Mato Grosso': 'Centro-Oeste',
    'Mato Grosso do Sul': 'Centro-Oeste',
}

# =========================================================================================
# 1. LEITURA DE CAMPOS LIVRES
# =========================================================================================
_NUM = r'\d+(?:[.,]\d+)*'
_MULT = {'mil': 1e3, 'milhão': 1e6, 'milhões': 1e6, 'milhoes': 1e6}
_NAO_PES = r'(?:muda|tonelada|kg\b|quilo|hectare|ha\b|metro|m²|m2\b|campo|cova|mes\b|mês|meses|ano\b|anos\b)'


def _valor(numero, mult):
    """'12.020' -> 12020 | '146,3' + mil -> 146300 | '1.6' + mil -> 1600 | '2,5' + milhões -> 2500000"""
    if mult:
        v = float(numero.replace(',', '.')) if numero.count('.') + numero.count(',') == 1 and not re.search(r'\.\d{3}$', numero) \
            else float(numero.replace('.', '').replace(',', '.'))
        return v * _MULT[mult]
    return float(numero.replace('.', '').replace(',', '.'))


def ler_pes(texto):
    """Devolve (pés, regra) ou (None, motivo)."""
    if pd.isna(texto):
        return None, 'vazio'
    t = re.sub(r'\s+', ' ', str(texto)).strip().lower()
    if not t or t == 'x' or t.startswith('sem informa'):
        return None, 'sem informação'
    quant = r'(' + _NUM + r')\s*(milhões|milhoes|milhão|mil)?\b'
    # "entre 10 mil e 15 mil": ponto médio
    m = re.search(r'entre\s+' + quant + r'\s+e\s+' + quant, t)
    if m:
        return (_valor(m.group(1), m.group(2)) + _valor(m.group(3), m.group(4))) / 2, 'ponto médio'
    # número seguido de "pés" tem prioridade: "200 covas (cerca de 800 pés)"
    m = re.search(quant + r'\s*pés', t)
    if m:
        return _valor(m.group(1), m.group(2)), 'pés explícitos'
    m = re.search(quant + r'\s*(\S*)', t)
    if m:
        if re.match(_NAO_PES, m.group(3)) or (not m.group(2) and re.match(r'(?:mes|mês|meses|ano|anos)\b', m.group(3))):
            return None, 'unidade que não é pé: ' + m.group(3)
        return _valor(m.group(1), m.group(2)), 'mais de (piso)' if 'mais de' in t else 'número'
    if re.search(r'\bmil pés\b|\bmil\b(?!\w)', t) and 'milhares' not in t:
        return 1000.0, 'mil sem número'
    return None, 'sem número'


def ler_uf(estado):
    if pd.isna(estado):
        return None
    t = str(estado)
    achadas = [uf for uf in POPULACAO if re.search(r'(?<![\w])' + re.escape(uf) + r'(?![\w])', t)]
    # "Mato Grosso do Sul" contém "Mato Grosso"; "Rio Grande do ..." não colide
    if 'Mato Grosso do Sul' in achadas and 'Mato Grosso' in achadas and not re.search(r'Mato Grosso(?! do Sul)', t):
        achadas.remove('Mato Grosso')
    if 'Pará' in achadas and not re.search(r'Pará(?!íba)', t):
        achadas.remove('Pará')
    return achadas[0] if len(achadas) == 1 else None


def ler_ano(data, base_original):
    if pd.isna(data):
        return None
    d = str(data).strip()
    m = re.match(r'^(\d{1,2})/(\d{1,2})/(\d{4})\b', d)
    if m:
        return int(m.group(3))
    anos = set(re.findall(r'\b(19\d{2}|20\d{2})\b', d))
    return int(anos.pop()) if len(anos) == 1 else None


_txt = lambda col: col.astype(str).str.strip().str.lower().str.replace(r'\s+', ' ', regex=True)
_link = lambda col: _txt(col).str.replace(r'#.*$', '', regex=True).str.rstrip('/')

# =========================================================================================
# 2. MONTAGEM DOS EVENTOS
# =========================================================================================
# Correções de registro conferidas na fonte (correcoes_registros.csv). Ficam fora das planilhas de origem
# para não se perderem na reimportação. Só valem se o campo ainda tiver o valor errado registrado.
def aplicar_correcoes(df, arq='correcoes_registros.csv'):
    if not os.path.exists(arq): return df
    cor = pd.read_csv(arq, dtype=str).fillna('')
    _l = lambda s: s.astype(str).str.strip().str.lower().str.replace(r'#.*$', '', regex=True).str.rstrip('/')
    chave = _l(df['Link de acesso'])
    n = 0
    for _, c in cor.iterrows():
        alvo = (chave == _l(pd.Series([c['link']])).iloc[0]) & (df[c['campo']].astype(str).str.strip() == c['valor_original'].strip())
        df.loc[alvo, c['campo']] = c['valor_corrigido']
        n += int(alvo.sum())
    logger.info(f"Correções de registro ('{arq}'): {n} células corrigidas.")
    return df


def montar_eventos():
    if not os.path.exists(ARQ_ANTIGO) or not os.path.exists(ARQ_NOVO):
        logger.error(f"Faltam '{ARQ_ANTIGO}' e '{ARQ_NOVO}' na pasta.")
        sys.exit(1)
    df_a = pd.read_csv(ARQ_ANTIGO, sep=',', engine='python', on_bad_lines='skip')
    df_n = pd.read_csv(ARQ_NOVO, sep=',', engine='python', on_bad_lines='skip')
    df_a.columns = df_a.columns.str.strip()
    df_n.columns = df_n.columns.str.strip()
    base = pd.concat([df_a, df_n], ignore_index=True)
    base = aplicar_correcoes(base)
    n0 = len(base)
    base = base.drop_duplicates(subset=['data', 'município', 'Instituição que efetuou a apreensao', 'Titulo da reportagem'], keep='first')
    base['origem'] = 'Base do Observatório'
    if os.path.exists(ARQ_COMPLEMENTAR):
        comp = pd.read_csv(ARQ_COMPLEMENTAR, dtype=str)
        comp.columns = comp.columns.str.strip()
        # Inserção manual do pesquisador é coleta corrente, não busca dirigida para preencher lacuna
        comp['origem'] = np.where(comp['origem_coleta'].fillna('').str.startswith('Inserção manual'),
                                  'Base do Observatório', 'Busca complementar')
        base = pd.concat([base, comp], ignore_index=True)
    logger.info(f"Registros lidos: {n0} linhas brutas, {len(base)} depois da chave de duplicatas do Atlas.")

    chave = pd.DataFrame({'link': _link(base['Link de acesso']), 'data': _txt(base['data']),
                          'qtd': _txt(base['Quantidade de pés encontrados'])})
    repetida = chave.duplicated(keep='first')
    base = base[~repetida].copy()
    logger.info(f"Mesma notícia nos dois arquivos de origem: {int(repetida.sum())} registros retirados.")

    if os.path.exists(ARQ_EVENTOS_REPETIDOS):
        fora = set(_link(pd.read_csv(ARQ_EVENTOS_REPETIDOS, dtype=str)['link_descartado']))
        marca = _link(base['Link de acesso']).isin(fora)
        base = base[~marca].copy()
        logger.info(f"Mesmo fato em dois veículos ('{ARQ_EVENTOS_REPETIDOS}'): {int(marca.sum())} registros retirados.")

    if os.path.exists(ARQ_EXCLUIDOS):
        exc = pd.read_csv(ARQ_EXCLUIDOS, dtype=str)
        mun = exc['municipio'].fillna('').str.strip().str.lower() if 'municipio' in exc else pd.Series('', index=exc.index)
        fora = set(_link(exc['link'])[mun == ''])
        pares = set(zip(_link(exc['link'])[mun != ''], mun[mun != '']))
        lk = _link(base['Link de acesso'])
        marca = lk.isin(fora) | pd.Series([(l, str(m).strip().lower()) in pares for l, m in zip(lk, base['município'])], index=base.index)
        base = base[~marca].copy()
        logger.info(f"Registros excluídos ('{ARQ_EXCLUIDOS}'): {int(marca.sum())} registros retirados.")

    base['uf'] = base['Estado'].apply(ler_uf)
    base['ano'] = [ler_ano(d, o == 'Base do Observatório') for d, o in zip(base['data'], base['origem'])]
    lidos = base['Quantidade de pés encontrados'].apply(ler_pes)
    base['pes'] = [p for p, _ in lidos]
    base['regra_pes'] = [r for _, r in lidos]
    agregado = base['data'].astype(str).str.contains('mensura', case=False) | \
        base['município'].astype(str).str.contains('aparato geral', case=False)
    base['situacao'] = np.select(
        [agregado, base['uf'].isna(), base['ano'].isna(), base['pes'].isna()],
        ['fora: balanço agregado', 'fora: sem UF única', 'fora: sem ano', 'fora: sem quantidade em pés'], 'evento')
    if os.path.exists(ARQ_AJUSTES):
        aj = pd.read_csv(ARQ_AJUSTES, dtype=str)
        forcado = dict(zip(_link(aj['link']), aj['pes'].astype(float)))
        marca = _link(base['Link de acesso']).isin(forcado) & base['uf'].notna() & base['ano'].notna()
        base.loc[marca, 'pes'] = _link(base.loc[marca, 'Link de acesso']).map(forcado)
        base.loc[marca, 'regra_pes'] = 'ajuste manual'
        base.loc[marca, 'situacao'] = 'evento'
        logger.info(f"Ajustes manuais ('{ARQ_AJUSTES}'): {int(marca.sum())} registros.")
    base['regiao'] = base['uf'].map(REGIAO)
    base['modalidade'], base['evidencia_modalidade'] = 'nao_informado', ''
    if os.path.exists(ARQ_MODALIDADE):
        md = pd.read_csv(ARQ_MODALIDADE, dtype=str).fillna('')
        lista = {(l, m): (a, e) for l, m, a, e in zip(_link(md['link']), _txt(md['municipio']), md['modalidade'], md['evidencia'])}
        achado = [lista.get((l, m)) or lista.get((l, '')) for l, m in zip(_link(base['Link de acesso']), _txt(base['município']))]
        base['modalidade'] = [a[0] if a else 'nao_informado' for a in achado]
        base['evidencia_modalidade'] = [a[1] if a else '' for a in achado]
        sem = int(((base['situacao'] == 'evento') & np.array([a is None for a in achado])).sum())
        if sem:
            logger.warning(f"{sem} eventos sem linha em '{ARQ_MODALIDADE}' (contados como não informado).")
    colunas = ['situacao', 'uf', 'regiao', 'ano', 'pes', 'regra_pes', 'modalidade', 'evidencia_modalidade', 'origem', 'data', 'município', 'Estado',
               'Quantidade de pés encontrados', 'Titulo da reportagem', 'Link de acesso']
    base[colunas].to_csv(ARQ_AUDITORIA, index=False, encoding='utf-8-sig')
    for s, q in base['situacao'].value_counts().items():
        logger.info(f"   {s}: {q}")
    ev = base[base['situacao'] == 'evento'][['uf', 'regiao', 'ano', 'pes', 'origem', 'modalidade', 'evidencia_modalidade']].copy()
    ev['ano'] = ev['ano'].astype(int)
    return ev.sort_values('uf', kind='stable').reset_index(drop=True)

# =========================================================================================
# 3. ESTATÍSTICA
# =========================================================================================
def _quartis(v):
    """Q1 e Q3 como medianas das metades inferior e superior (dobradiças de Tukey, sem a mediana quando n é ímpar)."""
    v = np.sort(np.asarray(v, dtype=float))
    n = len(v)
    if n == 1:
        return float(v[0]), float(v[0])
    return float(np.median(v[:n // 2])), float(np.median(v[(n + 1) // 2:]))


def _descritiva(chave, v):
    v = np.asarray(v, dtype=float)
    q1, q3 = _quartis(v)
    return {'chave': chave, 'n': int(len(v)), 'soma': float(v.sum()), 'media': float(v.mean()),
            'dp': float(v.std(ddof=1)) if len(v) > 1 else None, 'mediana': float(np.median(v)),
            'q1': q1, 'q3': q3, 'min': float(v.min()), 'max': float(v.max())}


def _ols(x, y):
    r = stats.linregress(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    return {'n': int(len(x)), 'slope': float(r.slope), 'intercept': float(r.intercept), 'r2': float(r.rvalue ** 2),
            'se_slope': float(r.stderr), 't': float(r.slope / r.stderr), 'p': float(r.pvalue)}


def _welch(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    t, p = stats.ttest_ind(a, b, equal_var=False)
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    gl = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
    return {'n1': int(len(a)), 'n2': int(len(b)), 'media1': float(a.mean()), 'media2': float(b.mean()),
            't': float(t), 'df': float(gl), 'p': float(p)}


def calcular(ev):
    ev = ev.copy()
    ev['lg'] = np.log10(ev['pes'])
    desc_uf = []
    for uf, g in ev.groupby('uf'):
        d = _descritiva(uf, g['pes'])
        d.update({'pop': POPULACAO[uf], 'pes_100k': d['soma'] / POPULACAO[uf] * 1e5, 'ocor_100k': d['n'] / POPULACAO[uf] * 1e5})
        desc_uf.append(d)
    desc_uf.sort(key=lambda d: -d['soma'])
    desc_regiao = sorted((_descritiva(r, g['pes']) for r, g in ev.groupby('regiao')), key=lambda d: -d['soma'])
    serie = [{'ano': int(a), 'regiao': r, 'n': int(len(g)), 'soma': float(g['pes'].sum()), 'media': float(g['pes'].mean()),
              'dp': float(g['pes'].std(ddof=1)) if len(g) > 1 else None}
             for (a, r), g in ev.groupby(['ano', 'regiao'])]

    rec = ev[ev['ano'].between(2017, 2026)]
    tend = {}
    for r in ['Norte', 'Nordeste', 'Sudeste', 'Sul', 'Centro-Oeste']:
        g = rec[rec['regiao'] == r]
        if len(g) >= 3 and g['ano'].nunique() >= 2:
            tend[r] = _ols(g['ano'], g['lg'])
    anual = ev[ev['ano'].between(2017, 2025)].groupby('ano')['pes'].sum()
    ne = ev.loc[ev['regiao'] == 'Nordeste', 'lg']
    por_uf = pd.DataFrame(desc_uf)
    x, y = np.log10(por_uf['pop']), np.log10(por_uf['soma'])
    r, p = stats.pearsonr(x, y)
    inferencia = {
        'tendencia_log10_pes_ano_por_regiao': tend,
        'tendencia_log10_soma_anual_2017_2025': _ols(anual.index, np.log10(anual.values)),
        'welch_log10_nordeste_vs_sudeste_sul': _welch(ne, ev.loc[ev['regiao'].isin(['Sudeste', 'Sul']), 'lg']),
        'welch_log10_nordeste_vs_norte': _welch(ne, ev.loc[ev['regiao'] == 'Norte', 'lg']),
        'pearson_log_pop_vs_log_pes_uf': {'n': int(len(x)), 'r': float(r), 't': float(r * np.sqrt((len(x) - 2) / (1 - r ** 2))), 'p': float(p)},
        'ols_log_pop_vs_log_pes_uf': _ols(x, y),
        'ols_ano_log10_pes_pooled': _ols(rec['ano'], rec['lg']),
    }
    eventos = [{'uf': u, 'regiao': r, 'ano': int(a), 'pes': float(p), 'mod': m, 'inf': int(e == 'inferida'), 'compl': int(o == 'Busca complementar')}
               for u, r, a, p, m, e, o in zip(ev['uf'], ev['regiao'], ev['ano'], ev['pes'], ev['modalidade'], ev['evidencia_modalidade'], ev['origem'])]
    # Série anual com origem do registro e mediana (a soma anual é dominada por poucas operações grandes)
    serie_anual = []
    for a, g in ev.groupby('ano'):
        q1, q3 = _quartis(g['pes'])
        serie_anual.append({'ano': int(a), 'n': int(len(g)), 'n_base': int((g['origem'] == 'Base do Observatório').sum()),
                            'n_compl': int((g['origem'] == 'Busca complementar').sum()), 'soma': float(g['pes'].sum()),
                            'mediana': float(g['pes'].median()), 'q1': q1, 'q3': q3})
    # Porte de cada ocorrência, por ordem de grandeza (a distribuição não tem um corte natural único)
    porte = pd.cut(ev['pes'], [0, 999, 9999, np.inf], labels=['pequeno', 'medio', 'grande'])
    porte_uf = []
    for uf, g in ev.assign(porte=porte).groupby('uf'):
        c = g['porte'].value_counts()
        porte_uf.append({'uf': uf, 'regiao': g['regiao'].iloc[0], 'n': int(len(g)), 'pequeno': int(c.get('pequeno', 0)),
                         'medio': int(c.get('medio', 0)), 'grande': int(c.get('grande', 0)),
                         'soma': float(g['pes'].sum()), 'mediana': float(g['pes'].median())})
    porte_uf.sort(key=lambda d: -d['soma'])
    return {'desc_uf': desc_uf, 'desc_regiao': desc_regiao, 'serie_regiao': serie, 'eventos': eventos,
            'serie_anual': serie_anual, 'porte_uf': porte_uf,
            'atualizado': pd.Timestamp.today().strftime('%d/%m/%Y'),
            'inferencia': inferencia, 'populacao': POPULACAO}

# =========================================================================================
# 4. GRAVAÇÃO NO DASHBOARD
# =========================================================================================
_BLOCO = re.compile(r'^const D = \{.*\};$', re.M)


def gravar(dados):
    if not os.path.exists(ARQ_DASHBOARD):
        logger.error(f"'{ARQ_DASHBOARD}' não encontrado: o gerador atualiza os dados de uma página que já existe.")
        sys.exit(1)
    with open(ARQ_DASHBOARD, encoding='utf-8', newline='') as f:
        html = f.read()
    if len(_BLOCO.findall(html)) != 1:
        logger.error("Bloco 'const D = {...};' não localizado em dashboard.html.")
        sys.exit(1)
    novo = 'const D = ' + json.dumps(dados, ensure_ascii=False, allow_nan=False) + ';'
    with open(ARQ_DASHBOARD, 'w', encoding='utf-8', newline='') as f:
        f.write(_BLOCO.sub(lambda _: novo, html))
    logger.info(f"'{ARQ_DASHBOARD}' atualizado.")


if __name__ == '__main__':
    eventos = montar_eventos()
    dados = calcular(eventos)
    logger.info(f"Eventos com quantidade de pés: {len(eventos)} | total de pés: {eventos['pes'].sum():,.0f}".replace(',', '.'))
    gravar(dados)
