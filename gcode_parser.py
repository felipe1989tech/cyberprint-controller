import re

def extrair_metadados_gcode(caminho_arquivo):
    """
    Varre o arquivo G-code identificando automaticamente a sintaxe do fatiador
    usado (Cura, PrusaSlicer, OrcaSlicer, Simplify3D) para extrair peso e tempo.
    """
    tempo_segundos = 0
    peso_gramas = 0.0

    try:
        with open(caminho_arquivo, 'r', encoding='utf-8', errors='ignore') as f:
            linhas_iniciais = [f.readline() for _ in range(250)]
            
            # Alguns fatiadores colocam o resumo no final do arquivo
            f.seek(0, 2)  # Vai para o fim do arquivo
            tamanho_arquivo = f.tell()
            f.seek(max(0, tamanho_arquivo - 20000)) # Lê os últimos ~20KB
            linhas_finais = f.readlines()

        conteudo = "\n".join(linhas_iniciais + linhas_finais)

        # ---------------------------------------------------------
        # 1. PARSER DE TEMPO (Minutos/Segundos)
        # ---------------------------------------------------------
        # Padrão Cura: ;TIME:10800
        match_tempo_cura = re.search(r';TIME:(\d+)', conteudo)
        
        # Padrão Prusa/Orca: ; estimated printing time (normal mode) = 2h 30m 15s
        match_tempo_prusa = re.search(
            r'; estimated printing time \(normal mode\)\s*=\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?', 
            conteudo
        )

        if match_tempo_cura:
            tempo_segundos = int(match_tempo_cura.group(1))
        elif match_tempo_prusa:
            horas = int(match_tempo_prusa.group(1) or 0)
            minutos = int(match_tempo_prusa.group(2) or 0)
            segundos = int(match_tempo_prusa.group(3) or 0)
            tempo_segundos = (horas * 3600) + (minutos * 60) + segundos

        # ---------------------------------------------------------
        # 2. PARSER DE PESO (Gramas)
        # ---------------------------------------------------------
        # Padrão Prusa/Orca: ; filament used [g] = 45.50
        match_peso_g = re.search(r'; filament used \[g\]\s*=\s*([\d\.]+)', conteudo)
        
        # Padrão Cura (Metros): ;Filament used: 4.52m -> converte aprox. (PLA 1.75mm ~ 3.0g/m)
        match_metro_cura = re.search(r';Filament used:\s*([\d\.]+)m', conteudo)

        if match_peso_g:
            peso_gramas = float(match_peso_g.group(1))
        elif match_metro_cura:
            metros = float(match_metro_cura.group(1))
            peso_gramas = metros * 2.98  # Densidade média aproximada do PLA 1.75mm

    except Exception as e:
        print(f"[PARSER ERROR] Falha ao ler metadados do G-code: {e}")

    tempo_minutos = round(tempo_segundos / 60)
    return round(peso_gramas, 2), tempo_minutos
