# ⚡ CyberPrint

[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/framework-Flask-black.svg)](https://flask.palletsprojects.com/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Controlador web embarcado para monitoramento e controle de impressoras 3D com
firmware **Marlin** (linha Creality Ender e similares).

O projeto adota uma **arquitetura síncrona atômica**: cada comando abre a porta
serial, envia a instrução e fecha a conexão imediatamente. Isso evita que o
barramento USB fique preso, previne quedas de buffer e eliminate o *stuttering*
(defeitos de superfície) causado por comunicação concorrente.

```text
       [ Interface Web / Touch Device ]
                      │ (HTTP / POST)
                      ▼
         [ Flask App Engine (CyberPrint) ]
                      │
         ┌────────────┴────────────┐
         ▼ (Sessão atômica)        ▼ (Buffer isolado)
   [ Webcam em tempo real ]   [ Armazenamento local / SD ]
     └─► OpenCV Stream         └─► Marlin G-code (M28/M29)
```

## ✨ Funcionalidades

- **Dashboard** com status da impressora.
- **Controle manual** de movimentação dos eixos (G91/G1/G90).
- **Aquecimento** preset de PLA e ABS, com trava de segurança que bloqueia
  alterações térmicas durante uma impressão.
- **Parada de emergência** (M25 + desligamento de aquecedores e ventoinha).
- **Cartão SD**: listagem (M20), seleção/início de impressão (M23/M24) e upload
  de G-code via M28/M29.
- **Streaming de webcam** em MJPEG.
- **Calculadora de precificação** com custo de material, energia, depreciação,
  margem de falha e lucro.
- **Parser de metadados** de G-code compatível com Cura, PrusaSlicer,
  OrcaSlicer e Simplify3D (extrai peso e tempo estimado).

## 🚀 Instalação

```bash
git clone https://github.com/felipe1989tech/cyberprint-controller.git
cd cyberprint-controller

python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env              # edite SECRET_KEY e APP_PASSWORD
```

> ⚠️ **Importante:** nunca use as credenciais padrão em produção. Gere uma
> chave aleatória com `python3 -c "import secrets; print(secrets.token_hex(32))"`.

## ⚙️ Configuração

Toda a configuração é feita por variáveis de ambiente (arquivo `.env`):

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `SECRET_KEY` | `dev-only-change-me` | Chave de assinatura da sessão Flask |
| `APP_USERNAME` | `admin` | Usuário da interface web |
| `APP_PASSWORD` | `admin` | Senha da interface web |
| `PRINTER_PORT` | `/dev/ttyUSB0` | Porta serial da impressora |
| `PRINTER_BAUDRATE` | `115200` | Baud rate da conexão serial |
| `CAMERA_INDEX` | `0` | Índice da webcam |
| `FLASK_DEBUG` | `0` | Ativa o debugger apenas em desenvolvimento |

### 🔑 Como configurar o login

O login da interface é lido das variáveis `APP_USERNAME` e `APP_PASSWORD` de um
arquivo `.env` na raiz do projeto. **Sem esse arquivo, o app usa `admin` / `admin`
apenas para desenvolvimento** e exibe um aviso no console.

Passo a passo:

```bash
# 1. Crie seu arquivo de configuracao a partir do modelo
cp .env.example .env

# 2. Gere uma chave de sessao aleatoria e copie o resultado
python3 -c "import secrets; print(secrets.token_hex(32))"

# 3. Edite o .env e preencha os valores (exemplo abaixo)
nano .env
```

Conteúdo sugerido do `.env`:

```dotenv
SECRET_KEY=cole_aqui_a_chave_gerada_no_passo_2
APP_USERNAME=admin
APP_PASSWORD=uma_senha_forte_e_unica
PRINTER_PORT=/dev/ttyUSB0
PRINTER_BAUDRATE=115200
CAMERA_INDEX=0
FLASK_DEBUG=0
```

```bash
# 4. Restringa o acesso ao arquivo (ele contem a senha)
chmod 600 .env

# 5. Reinicie a aplicacao para carregar as novas credenciais
python app.py
```

Acesse http://localhost:5000 e entre com `APP_USERNAME` / `APP_PASSWORD`.

> ⚠️ **Regras importantes**
>
> - As variáveis são lidas **na inicialização**: após alterar o `.env`, pare e
>   reinicie o servidor.
> - O `.env` está no `.gitignore` e **nunca deve ser enviado ao GitHub**. Se
>   usar `systemd`, Docker ou outro deploy, forneça as variáveis pelo próprio
>   mecanismo da ferramenta em vez de versionar o arquivo.
> - Variáveis definidas no ambiente do sistema têm precedência sobre as do
>   `.env` — útil para sobrescrever a senha sem editar arquivos.
> - Troque sempre o `APP_PASSWORD` padrão antes de expor a aplicação na rede,
>   e prefira uma senha longa e única.

Em uma Raspberry Pi, o usuário precisa pertencer ao grupo `dialout` para
acessar a serial:

```bash
sudo usermod -aG dialout $USER
```

## ▶️ Execução

```bash
python app.py
```

Acesse `http://<ip-do-dispositivo>:5000`.

Para desenvolvimento com auto-reload:

```bash
FLASK_DEBUG=1 python app.py
```

## 🧪 Estrutura do projeto

```text
cyberprint-controller/
├── app.py                 # Aplicação Flask, rotas e comunicação serial
├── gcode_parser.py        # Extração de peso/tempo de metadados G-code
├── config.json            # Exemplo de configuração de impressoras
├── templates/             # Templates Jinja2 (login, dashboard, controle, precificação)
├── static/img/            # Logotipos
├── uploads/               # Área temporária de upload (gitignored)
└── .env.example           # Modelo de variáveis de ambiente
```

## 🛡️ Boas práticas adotadas

- Segredos e credenciais **fora do código-fonte** (variáveis de ambiente).
- `debug` desligado por padrão (o debugger do Flask nunca é exposto).
- `secure_filename()` em uploads e validação de extensões.
- Decorator de autenticação aplicado a todas as rotas protegidas.
- Travas de segurança para operações térmicas e de escrita no SD.
- `.gitignore` cobrindo `venv`, `__pycache__`, `.env`, `uploads` e backups.

## 📄 Licença

Distribuído sob a licença [MIT](LICENSE).
