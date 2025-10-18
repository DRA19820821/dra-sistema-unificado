# backend/api/routes_pipeline.py
"""
Rotas para pipeline completo: Guias → Mapas
"""

from fastapi import APIRouter, HTTPException, File, UploadFile
from pathlib import Path
from typing import List
import asyncio

from ..core.config import get_settings
from ..services.config_parser import parse_yaml_config
from ..agents.guias.graph import execute_graph_guias
from ..agents.mapas.graph import execute_graph_mapas
from ..api.websocket import manager
from ..utils.logger import logger

router = APIRouter()
settings = get_settings()


@router.post("/process-full")
async def process_full_pipeline(
    config_file: UploadFile = File(...),
    modo: str = "sequencial"  # ou "paralelo"
):
    """
    Pipeline completo: Gera guias e depois mapas automaticamente.
    
    Fluxo:
    1. Parse do YAML de configuração
    2. Executa LangGraph GUIAS para gerar HTMLs
    3. Detecta HTMLs gerados
    4. Executa LangGraph MAPAS para gerar .mmd
    
    Args:
        config_file: Arquivo YAML de configuração
        modo: "sequencial" ou "paralelo"
    """
    
    try:
        logger.info("🚀 Iniciando pipeline completo")
        
        # === ETAPA 1: PARSE CONFIG ===
        await manager.send_progress({
            "stage": "config",
            "pipeline": "full",
            "message": "Carregando configuração...",
            "percentage": 0
        })
        
        config_content = await config_file.read()
        config = parse_yaml_config(config_content)
        
        logger.info(f"📋 Config carregada: {config['projeto']['nome']}")
        
        # === ETAPA 2: GERAR GUIAS ===
        await manager.send_progress({
            "stage": "guias",
            "pipeline": "full",
            "message": "Iniciando geração de guias...",
            "percentage": 5
        })
        
        await manager.send_log({
            "level": "info",
            "message": f"📚 Gerando {len(config['topicos'])} guia(s)..."
        })
        
        # Executa graph de guias
        resultado_guias = await execute_graph_guias(
            config=config,
            modo=modo
        )
        
        if resultado_guias["status"] != "concluido":
            raise Exception(f"Falha na geração de guias: {resultado_guias.get('erro_msg')}")
        
        arquivos_html = resultado_guias.get("arquivos_gerados", [])
        
        logger.success(f"✅ {len(arquivos_html)} guia(s) gerado(s)")
        
        await manager.send_progress({
            "stage": "guias",
            "pipeline": "full",
            "message": f"✅ {len(arquivos_html)} guias gerados",
            "percentage": 50
        })
        
        # === ETAPA 3: GERAR MAPAS ===
        await manager.send_progress({
            "stage": "mapas",
            "pipeline": "full",
            "message": "Iniciando geração de mapas mentais...",
            "percentage": 55
        })
        
        await manager.send_log({
            "level": "info",
            "message": f"🗺️ Processando {len(arquivos_html)} HTML(s) para mapas..."
        })
        
        # Executa graph de mapas para cada HTML
        resultados_mapas = []
        
        for i, html_file in enumerate(arquivos_html, 1):
            progress = 55 + (40 * i / len(arquivos_html))
            
            await manager.send_progress({
                "stage": "mapas",
                "pipeline": "full",
                "message": f"Processando {html_file} ({i}/{len(arquivos_html)})...",
                "percentage": int(progress)
            })
            
            try:
                resultado_mapa = await execute_graph_mapas(
                    html_filename=html_file,
                    config=config["modelos_mapas"]
                )
                
                resultados_mapas.append(resultado_mapa)
                
                if resultado_mapa["status"] == "concluido":
                    num_partes = len(resultado_mapa.get("partes_processadas", []))
                    logger.success(f"✅ {html_file}: {num_partes} mapa(s)")
                else:
                    logger.error(f"❌ {html_file}: {resultado_mapa.get('erro_msg')}")
                    
            except Exception as e:
                logger.error(f"❌ Erro em {html_file}: {e}")
                resultados_mapas.append({
                    "html_file": html_file,
                    "status": "erro",
                    "erro_msg": str(e)
                })
        
        # === CONCLUSÃO ===
        await manager.send_progress({
            "stage": "completo",
            "pipeline": "full",
            "message": "Pipeline completo concluído!",
            "percentage": 100
        })
        
        # Conta arquivos .mmd gerados
        total_mmds = sum(
            len(r.get("partes_processadas", []))
            for r in resultados_mapas
            if r.get("status") == "concluido"
        )
        
        await manager.send_completion({
            "success": True,
            "pipeline": "full",
            "guias": {
                "total": len(arquivos_html),
                "arquivos": arquivos_html
            },
            "mapas": {
                "total": total_mmds,
                "resultados": resultados_mapas
            }
        })
        
        logger.success(
            f"🎉 Pipeline completo!\n"
            f"   📚 Guias: {len(arquivos_html)}\n"
            f"   🗺️ Mapas: {total_mmds}"
        )
        
        return {
            "status": "completed",
            "pipeline": "full",
            "guias": {
                "total": len(arquivos_html),
                "arquivos": arquivos_html,
                "estatisticas": resultado_guias.get("estatisticas")
            },
            "mapas": {
                "total": total_mmds,
                "resultados": resultados_mapas
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erro no pipeline: {e}")
        
        await manager.send_log({
            "level": "error",
            "message": f"❌ Erro crítico: {str(e)}"
        })
        
        raise HTTPException(500, str(e))


@router.post("/process-guias-only")
async def process_guias_only(config_file: UploadFile = File(...)):
    """Processa apenas geração de guias (sem mapas)."""
    try:
        config_content = await config_file.read()
        config = parse_yaml_config(config_content)
        
        resultado = await execute_graph_guias(config=config)
        
        return {
            "status": "completed",
            "pipeline": "guias-only",
            "resultado": resultado
        }
        
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/process-mapas-only")
async def process_mapas_only(
    html_files: List[str],
    config_file: UploadFile = File(...)
):
    """
    Processa apenas geração de mapas (de HTMLs existentes).
    
    Args:
        html_files: Lista de nomes de arquivos HTML em output/guias/
        config_file: YAML com config dos modelos de mapas
    """
    try:
        config_content = await config_file.read()
        config = parse_yaml_config(config_content)
        
        resultados = []
        
        for html_file in html_files:
            resultado = await execute_graph_mapas(
                html_filename=html_file,
                config=config["modelos_mapas"]
            )
            resultados.append(resultado)
        
        return {
            "status": "completed",
            "pipeline": "mapas-only",
            "resultados": resultados
        }
        
    except Exception as e:
        raise HTTPException(500, str(e))