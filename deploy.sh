#!/bin/bash
# ============================================================
# TALINE 2.0 — Script de Deploy no Servidor Vultr
# Executa no servidor remoto via SSH
# ============================================================

set -e  # Parar em caso de erro

PROJECT_DIR="/root/taline-sdr"
LOG_DIR="$PROJECT_DIR/logs"

echo "🛸 Iniciando deploy do Taline 2.0..."
echo "📁 Diretório: $PROJECT_DIR"
echo "⏰ $(date)"

# ============================================================
# 1. CRIAR ESTRUTURA DE DIRETÓRIOS
# ============================================================
mkdir -p $PROJECT_DIR/{agents,integrations,prompts,utils,logs,docs}
touch $PROJECT_DIR/agents/__init__.py
touch $PROJECT_DIR/integrations/__init__.py
touch $PROJECT_DIR/utils/__init__.py
echo "✅ Estrutura de diretórios criada"

# ============================================================
# 2. INSTALAR DEPENDÊNCIAS
# ============================================================
echo "📦 Instalando dependências Python..."
pip3 install \
    fastapi \
    uvicorn \
    apscheduler \
    python-dotenv \
    httpx \
    openai \
    notion-client \
    pytz \
    --break-system-packages \
    --quiet

echo "✅ Dependências instaladas"

# ============================================================
# 3. VERIFICAR INSTALAÇÃO
# ============================================================
python3 -c "
import fastapi, uvicorn, apscheduler, openai, notion_client, pytz
print('✅ Todos os módulos importados com sucesso')
print(f'  FastAPI: {fastapi.__version__}')
print(f'  OpenAI: {openai.__version__}')
"

# ============================================================
# 4. CRIAR SERVIÇO SYSTEMD
# ============================================================
cat > /etc/systemd/system/taline-sdr.service << 'SERVICE_EOF'
[Unit]
Description=Taline 2.0 - SDR Autônomo Italinea
After=network.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/root/taline-sdr
EnvironmentFile=/root/taline-sdr/.env
ExecStart=/usr/bin/python3 /root/taline-sdr/main.py
Restart=always
RestartSec=10
StandardOutput=append:/root/taline-sdr/logs/taline.log
StandardError=append:/root/taline-sdr/logs/taline-error.log

[Install]
WantedBy=multi-user.target
SERVICE_EOF

systemctl daemon-reload
echo "✅ Serviço systemd configurado"

# ============================================================
# 5. CONFIGURAR NGINX (PROXY REVERSO)
# ============================================================
# Verificar se nginx está instalado
if command -v nginx &> /dev/null; then
    cat > /etc/nginx/sites-available/taline << 'NGINX_EOF'
server {
    listen 80;
    server_name _;

    # Taline 2.0 SDR
    location /taline/ {
        proxy_pass http://127.0.0.1:8001/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 60s;
    }

    # Health check direto
    location /taline/health {
        proxy_pass http://127.0.0.1:8001/health;
    }
}
NGINX_EOF

    # Ativar site (se não existir link)
    ln -sf /etc/nginx/sites-available/taline /etc/nginx/sites-enabled/taline 2>/dev/null || true
    nginx -t && systemctl reload nginx
    echo "✅ Nginx configurado"
fi

echo ""
echo "🎉 Deploy concluído!"
echo ""
echo "📋 PRÓXIMOS PASSOS:"
echo "  1. Verificar .env: cat $PROJECT_DIR/.env"
echo "  2. Iniciar serviço: systemctl start taline-sdr"
echo "  3. Ver logs: tail -f $PROJECT_DIR/logs/taline.log"
echo "  4. Health check: curl http://localhost:8001/health"
echo ""
echo "🔗 URL do Webhook para BotConversa:"
echo "  http://216.238.123.50:8001/webhook/botconversa"
