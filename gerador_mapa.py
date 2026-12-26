#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
=========================================================================================
OBSERVATÓRIO DOS PLANTIOS ILÍCITOS NO BRASIL
Pesquisador: Prof. Me. Alessandro Carneiro | NEVIDH - UFJF 2026
Objetivo: Mapeamento Sociológico e Cartografia de Precisão
=========================================================================================
"""
import json
from folium.plugins import MousePosition
import pandas as pd
import folium
from folium.plugins import MarkerCluster
import requests
import io
import sys
import os
import re
import numpy as np
import logging
from shapely.geometry import shape, box, mapping
from shapely.ops import unary_union

# =========================================================================================
# 0. CONFIGURAÇÃO DE LOGS E AMBIENTE
# =========================================================================================
logging.basicConfig(level=logging.INFO, format='%(asctime)s [ %(levelname)s ] %(message)s', datefmt='%H:%M:%S')
logger = logging.getLogger(__name__)

ARQ_ANTIGO = 'dados_antigos.csv'
ARQ_NOVO = 'dados_novos.csv'
ARQ_COMPLEMENTAR = 'dados_complementares.csv'  # opcional: busca complementar dirigida, com bairro geocodificado

if not os.path.exists(ARQ_ANTIGO) or not os.path.exists(ARQ_NOVO):
    logger.error(f"FATAL: Cadeia de custódia quebrada. Exijo '{ARQ_ANTIGO}' e '{ARQ_NOVO}' na mesma pasta.")
    sys.exit(1)

# =========================================================================================
# 1. MATRIZ DE NORMALIZAÇÃO ESPACIAL
# =========================================================================================
CORRECOES_MUNICIPIOS = {
    "rio janeiro": "rio de janeiro", "nas áreas caatinga em salgueiro": "salgueiro",
    "nas regiões orocó": "orocó", "circunscrição salgueiro": "salgueiro",
    "parauaopebas": "parauapebas", "brotas macaúbas": "brotas de macaúbas",
    "encontrado no km 402 da rodovia 020 em caucaia": "caucaia",
    "distrito pedro juan caballero": "ponta porã", "belém de são francisco": "belém do são francisco",
    "cabobró": "cabrobó", "conceição do lago açu": "conceição do lago-açu",
    "muquém do são francisco": "muquém de são francisco", "droga veio belém": "belém",
    "com destino para fortaleza": "fortaleza", "região do patrocínio": "patrocínio",
    "caraúba": "caraúbas", "são joão del-rei": "são joão del rei",
    "ibimirim e serra talhada": "ibimirim", "e manaíra": "manaíra"
}

ENTIDADES_ESPECIAIS = {
    # Terras indígenas: ponto interno ao polígono oficial da FUNAI (tis_poligonais, 06/12/2026)
    "alto turiaçu": {"lat": -2.8624, "lon": -46.2616, "uf": "MA"},
    "alto rio guamá": {"lat": -2.3231, "lon": -46.7060, "uf": "PA"},
    "terra indígena alto rio guamá": {"lat": -2.3231, "lon": -46.7060, "uf": "PA"},
    "complexo da maré": {"lat": -22.8596, "lon": -43.2428, "uf": "RJ"},
    "ilhas do rio são francisco": {"lat": -8.7619, "lon": -39.6000, "uf": "PE"}, 
    "rio japurá": {"lat": -1.8900, "lon": -66.6000, "uf": "AM"},
    "região do cariri": {"lat": -7.2333, "lon": -39.4167, "uf": "CE"}, 
    "barco município novo airão": {"lat": -2.6200, "lon": -60.9430, "uf": "AM"},
    "nova friburgo": {"lat": -22.2885, "lon": -42.5332, "uf": "RJ"} 
}

MAPA_UF = {
    11: 'RO', 12: 'AC', 13: 'AM', 14: 'RR', 15: 'PA', 16: 'AP', 17: 'TO',
    21: 'MA', 22: 'PI', 23: 'CE', 24: 'RN', 25: 'PB', 26: 'PE', 27: 'AL', 28: 'SE', 29: 'BA',
    31: 'MG', 32: 'ES', 33: 'RJ', 35: 'SP',
    41: 'PR', 42: 'SC', 43: 'RS',
    50: 'MS', 51: 'MT', 52: 'GO', 53: 'DF'
}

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


# =========================================================================================
# 2. CARGA DE DADOS E ENGENHARIA DE RASTREABILIDADE
# =========================================================================================
df_a = pd.read_csv(ARQ_ANTIGO, sep=',', engine='python', on_bad_lines='skip')
df_n = pd.read_csv(ARQ_NOVO, sep=',', engine='python', on_bad_lines='skip')
df_a.columns = df_a.columns.str.strip()
df_n.columns = df_n.columns.str.strip()
df_base = pd.concat([df_a, df_n], ignore_index=True)
df_base = aplicar_correcoes(df_base)
# Trava de Unificação: Eliminação de duplicatas reais nas matrizes brutas
contagem_antes = len(df_base)
logger.info(f"Matriz bruta consolidada com {contagem_antes} registros. Iniciando auditoria de duplicatas...")

# Consideramos duplicata se houver mesma Data, Município, Instituição e Título
df_base = df_base.drop_duplicates(
    subset=['data', 'município', 'Instituição que efetuou a apreensao', 'Titulo da reportagem'], 
    keep='first'
)

contagem_depois = len(df_base)

# Base complementar (opcional): entra depois da auditoria de duplicatas e mantém a marca de origem
TEM_COMPLEMENTAR = os.path.exists(ARQ_COMPLEMENTAR)
if TEM_COMPLEMENTAR:
    df_c = pd.read_csv(ARQ_COMPLEMENTAR, dtype=str)
    df_c.columns = df_c.columns.str.strip()
    df_base = pd.concat([df_base, df_c], ignore_index=True)
    logger.info(f"Base complementar acoplada: {len(df_c)} registros de '{ARQ_COMPLEMENTAR}'.")
for _col in ['origem_coleta', 'bairro', 'lat_bairro', 'lon_bairro', 'tipo_cultivo', 'precisao_local']:
    if _col not in df_base.columns: df_base[_col] = np.nan
percentual_removido = ((contagem_antes - contagem_depois) / contagem_antes) * 100
logger.info(f"Auditoria concluída. {contagem_antes - contagem_depois} duplicatas reais eliminadas ({percentual_removido:.1f}% da base). Matriz saneada com {contagem_depois} ocorrências únicas.")
# Mesmo fato noticiado por dois veículos (links diferentes): a lista em eventos_repetidos.csv diz qual
# notícia sai e qual fica. Regra: fica a de data mais antiga; a segunda costuma ser só a divulgação.
ARQ_EVENTOS_REPETIDOS = 'eventos_repetidos.csv'
_norm_link = lambda col: col.astype(str).str.strip().str.lower().str.replace(r'#.*$', '', regex=True).str.rstrip('/')
LINKS_DESCARTADOS = set()
if os.path.exists(ARQ_EVENTOS_REPETIDOS):
    LINKS_DESCARTADOS = set(_norm_link(pd.read_csv(ARQ_EVENTOS_REPETIDOS, dtype=str)['link_descartado']))
# Registros retirados por decisão do pesquisador (registros_excluidos.csv): matéria não localizada ou
# registro que mistura duas matérias. Com 'municipio' vazio sai a notícia inteira; preenchido, só aquele município.
ARQ_EXCLUIDOS = 'registros_excluidos.csv'
LINKS_EXCLUIDOS, PARES_EXCLUIDOS = set(), set()
if os.path.exists(ARQ_EXCLUIDOS):
    _exc = pd.read_csv(ARQ_EXCLUIDOS, dtype=str)
    _exc['_mun'] = _exc.get('municipio', pd.Series('', index=_exc.index)).fillna('').str.strip().str.lower()
    _exc['_link'] = _norm_link(_exc['link'])
    LINKS_EXCLUIDOS = set(_exc.loc[_exc['_mun'] == '', '_link'])
    PARES_EXCLUIDOS = set(zip(_exc.loc[_exc['_mun'] != '', '_link'], _exc.loc[_exc['_mun'] != '', '_mun']))
# Alerta de Terra Indígena: lista conferida (matéria diz que foi em TI + TI confirmada na base da FUNAI).
# Chave: link da notícia + município do ponto. Busca por palavra no texto não basta (gera falso alerta).
ARQ_ALERTAS_TI = 'alertas_ti.csv'
ALERTAS_TI = {}
if os.path.exists(ARQ_ALERTAS_TI):
    _ati = pd.read_csv(ARQ_ALERTAS_TI, dtype=str).fillna('')
    _ati['chave'] = _norm_link(_ati['link']) + '|' + _ati['municipio'].str.strip().str.lower()
    ALERTAS_TI = _ati.set_index('chave').to_dict('index')
# Alerta fluvial: lista conferida. tipo 'fluvial' = a matéria situa o plantio em ilha/margem de rio;
# tipo 'embarcacao' = apreensão de droga em barco/balsa (trânsito, não plantio). Nome do lugar com "rio" não basta.
ARQ_ALERTAS_FLUVIAIS = 'alertas_fluviais.csv'
ALERTAS_FLUVIAIS = {}
if os.path.exists(ARQ_ALERTAS_FLUVIAIS):
    _afl = pd.read_csv(ARQ_ALERTAS_FLUVIAIS, dtype=str).fillna('')
    _afl['chave'] = _norm_link(_afl['link']) + '|' + _afl['municipio'].str.strip().str.lower()
    ALERTAS_FLUVIAIS = _afl.set_index('chave').to_dict('index')
# Modalidade de cultivo: lista conferida na leitura da matéria, uma linha por link. Linha com município vale só
# para aquele ponto (mesma matéria com fatos diferentes) e passa na frente da linha geral do link.
ARQ_MODALIDADE = 'modalidade_cultivo.csv'
MODALIDADES = {  # chave: (rótulo, folha)
    'externo': ('Externo (a céu aberto)', 'folha_cannabis.svg'),
    'indoor': ('Indoor ou estufa', 'folha_indoor.svg'),
    'misto': ('Misto (externo e estufa)', 'folha_misto.svg'),
    'nao_informado': ('Ambiente não informado', 'folha_nao_informado.svg'),
    'sem_plantio': ('Sem plantio no local', 'folha_nao_informado.svg'),
}
MODALIDADE = {}
if os.path.exists(ARQ_MODALIDADE):
    _amd = pd.read_csv(ARQ_MODALIDADE, dtype=str).fillna('')
    _amd['chave'] = _norm_link(_amd['link']) + '|' + _amd['municipio'].str.strip().str.lower()
    MODALIDADE = _amd.set_index('chave').to_dict('index')
def rotina_limpeza(texto):
    if pd.isna(texto): return ""
    t = re.sub(r'\(.*?\)', '', str(texto)) 
    t = re.sub(r'/(PE|PA|PB|MA|BA|CE|AM|DF|RJ|SP|MG|RS|PR|SC|GO|MT|MS|TO|RO|AC|RR|AP|RN|AL|SE)', '', t, flags=re.IGNORECASE)
    for ruido in [r'\bentre\b', r'\bos\b', r'\bas\b', r'\bmunicípios\b', r'\bcidades\b', r'\bde\b', r'\bpróximo\b', r'\bao\b', r'\bproximidades\b', r'\bda\b', r'\bna\b']: 
        t = re.sub(ruido, ' ', t, flags=re.IGNORECASE)
    return t.replace(" e ", ", ").replace(".", ", ")

_RUIDO_PARTE = {'brasil', 'amazonas', 'bahia', 'pernambuco', 'paraíba', 'maranhão', 'pará', 'aparato geral', 'amazônia'}

def separar_partes(texto):
    """Separa a célula em candidatos a município SEM remover conectivos internos
    ('da', 'de', 'do'), para que 'Carnaubeira da Penha' continue inteiro."""
    if pd.isna(texto): return []
    t = re.sub(r'\(.*?\)', '', str(texto))
    t = re.sub(r'/(?:[A-Z]{2})\b', '', t, flags=re.IGNORECASE)
    t = re.sub(r'\s+e\s+', ',', t, flags=re.IGNORECASE)
    saida = []
    for parte in t.split(','):
        parte = re.sub(r'\s+', ' ', parte).strip()
        if len(parte) > 2 and parte.lower() not in _RUIDO_PARTE: saida.append(parte)
    return saida

def extrair_lista(t):
    return [c.strip() for c in t.split(",") if len(c.strip()) > 2 and c.strip().lower() not in ['brasil', 'amazonas', 'bahia', 'pernambuco', 'paraíba', 'maranhão', 'pará', 'aparato geral']]

logger.info("Acessando malha geodésica do IBGE...")
coords = pd.read_csv(io.StringIO(requests.get("https://raw.githubusercontent.com/kelvins/municipios-brasileiros/main/csv/municipios.csv", timeout=10).text))
coords['nome_match'] = coords['nome'].astype(str).str.lower().str.strip()
coords['sigla_uf'] = coords['codigo_uf'].map(MAPA_UF).astype(str).str.upper().str.strip()
NOMES_IBGE = set(coords['nome_match'])
# Nomes que existem em um único município do país: só esses podem ser casados sem UF
_cont = coords['nome_match'].value_counts()
NOMES_UNICOS = set(_cont[_cont == 1].index)

def _conhecido(parte):
    chave = str(parte).lower().strip()
    return (chave in NOMES_IBGE) or (chave in CORRECOES_MUNICIPIOS)

def montar_lista(texto):
    """Primeiro tenta casar a parte inteira com um município real; só o que
    sobrar passa pela limpeza antiga, que remove conectivos e pode quebrar nomes."""
    saida, resto = [], []
    for parte in separar_partes(texto):
        (saida if _conhecido(parte) else resto).append(parte)
    for parte in resto:
        saida.extend(extrair_lista(rotina_limpeza(parte)))
    return saida

col_alvo = next((c for c in df_base.columns if 'municipio' in c.lower() or 'município' in c.lower()), None)
df_base['municipio_lista'] = df_base[col_alvo].apply(montar_lista)
# Registros complementares já trazem o município limpo: não passam pela rotina de limpeza textual.
# Operação em vários municípios: nomes separados por ' | ' (um ponto por município, uma linha só no dashboard).
_comp = df_base['origem_coleta'].notna()
df_base.loc[_comp, 'municipio_lista'] = df_base.loc[_comp, col_alvo].apply(lambda x: [m.strip() for m in str(x).split('|')])
df_base['municipios_envolvidos'] = df_base['municipio_lista'].apply(lambda x: " | ".join([str(c).upper() for c in x]))
df_base['num_cidades_operacao'] = df_base['municipio_lista'].apply(len)

df_explodido = df_base.explode('municipio_lista').dropna(subset=['municipio_lista'])
df_explodido['municipio_match'] = df_explodido['municipio_lista'].apply(lambda x: CORRECOES_MUNICIPIOS.get(str(x).lower().strip(), str(x).lower().strip()))
df_explodido['lat_especial'] = df_explodido['municipio_match'].apply(lambda x: ENTIDADES_ESPECIAIS.get(x, {}).get('lat', None))
df_explodido['lon_especial'] = df_explodido['municipio_match'].apply(lambda x: ENTIDADES_ESPECIAIS.get(x, {}).get('lon', None))
df_explodido['uf_especial'] = df_explodido['municipio_match'].apply(lambda x: ENTIDADES_ESPECIAIS.get(x, {}).get('uf', None))


# Dicionário de normalização de Estados para Siglas
DE_NOME_PARA_SIGLA = {
    'acre': 'AC', 'alagoas': 'AL', 'amapá': 'AP', 'amazonas': 'AM', 'bahia': 'BA',
    'ceará': 'CE', 'distrito federal': 'DF', 'espírito santo': 'ES', 'goiás': 'GO',
    'maranhão': 'MA', 'mato grosso': 'MT', 'mato grosso do sul': 'MS', 'minas gerais': 'MG',
    'pará': 'PA', 'paraíba': 'PB', 'paraná': 'PR', 'pernambuco': 'PE', 'piauí': 'PI',
    'rio de janeiro': 'RJ', 'rio grande do norte': 'RN', 'rio grande do sul': 'RS',
    'rondônia': 'RO', 'roraima': 'RR', 'santa catarina': 'SC', 'são paulo': 'SP',
    'sergipe': 'SE', 'tocantins': 'TO'
}
NOME_UF = {v: k.title() for k, v in DE_NOME_PARA_SIGLA.items()}

# Normalizando a coluna 'Estado' da sua matriz original
df_explodido['estado_match'] = df_explodido['Estado'].astype(str).str.lower().str.strip().map(DE_NOME_PARA_SIGLA)
df_explodido['estado_match'] = df_explodido['estado_match'].combine_first(df_explodido['Estado'].astype(str).str.upper().str.strip())

# Junção rigorosa com trava dupla (Município + UF)
df_mapa = pd.merge(
    df_explodido, 
    coords[['nome_match', 'sigla_uf', 'latitude', 'longitude']], 
    left_on=['municipio_match', 'estado_match'], 
    right_on=['nome_match', 'sigla_uf'], 
    how='left'
)

# Registros cujo campo 'Estado' não é uma UF ("Pernambuco e Paraíba", "Norte da Bahia"):
# casa só pelo nome, e apenas quando ele identifica um único município no país
_UFS_VALIDAS = set(MAPA_UF.values())
# Só quando o próprio registro NÃO declara uma UF válida: se ele declara, a divergência
# é um conflito de dado e o ponto não entra no mapa (fica em sem_coordenada.csv).
_sem_uf = (df_mapa['latitude'].isna()
           & df_mapa['municipio_match'].isin(NOMES_UNICOS)
           & ~df_mapa['estado_match'].isin(_UFS_VALIDAS))
if _sem_uf.any():
    _fb = df_mapa.loc[_sem_uf, ['municipio_match']].merge(
        coords[['nome_match', 'sigla_uf', 'latitude', 'longitude']].rename(
            columns={'sigla_uf': 'uf_fb', 'latitude': 'lat_fb', 'longitude': 'lon_fb'}),
        left_on='municipio_match', right_on='nome_match', how='left')
    _fb.index = df_mapa.index[_sem_uf]
    df_mapa.loc[_sem_uf, 'latitude'] = _fb['lat_fb']
    df_mapa.loc[_sem_uf, 'longitude'] = _fb['lon_fb']
    df_mapa.loc[_sem_uf, 'sigla_uf'] = _fb['uf_fb']
    logger.info(f"Casados por nome único (UF ausente ou multiestadual): {int(_sem_uf.sum())} registros.")

# Acoplamento de entidades especiais (áreas indígenas, rios, etc)
df_mapa['latitude'] = df_mapa['lat_especial'].combine_first(df_mapa['latitude'])
df_mapa['longitude'] = df_mapa['lon_especial'].combine_first(df_mapa['longitude'])
df_mapa['sigla_uf'] = df_mapa['uf_especial'].combine_first(df_mapa['sigla_uf'])
# Coordenada própria conferida (ilha, aldeia ou interior de TI citados na matéria): arquivo separado,
# para não se perder quando a planilha de origem for reimportada. Usa a mesma via da precisão de bairro.
ARQ_COORD_PROPRIAS = 'coordenadas_proprias.csv'
df_mapa['local_preciso'] = None
if os.path.exists(ARQ_COORD_PROPRIAS):
    _cp = pd.read_csv(ARQ_COORD_PROPRIAS, dtype=str).fillna('')
    _cp.index = _norm_link(_cp['link']) + '|' + _cp['municipio'].str.strip().str.lower()
    _ch = _norm_link(df_mapa['Link de acesso']) + '|' + df_mapa['municipio_match'].astype(str).str.strip().str.lower()
    _ok = _ch.isin(_cp.index)
    if 'lat_bairro' not in df_mapa.columns: df_mapa['lat_bairro'] = np.nan
    if 'lon_bairro' not in df_mapa.columns: df_mapa['lon_bairro'] = np.nan
    df_mapa.loc[_ok, 'lat_bairro'] = _ch[_ok].map(lambda k: float(_cp.loc[k, 'lat']))
    df_mapa.loc[_ok, 'lon_bairro'] = _ch[_ok].map(lambda k: float(_cp.loc[k, 'lon']))
    df_mapa.loc[_ok, 'local_preciso'] = _ch[_ok].map(lambda k: f"{_cp.loc[k, 'lugar']} · precisão: {_cp.loc[k, 'precisao']} · {_cp.loc[k, 'fonte_coordenada']}")
    logger.info(f"Coordenadas próprias aplicadas: {int(_ok.sum())} pontos (de {len(_cp)} no arquivo).")
# Precisão de bairro: quando o registro traz coordenada de bairro, ela prevalece sobre o centro do município
df_mapa['latitude'] = pd.to_numeric(df_mapa['lat_bairro'], errors='coerce').combine_first(df_mapa['latitude'])
df_mapa['longitude'] = pd.to_numeric(df_mapa['lon_bairro'], errors='coerce').combine_first(df_mapa['longitude'])
_orfaos_comp = df_mapa[df_mapa['origem_coleta'].notna() & df_mapa['latitude'].isna()]
if len(_orfaos_comp): logger.warning(f"Complementares sem coordenada: {_orfaos_comp[col_alvo].tolist()}")
_sem_coord = df_mapa[df_mapa['latitude'].isna()]
if len(_sem_coord):
    _sem_coord[[col_alvo, 'municipio_lista', 'Estado', 'Titulo da reportagem']].to_csv('sem_coordenada.csv', index=False, encoding='utf-8-sig')
    logger.warning(f"{len(_sem_coord)} ocorrências sem coordenada (registradas em sem_coordenada.csv).")
df_mapa = df_mapa.dropna(subset=['latitude', 'longitude']).copy()
np.random.seed(42)  # dispersão reproduzível entre execuções
_amp = np.where(pd.to_numeric(df_mapa['lat_bairro'], errors='coerce').notna(), 0.0015, 0.004)  # ~170 m em bairro, ~1,3 km em município
df_mapa['latitude'] += np.random.uniform(-1, 1, len(df_mapa)) * _amp
df_mapa['longitude'] += np.random.uniform(-1, 1, len(df_mapa)) * _amp

# Eventos repetidos (lista curada). Fica depois da dispersão, como a trava abaixo, para não deslocar os demais pontos.
_fora = _norm_link(df_mapa['Link de acesso']).isin(LINKS_DESCARTADOS)
if _fora.any():
    logger.info(f"Eventos repetidos: {int(_fora.sum())} pontos retirados conforme '{ARQ_EVENTOS_REPETIDOS}'.")
    df_mapa = df_mapa[~_fora].copy()
_lk = _norm_link(df_mapa['Link de acesso'])
_sem_fonte = _lk.isin(LINKS_EXCLUIDOS) | pd.Series([(l, str(m).strip().lower()) in PARES_EXCLUIDOS for l, m in zip(_lk, df_mapa[col_alvo])], index=df_mapa.index)
if _sem_fonte.any():
    logger.info(f"Registros excluídos: {int(_sem_fonte.sum())} pontos retirados conforme '{ARQ_EXCLUIDOS}'.")
    df_mapa = df_mapa[~_sem_fonte].copy()

# Trava de repetição por ponto. A mesma notícia chega dos dois arquivos de origem com o campo
# 'município' redigido de formas diferentes ("Curaçá, Abaré" x "Entre Curaçá e Abaré") e por isso
# escapa da auditoria de duplicatas acima, que compara esse texto. Um ponto é repetição quando
# coincide com outro em link, data, quantidade de pés e local. A trava fica depois da dispersão
# para que os pontos mantidos não mudem de posição entre uma versão e outra do mapa.
_norm = lambda col: col.astype(str).str.strip().str.lower().str.replace(r'\s+', ' ', regex=True)
_chave = pd.DataFrame({
    'link': _norm(df_mapa['Link de acesso']).str.replace(r'#.*$', '', regex=True).str.rstrip('/'),
    'data': _norm(df_mapa['data']),
    'qtd': _norm(df_mapa['Quantidade de pés encontrados']),
    'local': df_mapa['municipio_match'].astype(str) + '/' + df_mapa['sigla_uf'].astype(str),
}, index=df_mapa.index)
_repetidos = _chave.duplicated(keep='first')
if _repetidos.any():
    df_mapa.loc[_repetidos, [col_alvo, 'municipio_match', 'sigla_uf', 'data', 'Titulo da reportagem', 'Link de acesso']].to_csv(
        'pontos_repetidos.csv', index=False, encoding='utf-8-sig')
    logger.info(f"Trava de repetição: {int(_repetidos.sum())} pontos repetidos retirados do mapa (registrados em pontos_repetidos.csv).")
    df_mapa = df_mapa[~_repetidos].copy()
logger.info(f"Pontos distintos no mapa: {len(df_mapa)}.")

# =========================================================================================
# 3. FUNDAÇÃO CARTOGRÁFICA, MÁSCARA DE ISOLAMENTO E POLÍGONOS
# =========================================================================================
COR_OCEANO = '#0f1714'  # as cores do mapa abaixo são as do tema escuro; o CSS de busca_mapa.html as troca no tema claro
mapa = folium.Map(
    location=[-14.235, -51.925], zoom_start=4, control_scale=True, zoom_snap=0.25, tiles=None,
    minZoom=3, maxZoom=19  # sem mapa-base inicial, o folium não repassa min_zoom/max_zoom
)
# Mapa-base (OpenStreetMap, escurecido por CSS em busca_mapa.html) só a partir do zoom 6. Na vista geral
# fica apenas o contorno do Brasil e das UFs, sem nomes cortados pela máscara nem escondidos pelas folhas.
folium.TileLayer('OpenStreetMap', name='Mapa-base', control=False, min_zoom=6).add_to(mapa)
# Coordenada sob o cursor em graus decimais com vírgula e hemisfério (S/N, O/L); some quando o cursor sai do mapa
MousePosition(
    position='bottomleft',
    separator=' · ',
    empty_string='',
    lng_first=False,
    num_digits=4,
    prefix='',
    lat_formatter="function(n) { return Math.abs(n).toFixed(4).replace('.', ',') + '° ' + (n < 0 ? 'S' : 'N'); }",
    lng_formatter="function(n) { return Math.abs(n).toFixed(4).replace('.', ',') + '° ' + (n < 0 ? 'O' : 'L'); }"
).add_to(mapa)
mapa.get_root().html.add_child(folium.Element("<style>.leaflet-marker-pane { z-index: 600 !important; } .leaflet-tooltip-pane { z-index: 650 !important; } .leaflet-popup-pane { z-index: 700 !important; }</style>"))

logger.info("A aplicar blecaute geométrico global...")
CONTORNO_BR = []  # contorno do Brasil amostrado: o JS confere se algum painel cobre o país na vista geral
try:
    url_br_hr = "https://raw.githubusercontent.com/codeforamerica/click_that_hood/master/public/data/brazil-states.geojson"
    br_geojson = requests.get(url_br_hr, timeout=20).json()
    poligonos_estados = [shape(feature['geometry']) for feature in br_geojson['features']]
    brasil_exato = unary_union(poligonos_estados).buffer(0.04)
    mascara_global = box(-180, -90, 180, 90).difference(brasil_exato)
    
    folium.GeoJson(
        mapping(mascara_global),
        style_function=lambda x: {'fillColor': COR_OCEANO, 'color': COR_OCEANO, 'weight': 1.5, 'fillOpacity': 1.0, 'className': 'mascara'},
        control=False
    ).add_to(mapa)
    # Realce do território e limites das UFs por cima do mapa-base (geometria simplificada, só para orientação visual)
    folium.GeoJson(
        mapping(brasil_exato.simplify(0.02)),
        style_function=lambda x: {'fillColor': '#24362e', 'fillOpacity': 1, 'color': '#86a596', 'weight': 1.2, 'interactive': False, 'className': 'brasil-base'},
        control=False
    ).add_to(mapa)
    folium.GeoJson(
        mapping(unary_union([p.simplify(0.02).boundary for p in poligonos_estados])),
        style_function=lambda x: {'color': '#5f7a6d', 'weight': 0.9, 'opacity': 0.8, 'fill': False, 'interactive': False, 'className': 'uf-linha'},
        control=False
    ).add_to(mapa)
    _simpl = brasil_exato.simplify(0.02)
    _anel = max(([_simpl] if _simpl.geom_type == 'Polygon' else list(_simpl.geoms)), key=lambda g: g.area).exterior
    _n_anel = max(16, int(_anel.length / 0.25))  # um ponto a cada ~0,25°
    CONTORNO_BR = [[round(_q.y, 2), round(_q.x, 2)] for _q in (_anel.interpolate(_i / _n_anel, normalized=True) for _i in range(_n_anel))]
except Exception as e:
    logger.error(f"Erro ao isolar o Brasil: {e}")

folium.Polygon(
    locations=[[-8.1, -40.2], [-7.5, -39.0], [-8.0, -37.8], [-9.2, -38.0], [-9.8, -39.5], [-9.2, -40.8]],
    color="#e0a83e", weight=1.5, dash_array="5 4", fill=True, fill_color="#e0a83e", fill_opacity=0.14, class_name="area-conc",
    tooltip=folium.Tooltip("<div class='dica dica-area'><b class='dica-tit'>Área de Concentração Histórica</b></div>", sticky=False, direction='auto'),
    control=False
).add_to(mapa)

# Rio São Francisco: traçado oficial da ANA (BHO 2017 50k, curso d'água 76), só como contexto geográfico
if os.path.exists('rio_sao_francisco.geojson'):
    with open('rio_sao_francisco.geojson', encoding='utf-8') as _f:
        _rio = json.load(_f)
    _camada_rio = folium.FeatureGroup(name='Rios citados nas matérias (ANA)', show=True).add_to(mapa)
    folium.GeoJson(
        _rio,
        style_function=lambda x: {'color': '#56aee2', 'weight': 2, 'opacity': 0.85, 'className': 'camada-rio'},
        tooltip=folium.Tooltip("<div class='dica dica-rio'><b class='dica-tit'>Rio São Francisco</b>Traçado: ANA, Base Hidrográfica Ottocodificada 2017</div>", sticky=True)
    ).add_to(_camada_rio)
    # Demais rios e riachos que as matérias relacionam a erradicações (ANA, BHO 6). Estar na camada não gera
    # alerta fluvial: o alerta continua dependendo de alertas_fluviais.csv (plantio em ilha ou margem).
    if os.path.exists('rios_citados.geojson'):
        with open('rios_citados.geojson', encoding='utf-8') as _f:
            _rios = json.load(_f)
        for _ft in _rios['features']:
            _pr = _ft['properties']
            folium.GeoJson(
                _ft,
                style_function=lambda x: {'color': '#56aee2', 'weight': 2, 'opacity': 0.85, 'className': 'camada-rio'},
                tooltip=folium.Tooltip(f"<div class='dica dica-rio'><b class='dica-tit'>{_pr['nome']}</b>Citado em: {_pr['local_citado']}<br>Traçado: ANA, Base Hidrográfica Ottocodificada (BHO 6)</div>", sticky=True)
            ).add_to(_camada_rio)

# Terras indígenas citadas nos alertas: polígonos oficiais da FUNAI (geometria simplificada para exibição)
if os.path.exists('tis_alerta.geojson'):
    with open('tis_alerta.geojson', encoding='utf-8') as _f:
        _tis = json.load(_f)
    _camada_ti = folium.FeatureGroup(name='Terras Indígenas citadas (FUNAI)', show=True).add_to(mapa)
    for _ft in _tis['features']:
        _pr = _ft['properties']
        folium.GeoJson(
            _ft,
            style_function=lambda x: {'color': '#e86057', 'weight': 1.5, 'fillColor': '#e86057', 'fillOpacity': 0.2, 'className': 'camada-ti'},
            tooltip=folium.Tooltip(f"<div class='dica dica-ti'><img src='logo_funai.png' alt=''><div><b class='dica-tit'>Terra Indígena {_pr['terra_indigena']}</b>{_pr['etnia']} · {_pr['fase']} (FUNAI)<i>{_pr['municipios']} / {_pr['uf']}</i></div></div>", sticky=False, direction='auto')
        ).add_to(_camada_ti)

# =========================================================================================
# 4. RENDERIZAÇÃO DOS DADOS E GATILHOS DE ALERTA
# =========================================================================================
ICON_LEAF = "folha_cannabis.svg"  # folha própria do Observatório; o CSS (.pt-folha, .grupo-folha) está em busca_mapa.html
codigo_cluster_js = """function(c) {
    var n = c.getChildCount(), l = n < 10 ? 46 : (n < 50 ? 56 : 68), a = Math.round(l * 0.78);
    // grupo de uma modalidade só leva a cor dela; grupo com mais de uma fica verde
    var ms = {}; c.getAllChildMarkers().forEach(function(m) { ms[(m.options.icon.options.className.match(/m-[a-z_]+/) || [''])[0]] = 1; });
    var k = Object.keys(ms), cor = k.length === 1 ? ' ' + k[0] : '';
    return L.divIcon({ html: '<span>' + n + '</span>', className: 'grupo-folha' + cor, iconSize: L.point(l, a) });
}"""
marker_cluster = MarkerCluster(name='Erradicações', showCoverageOnHover=False, icon_create_function=codigo_cluster_js).add_to(mapa)
PONTOS_SEM_MODALIDADE, CONTAGEM_MODALIDADE = [], {}
BUSCA_PONTOS = []  # índice da barra de pesquisa (um item por ponto do mapa)
# Célula vazia recebe o texto padrão. Não usar .replace('nan', ...): quebra palavras como "financiamento".
# "X" na planilha marca campo sem informação na matéria: na ficha aparece como não informado.
def _campo(linha, coluna, padrao):
    v = linha.get(coluna)
    return padrao if pd.isna(v) or str(v).strip().lower() in ('', 'nan', 'x') else str(v).strip()

def _data_br(d):
    """Só exibição: 9/7/2020 -> 09/07/2020."""
    m = re.fullmatch(r'\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*', str(d))
    return f"{int(m.group(1)):02d}/{int(m.group(2)):02d}/{m.group(3)}" if m else str(d)

def _veiculo(v):
    """Nome do veículo sem os sufixos da planilha ('- site de notícias', '200 anos')."""
    if pd.isna(v) or str(v).strip().lower() in ('', 'nan', 'x'): return ''
    t = re.sub(r'\s*-\s*(site de not[ií]cias|r[aá]dio online)\s*$', '', str(v).strip(), flags=re.I)
    t = re.sub(r'^\d+\s+anos\s+|\s+\d+\s+anos$', '', t, flags=re.I)
    return re.sub(r'\s+', ' ', t).strip(' -')

_CONECTIVOS = {'de', 'da', 'do', 'das', 'dos', 'e', 'em'}
def _titulo_pt(s):
    """Maiúsculas de nome próprio sem as preposições: 'nova esperança do piriá' -> 'Nova Esperança do Piriá'."""
    p = str(s).title().split(' ')
    return ' '.join(w.lower() if i and w.lower() in _CONECTIVOS else w for i, w in enumerate(p))

def _alerta(classe, icone, titulo, corpo):
    """Aviso da ficha (o visual fica em busca_mapa.html)."""
    return f"<div class='alerta {classe}'>{icone}<div><b class='alerta-tit'>{titulo}</b>{corpo}</div></div>"

for index, row in df_mapa.iterrows():
    local_base = _titulo_pt(row.get('municipio_lista', 'Desconhecido'))
    local_exato = f"{local_base} - {str(row.get('sigla_uf', '??'))}" 
    data_bruta = str(row.get('data', 'Sem data')).strip()
    data_op = f"{data_bruta.split('/')[1]}/{data_bruta.split('/')[0]}/{data_bruta.split('/')[2]}" if '/' in data_bruta and len(data_bruta.split('/')) == 3 and data_bruta.split('/')[0].isdigit() and int(data_bruta.split('/')[0]) <= 12 else data_bruta
    eh_complementar = pd.notna(row.get('origem_coleta'))
    if eh_complementar: data_op = data_bruta  # complementares já estão em dia/mês/ano
    data_op = _data_br(data_op)
    bairro = row.get('bairro')
    if pd.notna(bairro) and str(bairro).strip(): local_exato = f"{str(bairro).strip()}, {local_exato}"
    tipo_cultivo = str(row.get('tipo_cultivo', '')) if pd.notna(row.get('tipo_cultivo')) else ''
    alerta_judicial, meta = "", []
    if 'autorização judicial' in tipo_cultivo:
        alerta_judicial = _alerta('alerta-judicial', "<span class='alerta-emoji'>⚖️</span>", 'Cultivo com autorização judicial',
                                  'Caso de fronteira entre o plantio lícito e a ação repressiva. Não entra na contagem de erradicação.')
    _veic = _veiculo(row.get('Veículo de imprensa'))
    if _veic: meta.append(f"📰 <b>Veículo:</b> {_veic}")
    if eh_complementar:
        _coleta = 'inserção manual do pesquisador' if str(row.get('origem_coleta')).startswith('Inserção manual') else 'busca complementar dirigida'
        _prec = str(row.get('precisao_local')).strip() if pd.notna(row.get('precisao_local')) and str(row.get('precisao_local')).strip() else ('bairro' if pd.notna(row.get('lat_bairro')) else 'município')
        meta.append(f"<b>Precisão:</b> {_prec} · <b>Coleta:</b> {_coleta}")
    if pd.notna(row.get('local_preciso')) and row.get('local_preciso'):
        meta.append(f"📌 <b>Posição do ponto:</b> {row['local_preciso']}")
    instituicao = _campo(row, 'Instituição que efetuou a apreensao', 'Não informada')
    qtd = _campo(row, 'Quantidade de pés encontrados', 'Não especificado')
    prensado = _campo(row, 'quantidade prensada (embalada)', 'Não informada')
    armas = _campo(row, 'armas apreendidas', 'Não informado')
    titulo = _campo(row, 'Titulo da reportagem', 'Sem título')
    resumo = _campo(row, 'resumo', 'Resumo indisponível.')
    link = _campo(row, 'Link de acesso', '#')
    num_cidades = row.get('num_cidades_operacao', 1)

    alerta_simultaneidade = _alerta('alerta-abrangencia', "<span class='alerta-emoji'>⚠️</span>", 'Abrangência compartilhada',
                                    f"Operação abrangeu {num_cidades} municípios:<i>{str(row.get('municipios_envolvidos', ''))}</i>") if num_cidades > 1 else ""
    
    # ---------------------------------------------------------------------------------
    # MOTOR DE VARREDURA PROFUNDA PARA ALERTA DE JURISDIÇÃO INDÍGENA
    # ---------------------------------------------------------------------------------
    _ti = ALERTAS_TI.get(_norm_link(pd.Series([row.get('Link de acesso', '')])).iloc[0] + '|' + str(row.get('municipio_match', '')).strip().lower())
    if _ti:
        _obs_ti = f"<i>{_ti['observacao']}</i>" if _ti.get('observacao') else ""
        alerta_indigena = _alerta('alerta-ti', "<img class='alerta-logo' src='logo_funai.png' alt='FUNAI'>", 'Alerta de jurisdição: território originário',
                                  f"Operação estatal em Terra Indígena demarcada ou área de amortecimento. A assimetria institucional é crítica.<br><b>TI:</b> {_ti['terras_indigenas']} ({_ti['fase_funai']}, FUNAI){_obs_ti}")
    else:
        alerta_indigena = ""
    # ---------------------------------------------------------------------------------

    _chave_ponto = _norm_link(pd.Series([row.get('Link de acesso', '')])).iloc[0] + '|' + str(row.get('municipio_match', '')).strip().lower()
    _fl = ALERTAS_FLUVIAIS.get(_chave_ponto)
    if _fl and _fl['tipo'] == 'fluvial':
        _obs_fl = f"<i>{_fl['observacao']}</i>" if _fl.get('observacao') else ""
        alerta_fluvial = _alerta('alerta-fluvial', "<span class='alerta-emoji'>🚤</span>", 'Alerta tático: operação fluvial',
                                 f"Intervenção em calha fluvial ou arquipélago. O isolamento geográfico potencializa a assimetria da força.{_obs_fl}")
        tag_fluvial = "<div class='dica-linha dica-fluvial'>🌊 Zona de Intervenção Fluvial</div>"
    elif _fl and _fl['tipo'] == 'embarcacao':
        _obs_fl = f"<i>{_fl['observacao']}</i>" if _fl.get('observacao') else ""
        alerta_fluvial = _alerta('alerta-embarcacao', "<span class='alerta-emoji'>⛴️</span>", 'Apreensão em embarcação',
                                 f"Droga em trânsito por via fluvial (barco, balsa). Não se trata de plantio.{_obs_fl}")
        tag_fluvial = "<div class='dica-linha dica-embarcacao'>⛴️ Apreensão em embarcação</div>"
    else:
        alerta_fluvial, tag_fluvial = "", ""

    # Modalidade de cultivo (modalidade_cultivo.csv)
    _md = MODALIDADE.get(_chave_ponto) or MODALIDADE.get(_chave_ponto.split('|')[0] + '|')
    if not _md: PONTOS_SEM_MODALIDADE.append(titulo)
    _mod = _md['modalidade'] if _md else 'nao_informado'
    CONTAGEM_MODALIDADE[_mod] = CONTAGEM_MODALIDADE.get(_mod, 0) + 1
    _inferida = bool(_md) and _md['evidencia'] == 'inferida'
    nota_modalidade = "<small>Inferida pelo contexto: a fonte não descreve o ambiente do cultivo.</small>" if _inferida else ""

    # Dica ao passar o mouse e ficha do ponto (classes; o visual fica em busca_mapa.html)
    html_tooltip = (f"<div class='dica mod-{_mod}'><b class='dica-tit'>📍 {local_exato}</b>"
                    f"<div class='dica-linha'>📅 {data_op}</div>{tag_fluvial}"
                    f"<div class='dica-linha'>🌿 <b>Erradicação reportada:</b> {qtd}</div>"
                    f"<div class='dica-mod'>{MODALIDADES[_mod][0]}</div></div>")
    html_meta = f"<div class='ficha-meta'>{''.join(f'<div>{m}</div>' for m in meta)}</div>" if meta else ""
    html_popup = (f"<div class='ficha mod-{_mod}'><h4>{titulo}</h4>"
                  f"{alerta_judicial}{alerta_simultaneidade}{alerta_indigena}{alerta_fluvial}"
                  "<dl class='ficha-dados'>"
                  f"<div class='largo'><dt>📍 Local</dt><dd>{local_exato}</dd></div>"
                  f"<div><dt>📅 Data</dt><dd>{data_op}</dd></div>"
                  f"<div><dt>🌿 Pés erradicados</dt><dd>{qtd}</dd></div>"
                  f"<div class='largo'><dt>🚓 Agência</dt><dd>{instituicao}</dd></div>"
                  f"<div class='largo'><dt>🌱 Modalidade</dt><dd><span class='ficha-mod'>{MODALIDADES[_mod][0]}</span>{nota_modalidade}</dd></div>"
                  f"<div><dt>📦 Maconha prensada</dt><dd>{prensado}</dd></div>"
                  f"<div><dt><img src='pistola.png' alt=''> Armamento</dt><dd>{armas}</dd></div>"
                  "</dl>"
                  f"<div class='ficha-resumo'>{resumo}</div>{html_meta}"
                  f"<a class='ficha-fonte' href='{link}' target='_blank' rel='noopener noreferrer'>🔗 Acessar fonte documental</a></div>")

    _mk = folium.Marker(
        location=[row['latitude'], row['longitude']], 
        icon=folium.DivIcon(html='', class_name=f'pt-folha m-{_mod}', icon_size=(42, 33)), 
        tooltip=folium.Tooltip(html_tooltip, sticky=False, direction='auto'), 
        popup=folium.Popup(html_popup, max_width=350)
    ).add_to(marker_cluster)
    _m_data = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', data_op)
    _extra = []
    if _ti: _extra.append('terra indigena territorio originario ' + _ti['terras_indigenas'])
    if _fl: _extra.append('fluvial ilha rio' if _fl['tipo'] == 'fluvial' else 'embarcacao barco balsa apreensao')
    _extra.append('modalidade ' + {'externo': 'externo ceu aberto', 'indoor': 'indoor estufa', 'misto': 'misto externo estufa', 'nao_informado': 'ambiente nao informado', 'sem_plantio': 'sem plantio'}[_mod])
    BUSCA_PONTOS.append({
        'tp': 'pt', 'm': _mk.get_name(), 'md': _mod,
        'l': f"{local_exato} · {data_op}",
        's': titulo[:140],
        'k': ' '.join([NOME_UF.get(str(row.get('sigla_uf', '')), ''), instituicao, qtd,
                       _campo(row, 'localidade onde foi encontrado o plantio', ''), resumo[:500]] + _extra),
        'o': int(_m_data.group(3) + _m_data.group(2).zfill(2) + _m_data.group(1).zfill(2)) if _m_data else 0,
        'mun': f"{_titulo_pt(row.get('municipio_match', ''))} - {str(row.get('sigla_uf', ''))}",
        'lat': float(row['latitude']), 'lon': float(row['longitude']),
    })

logger.info(f"Modalidade de cultivo ('{ARQ_MODALIDADE}'): {CONTAGEM_MODALIDADE}")
if PONTOS_SEM_MODALIDADE:
    logger.warning(f"{len(PONTOS_SEM_MODALIDADE)} pontos sem linha em '{ARQ_MODALIDADE}' (aparecem como não informado): {sorted(set(PONTOS_SEM_MODALIDADE))[:10]}")
FILTRO_MODALIDADE = ''.join(
    f'<label class="leg leg-mod"><input type="checkbox" data-mod="{_k}" checked><span><img src="{_img}" alt=""></span>'
    f'<span>{_rot}</span><b>{CONTAGEM_MODALIDADE[_k]}</b></label>'
    for _k, (_rot, _img) in MODALIDADES.items() if CONTAGEM_MODALIDADE.get(_k))

# ---------- Índice da barra de pesquisa ----------
_por_mun = {}
for _b in BUSCA_PONTOS:
    _por_mun.setdefault(_b['mun'], []).append(_b)
INDICE_BUSCA = []
for _mun, _lst in _por_mun.items():
    _la = [x['lat'] for x in _lst]; _lo = [x['lon'] for x in _lst]
    _uf = _mun.rsplit(' - ', 1)[-1]
    INDICE_BUSCA.append({'tp': 'mun', 'l': _mun, 's': f"{len(_lst)} registro(s) no Atlas", 'k': NOME_UF.get(_uf, ''),
                         'b': [[min(_la), min(_lo)], [max(_la), max(_lo)]]})
for _b in BUSCA_PONTOS:
    INDICE_BUSCA.append({k: _b[k] for k in ('tp', 'm', 'md', 'l', 's', 'k', 'o')})
if os.path.exists('tis_alerta.geojson'):
    with open('tis_alerta.geojson', encoding='utf-8') as _f:
        _tis_b = json.load(_f)
    _ti_b = {}
    for _ft in _tis_b['features']:
        _nm = _ft['properties']['terra_indigena']
        _ti_b.setdefault(_nm, {'p': _ft['properties'], 'g': []})['g'].append(shape(_ft['geometry']))
    for _nm, _d in _ti_b.items():
        _bx = unary_union(_d['g']).bounds
        INDICE_BUSCA.append({'tp': 'ti', 'l': f"TI {_nm}", 's': f"{_d['p']['etnia']} · {_d['p']['fase']} (FUNAI) · {_d['p']['municipios']} / {_d['p']['uf']}",
                             'k': 'terra indigena', 'b': [[_bx[1], _bx[0]], [_bx[3], _bx[2]]]})
if os.path.exists('rio_sao_francisco.geojson'):
    with open('rio_sao_francisco.geojson', encoding='utf-8') as _f:
        _bx = shape(json.load(_f)['features'][0]['geometry']).bounds
    INDICE_BUSCA.append({'tp': 'rio', 'l': 'Rio São Francisco', 's': 'Traçado oficial da ANA (BHO 2017)', 'k': 'velho chico fluvial',
                         'b': [[_bx[1], _bx[0]], [_bx[3], _bx[2]]]})
if os.path.exists('rios_citados.geojson'):
    with open('rios_citados.geojson', encoding='utf-8') as _f:
        _rios_b = json.load(_f)
    for _ft in _rios_b['features']:
        _bx = shape(_ft['geometry']).bounds
        INDICE_BUSCA.append({'tp': 'rio', 'l': _ft['properties']['nome'], 's': f"Citado em: {_ft['properties']['local_citado']} · traçado da ANA (BHO 6)",
                             'k': _ft['properties']['busca'] + ' fluvial', 'b': [[_bx[1], _bx[0]], [_bx[3], _bx[2]]]})
logger.info(f"Barra de pesquisa: {len(INDICE_BUSCA)} itens no índice ({len(BUSCA_PONTOS)} pontos, {len(_por_mun)} municípios).")

# =========================================================================================
# 5. UI ESTÁTICA, CO-BRANDING INSTITUCIONAL E ACABAMENTO DE ALTO PADRÃO
# =========================================================================================
# Fórmulas estruturais dos canabinoides (botão do dashboard); coordenadas do PubChem
with open('moleculas.html', encoding='utf-8') as _f:
    FORMULAS = _f.read()
# Números do cabeçalho e data da atualização (legenda)
_fmt = lambda n: f"{n:,}".replace(',', '.')
_anos_pts = sorted({_b['o'] // 10000 for _b in BUSCA_PONTOS if _b['o']})
PERIODO = f"{_anos_pts[0]}–{_anos_pts[-1]}" if _anos_pts else ''
N_PONTOS = len(BUSCA_PONTOS)
N_MUNICIPIOS = len({_b['mun'] for _b in BUSCA_PONTOS if _b['mun'].rsplit(' - ', 1)[0].lower() in NOMES_IBGE})
ATUALIZADO = pd.Timestamp.today().strftime('%d/%m/%Y')
logger.info(f"Cabeçalho: {N_PONTOS} intervenções, {N_MUNICIPIOS} municípios, {PERIODO}; atualizado em {ATUALIZADO}.")
elementos_interface = f"""
    <header class="marca" id="marca">
        <img src="nevidh_logo.png" alt="NEVIDH" class="logo-nevidh">
        <div class="marca-texto">
            <a href="https://www2.ufjf.br/nevidh/?p=1290" target="_blank" rel="noopener noreferrer"
               class="titulo-link" title="Abrir a página do Observatório dos Plantios Ilícitos no Brasil (NEVIDH/UFJF)">
               <img src="brasil_flag.png" alt="" class="logo-brasil">
               <span>Atlas da Erradicação da Cannabis no Brasil</span>
               <span class="titulo-seta" aria-hidden="true">↗</span>
            </a>
            <div class="marca-sub"><b>{_fmt(N_PONTOS)}</b> intervenções<span class="sep">·</span><b>{_fmt(N_MUNICIPIOS)}</b> municípios<span class="sep">·</span>{PERIODO}</div>
        </div>
        <span class="marca-div" aria-hidden="true"></span>
        <button class="botao-tema" id="botaoTema" type="button"><svg class="ico-sol" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.6M12 18.9v2.6M2.5 12h2.6M18.9 12h2.6M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8"/></svg><svg class="ico-lua" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.2 8.2 0 1 0 10.2 10.2z"/></svg></button>
    </header>

    <div class="rosa-ventos" id="rosaVentos" role="button" tabindex="0" title="Clique para reenquadrar o Brasil" aria-label="Reenquadrar o Brasil">
        <svg viewBox="0 0 120 120" width="56" height="56" aria-hidden="true">
            <circle cx="60" cy="60" r="47" fill="none" stroke="var(--texto-3)" stroke-width="0.8"/>
            <g id="rosaTicks" stroke="var(--texto-3)"></g>
            <polygon points="60,18 66,58 60,62 54,58" fill="var(--realce)"/>
            <polygon points="60,102 66,62 60,58 54,62" fill="var(--texto-2)"/>
            <polygon points="18,60 58,54 62,60 58,66" fill="var(--inativo)"/>
            <polygon points="102,60 62,54 58,60 62,66" fill="var(--inativo)"/>
            <circle cx="60" cy="60" r="4" fill="var(--painel-liso)" stroke="var(--texto)" stroke-width="1.4"/>
            <g text-anchor="middle" font-size="11" font-weight="600" fill="var(--texto-2)">
              <text x="60" y="11" fill="var(--texto)">N</text><text x="60" y="118">S</text><text x="114" y="64">L</text><text x="6" y="64">O</text>
            </g>
        </svg>
    </div>

    <details class="painel-info" id="painelInfo" open>
        <summary><svg class="ico-leg" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6.5h2.5M4 12h2.5M4 17.5h2.5M10 6.5h10M10 12h10M10 17.5h10"/></svg>Legenda e créditos</summary>
        <div class="painel-corpo">
            <div class="leg-titulo">Intervenções por modalidade de cultivo</div>
            <div id="filtroModalidade">{FILTRO_MODALIDADE}</div>
            <p class="leg-dica">Desmarque uma modalidade para ocultá-la no mapa.</p>
            <div class="leg-titulo">Áreas e rios</div>
            <div class="leg"><span><i class="q q-area"></i></span><span>Área de concentração histórica</span></div>
            <div class="leg"><span><i class="q q-ti"></i></span><span>Terra indígena citada (FUNAI)</span></div>
            <div class="leg"><span><i class="q q-rio"></i></span><span>Rio citado nas matérias (ANA)</span></div>
            <div class="creditos">
                <b>Coordenação:</b> Prof. Dr. Paulo Fraga<br>
                <b>Desenvolvimento:</b> Prof. Me. Alessandro Carneiro<br>
                <b>Dados:</b> Prof. Me. Alessandro Carneiro e Maria Alice Vallo<br>
                <b>Parceiro:</b> Canabis Monitor<br>
                NEVIDH - UFJF 2026
            </div>
            <div class="atualizado">Dados atualizados em {ATUALIZADO}</div>
        </div>
    </details>

    <svg width="0" height="0" style="position: absolute" aria-hidden="true">
          <defs>
            <linearGradient id="pfGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#7fd48f"/><stop offset="60%" stop-color="#3f9a58"/><stop offset="100%" stop-color="#23693a"/>
            </linearGradient>
            <!-- folíolo serrilhado: base em (0,0), ponta em (0,-55) -->
            <path id="pfBlade" d="M0,0 L3.3,-6.6 6.0,-11.1 4.2,-10.7 6.7,-15.2 4.6,-14.7 6.9,-19.2 4.8,-18.8 6.8,-23.3 4.7,-22.8 6.4,-27.3 4.3,-26.8 5.7,-31.4 3.9,-30.9 4.9,-35.4 3.2,-35.0 3.9,-39.5 2.5,-39.0 2.9,-43.5 1.8,-43.0 1.8,-47.6 1.0,-47.1 0.9,-51.6 L0,-55 L-0.9,-51.6 -1.0,-47.1 -1.8,-47.6 -1.8,-43.0 -2.9,-43.5 -2.5,-39.0 -3.9,-39.5 -3.2,-35.0 -4.9,-35.4 -3.9,-30.9 -5.7,-31.4 -4.3,-26.8 -6.4,-27.3 -4.7,-22.8 -6.8,-23.3 -4.8,-18.8 -6.9,-19.2 -4.6,-14.7 -6.7,-15.2 -4.2,-10.7 -6.0,-11.1 -3.3,-6.6 Z"/>
            <!-- folha completa de 7 folíolos -->
            <g id="pfFolha" fill="url(#pfGrad)" stroke="#0c2415" stroke-width="0.9">
              <use href="#pfBlade" transform="rotate(-112) scale(0.34)"/>
              <use href="#pfBlade" transform="rotate(112) scale(0.34)"/>
              <use href="#pfBlade" transform="rotate(-74) scale(0.64)"/>
              <use href="#pfBlade" transform="rotate(74) scale(0.64)"/>
              <use href="#pfBlade" transform="rotate(-36) scale(0.88)"/>
              <use href="#pfBlade" transform="rotate(36) scale(0.88)"/>
              <use href="#pfBlade" transform="rotate(0) scale(1)"/>
            </g>
          </defs>
    </svg>
    {FORMULAS}
    <a class="mol-btn" id="dashBtn" href="dashboard.html" target="_blank" rel="noopener noreferrer"
       title="Abrir o dashboard estatístico do Atlas (descritiva e inferencial por UF)" aria-label="Dashboard estatístico">
        <span class="mol"><svg aria-hidden="true"><use href="#molTHC"/></svg>THC</span>
        <span class="mol"><svg aria-hidden="true"><use href="#molCBD"/></svg>CBD</span>
    </a>
"""
mapa.get_root().html.add_child(folium.Element(elementos_interface))

# Barra de pesquisa (HTML/CSS/JS em busca_mapa.html; o índice é gerado acima)
if os.path.exists('busca_mapa.html'):
    with open('busca_mapa.html', encoding='utf-8') as _f:
        _busca = _f.read()
    _busca = (_busca.replace('__INDICE__', json.dumps(INDICE_BUSCA, ensure_ascii=False).replace('</', '<\\/'))
                    .replace('__MAPA__', mapa.get_name()).replace('__CLUSTER__', marker_cluster.get_name()))
    mapa.get_root().html.add_child(folium.Element(_busca))

nome_mapa = mapa.get_name()
trava_centro_js = f"""
<script>
    document.addEventListener("DOMContentLoaded", function() {{
        var map_instance = {nome_mapa};
        if (map_instance.zoomControl) map_instance.zoomControl.setPosition('topright');
        // Vista geral: o maior zoom em que o Brasil inteiro cabe na tela, recalculado se a janela mudar
        var BRASIL = L.latLngBounds(L.latLng(-33.8, -74.0), L.latLng(5.3, -34.7));
        map_instance.options.worldCopyJump = false;
        var zoomGeral = 4;
        function vistaGeral() {{
            var z = map_instance.getZoom(), eraGeral = z <= zoomGeral + 0.01;
            var largo = window.innerWidth > 900;
            zoomGeral = Math.max(3, map_instance.getBoundsZoom(BRASIL, false, L.point(largo ? 160 : 16, largo ? 80 : 160)));
            // O mínimo só sobe depois de reenquadrar: se subisse antes, o Leaflet (ao manter o mapa dentro dos limites)
            // agendaria um zoom animado até o novo mínimo, que chega um quadro depois e desfaz a proteção da vista geral.
            map_instance.options.minZoom = Math.min(map_instance.options.minZoom, zoomGeral);
            if (eraGeral || z < zoomGeral) reenquadrar();
            map_instance.options.minZoom = zoomGeral;
        }}
        function reenquadrar() {{
            var a = map_instance.project(BRASIL.getSouthWest(), zoomGeral), b = map_instance.project(BRASIL.getNorthEast(), zoomGeral);
            map_instance.setView(map_instance.unproject(a.add(b).divideBy(2), zoomGeral), zoomGeral, {{animate: false}});
        }}
        function gerenciar_trava_centro() {{
            if (map_instance.getZoom() <= zoomGeral + 0.01) {{
                map_instance.dragging.disable();
                reenquadrar();
            }} else {{
                map_instance.dragging.enable();
            }}
        }}
        vistaGeral(); reenquadrar();
        // Limites de arrasto: o Brasil com folga de 15% de cada lado, medida em pixels da projeção do mapa, depois do primeiro
        // enquadramento. Folga medida em graus puxaria o centro para o sul (a projeção estica as latitudes altas), e o Leaflet
        // passaria a disputar o enquadramento com a vista geral, deixando o país fora do centro.
        (function() {{
            var pNE = map_instance.project(BRASIL.getNorthEast(), 0), pSW = map_instance.project(BRASIL.getSouthWest(), 0);
            var fx = (pNE.x - pSW.x) * 0.15, fy = (pSW.y - pNE.y) * 0.15;
            map_instance.setMaxBounds(L.latLngBounds(map_instance.unproject(L.point(pSW.x - fx, pSW.y + fy), 0),
                                                     map_instance.unproject(L.point(pNE.x + fx, pNE.y - fy), 0)));
        }})();
        // Na vista geral nenhum painel pode cobrir o Brasil: se cobrir, a marca perde a linha de números e a legenda recolhe
        var CONTORNO = {json.dumps(CONTORNO_BR, separators=(',', ':'))};
        function cobreBrasil(el) {{
            if (!el || !CONTORNO.length) return false;
            var r = el.getBoundingClientRect(), c = map_instance.getContainer().getBoundingClientRect(), f = 6;
            if (!r.width || !r.height) return false;
            var dentro = false, cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2, ant = null;
            for (var i = 0; i < CONTORNO.length; i++) {{
                var p = map_instance.latLngToContainerPoint(CONTORNO[i]), x = p.x + c.left, y = p.y + c.top;
                if (x >= r.left - f && x <= r.right + f && y >= r.top - f && y <= r.bottom + f) return true;
                if (ant && ((ant.y > cy) !== (y > cy)) && (cx < (x - ant.x) * (cy - ant.y) / (y - ant.y) + ant.x)) dentro = !dentro;
                ant = {{ x: x, y: y }};
            }}
            return dentro;
        }}
        // Se ainda houver painel sobre o país (tela estreita ou baixa), a vista geral recua 1/4 de zoom, até três vezes
        var PAINEIS = ['#marca', '#buscaAtlas .busca-caixa', '#rosaVentos', '.leaflet-control-zoom', '#dashBtn', '.leaflet-control-layers', '#painelInfo', '.leaflet-control-scale', '.leaflet-control-attribution'];
        function algumPainelSobre() {{ return PAINEIS.some(function(s) {{ return cobreBrasil(document.querySelector(s)); }}); }}
        function protegerVistaGeral() {{
            if (map_instance._animatingZoom || map_instance.getZoom() > zoomGeral + 0.01) return;
            var marca = document.getElementById('marca'), leg = document.getElementById('painelInfo');
            if (leg && leg.open && cobreBrasil(leg)) leg.open = false;
            marca.classList.remove('compacta');
            if (cobreBrasil(marca)) marca.classList.add('compacta');
            for (var k = 0; k < 3 && algumPainelSobre(); k++) {{
                zoomGeral -= 0.25; map_instance.options.minZoom = zoomGeral; reenquadrar();
            }}
            if (marca.classList.contains('compacta')) {{ marca.classList.remove('compacta'); if (cobreBrasil(marca)) marca.classList.add('compacta'); }}
            if (window.posicionarFormulas) window.posicionarFormulas();
        }}
        function mostrarBase() {{ map_instance.getContainer().classList.toggle('com-base', Math.round(map_instance.getZoom()) >= 6); }}
        map_instance.on('zoomend', mostrarBase); mostrarBase();
        // Mapa aproximado: o botão das moléculas some e a legenda recolhe; na vista geral, tudo volta como estava.
        // Só age na passagem de uma vista para a outra: legenda aberta à mão com o mapa aproximado continua aberta.
        var aproximado = false, legendaAberta = false;
        function limparTela() {{
            var agora = map_instance.getZoom() > zoomGeral + 0.01, leg = document.getElementById('painelInfo');
            if (agora === aproximado) return;
            aproximado = agora;
            document.documentElement.classList.toggle('mapa-aproximado', agora);
            if (agora) {{ legendaAberta = leg.open; leg.open = false; }} else if (legendaAberta) leg.open = true;
        }}
        map_instance.on('zoomend', limparTela);
        map_instance.on('zoomend', gerenciar_trava_centro);
        map_instance.on('resize', vistaGeral);
        gerenciar_trava_centro();
        if (window.innerWidth <= 900) document.getElementById('painelInfo').removeAttribute('open');
        protegerVistaGeral();
        map_instance.on('resize', protegerVistaGeral);
        // A fonte do site (Inter) chega pela rede e alarga a marca: quando ela termina de carregar, a vista geral é conferida de novo.
        // fonts.ready sozinho não basta: pode resolver antes de a Inter começar a baixar.
        function refazerVistaGeral() {{
            if (map_instance._animatingZoom || map_instance.getZoom() > zoomGeral + 0.01) return;
            vistaGeral(); protegerVistaGeral();
        }}
        if (document.fonts) {{
            document.fonts.ready.then(refazerVistaGeral);
            if (document.fonts.load) Promise.all(['400 13px Inter', '600 13px Inter', '700 13px Inter'].map(function(f) {{ return document.fonts.load(f); }}))
                .then(refazerVistaGeral, function() {{}});
            if (document.fonts.addEventListener) document.fonts.addEventListener('loadingdone', refazerVistaGeral);
        }}

        // --- Popup: não fica sob o título nem cortado pela borda da tela ---
        function folga() {{
            var largo = window.innerWidth > 900;
            return {{ cima: L.point(largo ? 24 : 10, largo ? 84 : 116),
                      baixo: L.point(largo ? 84 : 56, largo ? 80 : 60) }};
        }}
        if (window.L && L.Popup && L.Popup.mergeOptions) {{
            L.Popup.mergeOptions({{ autoPan: true, keepInView: true,
                autoPanPaddingTopLeft: folga().cima, autoPanPaddingBottomRight: folga().baixo }});
        }}
        map_instance.on('popupopen', function(e) {{
            var pop = e.popup, f = folga();
            pop.options.autoPan = true;
            pop.options.keepInView = true;
            pop.options.autoPanPaddingTopLeft = f.cima;
            pop.options.autoPanPaddingBottomRight = f.baixo;
            pop.options.maxHeight = Math.max(200, map_instance.getSize().y - (f.cima.y + f.baixo.y + 40));
            pop.update();
        }});

        // --- Rosa dos ventos: graduação, arrasto e reenquadramento ---
        var ticks = document.getElementById('rosaTicks');
        if (ticks) {{
            for (var g = 0; g < 360; g += 15) {{
                var maior = (g % 45 === 0), r1 = maior ? 40 : 44, rad = (g - 90) * Math.PI / 180;
                var l = document.createElementNS('http://www.w3.org/2000/svg', 'line');
                l.setAttribute('x1', 60 + r1 * Math.cos(rad)); l.setAttribute('y1', 60 + r1 * Math.sin(rad));
                l.setAttribute('x2', 60 + 47 * Math.cos(rad)); l.setAttribute('y2', 60 + 47 * Math.sin(rad));
                l.setAttribute('stroke-width', maior ? 1.4 : 0.6); ticks.appendChild(l);
            }}
        }}
        var rosa = document.getElementById('rosaVentos');
        if (rosa) {{
            rosa.addEventListener('click', function() {{ reenquadrar(); }});
            rosa.addEventListener('keydown', function(ev) {{ if (ev.key === 'Enter' || ev.key === ' ') {{ ev.preventDefault(); reenquadrar(); }} }});
        }}
    }});
</script>
"""
mapa.get_root().html.add_child(folium.Element(trava_centro_js))

folium.LayerControl(position='bottomleft', collapsed=True).add_to(mapa)

# Título da aba, descrição, ícone e idioma da página: o modelo de página do folium não traz nenhum dos quatro.
# O ícone é a folha do cabeçalho do dashboard, embutida como SVG (não depende de arquivo à parte).
ICONE_ABA = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='-38 -57 76 76'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0%25' stop-color='%237fd48f'/%3E%3Cstop offset='60%25' stop-color='%233f9a58'/%3E%3Cstop offset='100%25' stop-color='%2323693a'/%3E%3C/linearGradient%3E%3Cpath id='b' d='M0,0 L3.3,-6.6 6.0,-11.1 4.2,-10.7 6.7,-15.2 4.6,-14.7 6.9,-19.2 4.8,-18.8 6.8,-23.3 4.7,-22.8 6.4,-27.3 4.3,-26.8 5.7,-31.4 3.9,-30.9 4.9,-35.4 3.2,-35.0 3.9,-39.5 2.5,-39.0 2.9,-43.5 1.8,-43.0 1.8,-47.6 1.0,-47.1 0.9,-51.6 L0,-55 L-0.9,-51.6 -1.0,-47.1 -1.8,-47.6 -1.8,-43.0 -2.9,-43.5 -2.5,-39.0 -3.9,-39.5 -3.2,-35.0 -4.9,-35.4 -3.9,-30.9 -5.7,-31.4 -4.3,-26.8 -6.4,-27.3 -4.7,-22.8 -6.8,-23.3 -4.8,-18.8 -6.9,-19.2 -4.6,-14.7 -6.7,-15.2 -4.2,-10.7 -6.0,-11.1 -3.3,-6.6 Z'/%3E%3C/defs%3E%3Cline x1='0' y1='0' x2='1' y2='18' stroke='%234f9d5f' stroke-width='3' stroke-linecap='round'/%3E%3Cg fill='url(%23g)' stroke='%230c2415' stroke-width='1.2'%3E%3Cuse href='%23b' transform='rotate(-112) scale(0.34)'/%3E%3Cuse href='%23b' transform='rotate(112) scale(0.34)'/%3E%3Cuse href='%23b' transform='rotate(-74) scale(0.64)'/%3E%3Cuse href='%23b' transform='rotate(74) scale(0.64)'/%3E%3Cuse href='%23b' transform='rotate(-36) scale(0.88)'/%3E%3Cuse href='%23b' transform='rotate(36) scale(0.88)'/%3E%3Cuse href='%23b' transform='rotate(0) scale(1)'/%3E%3C/g%3E%3C/svg%3E"
mapa.get_root().title = 'Atlas da Erradicação da Cannabis no Brasil · Observatório dos Plantios Ilícitos'
mapa.get_root().header.add_child(folium.Element(
    '<meta name="description" content="Atlas do Observatório dos Plantios Ilícitos (NEVIDH/UFJF): intervenções de '
    'erradicação de plantios de cannabis noticiadas no Brasil, com terras indígenas, alertas fluviais e modalidade de cultivo.">'
    f'<link rel="icon" type="image/svg+xml" href="{ICONE_ABA}">'))
mapa.save('index.html')
with open('index.html', 'rb') as f:
    _pagina = f.read()
with open('index.html', 'wb') as f:
    f.write(_pagina.replace(b'<html>', b'<html lang="pt-BR">', 1))
logger.info("Isolamento geométrico total estabelecido. Arquivo gerado: index.html")