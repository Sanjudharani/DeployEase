#!/usr/bin/env bash
# DeployEase Predefined Template: Python Flask Application (v1.0.0)
# Provisions Python3, pip, venv, requirements, Gunicorn, systemd service, and Nginx reverse proxy.
set -euo pipefail

APP_NAME="${APP_NAME:-flask-app}"
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"
APP_PORT="${APP_PORT:-5000}"
WSGI_ENTRY="${WSGI_ENTRY:-app:app}"
DEPLOY_DIR="/opt/deployease/${APP_NAME}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-pip python3-venv nginx git

echo "[DeployEase] Cloning Flask repository (${BRANCH})..."
mkdir -p /opt/deployease
rm -rf "${DEPLOY_DIR}"
git clone --depth 1 --branch "${BRANCH}" "${REPO_URL}" "${DEPLOY_DIR}"

echo "[DeployEase] Creating Python virtual environment..."
python3 -m venv "${DEPLOY_DIR}/venv"
"${DEPLOY_DIR}/venv/bin/pip" install --upgrade pip
if [ -f "${DEPLOY_DIR}/requirements.txt" ]; then
    "${DEPLOY_DIR}/venv/bin/pip" install -r "${DEPLOY_DIR}/requirements.txt"
fi
"${DEPLOY_DIR}/venv/bin/pip" install gunicorn

if [ -f /etc/deployease/app.env ]; then
    cp /etc/deployease/app.env "${DEPLOY_DIR}/.env"
    chmod 640 "${DEPLOY_DIR}/.env"
fi

echo "[DeployEase] Creating systemd service for Gunicorn..."
cat > "/etc/systemd/system/${APP_NAME}.service" <<EOF
[Unit]
Description=DeployEase Flask Service - ${APP_NAME}
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=${DEPLOY_DIR}
EnvironmentFile=-${DEPLOY_DIR}/.env
ExecStart=${DEPLOY_DIR}/venv/bin/gunicorn --workers 3 --bind 127.0.0.1:${APP_PORT} ${WSGI_ENTRY}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

chown -R www-data:www-data "${DEPLOY_DIR}"
systemctl daemon-reload
systemctl enable "${APP_NAME}.service"
systemctl restart "${APP_NAME}.service"

echo "[DeployEase] Configuring Nginx reverse proxy..."
cat > "/etc/nginx/sites-available/${APP_NAME}" <<EOF
server {
    listen 80;
    server_name _;
    location / {
        proxy_pass http://127.0.0.1:${APP_PORT};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF

rm -f /etc/nginx/sites-enabled/default
ln -sf "/etc/nginx/sites-available/${APP_NAME}" "/etc/nginx/sites-enabled/${APP_NAME}"
nginx -t
systemctl enable nginx
systemctl restart nginx
echo "[DeployEase] Flask application deployed successfully."
