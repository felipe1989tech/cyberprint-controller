"""CyberPrint - Controlador web embarcado para impressoras 3D com firmware Marlin.

A arquitetura usa sessoes seriais atomicas: cada comando abre, envia e fecha a
porta imediatamente. Isso evita que o barramento USB fique preso e previne
quedas de buffer que causam 'stuttering' na impressao.
"""

import os
import time
from functools import wraps

import cv2
import serial
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

from gcode_parser import extrair_metadados_gcode

# =========================================================
# CONFIGURACAO
# =========================================================

# Carrega as variaveis do arquivo .env (se existir). Valores ja definidos no
# ambiente do sistema tem precedencia sobre os do arquivo.
load_dotenv()

app = Flask(__name__)

# Segredos e credenciais vem de variaveis de ambiente (ver .env.example).
# NUNCA deixe valores reais fixados no codigo-fonte.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")
APP_USERNAME = os.environ.get("APP_USERNAME", "admin")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "admin")

PORTA_IMPRESSORA = os.environ.get("PRINTER_PORT", "/dev/ttyUSB0")
BAUDRATE_IMPRESSORA = int(os.environ.get("PRINTER_BAUDRATE", "115200"))
CAMERA_INDEX = int(os.environ.get("CAMERA_INDEX", "0"))

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

# Extensoes aceitas no upload
EXTENSOES_PERMITIDAS = {".gcode"}


def login_obrigatorio(view):
    """Decorator que exige sessao autenticada para uma rota."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapper


# =========================================================
# MOTOR DE COMUNICACAO SERIAL ISOLADA
# =========================================================


def ler_progresso_sd_isolado():
    """Envia M27 e calcula a porcentagem de impressao a partir do SD.

    Retorna (porcentagem_float, status_string).
    """
    progresso = 0.0
    status = "Ociosa ou Pronta"
    try:
        with serial.Serial(PORTA_IMPRESSORA, BAUDRATE_IMPRESSORA, timeout=1.5) as ser:
            ser.write(b"M27\r\n")
            ser.flush()

            inicio = time.time()
            while (time.time() - inicio) < 1.0:
                if ser.in_waiting > 0:
                    linha = ser.readline().decode("ascii", errors="ignore").strip()

                    # Exemplo de retorno do Marlin: "SD printing byte 54321/100000"
                    if "byte" in linha:
                        status = "Imprimindo do SD"
                        try:
                            partes = linha.split("byte ")[1].split("/")
                            bytes_impressos = int(partes[0])
                            bytes_totais = int(partes[1])
                            if bytes_totais > 0:
                                progresso = round((bytes_impressos / bytes_totais) * 100, 1)
                        except (ValueError, IndexError) as e:
                            app.logger.warning("Erro ao interpretar M27: %s", e)
                    elif "Not SD printing" in linha:
                        status = "Pronta / Sem Impressao Ativa"
                        progresso = 0.0
    except serial.SerialException as e:
        app.logger.error("Falha ao ler M27: %s", e)
        status = "Impressora Desconectada"

    return progresso, status


def enviar_gcode_isolado(comando):
    """Abre a porta, envia o comando com terminacao limpa e fecha imediatamente."""
    try:
        comando_completo = (comando.strip() + "\r\n").encode("ascii")
        with serial.Serial(PORTA_IMPRESSORA, BAUDRATE_IMPRESSORA, timeout=2) as ser:
            ser.write(comando_completo)
            ser.flush()
        app.logger.info("Comando enviado: %s", comando.strip())
        return True
    except (serial.SerialException, UnicodeEncodeError) as e:
        app.logger.error("Falha ao enviar '%s': %s", comando.strip(), e)
        return False


def ler_temperatura_isolada():
    """Envia M105, le a resposta e fecha a porta. Retorna (hotend, mesa)."""
    try:
        with serial.Serial(PORTA_IMPRESSORA, BAUDRATE_IMPRESSORA, timeout=2) as ser:
            ser.write(b"M105\r\n")
            ser.flush()

            inicio = time.time()
            while (time.time() - inicio) < 1.5:
                if ser.in_waiting > 0:
                    linha = ser.readline().decode("ascii", errors="ignore").strip()
                    if "T:" in linha:
                        partes = linha.split()
                        temp_bico = next(
                            (p for p in partes if p.startswith("T:")), "T:0.0"
                        ).split(":")[1].split("/")[0]
                        temp_mesa = next(
                            (p for p in partes if p.startswith("B:")), "B:0.0"
                        ).split(":")[1].split("/")[0]
                        return float(temp_bico), float(temp_mesa)
    except (serial.SerialException, ValueError, IndexError) as e:
        app.logger.error("Falha ao ler temperatura: %s", e)
    return 0.0, 0.0


def listar_arquivos_sd_isolado():
    """Lista arquivos G-code do cartao SD via comando M20 (sincrono)."""
    arquivos = []
    try:
        with serial.Serial(PORTA_IMPRESSORA, BAUDRATE_IMPRESSORA, timeout=2) as ser:
            ser.write(b"M20\r\n")
            ser.flush()

            inicio = time.time()
            while (time.time() - inicio) < 2.0:
                if ser.in_waiting > 0:
                    linha = ser.readline().decode("ascii", errors="ignore").strip()
                    if "Begin file list" in linha or "End file list" in linha or linha == "ok":
                        continue
                    nome = linha.split(" ")[0].strip()
                    if nome.upper().endswith((".GCO", ".GCODE")):
                        arquivos.append(nome)
    except serial.SerialException as e:
        app.logger.error("Falha ao listar arquivos do SD: %s", e)
    return arquivos


def impressora_ocupada():
    """Retorna True se a impressora estiver executando um trabalho do SD."""
    _, status = ler_progresso_sd_isolado()
    return status == "Imprimindo do SD"


# =========================================================
# AUTENTICACAO
# =========================================================


@app.route("/", methods=["GET"])
def index():
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if (
            request.form.get("username") == APP_USERNAME
            and request.form.get("password") == APP_PASSWORD
        ):
            session["user"] = APP_USERNAME
            return redirect(url_for("dashboard"))
        flash("Usuario ou senha invalidos", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.pop("user", None)
    return redirect(url_for("login"))


# =========================================================
# DASHBOARD
# =========================================================


@app.route("/dashboard")
@login_obrigatorio
def dashboard():
    # Card estatico: a lista de impressoras vira de um unico dispositivo local.
    impressora = {
        "id": 1,
        "name": "Ender-3",
        "porta": PORTA_IMPRESSORA,
        "status": "Online",
    }
    return render_template("dashboard.html", printers={"Impressora_1": impressora})


# =========================================================
# CONTROLE
# =========================================================


@app.route("/control/<printer_name>")
@login_obrigatorio
def control(printer_name):
    t_bico, t_mesa = ler_temperatura_isolada()
    porcentagem, status_marlin = ler_progresso_sd_isolado()
    dados_impressora = {
        "porta": PORTA_IMPRESSORA,
        "temperature": {"hotend": t_bico, "bed": t_mesa},
        "progresso": porcentagem,
        "status": status_marlin,
    }
    arquivos_sd = listar_arquivos_sd_isolado()
    return render_template(
        "control.html",
        printer=dados_impressora,
        printer_name=printer_name,
        arquivos_sd=arquivos_sd,
    )


@app.route("/move/<printer_name>", methods=["POST"])
@login_obrigatorio
def move(printer_name):
    axis = request.form.get("axis")
    distance = request.form.get("distance")
    if axis and distance:
        enviar_gcode_isolado("G91")  # Movimento relativo
        enviar_gcode_isolado(f"G1 {axis}{distance} F3000")
        enviar_gcode_isolado("G90")  # Volta ao absoluto
    return redirect(url_for("control", printer_name=printer_name))


@app.route("/aquecer/<printer_name>", methods=["POST"])
@login_obrigatorio
def aquecer(printer_name):
    # Trava de seguranca termica: nao altera temperaturas durante impressao.
    if impressora_ocupada():
        flash(
            "Acao bloqueada! Nao e permitido alterar temperaturas durante a impressao.",
            "error",
        )
        return redirect(url_for("control", printer_name=printer_name))

    material = request.form.get("material")
    temperaturas = {
        "pla": (200, 60, "PLA (200C / 60C)"),
        "abs": (240, 100, "ABS (240C / 100C)"),
    }
    if material in temperaturas:
        hotend, mesa, descricao = temperaturas[material]
        enviar_gcode_isolado(f"M104 S{hotend}")
        enviar_gcode_isolado(f"M140 S{mesa}")
        flash(f"Aquecendo para {descricao}...", "success")
    return redirect(url_for("control", printer_name=printer_name))


@app.route("/comando/<printer_name>", methods=["POST"])
@login_obrigatorio
def comando(printer_name):
    comando_gcode = request.form.get("command")
    if comando_gcode:
        enviar_gcode_isolado(comando_gcode)
    return redirect(url_for("control", printer_name=printer_name))


@app.route("/sd/parar/<printer_name>", methods=["POST"])
@login_obrigatorio
def parar_impressao(printer_name):
    app.logger.warning("Parada de emergencia disparada para: %s", printer_name)
    # Sequencia "dispara e esquece" para abortar com seguranca.
    for cmd in ("M25", "M104 S0", "M140 S0", "M107"):
        enviar_gcode_isolado(cmd)
    flash("Impressao abortada e aquecedores desligados por seguranca!", "warning")
    return redirect(url_for("control", printer_name=printer_name))


@app.route("/sd/arquivos/<printer_name>")
@login_obrigatorio
def sd_arquivos(printer_name):
    """Lista os arquivos do SD em JSON (rota antes quebrada por variavel 'printers')."""
    return jsonify(listar_arquivos_sd_isolado())


@app.route("/sd/imprimir/<printer_name>/<path:arquivo>", methods=["POST"])
@login_obrigatorio
def sd_imprimir(printer_name, arquivo):
    app.logger.info("Iniciando arquivo do cartao: %s", arquivo)
    # 'path' aceita nomes com espacos; valida extensao para evitar abuso.
    if not arquivo.upper().endswith((".GCO", ".GCODE")):
        flash("Formato de arquivo invalido.", "error")
        return redirect(url_for("control", printer_name=printer_name))
    enviar_gcode_isolado(f"M23 {arquivo}")
    enviar_gcode_isolado("M24")
    return redirect(url_for("control", printer_name=printer_name))


@app.route("/upload", methods=["POST"])
@login_obrigatorio
def upload_arquivo():
    if impressora_ocupada():
        flash("Acao bloqueada! A impressora esta executando um trabalho.", "error")
        return redirect(request.referrer or url_for("control", printer_name="Impressora_1"))

    if "file" not in request.files:
        flash("Nenhum arquivo encontrado", "error")
        return redirect(request.referrer or url_for("dashboard"))

    arquivo = request.files["file"]
    if arquivo.filename == "":
        flash("Nenhum arquivo selecionado", "error")
        return redirect(request.referrer or url_for("dashboard"))

    if not arquivo.filename.lower().endswith(".gcode"):
        flash("Formato invalido. Envie apenas arquivos .gcode", "error")
        return redirect(request.referrer or url_for("dashboard"))

    # Nome curto no padrao 8.3 do Marlin
    nome_original = arquivo.filename.upper().replace(" ", "_")
    nome_arquivo_sd = (
        nome_original[:8] + ".GCO" if len(nome_original) > 12 else nome_original
    )

    app.logger.info("Enviando %s para o cartao SD", nome_arquivo_sd)
    try:
        with serial.Serial(PORTA_IMPRESSORA, BAUDRATE_IMPRESSORA, timeout=3) as ser:
            ser.write(f"M28 {nome_arquivo_sd}\r\n".encode("ascii"))
            ser.flush()
            time.sleep(0.5)

            for linha in arquivo:
                linha_texto = linha.decode("utf-8", errors="ignore").strip()
                if not linha_texto or linha_texto.startswith(";"):
                    continue
                ser.write((linha_texto + "\r\n").encode("ascii"))

            ser.flush()
            time.sleep(0.5)
            ser.write(b"M29\r\n")
            ser.flush()
        flash(f"Arquivo gravado no cartao SD como {nome_arquivo_sd}!", "success")
    except serial.SerialException as e:
        app.logger.error("Erro ao transferir para o SD: %s", e)
        flash(f"Erro ao transferir: {e}", "error")

    return redirect(request.referrer or url_for("dashboard"))


# =========================================================
# PRECIFICACAO
# =========================================================


def calcular_precificacao_detalhada(
    peso_g,
    tempo_min,
    preco_kg,
    tarifa_kwh,
    potencia_w=150,
    margem_lucro=100,
    depreciacao_h=1.50,
    falhas_pct=5,
):
    """Calcula custos operacionais e aplica taxa de risco e margem de lucro."""
    horas = tempo_min / 60.0

    custo_material = (peso_g / 1000.0) * preco_kg
    custo_energia = ((potencia_w / 1000.0) * horas) * tarifa_kwh
    custo_maquina = horas * depreciacao_h

    subtotal = custo_material + custo_energia + custo_maquina
    custo_risco = subtotal * (falhas_pct / 100.0)
    custo_total_base = subtotal + custo_risco
    preco_venda = custo_total_base * (1 + (margem_lucro / 100.0))

    return {
        "custo_material": round(custo_material, 2),
        "custo_energia": round(custo_energia, 2),
        "custo_maquina": round(custo_maquina, 2),
        "custo_risco": round(custo_risco, 2),
        "custo_total_base": round(custo_total_base, 2),
        "preco_venda": round(preco_venda, 2),
        "lucro_liquido": round(preco_venda - custo_total_base, 2),
    }


@app.route("/precificacao", methods=["GET", "POST"])
@login_obrigatorio
def precificacao():
    resultado = None
    dados_iniciais = {
        "peso": "",
        "tempo": "",
        "preco_kg": 100.0,
        "tarifa_kwh": 0.90,
        "margem": 100,
    }

    if request.method == "POST":
        try:
            dados_iniciais["peso"] = float(request.form.get("peso", 0))
            dados_iniciais["tempo"] = float(request.form.get("tempo", 0))
            dados_iniciais["preco_kg"] = float(request.form.get("preco_kg", 100.0))
            dados_iniciais["tarifa_kwh"] = float(request.form.get("tarifa_kwh", 0.90))
            dados_iniciais["margem"] = float(request.form.get("margem", 100.0))

            resultado = calcular_precificacao_detalhada(
                peso_g=dados_iniciais["peso"],
                tempo_min=dados_iniciais["tempo"],
                preco_kg=dados_iniciais["preco_kg"],
                tarifa_kwh=dados_iniciais["tarifa_kwh"],
                margem_lucro=dados_iniciais["margem"],
            )
        except ValueError:
            flash("Valores numericos invalidos fornecidos.", "error")

    return render_template("precificacao.html", resultado=resultado, dados=dados_iniciais)


@app.route("/api/parse-gcode", methods=["POST"])
@login_obrigatorio
def api_parse_gcode():
    """Endpoint AJAX que processa um G-code sem recarregar a pagina."""
    if "file" not in request.files:
        return jsonify({"error": "Nenhum arquivo enviado"}), 400

    arquivo = request.files["file"]
    if not arquivo.filename or not arquivo.filename.lower().endswith(".gcode"):
        return jsonify({"error": "Formato invalido. Envie um arquivo .gcode"}), 400

    nome_seguro = secure_filename(arquivo.filename)
    caminho = os.path.join(app.config["UPLOAD_FOLDER"], nome_seguro)
    arquivo.save(caminho)
    try:
        peso, tempo = extrair_metadados_gcode(caminho)
    finally:
        if os.path.exists(caminho):
            os.remove(caminho)

    return jsonify({"peso": peso, "tempo": tempo, "sucesso": True})


# =========================================================
# CAMERA / VIDEO
# =========================================================


def gerar_frames():
    cap = cv2.VideoCapture(CAMERA_INDEX)
    try:
        while True:
            success, frame = cap.read()
            if not success:
                time.sleep(0.1)
                continue

            ret, buffer = cv2.imencode(".jpg", frame)
            if not ret:
                continue

            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + buffer.tobytes() + b"\r\n"
            )
    finally:
        cap.release()


@app.route("/video/<printer_name>")
@login_obrigatorio
def video(printer_name):
    return Response(
        gerar_frames(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
    )


# =========================================================
# MAIN
# =========================================================

if __name__ == "__main__":
    # Avisa quando as credenciais de desenvolvimento estao em uso.
    if APP_PASSWORD == "admin" or app.secret_key == "dev-only-change-me":
        app.logger.warning(
            "AVISO: usando SECRET_KEY/APP_PASSWORD padrao. "
            "Defina variaveis de ambiente antes de expor a aplicacao."
        )

    # debug fica DESLIGADO por padrao: nunca exponha o debugger em producao.
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="0.0.0.0", port=5000, debug=debug)
