#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
=========================================================================================
OBSERVATÓRIO DOS PLANTIOS ILÍCITOS NO BRASIL
Pesquisador: Me. Alessandro Carneiro | NEVIDH - UFJF 2026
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
COR_OCEANO = '#e3eaef'
mapa = folium.Map(
    location=[-14.235, -51.925], zoom_start=4, min_zoom=4, control_scale=True, tiles='OpenStreetMap'
)
MousePosition(
    position='bottomleft',
    separator='  |  Long: ',
    empty_string='Fora do Perímetro',
    lng_first=False,
    num_digits=6,
    prefix='Lat: '
).add_to(mapa)
mapa.get_root().html.add_child(folium.Element("<style>.leaflet-marker-pane { z-index: 600 !important; } .leaflet-tooltip-pane { z-index: 650 !important; } .leaflet-popup-pane { z-index: 700 !important; }</style>"))

logger.info("A aplicar blecaute geométrico global...")
try:
    url_br_hr = "https://raw.githubusercontent.com/codeforamerica/click_that_hood/master/public/data/brazil-states.geojson"
    br_geojson = requests.get(url_br_hr, timeout=20).json()
    poligonos_estados = [shape(feature['geometry']) for feature in br_geojson['features']]
    brasil_exato = unary_union(poligonos_estados).buffer(0.04)
    mascara_global = box(-180, -90, 180, 90).difference(brasil_exato)
    
    folium.GeoJson(
        mapping(mascara_global),
        style_function=lambda x: {'fillColor': COR_OCEANO, 'color': COR_OCEANO, 'weight': 1.5, 'fillOpacity': 1.0},
        control=False
    ).add_to(mapa)
except Exception as e:
    logger.error(f"Erro ao isolar o Brasil: {e}")

folium.Polygon(
    locations=[[-8.1, -40.2], [-7.5, -39.0], [-8.0, -37.8], [-9.2, -38.0], [-9.8, -39.5], [-9.2, -40.8]],
    color="#d35400", weight=2, fill=True, fill_color="#f39c12", fill_opacity=0.3,
    tooltip=folium.Tooltip("<div style='font-family: Arial; font-size: 11px;'><b>Área de Concentração Histórica</b></div>", sticky=False, direction='auto'),
    control=False
).add_to(mapa)

# Rio São Francisco: traçado oficial da ANA (BHO 2017 50k, curso d'água 76), só como contexto geográfico
if os.path.exists('rio_sao_francisco.geojson'):
    with open('rio_sao_francisco.geojson', encoding='utf-8') as _f:
        _rio = json.load(_f)
    _camada_rio = folium.FeatureGroup(name='Rios citados nas matérias (ANA)', show=True).add_to(mapa)
    folium.GeoJson(
        _rio,
        style_function=lambda x: {'color': '#1f6fb2', 'weight': 3, 'opacity': 0.7, 'className': 'camada-rio'},
        tooltip=folium.Tooltip("<div style='font-family: Arial; font-size: 11px;'><b>Rio São Francisco</b><br>Traçado: ANA, Base Hidrográfica Ottocodificada 2017</div>", sticky=True)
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
                style_function=lambda x: {'color': '#1f6fb2', 'weight': 3, 'opacity': 0.7, 'className': 'camada-rio'},
                tooltip=folium.Tooltip(f"<div style='font-family: Arial; font-size: 11px;'><b>{_pr['nome']}</b><br>Citado em: {_pr['local_citado']}<br>Traçado: ANA, Base Hidrográfica Ottocodificada (BHO 6)</div>", sticky=True)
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
            style_function=lambda x: {'color': '#8b0000', 'weight': 2, 'fillColor': '#ff4500', 'fillOpacity': 0.15, 'className': 'camada-ti'},
            tooltip=folium.Tooltip(f"<div style='font-family: Arial; font-size: 11px; background: #fff3cd; color: #856404; padding: 8px; border-left: 4px solid #8b0000; display: flex; align-items: center;'><img src='logo_funai.png' style='width: 35px; height: 35px; margin-right: 10px; border-radius: 3px;'><div><b>TERRA INDÍGENA {_pr['terra_indigena'].upper()}</b><br>{_pr['etnia']} · {_pr['fase']} (FUNAI)<br><i>{_pr['municipios']} / {_pr['uf']}</i></div></div>", sticky=False, direction='auto')
        ).add_to(_camada_ti)

# =========================================================================================
# 4. RENDERIZAÇÃO DOS DADOS E GATILHOS DE ALERTA
# =========================================================================================
ICON_LEAF = "https://img.icons8.com/color/48/marijuana-leaf.png" 
codigo_cluster_js = f"function(c) {{ return L.divIcon({{ html: '<div style=\"background-image: url({ICON_LEAF}); background-size: cover; width: 50px; height: 50px; display: flex; align-items: center; justify-content: center; font-family: Arial; font-weight: 900; color: #000; font-size: 13px; filter: drop-shadow(0px 4px 4px rgba(0,0,0,0.4));\">' + c.getChildCount() + '</div>', className: 'custom-cluster-leaf', iconSize: L.point(50, 50) }}); }}"
marker_cluster = MarkerCluster(name='Erradicações', showCoverageOnHover=False, icon_create_function=codigo_cluster_js).add_to(mapa)
BUSCA_PONTOS = []  # índice da barra de pesquisa (um item por ponto do mapa)
# Célula vazia recebe o texto padrão. Não usar .replace('nan', ...): quebra palavras como "financiamento".
def _campo(linha, coluna, padrao):
    v = linha.get(coluna)
    return padrao if pd.isna(v) or str(v).strip().lower() in ('', 'nan') else str(v)
for index, row in df_mapa.iterrows():
    local_base = str(row.get('municipio_lista', 'Desconhecido')).title()
    local_exato = f"{local_base} - {str(row.get('sigla_uf', '??'))}" 
    data_bruta = str(row.get('data', 'Sem data')).strip()
    data_op = f"{data_bruta.split('/')[1]}/{data_bruta.split('/')[0]}/{data_bruta.split('/')[2]}" if '/' in data_bruta and len(data_bruta.split('/')) == 3 and data_bruta.split('/')[0].isdigit() and int(data_bruta.split('/')[0]) <= 12 else data_bruta
    eh_complementar = pd.notna(row.get('origem_coleta'))
    if eh_complementar: data_op = data_bruta  # complementares já estão em dia/mês/ano
    bairro = row.get('bairro')
    if pd.notna(bairro) and str(bairro).strip(): local_exato = f"{str(bairro).strip()}, {local_exato}"
    tipo_cultivo = str(row.get('tipo_cultivo', '')) if pd.notna(row.get('tipo_cultivo')) else ''
    alerta_extra = ""
    if 'autorização judicial' in tipo_cultivo:
        alerta_extra += "<div style='background: #e8f5e9; color: #1b5e20; padding: 10px; margin-bottom: 12px; border-left: 5px solid #2e7d32; font-family: Arial; font-size: 11px;'><b style='font-size: 12px;'>⚖️ CULTIVO COM AUTORIZAÇÃO JUDICIAL</b><br>Caso de fronteira entre o plantio lícito e a ação repressiva. Não entra na contagem de erradicação.</div>"
    if eh_complementar:
        _coleta = 'inserção manual do pesquisador' if str(row.get('origem_coleta')).startswith('Inserção manual') else 'busca complementar dirigida'
        _prec = str(row.get('precisao_local')).strip() if pd.notna(row.get('precisao_local')) and str(row.get('precisao_local')).strip() else ('bairro' if pd.notna(row.get('lat_bairro')) else 'município')
        alerta_extra += f"<div style='color: #555; font-family: Arial; font-size: 10px; margin-bottom: 8px;'>{('<b>Tipo:</b> ' + tipo_cultivo + ' · ') if tipo_cultivo.strip() else ''}<b>Precisão:</b> {_prec} · <b>Coleta:</b> {_coleta}</div>"

    if pd.notna(row.get('local_preciso')) and row.get('local_preciso'):
        alerta_extra += f"<div style='color: #000; font-family: Arial; font-size: 10px; margin-bottom: 8px;'>📌 <b>Posição do ponto:</b> {row['local_preciso']}</div>"
    instituicao = _campo(row, 'Instituição que efetuou a apreensao', 'Não informada')
    qtd = _campo(row, 'Quantidade de pés encontrados', 'Não especificado')
    prensado = _campo(row, 'quantidade prensada (embalada)', 'Não informada')
    armas = _campo(row, 'armas apreendidas', 'Não informada')
    titulo = _campo(row, 'Titulo da reportagem', 'Sem título')
    resumo = _campo(row, 'resumo', 'Resumo indisponível.')
    link = _campo(row, 'Link de acesso', '#')
    num_cidades = row.get('num_cidades_operacao', 1)

    alerta_simultaneidade = f"<div style='background: #fdf5e6; color: #856404; padding: 10px; margin-bottom: 12px; border-left: 5px solid #d35400; font-family: Arial; font-size: 11px;'><b style='font-size: 12px;'>⚠️ ABRANGÊNCIA COMPARTILHADA</b><br>Operação abrangeu {num_cidades} municípios:<br><i>{str(row.get('municipios_envolvidos', ''))}</i></div>" if num_cidades > 1 else ""
    
    # ---------------------------------------------------------------------------------
    # MOTOR DE VARREDURA PROFUNDA PARA ALERTA DE JURISDIÇÃO INDÍGENA
    # ---------------------------------------------------------------------------------
    _ti = ALERTAS_TI.get(_norm_link(pd.Series([row.get('Link de acesso', '')])).iloc[0] + '|' + str(row.get('municipio_match', '')).strip().lower())
    if _ti:
        _obs_ti = f"<br><i style='font-size: 10px;'>{_ti['observacao']}</i>" if _ti.get('observacao') else ""
        alerta_indigena = f"<div style='background: #ffe6e6; color: #721c24; padding: 10px; margin-bottom: 12px; border-left: 5px solid #8b0000; font-family: Arial; font-size: 11px; display: flex; align-items: center;'><img src='logo_funai.png' style='width: 45px; height: 45px; margin-right: 12px; background: white; padding: 2px; border-radius: 50%; border: 1px solid #8b0000;'><div><b style='font-size: 12px;'>ALERTA DE JURISDIÇÃO: TERRITÓRIO ORIGINÁRIO</b><br>Operação estatal em Terra Indígena demarcada ou área de amortecimento. A assimetria institucional é crítica.<br><b>TI:</b> {_ti['terras_indigenas']} ({_ti['fase_funai']}, FUNAI){_obs_ti}</div></div>"
    else:
        alerta_indigena = ""
    # ---------------------------------------------------------------------------------

    _chave_ponto = _norm_link(pd.Series([row.get('Link de acesso', '')])).iloc[0] + '|' + str(row.get('municipio_match', '')).strip().lower()
    _fl = ALERTAS_FLUVIAIS.get(_chave_ponto)
    if _fl and _fl['tipo'] == 'fluvial':
        _obs_fl = f"<br><i style='font-size: 10px;'>{_fl['observacao']}</i>" if _fl.get('observacao') else ""
        alerta_fluvial = f"<div style='background: #e6f2ff; color: #004085; padding: 10px; margin-bottom: 12px; border-left: 5px solid #0056b3; font-family: Arial; font-size: 11px; display: flex; align-items: center;'><div style='font-size: 24px; margin-right: 12px;'>🚤</div><div><b style='font-size: 12px;'>ALERTA TÁTICO: OPERAÇÃO FLUVIAL</b><br>Intervenção em calha fluvial ou arquipélago. O isolamento geográfico potencializa a assimetria da força.{_obs_fl}</div></div>"
        tag_fluvial = "<span style='color: #0056b3; font-weight: bold;'>🌊 Zona de Intervenção Fluvial</span><br>"
    elif _fl and _fl['tipo'] == 'embarcacao':
        _obs_fl = f"<br><i style='font-size: 10px;'>{_fl['observacao']}</i>" if _fl.get('observacao') else ""
        alerta_fluvial = f"<div style='background: #eef3f7; color: #2c3e50; padding: 10px; margin-bottom: 12px; border-left: 5px solid #34495e; font-family: Arial; font-size: 11px; display: flex; align-items: center;'><div style='font-size: 24px; margin-right: 12px;'>⛴️</div><div><b style='font-size: 12px;'>APREENSÃO EM EMBARCAÇÃO</b><br>Droga em trânsito por via fluvial (barco, balsa). Não se trata de plantio.{_obs_fl}</div></div>"
        tag_fluvial = "<span style='color: #34495e; font-weight: bold;'>⛴️ Apreensão em embarcação</span><br>"
    else:
        alerta_fluvial, tag_fluvial = "", ""

    html_tooltip = f"<div style='font-family: Arial; font-size: 12px; padding: 6px; min-width: 300px; max-width: 450px; white-space: normal; line-height: 1.4; white-space: normal !important; overflow-wrap: break-word; word-break: normal;'><b style='color: #1a1a1a; font-size: 13px; text-transform: uppercase;'>📍 {local_exato}</b><hr style='margin:4px 0;'><span style='color: #555;'>Data: {data_op}</span><br>{tag_fluvial}<span style='color: #1a1a1a;'><b>🌿 Erradicação Reportada:</b> {qtd}</span><br></div>"
    
    html_popup = f"<div style='font-family: Arial; width: 100%; max-width: 300px; font-size: 12px; line-height: 1.6; color: #333; overflow-wrap: break-word;'><h4 style='color: #1a1a1a; margin-bottom: 8px; font-size: 13px; text-transform: uppercase; font-weight: 900;'>{titulo}</h4>{alerta_extra}{alerta_simultaneidade}{alerta_indigena}{alerta_fluvial}<div style='border-top: 2px solid #1a1a1a; border-bottom: 1px solid #ddd; padding: 10px 0; margin-bottom: 10px; font-size: 12px;'><div style='margin-bottom: 4px;'>📍 <b>Local:</b> {local_exato}</div><div style='margin-bottom: 4px;'>📅 <b>Data:</b> {data_op}</div><div style='margin-bottom: 4px;'>🚓 <b>Agência:</b> {instituicao}</div><div style='margin-bottom: 4px;'>🌿 <b>Pés Erradicados:</b> {qtd}</div><div style='margin-bottom: 4px;'>📦 <b>Maconha Prensada:</b> {prensado}</div><div style='margin-bottom: 4px;'><img src='pistola.png' style='width: 16px; height: auto; vertical-align: middle; margin-right: 4px; padding-bottom: 2px;'> <b>Armamento:</b> {armas}</div></div><div style='background: #f8f9fa; padding: 12px; margin: 10px 0; border-left: 4px solid #27ae60; max-height: 140px; overflow-y: auto; text-align: justify; font-size: 11px;'>{resumo}</div><a href='{link}' target='_blank' style='display: block; text-align: center; background: #1a1a1a; color: white; padding: 10px; text-decoration: none; font-weight: bold; border-radius: 4px; border: 1px solid #000;'>🔗 ACESSAR FONTE DOCUMENTAL</a></div>"

    _mk = folium.Marker(
        location=[row['latitude'], row['longitude']], 
        icon=folium.CustomIcon(ICON_LEAF, icon_size=(35, 35)), 
        tooltip=folium.Tooltip(html_tooltip, sticky=False, direction='auto'), 
        popup=folium.Popup(html_popup, max_width=350)
    ).add_to(marker_cluster)
    _m_data = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', data_op)
    _extra = []
    if _ti: _extra.append('terra indigena territorio originario ' + _ti['terras_indigenas'])
    if _fl: _extra.append('fluvial ilha rio' if _fl['tipo'] == 'fluvial' else 'embarcacao barco balsa apreensao')
    BUSCA_PONTOS.append({
        'tp': 'pt', 'm': _mk.get_name(),
        'l': f"{local_exato} · {data_op}",
        's': titulo[:140],
        'k': ' '.join([NOME_UF.get(str(row.get('sigla_uf', '')), ''), instituicao, qtd,
                       _campo(row, 'localidade onde foi encontrado o plantio', ''), resumo[:500]] + _extra),
        'o': int(_m_data.group(3) + _m_data.group(2).zfill(2) + _m_data.group(1).zfill(2)) if _m_data else 0,
        'mun': f"{str(row.get('municipio_match', '')).title()} - {str(row.get('sigla_uf', ''))}",
        'lat': float(row['latitude']), 'lon': float(row['longitude']),
    })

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
    INDICE_BUSCA.append({k: _b[k] for k in ('tp', 'm', 'l', 's', 'k', 'o')})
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
elementos_interface = f"""
    <style>
        .map-title:hover {{ box-shadow: 0 6px 20px rgba(0,0,0,0.35); }}
        .titulo-link {{ color: #1a1a1a; text-decoration: none; display: inline-flex; align-items: center;
            gap: 7px; border-bottom: 1px solid transparent; transition: border-color .2s, color .2s; }}
        .titulo-link:hover {{ color: #1b5e20; border-bottom-color: #1b5e20; }}
        .titulo-seta {{ font-size: 11px; opacity: .55; }}
        .titulo-link:hover .titulo-seta {{ opacity: 1; }}
        .rosa-ventos {{ user-select: none; }}
        .map-title {{
            position: fixed; top: 8px; left: 50%; transform: translateX(-50%); z-index: 1000;
            font-family: Arial, sans-serif; font-size: 13px; font-weight: 900; background: rgba(255, 255, 255, 0.98);
            padding: 4px 12px; border: 2px solid #1a1a1a; box-shadow: 0 4px 10px rgba(0,0,0,0.25);
            text-transform: uppercase; white-space: nowrap;
            display: flex; align-items: center; justify-content: center; gap: 10px;
            border-radius: 2px;
        }}
        .logo-nevidh {{ height: 32px; width: auto; display: block; }}
        .logo-brasil {{ height: 18px; width: auto; display: block; border: 1px solid #eaeaea; }}
        .rosa-ventos {{ 
            position: fixed; top: 20px; right: 20px; z-index: 1000; 
            background: rgba(255,255,255,0.8); border-radius: 50%; box-shadow: 0 2px 5px rgba(0,0,0,0.2); padding: 5px;
        }}
        .legend-box {{ 
            position: fixed; bottom: 165px; right: 20px; z-index: 1000; 
            background: rgba(255, 255, 255, 0.95); padding: 8px 12px; border: 2px solid #1a1a1a; 
            font-family: Arial, sans-serif; font-size: 10px; width: 230px; box-shadow: 0 4px 10px rgba(0,0,0,0.2);
            transition: opacity 0.4s ease-in-out;
        }}
        .legend-box:hover {{ opacity: 0.10; }}
        .credits-box {{ 
            position: fixed; bottom: 20px; right: 20px; z-index: 1000; 
            background: rgba(255, 255, 255, 0.95); padding: 8px 12px; border: 2px solid #1a1a1a; 
            font-family: Arial, sans-serif; font-size: 10px; width: 230px; box-shadow: 0 4px 10px rgba(0,0,0,0.2);
            line-height: 1.4; transition: opacity 0.4s ease-in-out;
        }}
        .credits-box:hover {{ opacity: 0.10; }}
        .leaf-btn {{
            position: fixed; top: 86px; left: 12px; z-index: 1000; display: flex; flex-direction: column; align-items: center;
            width: 66px; text-decoration: none; transition: transform .2s ease; transform-origin: 50% 100%;
        }}
        .leaf-btn svg {{ display: block; width: 62px; height: 82px; overflow: visible;
            filter: drop-shadow(0 1px 1px rgba(255,255,255,0.9)); transition: filter .2s ease; }}
        .leaf-btn:hover {{ transform: scale(1.07); }}
        .leaf-btn:hover svg {{ filter: drop-shadow(0 0 4px rgba(102,187,106,0.85)); }}

      /* =========================================================
           MOTOR DE RESPONSIVIDADE (MOBILE OVERRIDE V5)
           ========================================================= */
        @media screen and (max-width: 768px) {{
            .map-title {{
                width: 75vw; min-width: 0; padding: 4px; font-size: 8px;
                white-space: normal; text-align: center; gap: 4px; 
                top: 5px; left: 55%; transform: translateX(-50%);
            }}
            .logo-nevidh {{ height: 16px; }}
            .logo-brasil {{ height: 10px; }}
            
            .rosa-ventos {{ top: 40px; right: 5px; transform: scale(0.55); transform-origin: top right; }}
            
            .legend-box {{ bottom: 80px; right: 5px; width: 110px; padding: 4px; font-size: 6.5px; line-height: 1; }}
            .legend-box b {{ font-size: 7px !important; margin-bottom: 2px !important; padding-bottom: 1px !important; border-bottom: 0.5px solid #1a1a1a; }}
            .legend-box table td {{ padding: 1px 0 !important; font-size: 6.5px !important; }}
            .legend-box i {{ width: 7px !important; height: 7px !important; }}
            .legend-box img {{ width: 8px !important; height: auto !important; }}
            
            .credits-box {{ bottom: 5px; right: 5px; width: 110px; padding: 4px; font-size: 6px; line-height: 1.1; }}
            
            .leaf-btn {{ top: 62px; left: 4px; width: 44px; }}
            .leaf-btn svg {{ width: 38px; height: 50px; }}
            .leaflet-control-zoom a {{ width: 20px !important; height: 20px !important; line-height: 20px !important; font-size: 12px !important; }}
            .leaflet-control-zoom {{ margin-top: 5px !important; margin-left: 5px !important; }}
            .leaflet-control-mouseposition {{ display: none !important; }}
        }}
    </style>
    
    <div class="map-title">
        <img src="brasil_flag.png" alt="Brasil" class="logo-brasil">
        <a href="https://www2.ufjf.br/nevidh/?p=1290" target="_blank" rel="noopener noreferrer"
           class="titulo-link" title="Abrir a página do Observatório dos Plantios Ilícitos no Brasil (NEVIDH/UFJF)">
           <span style="letter-spacing: 0.5px;">ATLAS DA ERRADICAÇÃO DA CANNABIS NO BRASIL</span>
           <span class="titulo-seta" aria-hidden="true">↗</span>
        </a>
        <img src="nevidh_logo.png" alt="NEVIDH" class="logo-nevidh">
    </div>
    
    <div class="rosa-ventos" id="rosaVentos" title="Clique para reenquadrar o Brasil">
        <svg viewBox="0 0 120 120" width="62" height="62" aria-label="Rosa dos ventos">
            <defs>
                <linearGradient id="agN" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stop-color="#c0392b"/><stop offset="100%" stop-color="#7b241c"/>
                </linearGradient>
            </defs>
            <circle cx="60" cy="60" r="56" fill="#ffffff" stroke="#1a1a1a" stroke-width="1.6"/>
            <circle cx="60" cy="60" r="47" fill="none" stroke="#1a1a1a" stroke-width="0.7"/>
            <g id="rosaTicks" stroke="#1a1a1a"></g>
            <polygon points="60,16 66,58 60,62 54,58" fill="url(#agN)"/>
            <polygon points="60,104 66,62 60,58 54,62" fill="#1a1a1a"/>
            <polygon points="16,60 58,54 62,60 58,66" fill="#9a9a9a"/>
            <polygon points="104,60 62,54 58,60 62,66" fill="#d5d5d5"/>
            <circle cx="60" cy="60" r="5" fill="#fff" stroke="#1a1a1a" stroke-width="1.4"/>
            <text x="60" y="13" text-anchor="middle" font-family="Arial" font-size="12" font-weight="900" fill="#7b241c">N</text>
            <text x="60" y="117" text-anchor="middle" font-family="Arial" font-size="9" font-weight="700" fill="#1a1a1a">S</text>
            <text x="114" y="64" text-anchor="middle" font-family="Arial" font-size="9" font-weight="700" fill="#1a1a1a">L</text>
            <text x="6" y="64" text-anchor="middle" font-family="Arial" font-size="9" font-weight="700" fill="#1a1a1a">O</text>
        </svg>
    </div>

    <div class="legend-box">
        <b style="display:block; margin-bottom:4px; border-bottom:1px solid #1a1a1a; padding-bottom:2px; font-size:11px;">TIPOLOGIA TERRITORIAL</b>
        <table style="width:100%; border-collapse:collapse;">
            <tr><td style="padding:2px 0;">Área de Concentração</td><td style="text-align:right;"><i style="background:rgba(255, 165, 0, 0.5); width:12px; height:12px; display:inline-block; border:1px solid #d35400;"></i></td></tr>
            <tr><td style="padding:2px 0;">Território Indígena</td><td style="text-align:right;"><i style="background:rgba(255, 69, 0, 0.2); width:12px; height:12px; display:inline-block; border:1px solid #8b0000;"></i></td></tr>
            <tr><td style="padding:2px 0;">Intervenção Hídrica</td><td style="text-align:right; font-size:13px;">🚤</td></tr>
            <tr><td style="padding:2px 0;">Ponto de Intervenção</td><td style="text-align:right;"><img src="{ICON_LEAF}" width="14"></td></tr>
        </table>
    </div>

    <div class="credits-box">
        <b>Coordenação:</b> Prof. Dr. Paulo Fraga<br>
        <b>Desenvolvimento:</b> Me. Alessandro Carneiro<br>
        <b>Dados:</b> Me. Alessandro Carneiro e Maria Alice Vallo<br>
        <b>Parceiro:</b> Canabis Monitor<br>
        <hr style="margin:4px 0; border:0; border-top:1px solid #1a1a1a;">
        <div style="text-align:center; font-weight:900;">NEVIDH - UFJF 2026</div>
    </div>

    <a class="leaf-btn" id="leafBtn" href="dashboard.html" target="_blank" rel="noopener noreferrer"
       title="Abrir o dashboard estatístico do Atlas (descritiva e inferencial por UF)" aria-label="Dashboard estatístico">
        <svg viewBox="0 0 100 132" aria-hidden="true">
          <defs>
            <linearGradient id="pfGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#5cb85c"/><stop offset="55%" stop-color="#2e7d32"/><stop offset="100%" stop-color="#1b5e20"/>
            </linearGradient>
            <linearGradient id="pfCaule" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#4c8c2b"/><stop offset="100%" stop-color="#2f4f1a"/>
            </linearGradient>
            <!-- folíolo serrilhado: base em (0,0), ponta em (0,-55) -->
            <path id="pfBlade" d="M0,0 C-1.6,-5 -3.6,-11 -4.9,-17 L-6.6,-18.6 L-5.6,-22.6 L-7.4,-25.4 L-5.8,-29.4 L-7.2,-32.6 L-5.2,-36.2 L-6,-39.8 L-3.8,-43 L-3.8,-46.4 L-1.8,-49.6 L0,-55 L1.8,-49.6 L3.8,-46.4 L3.8,-43 L6,-39.8 L5.2,-36.2 L7.2,-32.6 L5.8,-29.4 L7.4,-25.4 L5.6,-22.6 L6.6,-18.6 L4.9,-17 C3.6,-11 1.6,-5 0,0 Z"/>
            <!-- folha completa de 7 folíolos -->
            <g id="pfFolha" fill="url(#pfGrad)" stroke="#0f3d13" stroke-width="0.9" stroke-linejoin="round">
              <use href="#pfBlade" transform="rotate(-92) scale(0.42)"/>
              <use href="#pfBlade" transform="rotate(92) scale(0.42)"/>
              <use href="#pfBlade" transform="rotate(-60) scale(0.66)"/>
              <use href="#pfBlade" transform="rotate(60) scale(0.66)"/>
              <use href="#pfBlade" transform="rotate(-29) scale(0.86)"/>
              <use href="#pfBlade" transform="rotate(29) scale(0.86)"/>
              <use href="#pfBlade" transform="scale(1)"/>
            </g>
            <filter id="pfSombra" x="-20%" y="-20%" width="140%" height="140%">
              <feDropShadow dx="0" dy="1.6" stdDeviation="1.6" flood-color="#000" flood-opacity="0.35"/>
            </filter>
          </defs>
          <g filter="url(#pfSombra)">
            <ellipse cx="50" cy="122" rx="15" ry="2.4" fill="#000" opacity="0.16"/>
            <g stroke="url(#pfCaule)" stroke-linecap="round" fill="none">
              <path d="M50,122 C49.3,102 50.7,72 50,22" stroke-width="3"/>
              <path d="M49.8,106 C43,103 36,98 28,92" stroke-width="1.8"/>
              <path d="M50.2,106 C57,103 64,98 72,92" stroke-width="1.8"/>
              <path d="M49.8,88 C44,85 38,80 32,74" stroke-width="1.6"/>
              <path d="M50.2,88 C56,85 62,80 68,74" stroke-width="1.6"/>
              <path d="M49.9,70 C45.5,67 41.5,62 37,57" stroke-width="1.4"/>
              <path d="M50.1,70 C54.5,67 58.5,62 63,57" stroke-width="1.4"/>
              <path d="M49.9,52 C47,49.5 44.5,46 42,42" stroke-width="1.2"/>
              <path d="M50.1,52 C53,49.5 55.5,46 58,42" stroke-width="1.2"/>
            </g>
            <use href="#pfFolha" transform="translate(28,92) rotate(-56) scale(0.46)"/>
            <use href="#pfFolha" transform="translate(72,92) rotate(56) scale(0.46)"/>
            <use href="#pfFolha" transform="translate(50,106) rotate(-8) scale(0.2)"/>
            <use href="#pfFolha" transform="translate(32,74) rotate(-48) scale(0.42)"/>
            <use href="#pfFolha" transform="translate(68,74) rotate(48) scale(0.42)"/>
            <use href="#pfFolha" transform="translate(50,88) rotate(8) scale(0.19)"/>
            <use href="#pfFolha" transform="translate(37,57) rotate(-40) scale(0.36)"/>
            <use href="#pfFolha" transform="translate(63,57) rotate(40) scale(0.36)"/>
            <use href="#pfFolha" transform="translate(50,70) rotate(-6) scale(0.18)"/>
            <use href="#pfFolha" transform="translate(42,42) rotate(-30) scale(0.29)"/>
            <use href="#pfFolha" transform="translate(58,42) rotate(30) scale(0.29)"/>
            <use href="#pfFolha" transform="translate(50,24) scale(0.36)"/>
          </g>
        </svg>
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
        var limites_territorio = L.latLngBounds(L.latLng(-35.0, -75.0), L.latLng(6.0, -34.0));
        map_instance.setMaxBounds(limites_territorio);
        map_instance.options.worldCopyJump = false;

        function gerenciar_trava_centro() {{
            if (map_instance.getZoom() <= 4) {{
                map_instance.dragging.disable();
                map_instance.setView([-14.235, -51.925], 4, {{animate: false}});
            }} else {{
                map_instance.dragging.enable();
            }}
        }}
        map_instance.on('zoomend', gerenciar_trava_centro);
        gerenciar_trava_centro();

        // --- Popup: não fica sob o título nem cortado pela borda da tela ---
        function folga() {{
            var largo = window.innerWidth > 760;
            return {{ cima: L.point(20, largo ? 95 : 70),
                      baixo: L.point(largo ? 265 : 20, largo ? 75 : 25) }};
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
            rosa.style.cursor = 'pointer';
            rosa.addEventListener('click', function() {{ map_instance.setView([-14.235, -51.925], 4); }});
        }}
    }});
</script>
"""
mapa.get_root().html.add_child(folium.Element(trava_centro_js))

folium.LayerControl(position='bottomleft', collapsed=True).add_to(mapa)
mapa.save('index.html')
logger.info("Isolamento geométrico total estabelecido. Arquivo gerado: index.html")